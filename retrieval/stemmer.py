"""Porter (1980) stemmer — the reference suffix-stripping algorithm, no dependency.

Why this exists
---------------
Lexical matching (BM25 retrieval and the offline router) is only as good as the
token conflation underneath it. The previous conservative suffix list collapsed
inflections but could not relate derivations:

    retrieve / retriever / retrieval   ->  three different terms
    optimise / optimisation / optimal  ->  three different terms
    discuss / discussion / discussed   ->  two different terms

The two English derivational suffixes that matter most for technical documents are
``-ion``/``-ation`` (discussion, optimisation, evaluation) and ``-er``/``-al``/
``-ive`` (retriever, retrieval). The classic Porter algorithm handles all of them
with its measure ``m`` (roughly: the number of vowel-consonant sequences), which is
what stops it from mangling short words such as ``ring`` or ``sing``.

This is a direct, dependency-free implementation of Porter's published algorithm
(Porter, M.F. 1980, "An algorithm for suffix stripping", *Program*, 14(3), 130-137),
which is in the public domain. It is applied identically to index and query text
(see :func:`retrieval.lexical.tokenize`), so stemming can never create an
index/query asymmetry.

Numerals, decimals and short identifiers are never stemmed: ``0.42``, ``iso26262``
and ``rag`` must survive verbatim because they are exactly the tokens that dense
embeddings smooth away.
"""

from __future__ import annotations

from functools import lru_cache

_VOWELS = frozenset("aeiou")


def _is_consonant(word: str, index: int) -> bool:
    """Report whether the character at *index* is a consonant in Porter's sense.

    Args:
        word: The word being stemmed.
        index: Character index.

    Returns:
        True for consonants and for ``y`` that follows a vowel (``toy``), False
        otherwise (``y`` after a consonant behaves as a vowel: ``cry``).
    """
    char = word[index]
    if char in _VOWELS:
        return False
    if char == "y":
        return index == 0 or not _is_consonant(word, index - 1)
    return True


def _measure(stem: str) -> int:
    """Return Porter's measure ``m`` of a stem.

    ``m`` counts the vowel-consonant sequences, i.e. ``[C](VC){m}[V]``.

    Args:
        stem: The candidate stem.

    Returns:
        The measure (0 for ``tr``, 1 for ``ee``, 2 for ``trouble``).
    """
    count = 0
    previous_was_vowel = False
    for index in range(len(stem)):
        is_vowel = not _is_consonant(stem, index)
        if previous_was_vowel and not is_vowel:
            count += 1
        previous_was_vowel = is_vowel
    return count


def _contains_vowel(stem: str) -> bool:
    """Report whether *stem* contains a vowel.

    Args:
        stem: The candidate stem.

    Returns:
        True when at least one character behaves as a vowel.
    """
    return any(not _is_consonant(stem, index) for index in range(len(stem)))


def _ends_double_consonant(word: str) -> bool:
    """Report whether *word* ends with a doubled consonant (``-ll``, ``-ss``).

    Args:
        word: The word being stemmed.

    Returns:
        True when the final two characters are the same consonant.
    """
    if len(word) < 2 or word[-1] != word[-2]:
        return False
    return _is_consonant(word, len(word) - 1)


def _ends_cvc(word: str) -> bool:
    """Report whether *word* ends consonant-vowel-consonant with a non w/x/y final.

    Args:
        word: The word being stemmed.

    Returns:
        True when the ``m > 1`` deletion that needs this test is allowed.
    """
    if len(word) < 3:
        return False
    if _is_consonant(word, len(word) - 1) is False:
        return False
    if _is_consonant(word, len(word) - 2) is True:
        return False
    if not _is_consonant(word, len(word) - 3):
        return False
    return word[-1] not in "wxy"


_STEP2_RULES: tuple[tuple[str, str], ...] = (
    ("ational", "ate"),
    ("tional", "tion"),
    ("enci", "ence"),
    ("anci", "ance"),
    ("izer", "ize"),
    ("bli", "ble"),
    ("alli", "al"),
    ("entli", "ent"),
    ("eli", "e"),
    ("ousli", "ous"),
    ("ization", "ize"),
    ("ation", "ate"),
    ("ator", "ate"),
    ("alism", "al"),
    ("iveness", "ive"),
    ("fulness", "ful"),
    ("ousness", "ous"),
    ("aliti", "al"),
    ("iviti", "ive"),
    ("biliti", "ble"),
    ("logi", "log"),
)

_STEP3_RULES: tuple[tuple[str, str], ...] = (
    ("icate", "ic"),
    ("ative", ""),
    ("alize", "al"),
    ("iciti", "ic"),
    ("ical", "ic"),
    ("ful", ""),
    ("ness", ""),
)

_STEP4_SUFFIXES: tuple[str, ...] = (
    "al",
    "ance",
    "ence",
    "er",
    "ic",
    "able",
    "ible",
    "ant",
    "ement",
    "ment",
    "ent",
    "ion",
    "ou",
    "ism",
    "ate",
    "iti",
    "ous",
    "ive",
    "ize",
)


def _apply_rule_list(
    word: str, rules: tuple[tuple[str, str], ...], minimum_measure: int = 0
) -> tuple[str, bool]:
    """Apply the first matching rule whose stem has at least *minimum_measure*.

    Args:
        word: The word being stemmed.
        rules: Ordered ``(suffix, replacement)`` pairs.
        minimum_measure: Required measure of the stem before replacing.

    Returns:
        ``(new_word, applied)``.
    """
    for suffix, replacement in rules:
        if not word.endswith(suffix):
            continue
        candidate = word[: len(word) - len(suffix)]
        if _measure(candidate) > minimum_measure:
            return candidate + replacement, True
        return word, False
    return word, False


@lru_cache(maxsize=131072)
def porter_stem(word: str) -> str:
    """Return the Porter stem of a lower-cased word.

    Memoised: stemming is a pure function of the word, and the routing path
    re-stems the same section titles/summaries/keywords on every query. The
    uncached implementation cost ~35 us per token and dominated warm-route
    latency (prodtest finding F6: 21k+ stems per route call, ~0.8 s on a
    190-section document). A bounded LRU keeps memory flat while making the
    repeated vocabulary of a document's TOC essentially free.

    Args:
        word: A lower-cased token.

    Returns:
        The stemmed token (unchanged when it is too short or purely numeric).
    """
    if len(word) <= 2 or any(char.isdigit() for char in word):
        return word

    # Step 1a — plural forms.
    if word.endswith("sses"):
        word = word[:-2]
    elif word.endswith("ies"):
        word = word[:-2]
    elif word.endswith("ss"):
        pass
    elif word.endswith("s"):
        word = word[:-1]

    # Step 1b — -eed, -ed, -ing.
    if word.endswith("eed"):
        if _measure(word[:-3]) > 0:
            word = word[:-1]
    else:
        trimmed = ""
        if word.endswith("ed") and _contains_vowel(word[:-2]):
            trimmed = word[:-2]
        elif word.endswith("ing") and _contains_vowel(word[:-3]):
            trimmed = word[:-3]
        if trimmed:
            word = trimmed
            if word.endswith(("at", "bl", "iz")):
                word += "e"
            elif _ends_double_consonant(word) and word[-1] not in "lsz":
                word = word[:-1]
            elif _measure(word) == 1 and _ends_cvc(word):
                word += "e"

    # Step 1c — y -> i when the stem carries a vowel.
    if word.endswith("y") and _contains_vowel(word[:-1]):
        word = word[:-1] + "i"

    # Steps 2 and 3 — derivational suffixes.
    word, _ = _apply_rule_list(word, _STEP2_RULES, minimum_measure=0)
    word, _ = _apply_rule_list(word, _STEP3_RULES, minimum_measure=0)

    # Step 4 — strip a suffix when the remaining stem is "long enough" (m > 1).
    for suffix in _STEP4_SUFFIXES:
        if not word.endswith(suffix):
            continue
        candidate = word[: len(word) - len(suffix)]
        if _measure(candidate) > 1:
            if suffix == "ion" and candidate and candidate[-1] not in "st":
                continue
            word = candidate
        break

    # Step 5a — drop a final e.
    if word.endswith("e"):
        candidate = word[:-1]
        if _measure(candidate) > 1 or (_measure(candidate) == 1 and not _ends_cvc(candidate)):
            word = candidate

    # Step 5b — collapse a final double l (``controll`` -> ``control``).
    if _measure(word) > 1 and _ends_double_consonant(word) and word.endswith("l"):
        word = word[:-1]

    return word
