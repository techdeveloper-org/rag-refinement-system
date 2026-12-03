"""Unicode-aware content-token pattern shared by retrieval and ingestion.

Why this module exists
----------------------
The previous ASCII-only pattern (``[a-z0-9]...``) silently produced ZERO tokens for
any non-Latin script. A Hindi query therefore matched nothing: lexical retrieval
contributed no candidates, the offline router saw no shared terms and fell back to
whole-document search, and section keywords came out empty. NFR-012 promises
multilingual support, so the token pattern has to accept letters in any script.

Two details matter:

1. **Letters in any script.** ``[^\\W_]`` is "a word character that is not an
   underscore", i.e. letters and digits in any script (Python 3 regexes are
   Unicode-aware by default).
2. **Combining marks.** Indic scripts (Devanagari, Bengali, Tamil, ...) write vowels
   as combining marks that are NOT ``\\w``. Without them, "डेटा" is shredded into
   "ड", "ट" - consonants only, semantics lost. They are added back explicitly, and
   the whole Indic block range is covered so every Indian language works.

Identifiers keep their internal ``.``, ``-`` and ``/`` so ``0.42``, ``iso26262`` and
``rag-token`` survive as single tokens - they are exactly what dense embeddings
smooth away.
"""

from __future__ import annotations

import re

_WORD_CHAR = r"[^\W_]"
"""One letter or digit in any script (underscore excluded)."""

_COMBINING_MARK = (
    r"[\u0300-\u036f\u0483-\u0489\u0591-\u05c7\u0610-\u061a\u064b-\u065f\u0670"
    r"\u06d6-\u06ed\u0711\u0730-\u074a\u07a6-\u07b0\u0900-\u0dff\u0e31\u0e34-\u0e3a"
    r"\u0e47-\u0e4e\u0eb1\u0eb4-\u0ebc\u0ec8-\u0ecd\u0f71-\u0f84\u0f86-\u0f87"
    r"\u0f8d-\u0fbc]"
)
"""Combining marks (vowel signs, viramas) for Latin/Indic/Hebrew/Arabic/Thai scripts."""

_CHAR = rf"(?:{_WORD_CHAR}|{_COMBINING_MARK})"
"""One content character: a letter/digit or a combining mark that belongs to it."""

TOKEN_PATTERN = rf"{_CHAR}+(?:[._\-/]{_CHAR}+)*"
"""Content-token pattern: letters/digits with internal ``.``, ``-`` or ``/``."""

TOKEN_RE = re.compile(TOKEN_PATTERN)
"""Compiled :data:`TOKEN_PATTERN`. Lower-case the input before matching."""
