"""Tests for the calendar platform: events_from_calendar and the entity itself."""

from datetime import UTC, date, datetime, timedelta
from unittest.mock import MagicMock

from custom_components.mychildatschool.api import (
    SchoolCalendarEvent,
    events_from_calendar,
)
from custom_components.mychildatschool.calendar import SchoolCalendar


def test_a_contiguous_holiday_run_becomes_one_event():
    """Mon-Fri Holiday collapses to one event, end exclusive of the Saturday."""
    calendar = {
        "2026-10-26": "Holiday",
        "2026-10-27": "Holiday",
        "2026-10-28": "Holiday",
    }
    assert events_from_calendar(calendar) == [
        SchoolCalendarEvent(date(2026, 10, 26), date(2026, 10, 29), "Holiday")
    ]


def test_a_gap_splits_the_run_even_with_the_same_status():
    """A school day in between means two half-terms, not one long holiday."""
    calendar = {
        "2026-10-26": "Holiday",
        "2026-10-27": "School day",
        "2026-10-28": "Holiday",
    }
    assert events_from_calendar(calendar) == [
        SchoolCalendarEvent(date(2026, 10, 26), date(2026, 10, 27), "Holiday"),
        SchoolCalendarEvent(date(2026, 10, 28), date(2026, 10, 29), "Holiday"),
    ]


def test_school_days_and_weekends_produce_no_events():
    """190-odd one-day events a year would be noise, not information."""
    calendar = {"2026-09-01": "School day", "2026-09-05": "Weekend"}
    assert events_from_calendar(calendar) == []


def test_a_staff_day_next_to_a_holiday_stays_a_separate_event():
    """Different statuses on consecutive days must not merge into one run."""
    calendar = {
        "2026-09-04": "Staff day",
        "2026-09-05": "Weekend",
        "2026-09-07": "Holiday",
    }
    assert events_from_calendar(calendar) == [
        SchoolCalendarEvent(date(2026, 9, 4), date(2026, 9, 5), "Staff day"),
        SchoolCalendarEvent(date(2026, 9, 7), date(2026, 9, 8), "Holiday"),
    ]


def test_malformed_dates_are_skipped_not_raised():
    calendar = {"not-a-date": "Holiday", "2026-10-26": "Holiday"}
    assert events_from_calendar(calendar) == [
        SchoolCalendarEvent(date(2026, 10, 26), date(2026, 10, 27), "Holiday")
    ]


def test_empty_calendar_gives_no_events():
    assert events_from_calendar({}) == []


def _calendar_entity(data: dict) -> SchoolCalendar:
    coordinator = MagicMock()
    coordinator.data = data
    entry = MagicMock()
    entry.unique_id = "12345"
    return SchoolCalendar(coordinator, entry)


def test_event_property_returns_the_next_upcoming_holiday():
    """Dates are relative to today so the test does not rot as the year passes."""
    start = date.today() + timedelta(days=10)
    end = start + timedelta(days=1)
    entity = _calendar_entity(
        {
            "calendar": {start.isoformat(): "Holiday", end.isoformat(): "Holiday"},
            "student_name": "Alex",
        }
    )
    assert entity.event.start == start
    assert entity.event.summary == "Holiday"


def test_event_property_ignores_a_holiday_that_has_already_ended():
    past = date.today() - timedelta(days=30)
    entity = _calendar_entity(
        {"calendar": {past.isoformat(): "Holiday"}, "student_name": "Alex"}
    )
    assert entity.event is None


async def test_async_get_events_filters_to_the_requested_window():
    today = date.today()
    inside = today + timedelta(days=5)
    outside = today + timedelta(days=60)
    entity = _calendar_entity(
        {
            "calendar": {
                inside.isoformat(): "Holiday",
                outside.isoformat(): "Holiday",
            },
            "student_name": "Alex",
        }
    )
    window_start = datetime.combine(today, datetime.min.time(), tzinfo=UTC)
    window_end = datetime.combine(
        today + timedelta(days=30), datetime.min.time(), tzinfo=UTC
    )

    events = await entity.async_get_events(
        hass=MagicMock(), start_date=window_start, end_date=window_end
    )

    assert [event.start for event in events] == [inside]
