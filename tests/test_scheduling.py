from datetime import UTC, datetime, timedelta

import pytest

from myvideo_uploader.scheduling import calculate_schedule, parse_iso_timestamp


def test_timezone_normalization() -> None:
    timestamp = parse_iso_timestamp("2026-12-05T19:00:00+02:00")
    assert timestamp == datetime(2026, 12, 5, 17, 0, tzinfo=UTC)


def test_naive_timestamp_rejected() -> None:
    with pytest.raises(ValueError):
        parse_iso_timestamp("2026-12-05T17:00:00")


def test_interval_arithmetic() -> None:
    now = datetime(2026, 11, 30, tzinfo=UTC)
    timestamps = calculate_schedule(
        "2026-12-05T17:00:00Z",
        24,
        3,
        now=now,
    )
    assert timestamps[1] == timestamps[0] + timedelta(hours=24)
    assert timestamps[2] == timestamps[0] + timedelta(hours=48)


def test_positive_interval_required_for_multiple_items() -> None:
    now = datetime(2026, 11, 30, tzinfo=UTC)
    with pytest.raises(ValueError):
        calculate_schedule("2026-12-05T17:00:00Z", None, 2, now=now)
