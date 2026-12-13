"""Curated notes for media files that were *actually* inspected.

The runtime agent cannot see an image or watch a video. When a creative detail
matters, a deterministic note is attached here only if a person/agent inspected
that exact file during development. The note records the SHA-256 of the bytes it
describes, so a changed asset simply stops matching and the note is withdrawn
rather than silently applied to different artwork.

Nothing here is inferred from a filename, a request, or a database string. If an
asset has no verified note, callers must not claim to have inspected it.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import retrieval, security


@dataclass(frozen=True)
class AssetNote:
    media_path: str
    sha256: str
    inspected_on: str
    kind: str
    summary: str
    address_text: str | None = None
    address_region: str | None = None
    address_city: str | None = None
    # Top edge of the address block as a percentage of image height. A crop that
    # ends above this line removes the address; a crop below it does not.
    address_top_pct: float | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "media_path": self.media_path,
            "sha256": self.sha256,
            "inspected_on": self.inspected_on,
            "kind": self.kind,
            "summary": self.summary,
            "address_text": self.address_text,
            "address_region": self.address_region,
            "address_city": self.address_city,
        }


# Notes produced by direct inspection (viewing the image) during development.
# Keyed by the repository-relative media path exactly as stored in ads.media_path.
ASSET_NOTES: dict[str, AssetNote] = {
    "media/amul/nashik-scooping-parlour-1931441694681199.jpg": AssetNote(
        media_path="media/amul/nashik-scooping-parlour-1931441694681199.jpg",
        sha256="2ac05aa5357c7cbc24c51e39e489ca95f87fa4299b39242773f5fce6fa94cf84",
        inspected_on="2026-12-13",
        kind="image",
        summary=(
            "480x600 storefront creative: Amul signage over a scooping-parlour "
            "interior, the line 'YOUR FAVOURITE FLAVOURS, NOW CLOSER TO YOU.', and "
            "a printed store address block across the bottom of the artwork."
        ),
        address_text=(
            "PLOT NO.-29, GUTTA NO-170, MAHAVEER NAGAR CIDCO WALUJ MAHANAGAR, "
            "SAMBHAJINAGAR, MAHARASHTRA-431136"
        ),
        address_region="bottom address block, roughly y=520-575 of 600 px (about 87-96% down)",
        address_city="Sambhajinagar",
        address_top_pct=87.0,
    ),
}

_NOTE_CACHE: dict[str, AssetNote | None] = {}


def _normalise(media_path: str) -> str:
    return str(media_path or "").strip().replace("\\", "/").lstrip("./")


def annotation_for(media_path: str) -> AssetNote | None:
    """Return the verified note for ``media_path``, or ``None``.

    The file is resolved through the same containment check as any other
    database-supplied path, and the note only applies when the SHA-256 matches
    the bytes that were inspected.
    """
    key = _normalise(media_path)
    if not key:
        return None
    if key in _NOTE_CACHE:
        return _NOTE_CACHE[key]

    note = ASSET_NOTES.get(key)
    if note is None:
        _NOTE_CACHE[key] = None
        return None

    resolved = retrieval.resolve_media_path(key)
    if resolved is None:
        _NOTE_CACHE[key] = None
        return None
    try:
        size = resolved.stat().st_size
        if size <= 0 or size > 8 * 1024 * 1024:
            _NOTE_CACHE[key] = None
            return None
        digest = hashlib.sha256(resolved.read_bytes()).hexdigest()
    except OSError:
        _NOTE_CACHE[key] = None
        return None
    verified = note if digest == note.sha256 else None
    _NOTE_CACHE[key] = verified
    return verified


def crop_removes_address(note: AssetNote, crop_percent: int | None) -> bool:
    """True when a top-N% crop cuts above the inspected address block."""
    if crop_percent is None or note.address_top_pct is None:
        return False
    return 0 < crop_percent < note.address_top_pct


def media_kind(media_path: str) -> str:
    suffix = Path(str(media_path or "")).suffix.lower()
    if suffix in {".mp4", ".mov", ".webm", ".m4v"}:
        return "video"
    if suffix in {".jpg", ".jpeg", ".png", ".gif", ".webp"}:
        return "image"
    return "unknown"


def timestamp(ms: Any) -> str:
    """Render a segment boundary as ``MM:SS``."""
    try:
        total = int(ms) // 1000
    except (TypeError, ValueError):
        return "00:00"
    return f"{total // 60:02d}:{total % 60:02d}"


def segment_window(segment: dict[str, Any]) -> str:
    """``00:03-00:04`` for one ``video_segment_metrics`` row."""
    return f"{timestamp(segment.get('segment_start_ms'))}-{timestamp(segment.get('segment_end_ms'))}"


def safe_note_detail(note: AssetNote) -> str:
    """One-line, path-free description used inside a rationale cell."""
    return security.clip_text(note.summary, 240)
