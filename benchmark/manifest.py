"""Corpus manifest: the single source of truth for benchmark documents.

Each entry records where the document came from, under what licence, exactly
which bytes we evaluated (SHA-256), and the difficulty class we expect it to
exercise. The files themselves are never committed: the manifest plus
``benchmark/fetch.py`` reproduce them (ADR-0010).

A manifest entry is frozen once pinned: a download whose SHA-256 differs from the
pinned value is a hard error, so a number measured today can be reproduced from a
URL that changed tomorrow (the fetch fails loudly instead of silently evaluating
different bytes).
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "CorpusEntry",
    "CorpusManifest",
    "LICENCE_ALLOWLIST",
    "ManifestError",
    "sha256_bytes",
    "sha256_file",
]

_log = logging.getLogger(__name__)

MANIFEST_PATH = Path("e2e/corpus/manifest.json")

LICENCE_ALLOWLIST: tuple[str, ...] = (
    "public-domain-us-gov",
    "public-domain",
    "cc-by-4.0",
    "cc-by-3.0",
    "cc-by-sa-4.0",
    "ietf-trust",
    "eur-lex-reuse-2011-833",
    "postgresql-licence",
    "arxiv-nonexclusive-distrib-1.0",
    "apache-2.0",
    "mit",
    "ogl-3.0",
    "godl-india-1.0",
)
"""Licences we are willing to evaluate on. Anything else is a manifest error.

The corpus is used internally for measurement and never redistributed from the
repository, but the allowlist keeps the intent explicit and catches a
copy-pasted URL under an unknown licence.
"""

DIFFICULTY_TAGS = frozenset(
    {
        "bookmarked-toc",
        "no-toc",
        "heuristic-toc",
        "deep-toc",
        "two-column",
        "tables-heavy",
        "scanned",
        "one-page",
        "very-long",
        "multilingual",
        "docx",
        "corrupt",
        "password-protected",
    }
)


class ManifestError(ValueError):
    """Raised when the manifest is malformed or an entry breaks a rule."""


def sha256_bytes(data: bytes) -> str:
    """Return the hex SHA-256 of ``data``."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    """Return the hex SHA-256 of a file, read in chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass
class CorpusEntry:
    """One benchmark document.

    Attributes:
        id: Stable short identifier (also the cache file stem).
        url: Direct download URL.
        licence: Licence identifier; must be in :data:`LICENCE_ALLOWLIST`.
        sha256: Pinned content hash, or ``None`` before the first fetch.
        pages: Page count (0 until measured by the parser).
        domain: Subject domain used for the per-domain breakdown.
        language: BCP-47-ish language tag.
        difficulty: Tags describing the structural challenge.
        notes: Free-text provenance/attribution note.
    """

    id: str
    url: str
    licence: str
    sha256: str | None = None
    pages: int = 0
    domain: str = "unknown"
    language: str = "en"
    difficulty: tuple[str, ...] = ()
    notes: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def filename(self) -> str:
        """Cache filename for this entry (keeps the manifest id as the stem)."""
        suffix = self.extra.get("suffix", "pdf")
        return f"{self.id}.{suffix}"

    def validate(self) -> None:
        """Raise :class:`ManifestError` if the entry breaks a manifest rule."""
        if not self.id or not self.id.replace("-", "").replace("_", "").isalnum():
            raise ManifestError(f"bad id: {self.id!r}")
        if self.licence not in LICENCE_ALLOWLIST:
            raise ManifestError(f"{self.id}: licence {self.licence!r} is not allowlisted")
        if self.sha256 is not None and len(self.sha256) != 64:
            raise ManifestError(f"{self.id}: sha256 must be 64 hex chars")
        unknown = set(self.difficulty) - DIFFICULTY_TAGS
        if unknown:
            raise ManifestError(f"{self.id}: unknown difficulty tags {sorted(unknown)}")

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON form of the entry (stable key order)."""
        data: dict[str, Any] = {
            "id": self.id,
            "url": self.url,
            "licence": self.licence,
            "sha256": self.sha256,
            "pages": self.pages,
            "domain": self.domain,
            "language": self.language,
            "difficulty_tags": list(self.difficulty),
            "notes": self.notes,
        }
        data.update(self.extra)
        return data

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> CorpusEntry:
        """Build an entry from its JSON form, rejecting unknown-only fields."""
        known = {
            "id",
            "url",
            "licence",
            "sha256",
            "pages",
            "domain",
            "language",
            "difficulty_tags",
            "notes",
        }
        extra = {k: v for k, v in raw.items() if k not in known}
        return cls(
            id=raw["id"],
            url=raw["url"],
            licence=raw["licence"],
            sha256=raw.get("sha256"),
            pages=int(raw.get("pages") or 0),
            domain=raw.get("domain", "unknown"),
            language=raw.get("language", "en"),
            difficulty=tuple(raw.get("difficulty_tags") or ()),
            notes=raw.get("notes", ""),
            extra=extra,
        )


@dataclass
class CorpusManifest:
    """An ordered collection of :class:`CorpusEntry` objects plus IO helpers."""

    entries: list[CorpusEntry]
    path: Path

    def __len__(self) -> int:
        """Return the number of entries."""
        return len(self.entries)

    def by_id(self) -> dict[str, CorpusEntry]:
        """Return the entries keyed by id."""
        return {entry.id: entry for entry in self.entries}

    def pinned(self) -> list[CorpusEntry]:
        """Return only entries whose SHA-256 has been pinned."""
        return [entry for entry in self.entries if entry.sha256]

    def validate(self) -> None:
        """Validate every entry and reject duplicate ids."""
        seen: set[str] = set()
        for entry in self.entries:
            entry.validate()
            if entry.id in seen:
                raise ManifestError(f"duplicate id: {entry.id}")
            seen.add(entry.id)

    def save(self) -> None:
        """Write the manifest back to disk with a trailing newline."""
        payload = {
            "schema_version": 1,
            "description": (
                "Benchmark corpus. Files are NOT committed: run `make corpus` to "
                "download them into .cache/corpus/ and verify the pinned SHA-256."
            ),
            "documents": [entry.to_dict() for entry in self.entries],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: Path = MANIFEST_PATH) -> CorpusManifest:
        """Load and validate a manifest from ``path``."""
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("schema_version") != 1:
            raise ManifestError(f"unsupported schema_version: {raw.get('schema_version')!r}")
        manifest = cls(
            entries=[CorpusEntry.from_dict(item) for item in raw["documents"]],
            path=path,
        )
        manifest.validate()
        return manifest


def corpus_cache_dir(root: Path) -> Path:
    """Return the (git-ignored) corpus cache directory under ``root``."""
    return root / ".cache" / "corpus"
