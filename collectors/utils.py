from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import urlparse


def compact_number(value):
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().replace(",", "")
    match = re.search(r"([-+]?\d+(?:\.\d+)?)\s*([KMB])?", text, re.I)
    if not match:
        return None
    number = float(match.group(1))
    suffix = (match.group(2) or "").upper()
    multiplier = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}[suffix]
    return int(number * multiplier)


def iso_from_timestamp(value) -> str | None:
    if value in (None, ""):
        return None
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat(timespec="seconds")
    except Exception:
        return None


def iso_from_yyyymmdd(value) -> str | None:
    if not value:
        return None
    try:
        return datetime.strptime(str(value), "%Y%m%d").replace(tzinfo=timezone.utc).isoformat(timespec="seconds")
    except Exception:
        return None


def best_thumbnail(thumbnails) -> str | None:
    if not thumbnails:
        return None
    try:
        ordered = sorted(
            [t for t in thumbnails if isinstance(t, dict) and t.get("url")],
            key=lambda t: (t.get("preference") or 0, (t.get("width") or 0) * (t.get("height") or 0)),
        )
        return ordered[-1]["url"] if ordered else None
    except Exception:
        return thumbnails[-1].get("url") if isinstance(thumbnails[-1], dict) else None


def normalize_space(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def infer_format(clip_id: str | None, source_key: str | None = None) -> str | None:
    """Generic fallback labels. User-specific matching belongs in configurable format rules."""
    value = (clip_id or "").lower()
    if value.startswith("story_"):
        return "Original story"
    if value.startswith("clip_") or "compilation" in (source_key or "").lower():
        return "Compilation clip"
    if value:
        return "Clip"
    return None


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except Exception:
        return None


def host_platform(value: str) -> str | None:
    host = urlparse(value if "://" in value else "https://" + value).netloc.lower()
    if "youtube.com" in host or "youtu.be" in host:
        return "youtube"
    if "tiktok.com" in host:
        return "tiktok"
    return None


def strip_at(handle: str) -> str:
    return handle.strip().lstrip("@").strip()


def duration_from_iso8601(value: str | None) -> float | None:
    if not value:
        return None
    m = re.fullmatch(
        r"P(?:(\d+)Y)?(?:(\d+)M)?(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?",
        value,
    )
    if not m:
        return None
    years, months, weeks, days, hours, minutes, seconds = [float(x or 0) for x in m.groups()]
    return years * 365 * 86400 + months * 30 * 86400 + weeks * 7 * 86400 + days * 86400 + hours * 3600 + minutes * 60 + seconds
