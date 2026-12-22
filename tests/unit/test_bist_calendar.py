from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from app.market.calendar import SessionKind, bist_calendar


def test_official_bist_calendar_regular_weekend_holiday_and_half_day() -> None:
    calendar = bist_calendar()
    assert calendar.session(date(2026, 8, 24)).kind == SessionKind.REGULAR
    assert calendar.session(date(2026, 8, 23)).kind == SessionKind.CLOSED
    assert calendar.session(date(2026, 7, 15)).kind == SessionKind.CLOSED
    half = calendar.session(date(2026, 10, 28))
    assert half.kind == SessionKind.HALF_DAY
    assert half.closes_at is not None and half.closes_at.hour == 13


def test_calendar_timezone_and_uncovered_date_fail_observably() -> None:
    calendar = bist_calendar()
    instant = datetime(2026, 8, 24, 7, 30, tzinfo=UTC)
    assert calendar.market_open(instant)
    assert calendar.session(instant).opens_at.tzinfo == ZoneInfo("Europe/Istanbul")  # type: ignore[union-attr]
    assert calendar.session(date(2027, 1, 4)).kind == SessionKind.UNKNOWN
