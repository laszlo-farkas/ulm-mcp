"""Controlled UTC normalization and typed, single-line fields for decision records."""
import re
from datetime import datetime, timedelta, timezone

STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-](?:0[0-9]|1[0-9]|2[0-3]):[0-5][0-9])")
KEY = re.compile(r"[a-z0-9][a-z0-9_.-]{0,79}")
REFERENCE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,119}")
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def timestamp(value: str) -> int:
    if not isinstance(value, str) or not STAMP.fullmatch(value) or value.endswith("-00:00"):
        raise ValueError("Expected RFC3339 timestamp with a known UTC offset")
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
        delta = dt - EPOCH
    except (ValueError, OverflowError):
        raise ValueError("Invalid RFC3339 timestamp") from None
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


def validity_window(valid_from: str, valid_until: str | None) -> tuple[int, int | None]:
    start = timestamp(valid_from)
    end = timestamp(valid_until) if valid_until is not None else None
    if end is not None and end <= start:
        raise ValueError("Decision validity must end after it starts")
    return start, end


def historical_timestamp(value: str, mode: str) -> int:
    if mode not in {"dsl", "original"}:
        raise ValueError("Historical recall currently supports text only")
    return timestamp(value)


def render(value: int) -> str:
    return (EPOCH + timedelta(microseconds=value)).isoformat(
        timespec="microseconds" if value % 1_000_000 else "seconds"
    ).replace("+00:00", "Z")


def decision_window_fields(item):
    """Project the decision window carried by a recall item."""
    return {key: item[key] for key in ("decision_key", "source_ref", "valid_from", "valid_until")
            if key in item}
