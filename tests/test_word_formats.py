"""Word format edge cases found by running real documents through the pipeline.

Every test here corresponds to a real file in ``e2e/fixtures/word`` (see its
README for provenance) that broke something during development:

* a Strict Open XML package was rejected as "not a readable Word document",
* a document whose only content sat in a text box extracted no text at all,
* footnote text (a separate package part) was silently dropped,
* a genuine Word 97-2003 ``.doc`` needed a converter that is not installed,
* documents that repeat a heading ("Key points" in every chapter) generated the
  same question twice, which collided on the ``qa_pairs`` primary key and rolled
  the whole study set back,
* long-sentence documents produced no multiple-choice items at all, so the quiz
  was unavailable exactly where there was the most material.

The fixtures are pinned by SHA-256 in ``e2e/fixtures/word/README.md`` and checked
by ``python e2e/prodtest/word_corpus.py --verify``.
"""

from __future__ import annotations

import pathlib

import pytest

from ingestion.docx_parser import DocxParser, MultiFormatParser, sniff_format
from ingestion.legacy_doc import LegacyDocError, extract_paragraphs, extract_text
from ingestion.parser import ParseError
from ingestion.qa_dataset import (
    OfflineQaGenerator,
    _cloze_mcq,
    build_qa_dataset,
    qa_id_for,
)

_FIXTURES = pathlib.Path(__file__).resolve().parents[1] / "e2e" / "fixtures" / "word"


def _fixture(name: str) -> bytes:
    """Load a committed Word fixture.

    Args:
        name: Fixture file name.

    Returns:
        The file bytes.

    Raises:
        pytest.skip: When the fixture is not present (partial checkout).
    """
    path = _FIXTURES / name
    if not path.is_file():
        pytest.skip(f"missing fixture {name}")
    return path.read_bytes()


class TestStrictOpenXml:
    """Word's "Strict Open XML" save mode uses different namespaces."""

    def test_strict_package_is_normalised_and_parsed(self) -> None:
        """A Strict package is converted instead of being rejected."""
        data = _fixture("strict-format.docx")
        parsed = DocxParser().parse(data)
        assert "Test" in parsed.pages[0].text
        assert parsed.content_hash

    def test_transitional_package_is_untouched(self) -> None:
        """A normal DOCX is not rewritten (the normaliser returns None)."""
        from ingestion.docx_parser import normalize_strict_ooxml

        assert normalize_strict_ooxml(_fixture("sample-business.docx")) is None

    def test_non_zip_payload_is_not_normalised(self) -> None:
        """A non-ZIP payload has nothing to normalise."""
        from ingestion.docx_parser import normalize_strict_ooxml

        assert normalize_strict_ooxml(b"%PDF-1.7") is None


class TestContentOutsideTheBody:
    """Text that does not live in the body paragraph flow."""

    def test_text_box_content_is_extracted(self) -> None:
        """A text box's paragraphs reach the pipeline (a callout box is content)."""
        parsed = DocxParser().parse(_fixture("text-box.docx"))
        assert "Datum plane" in parsed.pages[0].text

    def test_footnote_text_is_extracted(self) -> None:
        """Footnote text (a separate package part) is not dropped."""
        parsed = DocxParser().parse(_fixture("footnotes.docx"))
        text = parsed.pages[0].text
        assert "tachyon" in text
        # Footnote paragraphs are set smaller than body text.
        note_sizes = [
            block.font_size
            for block in parsed.pages[0].blocks
            if "tachyon" in block.text
        ]
        assert note_sizes and note_sizes[0] < 11.0

    def test_table_cells_are_extracted(self) -> None:
        """Table cells are ingested as row text, not skipped."""
        parsed = DocxParser().parse(_fixture("tables.docx"))
        text = parsed.pages[0].text
        assert "Top left" in text and "Bottom right" in text


class TestLegacyDoc:
    """Word 97-2003 binary documents are read from their piece table."""

    def test_text_is_extracted_without_a_converter(self) -> None:
        """The OLE2 piece table is decoded directly (no LibreOffice needed)."""
        text = extract_text(_fixture("legacy-word-97.doc"))
        paragraphs = extract_paragraphs(text)
        assert any("Pine & Birch" in paragraph for paragraph in paragraphs)
        assert len(paragraphs) > 10

    def test_parser_produces_sections_from_inferred_headings(self) -> None:
        """Numbered headings give a real TOC, not a whole-document fallback."""
        parsed = MultiFormatParser().parse(_fixture("legacy-word-97.doc"))
        titles = [title for _level, title, _page in parsed.native_toc]
        assert "1. Section 1" in titles
        assert parsed.page_count >= 1

    def test_control_characters_are_stripped(self) -> None:
        """Word's control characters never reach chunk text."""
        paragraphs = extract_paragraphs(extract_text(_fixture("legacy-word-97.doc")))
        joined = " ".join(paragraphs)
        for marker in ("\x07", "\r", "\x0b", "\x1f", "\x13", "\x14", "\x15"):
            assert marker not in joined

    def test_non_word_ole2_document_is_rejected(self) -> None:
        """An OLE2 file that is not Word fails with a clear message."""
        with pytest.raises(LegacyDocError, match="not a readable legacy Word"):
            extract_text(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 4096)

    def test_multi_format_parser_reads_doc_through_the_text_path(self) -> None:
        """The dispatcher parses .doc without a converter installed."""
        data = _fixture("legacy-word-97.doc")
        assert sniff_format(data) == "doc"
        parsed = MultiFormatParser().parse(data)
        assert "Pine & Birch" in parsed.pages[0].text


class TestQuizItemIdentity:
    """Q&A ids must be unique inside one document."""

    def test_same_question_in_two_sections_gets_two_ids(self) -> None:
        """Repeated headings must not collide on the primary key."""
        first = qa_id_for("doc_1", "What is the rate?", "sec_a", 0)
        second = qa_id_for("doc_1", "What is the rate?", "sec_b", 0)
        same = qa_id_for("doc_1", "What is the rate?", "sec_a", 0)
        assert first != second
        assert first == same  # deterministic for re-ingest idempotency

    def test_repeated_sections_do_not_break_the_dataset(self) -> None:
        """A document repeating one heading still produces a usable dataset."""
        body = (
            "The standard mileage reimbursement rate is 0.42 USD per kilometre for "
            "approved business travel, and claims are due within thirty days."
        )
        sections = [(f"sec_{index}", "Key points", 1, body) for index in range(12)]

        class _Store:
            def __init__(self) -> None:
                self.rows: list[object] = []

            def replace_qa_pairs(self, tenant_id: str, doc_id: str, rows: list[object]) -> int:
                self.rows.extend(rows)
                return len(rows)

        class _Vectors:
            def upsert_points(self, points: list[dict[str, object]]) -> int:
                return len(points)

        store = _Store()
        count = build_qa_dataset(
            doc_id="doc_repeat",
            tenant_id="tenant_a",
            sections=sections,  # type: ignore[arg-type]
            generator=OfflineQaGenerator(),
            embedder=_offline_embedder(),
            vector_store=_Vectors(),
            qa_store=store,  # type: ignore[arg-type]
            pairs_per_section=3,
        )
        ids = [row.qa_id for row in store.rows]
        assert count > 0
        assert len(set(ids)) == len(ids)
        questions = [row.question for row in store.rows]
        assert len(set(questions)) == len(questions)


def _offline_embedder():  # noqa: N802 - test helper
    """Build the offline embedder used by the dataset tests.

    Returns:
        A deterministic hashing embedder.
    """
    from ingestion.embedder import HashingEmbedder

    return HashingEmbedder()


class TestClozeForLongSentences:
    """Long sentences must still become multiple-choice questions."""

    def test_long_sentence_is_windowed_around_the_keyword(self) -> None:
        """A 400-character sentence yields a cloze item instead of nothing."""
        sentence = (
            "Employees must submit expense claims within thirty calendar days of the "
            "expense date, attaching itemised receipts for every line item, and any "
            "claim submitted after that window requires written director approval "
            "before it can be reimbursed through the finance portal."
        )
        pool = ["receipts", "approval", "portal", "finance", "window", "director"]
        draft = _cloze_mcq(sentence, "receipts", pool, "Expense Policy")

        assert draft is not None
        assert draft.question_type == "mcq"
        assert draft.options is not None and len(draft.options) == 4
        assert draft.options[draft.answer_index] == "receipts"
        assert "_____" in draft.question

    def test_short_sentence_still_works(self) -> None:
        """The window logic does not disturb ordinary short sentences."""
        draft = _cloze_mcq(
            "The mileage rate is 0.42 USD per kilometre.",
            "mileage",
            ["allowance", "receipt", "kilometre", "travel"],
            "Travel",
        )
        assert draft is not None
        assert draft.options[draft.answer_index] == "mileage"

    def test_missing_keyword_returns_none(self) -> None:
        """A keyword that is absent cannot produce a cloze item."""
        assert _cloze_mcq("Nothing relevant here.", "mileage", [], "Travel") is None


class TestUnsupportedUploads:
    """The format gate stays honest about what it cannot read."""

    def test_unknown_bytes_are_a_parse_error(self) -> None:
        """Random bytes are a client error listing the accepted formats."""
        with pytest.raises(ParseError, match="Only PDF and Word documents"):
            MultiFormatParser().parse(b"not a document")

    def test_empty_word_document_is_a_parse_error(self) -> None:
        """A document with no text is rejected rather than ingested empty."""
        docx = pytest.importorskip("docx")
        import io

        document = docx.Document()
        buffer = io.BytesIO()
        document.save(buffer)

        with pytest.raises(ParseError, match="no readable text"):
            DocxParser().parse(buffer.getvalue())


def _macro_enabled_docx() -> bytes:
    """Build a macro-enabled Word package (.docm shape) from a plain DOCX.

    Returns:
        Package bytes whose main part uses the macro-enabled content type and
        which carries a fake VBA part.
    """
    import io
    import zipfile

    docx = pytest.importorskip("docx")

    document = docx.Document()
    document.add_heading("1. Macro Policy", level=1)
    document.add_paragraph("Body of a macro-enabled policy document.")
    plain = io.BytesIO()
    document.save(plain)

    with zipfile.ZipFile(io.BytesIO(plain.getvalue())) as source:
        contents = {name: source.read(name) for name in source.namelist()}
    types = contents["[Content_Types].xml"].decode("utf-8").replace(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
        "application/vnd.ms-word.document.macroEnabled.main+xml",
    )
    contents["[Content_Types].xml"] = types.encode("utf-8")
    contents["word/vbaProject.bin"] = b"\x00fake-vba-project"

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as target:
        for name, blob in contents.items():
            target.writestr(name, blob)
    return buffer.getvalue()


class TestMacroEnabledAndRtf:
    """Container variants that are real user files, not corrupt input."""

    def test_macro_enabled_package_is_parsed(self) -> None:
        """A .docm upload is read (macros are never executed, only the XML)."""
        parsed = MultiFormatParser().parse(_macro_enabled_docx())
        assert "Macro Policy" in parsed.pages[0].text
        assert "macro-enabled policy" in parsed.pages[0].text

    def test_rtf_payload_gets_its_own_message(self) -> None:
        """An .rtf renamed to .doc is named for what it is."""
        rtf = bytes((0x7B, 0x5C, 0x72, 0x74, 0x66, 0x31)) + b"ansi Hello}"
        with pytest.raises(ParseError, match="Rich Text Format"):
            MultiFormatParser().parse(rtf)

    def test_plain_text_is_still_rejected(self) -> None:
        """A text file is not silently ingested."""
        with pytest.raises(ParseError, match="Only PDF and Word documents"):
            MultiFormatParser().parse(b"plain text pretending to be a document")


class TestEncryptedWord:
    """Word's 'Encrypt with Password' wraps the package in OLE2."""

    _PASSWORD = "Hunter2!"  # noqa: S105 - test fixture password, not a secret

    def _encrypted(self, password: str | None = None) -> bytes:
        """Build an encrypted DOCX.

        Args:
            password: Encryption password (defaults to the fixture password).

        Returns:
            The encrypted bytes (an OLE2 container).
        """
        import io

        msoffcrypto = pytest.importorskip("msoffcrypto")
        docx = pytest.importorskip("docx")

        document = docx.Document()
        document.add_heading("1. Secret Policy", level=1)
        document.add_paragraph("Confidential content behind a password.")
        plain = io.BytesIO()
        document.save(plain)

        encrypted = io.BytesIO()
        msoffcrypto.OfficeFile(io.BytesIO(plain.getvalue())).encrypt(
            self._PASSWORD if password is None else password, encrypted
        )
        return encrypted.getvalue()

    def test_encrypted_payload_is_recognised(self) -> None:
        """The container is detected before it is mistaken for a legacy .doc."""
        from ingestion.docx_parser import is_encrypted_ooxml

        encrypted = self._encrypted()
        assert encrypted.startswith(b"\xd0\xcf\x11\xe0")
        assert is_encrypted_ooxml(encrypted) is True
        assert is_encrypted_ooxml(_fixture("legacy-word-97.doc")) is False

    def test_without_a_password_the_message_names_the_real_problem(self) -> None:
        """No password: the user is told the file is password-protected."""
        with pytest.raises(ParseError, match="password-protected"):
            MultiFormatParser().parse(self._encrypted())

    def test_wrong_password_is_reported(self) -> None:
        """A wrong password is a client error, not a crash."""
        with pytest.raises(ParseError, match="does not decrypt"):
            MultiFormatParser().parse(self._encrypted(), "wrong-password")

    def test_right_password_decrypts_in_memory(self) -> None:
        """The document is decrypted for parsing only."""
        parsed = MultiFormatParser().parse(self._encrypted(), self._PASSWORD)
        assert "Secret Policy" in parsed.pages[0].text


class TestMultilingualWord:
    """Word documents in non-Latin scripts round-trip exactly."""

    @pytest.mark.parametrize(
        ("lang", "heading", "sentence", "token"),
        [
            ("hi", "1. परिचय", "भारत दक्षिण एशिया का एक विशाल देश है।", "भारत"),
            ("ta", "1. அறிமுகம்", "தமிழ்நாடு தென்னிந்தியாவின் ஒரு மாநிலம்.", "தமிழ்நாடு"),
            ("ar", "1. مقدمة", "القاهرة هي عاصمة مصر وأكبر مدينة.", "القاهرة"),
            ("ru", "1. Введение", "Москва является столицей России.", "Москва"),
            ("zh", "1. 简介", "北京是中华人民共和国的首都。", "北京"),
            ("th", "1. บทนำ", "กรุงเทพมหานครเป็นเมืองหลวงของประเทศไทย", "กรุงเทพ"),
        ],
    )
    def test_script_survives_extraction(
        self, lang: str, heading: str, sentence: str, token: str
    ) -> None:
        """Every character of the script comes back in order."""
        import io

        docx = pytest.importorskip("docx")
        from ingestion.unicode_text import normalize_text

        document = docx.Document()
        document.add_heading(heading, level=1)
        document.add_paragraph(sentence)
        buffer = io.BytesIO()
        document.save(buffer)

        parsed = MultiFormatParser().parse(buffer.getvalue())
        text = "\n".join(page.text for page in parsed.pages)

        assert normalize_text(token) in text
        assert normalize_text(heading) in text
        expected = "".join(normalize_text(heading + sentence).split())
        assert expected in "".join(text.split())
        assert "\ufffd" not in text
        assert parsed.native_toc, f"{lang}: heading did not form an outline"
