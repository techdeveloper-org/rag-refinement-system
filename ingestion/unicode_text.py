"""Unicode text normalisation for multilingual ingestion and retrieval (NFR-012).

Why this module exists
----------------------
Indic (and generally non-Latin) text arrives with invisible layout artefacts that
silently break matching: the same visible word can be encoded as different
Unicode sequences, government PDFs are full of zero-width joiners, and every
Unicode space variant looks identical but hashes differently. The operations
here follow the standard established by the Indic NLP Library
(https://anoopkunchukuttan.github.io/indic_nlp_library/) and its derivatives:

* **NFC** - unify nukta encodings (``क़`` as one code point vs ``क`` + nukta)
  and two-part vowel-sign order, so canonically equivalent spellings match.
* **Invisibles stripped** - ZWJ/ZWNJ/ZWSP, BOM, word joiner. The Mark category
  is NEVER stripped: matras and viramas are content, removing them silently
  deletes vowels from Indic text.
* **Unicode spaces folded** - NBSP, narrow NBSP, line/paragraph separators
  become the ASCII space, at index time and query time alike.
* **Indic digits folded** - Devanagari digits (``५``) become ASCII (``5``) so a
  numeric query matches regardless of the digits' script.
* **Pipe → danda** - a ``|`` between two Devanagari characters is a typed
  poorna-virama, not a table separator, so it becomes ``।``.

The soft hyphen (U+00AD) is deliberately KEPT: it is a layout artefact the TOC
extractor uses to detect narrow-column table text masquerading as headings.
"""

from __future__ import annotations

import re
import unicodedata

_INVISIBLES = "\u200b\u200c\u200d\u2060\ufeff"
"""Zero-width space, ZWNJ, ZWJ, word joiner, BOM - never content."""

_SPACES = "\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000"
"""Unicode space variants folded to the ASCII space."""

_DEVANAGARI = r"\u0900-\u097f"
_DEVANAGARI_DIGITS = str.maketrans(
    {chr(0x0966 + i): str(i) for i in range(10)}
)
_PIPE_BETWEEN_DEVANAGARI = re.compile(
    rf"({_DEVANAGARI})\s*\|\s*({_DEVANAGARI})"
)

_SPACE_CLASS = re.compile(rf"[{_SPACES}]+")
_INVISIBLE_CLASS = re.compile(rf"[{_INVISIBLES}]+")


def normalize_text(text: str) -> str:
    """Return *text* in one canonical, matchable form.

    Applied to every parsed span at index time and to every query before
    tokenisation, so both sides of a match see identical code points.

    Args:
        text: Raw text from a PDF span, a query, or any user content.

    Returns:
        NFC-normalised text with invisibles removed, Unicode spaces folded to
        the ASCII space, Devanagari digits folded to ASCII digits, and a pipe
        between Devanagari characters read as a danda.
    """
    if not text:
        return text
    # NFKC, not NFC: Arabic-script PDFs (Urdu, Sindhi, Kashmiri, ...) extract as
    # PRESENTATION forms (U+FB50-U+FEFF ligature/shaping glyphs), which NFC keeps
    # and which then never match a canonical query. NFKC folds them back to the
    # canonical letters (and folds Latin ligatures like the fi digraph too).
    text = unicodedata.normalize("NFKC", text)
    text = _INVISIBLE_CLASS.sub("", text)
    text = _SPACE_CLASS.sub(" ", text)
    text = text.translate(_DEVANAGARI_DIGITS)
    text = _PIPE_BETWEEN_DEVANAGARI.sub(r"\1।\2", text)
    return text
