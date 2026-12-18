"""Production-readiness matrix: one Word document per language.

The PDF product path is already covered by ``e2e/lang22_matrix.py`` (one real PDF
per Eighth-Schedule language). Word documents have their own failure mode: the
text is not a rendered glyph stream but XML text runs, so a script can survive
extraction while being re-ordered, truncated at a code-point boundary, or dropped
by the pseudo-page reconstruction. This harness generates a real ``.docx`` per
language, runs it through the production parser and the heuristic TOC extractor
(offline), and optionally through a live stack (upload -> sections -> grounded
answer with citations), then reports one row per language.

Per language it reports:

    parse    - the document parses and every script character survives verbatim
    sections - the headings become sections (or an honest whole-document fallback)
    answer   - (live) the streamed answer quotes the document and carries citations

Any FAIL row is a production gap for the speakers of that language.

Usage:
    python e2e/prodtest/word_lang_matrix.py
    python e2e/prodtest/word_lang_matrix.py --base-url http://localhost:8000 \\
        --stack-json e2e/.local/stack.json
"""

from __future__ import annotations

import argparse
import io
import json
import pathlib
import sys
import unicodedata

_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_ROOT / "e2e") not in sys.path:  # the shared harness provisioning helper
    sys.path.insert(0, str(_ROOT / "e2e"))

from ingestion.docx_parser import MultiFormatParser  # noqa: E402
from ingestion.parser import ParseError  # noqa: E402
from ingestion.toc_extractor import extract_toc  # noqa: E402
from ingestion.unicode_text import normalize_text  # noqa: E402

#: lang -> (language name, section heading, topic sentence, expected token)
CASES: dict[str, tuple[str, str, str, str]] = {
    "hi": (
        "Hindi",
        "1. परिचय",
        "भारत दक्षिण एशिया का एक विशाल देश है जिसकी राजधानी नई दिल्ली है।",
        "भारत",
    ),
    "bn": (
        "Bengali",
        "১. ভূমিকা",
        "পশ্চিমবঙ্গ ভারতের পূর্বাঞ্চলীয় একটি রাজ্য যার রাজধানী কলকাতা।",
        "পশ্চিমবঙ্গ",
    ),
    "ta": (
        "Tamil",
        "1. அறிமுகம்",
        "தமிழ்நாடு தென்னிந்தியாவின் ஒரு மாநிலம் ஆகும், தலைநகரம் சென்னை.",
        "தமிழ்நாடு",
    ),
    "te": (
        "Telugu",
        "1. పరిచయం",
        "తెలంగాణ భారతదేశంలోని ఒక రాష్ట్రం, రాజధాని హైదరాబాద్.",
        "తెలంగాణ",
    ),
    "kn": (
        "Kannada",
        "1. ಪರಿಚಯ",
        "ಕರ್ನಾಟಕ ದಕ್ಷಿಣ ಭಾರತದ ಒಂದು ರಾಜ್ಯವಾಗಿದ್ದು ರಾಜಧಾನಿ ಬೆಂಗಳೂರು.",
        "ಕರ್ನಾಟಕ",
    ),
    "ml": (
        "Malayalam",
        "1. ആമുഖം",
        "കേരളം തെക്കേ ഇന്ത്യയിലെ ഒരു സംസ്ഥാനമാണ്, തലസ്ഥാനം തിരുവനന്തപുരം.",
        "കേരളം",
    ),
    "mr": (
        "Marathi",
        "1. प्रस्तावना",
        "महाराष्ट्र हे भारतातील एक राज्य आहे आणि राजधानी मुंबई आहे.",
        "महाराष्ट्र",
    ),
    "gu": (
        "Gujarati",
        "1. પ્રસ્તાવના",
        "ગુજરાત ભારતનું એક રાજ્ય છે અને તેની રાજધાની ગાંધીનગર છે.",
        "ગુજરાત",
    ),
    "pa": (
        "Punjabi",
        "1. ਜਾਣ-ਪਛਾਣ",
        "ਪੰਜਾਬ ਭਾਰਤ ਦਾ ਇੱਕ ਰਾਜ ਹੈ ਜਿਸਦੀ ਰਾਜਧਾਨੀ ਚੰਡੀਗੜ੍ਹ ਹੈ।",
        "ਪੰਜਾਬ",
    ),
    "or": (
        "Odia",
        "1. ପରିଚୟ",
        "ଓଡ଼ିଶା ଭାରତର ଏକ ରାଜ୍ୟ ଏବଂ ଏହାର ରାଜଧାନୀ ଭୁବନେଶ୍ୱର।",
        "ଓଡ଼ିଶା",
    ),
    "as": (
        "Assamese",
        "১. পৰিচয়",
        "অসম ভাৰতৰ এখন ৰাজ্য আৰু ইয়াৰ ৰাজধানী দিছপুৰ।",
        "অসম",
    ),
    "ur": (
        "Urdu",
        "1. تعارف",
        "دہلی بھارت کا دارالحکومت ہے اور یہ شہر تاریخی اہمیت رکھتا ہے۔",
        "دہلی",
    ),
    "sd": (
        "Sindhi",
        "1. تعارف",
        "ڪراچي پاڪستان جو سڀ کان وڏو شهر آهي ۽ سنڌ جو گاديءَ جو هنڌ آهي.",
        "ڪراچي",
    ),
    "ar": (
        "Arabic",
        "1. مقدمة",
        "القاهرة هي عاصمة مصر وأكبر مدينة في العالم العربي من حيث السكان.",
        "القاهرة",
    ),
    "he": (
        "Hebrew",
        "1. מבוא",
        "ירושלים היא עיר הבירה של ישראל ומרכז תרבותי ודתי חשוב.",
        "ירושלים",
    ),
    "fa": (
        "Persian",
        "1. مقدمه",
        "تهران پایتخت ایران است و بزرگ‌ترین شهر این کشور به شمار می‌رود.",
        "تهران",
    ),
    "ru": (
        "Russian",
        "1. Введение",
        "Москва является столицей России и крупнейшим городом страны.",
        "Москва",
    ),
    "uk": (
        "Ukrainian",
        "1. Вступ",
        "Київ є столицею України та найбільшим містом держави.",
        "Київ",
    ),
    "el": (
        "Greek",
        "1. Εισαγωγή",
        "Η Αθήνα είναι η πρωτεύουσα της Ελλάδας και ιστορικό κέντρο.",
        "Αθήνα",
    ),
    "th": (
        "Thai",
        "1. บทนำ",
        "กรุงเทพมหานครเป็นเมืองหลวงของประเทศไทยและศูนย์กลางทางเศรษฐกิจ",
        "กรุงเทพ",
    ),
    "vi": (
        "Vietnamese",
        "1. Giới thiệu",
        "Hà Nội là thủ đô của Việt Nam và là trung tâm chính trị của cả nước.",
        "Hà Nội",
    ),
    "tr": (
        "Turkish",
        "1. Giriş",
        "İstanbul Türkiye'nin en kalabalık şehri ve kültürel merkezidir.",
        "İstanbul",
    ),
    "zh": (
        "Chinese",
        "1. 简介",
        "北京是中华人民共和国的首都，也是全国的政治文化中心。",
        "北京",
    ),
    "ja": (
        "Japanese",
        "1. はじめに",
        "東京は日本の首都であり、世界最大級の都市圏を形成している。",
        "東京",
    ),
    "ko": (
        "Korean",
        "1. 소개",
        "서울은 대한민국의 수도이며 정치와 경제의 중심지이다.",
        "서울",
    ),
    "emoji": (
        "Emoji + mixed",
        "1. Mixed content 🚀",
        "Policy 1: the allowance is 500 ₹ per month 😀 and the review happens每季度。",
        "500",
    ),
}

_BODY_EXTRA: tuple[str, ...] = (
    "यह दस्तावेज़ परीक्षण के लिए है और इसमें कोई वास्तविक गोपनीय जानकारी नहीं है.",
    "This English sentence is deliberately mixed in to test script boundaries.",
    "Numbers and symbols: 42, 3.14, ₹500, 50%, +91-98765-43210.",
)


def build_docx(lang: str) -> tuple[bytes, list[str]]:
    """Build a small real Word document in the language's script.

    Args:
        lang: Language key from :data:`CASES`.

    Returns:
        The DOCX bytes and the body strings in document order (used to assert the
        extracted text round-trips exactly).
    """
    import docx

    _label, heading, topic, _token = CASES[lang]
    second_heading = "2. " + _label + " details"
    rows = [("Item", topic[:24]), ("Value", "42")]
    document = docx.Document()
    document.core_properties.title = f"Language fixture {lang}"
    document.add_heading(heading, level=1)
    document.add_paragraph(topic)
    document.add_heading(second_heading, level=1)
    for paragraph in _BODY_EXTRA:
        document.add_paragraph(paragraph)
    table = document.add_table(rows=len(rows), cols=2)
    for row_index, row in enumerate(rows):
        for column_index, cell in enumerate(row):
            table.cell(row_index, column_index).text = cell
    buffer = io.BytesIO()
    document.save(buffer)
    ordered = [heading, topic, second_heading, *_BODY_EXTRA]
    ordered.extend(f"{left} | {right}" for left, right in rows)
    return buffer.getvalue(), ordered


def _script_of(text: str) -> set[str]:
    """Return the Unicode script-ish categories present in a text.

    Args:
        text: Text to classify.

    Returns:
        A set of coarse script labels for the non-ASCII characters.
    """
    labels: set[str] = set()
    for character in text:
        if ord(character) < 128:
            continue
        name = unicodedata.name(character, "")
        labels.add(name.split(" ")[0])
    return labels


def check_language(report_failures: list[str], lang: str) -> dict[str, object]:
    """Run the offline checks for one language.

    Args:
        report_failures: Collector for failure messages.
        lang: Language key from :data:`CASES`.

    Returns:
        The row describing this language.
    """
    _label, heading, topic, token = CASES[lang]
    data, ordered = build_docx(lang)
    row: dict[str, object] = {"lang": lang, "bytes": len(data)}
    parser = MultiFormatParser()
    try:
        parsed = parser.parse(data)
    except ParseError as exc:
        report_failures.append(f"{lang}: parse failed ({exc})")
        row["status"] = "PARSE-FAIL"
        return row

    text = "\n".join(page.text for page in parsed.pages)
    toc = extract_toc(parsed)
    row.update(
        {
            "pages": parsed.page_count,
            "chars": len(text),
            "sections": len(toc.entries),
            "fallback": toc.fallback_only,
        }
    )
    failures: list[str] = []
    # The pipeline normalises text on purpose (NFC, invisible characters stripped,
    # Unicode spaces folded, Indic digits to ASCII), so integrity is judged against
    # the normalised input rather than the raw text.
    written = normalize_text("\n".join(ordered))
    expected_token = normalize_text(token)
    expected_heading = normalize_text(heading)
    if expected_token not in text:
        failures.append(f"{lang}: expected token {token!r} missing from extracted text")
    if expected_heading not in text:
        failures.append(f"{lang}: heading {heading!r} missing from extracted text")
    if "\ufffd" in text:
        failures.append(f"{lang}: replacement characters in extracted text")
    # Every script that went in must come out: a script that vanished means the
    # text runs were dropped rather than merely re-encoded.
    missing_scripts = _script_of(written) - _script_of(text)
    if missing_scripts:
        failures.append(f"{lang}: scripts lost in extraction: {sorted(missing_scripts)}")
    # Round-trip: every character must survive, in order, across the reconstructed
    # pages (the pseudo-page newlines are only paragraph boundaries).
    squashed_in = "".join(written.split())
    squashed_out = "".join(text.split())
    if squashed_in not in squashed_out:
        failures.append(f"{lang}: text round-trip changed the content")
    if toc.fallback_only:
        failures.append(f"{lang}: headings did not produce sections")
    elif len(toc.entries) < 2:
        failures.append(f"{lang}: only {len(toc.entries)} section(s) from 2 headings")

    row["status"] = "OK" if not failures else "FAIL"
    report_failures.extend(failures)
    return row


def check_live(failures: list[str], base_url: str, token: str, rows: list[dict[str, object]]) -> None:
    """Upload each language document to a live stack and check the answer path.

    Args:
        failures: Collector for failure messages.
        base_url: API base URL.
        token: Bearer token.
        rows: Offline result rows (augmented in place).
    """
    from e2e.prodtest.docx_flow import stream_answer

    for row in rows:
        lang = str(row["lang"])
        if row.get("status") in {"PARSE-FAIL", "MISSING"}:
            continue
        _label, _heading, topic, token_text = CASES[lang]
        status, body = _upload_language_doc(base_url, token, lang)
        if status not in {200, 201}:
            failures.append(f"{lang}: upload failed ({status})")
            row["live"] = f"UPLOAD {status}"
            continue
        document_id = body["doc_id"]
        row["sections_live"] = len(body.get("toc") or [])
        answer, citations = stream_answer(base_url, token, document_id, topic)
        ok = bool(answer.strip()) and bool(citations)
        if not ok:
            failures.append(f"{lang}: live answer/citation missing")
        # The streamed answer must quote this document, not generic filler.
        grounded = token_text in answer or token_text in json.dumps(citations)
        if not grounded:
            failures.append(f"{lang}: live answer never mentions {token_text!r}")
        row["live"] = "OK" if ok and grounded else "FAIL"


def _upload_language_doc(base_url: str, token: str, lang: str) -> tuple[int, dict[str, object]]:
    """Upload one generated language document.

    Args:
        base_url: API base URL.
        token: Bearer token.
        lang: Language key.

    Returns:
        Status code and decoded body.
    """
    from e2e.prodtest.docx_flow import _call

    boundary = "----wordlang"
    payload, _ordered = build_docx(lang)
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
        f'filename="lang_{lang}.docx"\r\nContent-Type: application/vnd.openxmlformats-'
        "officedocument.wordprocessingml.document\r\n\r\n"
    ).encode() + payload + f"\r\n--{boundary}--\r\n".encode()
    return _call(
        base_url,
        token,
        "POST",
        "/v1/documents",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )


def main() -> int:
    """CLI entry point.

    Returns:
        Process exit code (0 when every language passed).
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=None, help="also run the live answer path")
    parser.add_argument("--stack-json", default="e2e/.local/stack.json")
    parser.add_argument("--tenant-id", default="tenant-prodtest")
    arguments = parser.parse_args()

    failures: list[str] = []
    rows: list[dict[str, object]] = []
    print(f"{len(CASES)} languages\n")
    print(f"{'lang':8} {'status':10} {'pages':>5} {'chars':>6} {'sections':>8}  language")
    for lang in CASES:
        row = check_language(failures, lang)
        rows.append(row)
        print(
            f"{lang:8} {str(row.get('status')):10} {str(row.get('pages', '-')):>5} "
            f"{str(row.get('chars', '-')):>6} {str(row.get('sections', '-')):>8}  "
            f"{CASES[lang][0]}"
        )

    if arguments.base_url:
        # Provision through the real self-serve flow: metering refuses tenants
        # that were never provisioned (ADR-0011).
        import httpx

        from provision import provision_tenant

        with httpx.Client(timeout=60.0) as client:
            harness_tenant = provision_tenant(
                client, label=arguments.tenant_id, base_url=arguments.base_url
            )
        token = harness_tenant.access_token
        check_live(failures, arguments.base_url, token, rows)
        for row in rows:
            print(f"  {str(row['lang']):8} live={row.get('live', 'skipped'):8} sections={row.get('sections_live', '-')}")

    print()
    if failures:
        print(f"FAILED ({len(failures)} problem(s)):")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print(f"Word language matrix: all {len(CASES)} languages passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
