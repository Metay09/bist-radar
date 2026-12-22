from datetime import UTC, datetime

from app.research.daily_scan import latest_closed_session


def test_daily_refresh_does_not_use_incomplete_session() -> None:
    during = latest_closed_session(datetime(2026, 12, 22, 12, tzinfo=UTC))
    after = latest_closed_session(datetime(2026, 12, 22, 16, tzinfo=UTC))
    assert during is not None and during.day.isoformat() == "2026-12-21"
    assert after is not None and after.day.isoformat() == "2026-12-22"


def test_unknown_calendar_does_not_publish_daily_session() -> None:
    assert latest_closed_session(datetime(2027, 1, 5, 16, tzinfo=UTC)) is None
