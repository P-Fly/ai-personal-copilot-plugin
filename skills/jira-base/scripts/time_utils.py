"""UTC timestamp helpers for public dataset fields and directory names."""

from __future__ import annotations

from datetime import datetime, timezone


def utc_now() -> datetime:
    """Return the current timezone-aware UTC time."""

    return datetime.now(timezone.utc)


def format_utc(value: datetime) -> str:
    """Format one timestamp as an RFC 3339 UTC string ending in Z."""

    normalized = value.astimezone(timezone.utc).replace(microsecond=0)
    return normalized.isoformat().replace("+00:00", "Z")


def format_source_utc(value: datetime) -> str:
    """Format a source timestamp without discarding fractional seconds."""

    normalized = value.astimezone(timezone.utc)
    if normalized.microsecond == 0:
        return normalized.isoformat(timespec="seconds").replace("+00:00", "Z")
    timestamp = normalized.isoformat(timespec="microseconds").replace("+00:00", "Z")
    whole, fractional = timestamp[:-1].split(".", 1)
    return f"{whole}.{fractional.rstrip('0')}Z"


def compact_utc(value: datetime) -> str:
    """Format one timestamp for a dataset directory identifier."""

    return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")