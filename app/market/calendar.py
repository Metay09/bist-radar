import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo


class SessionKind(StrEnum):
    REGULAR = "REGULAR"
    HALF_DAY = "HALF_DAY"
    CLOSED = "CLOSED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class MarketSession:
    day: date
    kind: SessionKind
    opens_at: datetime | None
    closes_at: datetime | None
    calendar_id: str
    provenance: dict[str, str]
    verified: bool

    def is_open_at(self, moment: datetime) -> bool:
        if self.opens_at is None or self.closes_at is None:
            return False
        return self.opens_at <= moment.astimezone(self.opens_at.tzinfo) <= self.closes_at


class BistCalendar:
    """Versioned BIST equity calendar; uncovered dates fail observably as UNKNOWN."""

    def __init__(self, path: Path | None = None) -> None:
        source = path or Path(__file__).parents[2] / "config" / "bist_calendar_2026.json"
        payload = json.loads(source.read_text(encoding="utf-8"))
        self.calendar_id = str(payload["calendar_id"])
        self.timezone = ZoneInfo(str(payload["timezone"]))
        self.valid_from = date.fromisoformat(payload["valid_from"])
        self.valid_through = date.fromisoformat(payload["valid_through"])
        self.regular_open = time.fromisoformat(payload["regular_open"])
        self.regular_close = time.fromisoformat(payload["regular_close"])
        self.half_day_close = time.fromisoformat(payload["half_day_close"])
        self.full_holidays = {date.fromisoformat(value) for value in payload["full_holidays"]}
        self.half_days = {date.fromisoformat(value) for value in payload["half_days"]}
        self.provenance = {str(k): str(v) for k, v in payload["provenance"].items()}

    def session(self, value: date | datetime) -> MarketSession:
        day = value.astimezone(self.timezone).date() if isinstance(value, datetime) else value
        if day.weekday() >= 5 or day in self.full_holidays:
            return MarketSession(
                day, SessionKind.CLOSED, None, None, self.calendar_id, self.provenance, True
            )
        if not self.valid_from <= day <= self.valid_through:
            return MarketSession(
                day, SessionKind.UNKNOWN, None, None, self.calendar_id, self.provenance, False
            )
        kind = SessionKind.HALF_DAY if day in self.half_days else SessionKind.REGULAR
        close = self.half_day_close if kind == SessionKind.HALF_DAY else self.regular_close
        return MarketSession(
            day,
            kind,
            datetime.combine(day, self.regular_open, self.timezone),
            datetime.combine(day, close, self.timezone),
            self.calendar_id,
            self.provenance,
            True,
        )

    def market_open(self, now: datetime | None = None) -> bool:
        moment = now or datetime.now(UTC)
        return self.session(moment).is_open_at(moment)


@lru_cache
def bist_calendar() -> BistCalendar:
    return BistCalendar()
