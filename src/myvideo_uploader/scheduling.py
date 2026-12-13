from __future__ import annotations

from datetime import UTC, datetime, timedelta


def parse_iso_timestamp(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError("Timestamp must be a valid ISO 8601 value") from exc
    if parsed.tzinfo is None:
        raise ValueError("Timestamp must include timezone information")
    return parsed.astimezone(UTC)


def calculate_schedule(
    publish_at: str | None,
    interval_hours: float | None,
    item_count: int,
    now: datetime | None = None,
) -> list[datetime | None]:
    if item_count == 0:
        return []
    if publish_at is None:
        return [None] * item_count
    first = parse_iso_timestamp(publish_at)
    current = now or datetime.now(UTC)
    if first <= current:
        raise ValueError("Publish timestamp must be safely in the future")
    if item_count > 1:
        if interval_hours is None or interval_hours <= 0:
            raise ValueError("A positive --interval-hours is required for multiple items")
    interval = timedelta(hours=interval_hours or 0)
    return [first + index * interval for index in range(item_count)]
