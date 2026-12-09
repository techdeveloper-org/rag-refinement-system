"""Text extraction for legacy Word 97-2003 binary documents (``.doc``).

Legacy ``.doc`` files are OLE2 compound documents: the text does not live in a
readable markup, it sits in the ``WordDocument`` stream as a sequence of *pieces*
described by a piece table in the ``1Table``/``0Table`` stream (MS-DOC 2.4.1).
Reading it therefore means three steps, all implemented here without any external
binary (LibreOffice and antiword are not required, and antiword in particular
fails on perfectly valid larger files):

1. open the OLE2 container and locate the ``WordDocument`` and table streams,
2. read the File Information Block (FIB) to find the piece table (``fcClx``),
3. walk the piece table and decode each piece (1-byte CP1252 runs and 2-byte
   UTF-16LE runs are mixed freely inside one document).

The result is plain text with paragraph, cell and page breaks preserved as
control characters, which :func:`extract_paragraphs` turns into the paragraph list
the ingestion pipeline consumes. Formatting (bold/size) lives in separately
compressed property runs and is deliberately not decoded: legacy heading styles
are inferred from the text instead (see ``ingestion.docx_parser``), which is what
keeps this module small and dependency-light.
"""

from __future__ import annotations

import io
import logging
import struct

logger = logging.getLogger(__name__)

PARAGRAPH_BREAK = "\r"
"""Word stores a paragraph mark as CR (0x0D)."""

CELL_MARK = "\x07"
"""End of a table cell, and also end of a table row."""

LINE_BREAK = "\x0b"
PAGE_BREAK = "\x0c"
FIELD_BEGIN = "\x13"
FIELD_SEPARATOR = "\x14"
FIELD_END = "\x15"
_OBJECT_MARK = "\x08"
_OPTIONAL_HYPHEN = "\x1f"

_FIB_FLAGS_OFFSET = 0x000A
_FIB_WHICH_TABLE_STREAM_BIT = 0x0200
"""``fWhichTblStm``: set means the 1Table stream, clear means 0Table."""

_FIB_FC_CLX_OFFSET = 0x01A2
_FIB_LCB_CLX_OFFSET = 0x01A6

_CLX_PRC_ENTRY = 0x01
_CLX_PCDT_ENTRY = 0x02

_COMPRESSED_FLAG = 0x40000000
"""Bit 30 of a piece descriptor's ``fc``: text is 1-byte (CP1252)."""

_MAX_TEXT_CHARS = 5_000_000
"""Hard ceiling so a malformed piece table cannot allocate unbounded memory."""


class LegacyDocError(ValueError):
    """Raised when a legacy ``.doc`` payload cannot be read."""


def extract_text(data: bytes) -> str:
    """Extract the document text from legacy ``.doc`` bytes.

    Args:
        data: Raw legacy Word bytes.

    Returns:
        The document text with Word control characters preserved.

    Raises:
        LegacyDocError: When the payload is not a readable Word 97-2003
            document, or its piece table cannot be decoded.
    """
    try:
        import olefile
    except ImportError as exc:  # pragma: no cover - dependency is pinned
        raise LegacyDocError(
            "olefile is required to read legacy .doc files; install olefile."
        ) from exc

    try:
        container = olefile.OleFileIO(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - olefile raises several types
        raise LegacyDocError(
            "File is not a readable legacy Word (.doc) document "
            "(the OLE2 container is corrupt or it is a different file type)."
        ) from exc

    try:
        if not container.exists("WordDocument"):
            raise LegacyDocError(
                "The file is an OLE2 document but not a Word document "
                "(no WordDocument stream)."
            )
        stream = container.openstream("WordDocument").read()
        if len(stream) < _FIB_LCB_CLX_OFFSET + 4:
            raise LegacyDocError("The Word document header is truncated.")
        flags = struct.unpack_from("<H", stream, _FIB_FLAGS_OFFSET)[0]
        table_name = "1Table" if flags & _FIB_WHICH_TABLE_STREAM_BIT else "0Table"
        if not container.exists(table_name):
            # Some writers always use 1Table regardless of the flag.
            table_name = "1Table" if container.exists("1Table") else "0Table"
        if not container.exists(table_name):
            raise LegacyDocError("The Word document has no table stream.")
        table = container.openstream(table_name).read()
    finally:
        container.close()

    fc_clx, lcb_clx = struct.unpack_from("<II", stream, _FIB_FC_CLX_OFFSET)
    if lcb_clx == 0:
        raise LegacyDocError("The Word document carries no piece table.")
    clx = table[fc_clx : fc_clx + lcb_clx]
    if len(clx) < lcb_clx:
        raise LegacyDocError("The Word document's piece table is truncated.")
    return _text_from_clx(clx, stream)


def _text_from_clx(clx: bytes, stream: bytes) -> str:
    """Decode the CLX (piece table) into document text.

    Args:
        clx: The CLX bytes from the table stream.
        stream: The ``WordDocument`` stream (holds the character data).

    Returns:
        The concatenated document text.

    Raises:
        LegacyDocError: When the piece table is malformed.
    """
    offset = 0
    plc_pcd: bytes | None = None
    while offset < len(clx):
        entry = clx[offset]
        if entry == _CLX_PRC_ENTRY:
            if offset + 3 > len(clx):
                break
            (cb_grpprl,) = struct.unpack_from("<H", clx, offset + 1)
            offset += 3 + cb_grpprl
            continue
        if entry == _CLX_PCDT_ENTRY:
            if offset + 5 > len(clx):
                break
            (lcb,) = struct.unpack_from("<I", clx, offset + 1)
            plc_pcd = clx[offset + 5 : offset + 5 + lcb]
            break
        # Unknown entry: the CLX is not in the expected shape.
        logger.debug("unexpected CLX entry 0x%02x at offset %d", entry, offset)
        break
    if not plc_pcd:
        raise LegacyDocError("The Word document's piece table is not readable.")

    pieces = _decode_plc_pcd(plc_pcd)
    parts: list[str] = []
    total = 0
    for cp_start, cp_end, fc, compressed in pieces:
        length = cp_end - cp_start
        if length <= 0:
            continue
        if compressed:
            raw = stream[fc : fc + length]
            text = raw.decode("cp1252", "replace")
        else:
            raw = stream[fc : fc + length * 2]
            text = raw.decode("utf-16-le", "replace")
        parts.append(text)
        total += len(text)
        if total > _MAX_TEXT_CHARS:
            logger.warning("legacy .doc exceeded %d characters; truncating", _MAX_TEXT_CHARS)
            break
    return "".join(parts)[:_MAX_TEXT_CHARS]


def _decode_plc_pcd(plc_pcd: bytes) -> list[tuple[int, int, int, bool]]:
    """Decode a ``PlcPcd`` structure into ``(cp_start, cp_end, fc, compressed)``.

    The structure is ``aCP`` (``n + 1`` 32-bit values) followed by ``n`` 8-byte
    ``Pcd`` records. A ``Pcd`` stores the file offset in ``fc`` whose bit 30 marks
    compressed (1-byte) text, in which case the real offset is halved.

    Args:
        plc_pcd: The ``PlcPcd`` bytes.

    Returns:
        One tuple per piece.

    Raises:
        LegacyDocError: When the structure length is inconsistent.
    """
    if len(plc_pcd) < 4 + 8:
        raise LegacyDocError("The Word document's piece table is empty.")
    # n pieces satisfy: 4 * (n + 1) + 8 * n == len
    remainder = len(plc_pcd) - 4
    if remainder % 12 != 0:
        raise LegacyDocError("The Word document's piece table has an invalid length.")
    count = remainder // 12
    cps = struct.unpack_from(f"<{count + 1}I", plc_pcd, 0)
    pieces: list[tuple[int, int, int, bool]] = []
    pcd_base = 4 * (count + 1)
    for index in range(count):
        pcd_offset = pcd_base + index * 8
        (raw_fc,) = struct.unpack_from("<I", plc_pcd, pcd_offset + 2)
        compressed = bool(raw_fc & _COMPRESSED_FLAG)
        fc = raw_fc & ~_COMPRESSED_FLAG
        if compressed:
            fc //= 2
        pieces.append((cps[index], cps[index + 1], fc, compressed))
    return pieces


def extract_paragraphs(text: str) -> list[str]:
    """Split extracted text into paragraphs, keeping table rows whole.

    Args:
        text: Text from :func:`extract_text`.

    Returns:
        Paragraph strings with Word's control characters removed.
    """
    cleaned = text
    for marker in (_OBJECT_MARK, _OPTIONAL_HYPHEN, FIELD_BEGIN, FIELD_SEPARATOR, FIELD_END):
        cleaned = cleaned.replace(marker, "")
    cleaned = cleaned.replace(CELL_MARK, " | ").replace(LINE_BREAK, "\n")
    cleaned = cleaned.replace(PAGE_BREAK, "").replace(PARAGRAPH_BREAK, "\n")
    paragraphs: list[str] = []
    for block in cleaned.split("\n"):
        collapsed = " ".join(block.split())
        collapsed = collapsed.strip(" |")
        if collapsed:
            paragraphs.append(collapsed)
    return paragraphs
