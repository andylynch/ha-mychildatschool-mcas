"""Tests for the pieces of coordinator logic that are easy to get wrong."""

from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest

from custom_components.mychildatschool.api import AttendanceDay
from custom_components.mychildatschool.coordinator import MCASCoordinator, _period_order


@pytest.mark.parametrize(
    ("periods", "expected"),
    [
        (["2", "Tutor", "10", "1"], ["Tutor", "1", "2", "10"]),
        (["10", "9"], ["9", "10"]),
        (["1", "Registration", "Tutor"], ["Tutor", "1", "Registration"]),
    ],
)
def test_period_order(periods, expected):
    """Tutor is morning registration, and period 10 comes after period 2.

    Sorting the labels as plain strings gets both of these wrong.
    """
    assert sorted(periods, key=_period_order) == expected


def test_attendance_day_present_requires_every_period():
    day = AttendanceDay(
        day=None,
        periods=[{"MarkSign": "P"}, {"MarkSign": "L"}],
    )
    assert day.present is True

    partial = AttendanceDay(day=None, periods=[{"MarkSign": "P"}, {"MarkSign": "N"}])
    assert partial.present is False


def test_attendance_day_with_no_marks_is_unknown_not_absent():
    """Weekends, holidays and pre-registration mornings must not read as absent."""
    assert AttendanceDay(day=None, periods=[]).present is None
    assert AttendanceDay(day=None, periods=[]).summary == "No data"


def test_attendance_day_ignores_a_not_yet_taken_period():
    """AM present, PM not yet marked must read as present, not absent.

    This is the "Not present all morning" bug: PM isn't marked until the
    afternoon, and a period still reading "Not Taken" is not an absence.
    """
    day = AttendanceDay(day=None, periods=[{"MarkSign": "P"}, {"MarkSign": "?"}])
    assert day.present is True
    assert day.pending is True


def test_attendance_day_a_real_absence_still_wins_over_pending():
    """A genuine absence this morning must not wait on this afternoon's PM mark."""
    day = AttendanceDay(day=None, periods=[{"MarkSign": "A"}, {"MarkSign": "?"}])
    assert day.present is False
    assert day.pending is True


def test_attendance_day_all_pending_is_unknown():
    """Before the first register of the day is taken, there is simply no data."""
    day = AttendanceDay(day=None, periods=[{"MarkSign": "?"}, {"MarkSign": "?"}])
    assert day.present is None
    assert day.pending is True


def test_attendance_summary_lists_each_period():
    day = AttendanceDay(
        day=None,
        periods=[
            {"PeriodName": "AM", "MarkMeaning": "Present"},
            {"PeriodName": "PM", "MarkMeaning": "Late"},
        ],
    )
    assert day.summary == "AM: Present, PM: Late"


async def test_fetch_passes_the_full_year_calendar_through(hass):
    """The calendar platform needs the whole map, not just today's slice of it."""
    client = MagicMock()
    client.modules.return_value = {}
    client.attendance.return_value = AttendanceDay(day=None, periods=[])
    client.behaviour.return_value = []
    year_calendar = {"2026-10-26": "Holiday", "2026-10-27": "Holiday"}
    client.behaviour_year.return_value = {
        "calendar": year_calendar,
        "events": [],
        "points": {},
        "year_name": None,
    }
    client.timetable.return_value = []
    client.detentions.return_value = []
    coordinator = MCASCoordinator(hass, client)

    data = coordinator._fetch()

    assert data["calendar"] == year_calendar


async def test_fetch_passes_the_year_attendance_summary_through(hass):
    """The year-to-date sensor reads this straight off the fetched data."""
    client = MagicMock()
    client.modules.return_value = {}
    client.attendance.return_value = AttendanceDay(day=None, periods=[])
    client.behaviour.return_value = []
    client.behaviour_year.return_value = {
        "calendar": {},
        "events": [],
        "points": {},
        "year_name": None,
    }
    year_attendance = {"total_marks": 112, "present_marks": 99, "percent": 88.4}
    client.attendance_year.return_value = year_attendance
    client.timetable.return_value = []
    client.detentions.return_value = []
    coordinator = MCASCoordinator(hass, client)

    data = coordinator._fetch()

    assert data["attendance_year"] == year_attendance


async def test_fetch_filters_lessons_to_today_and_the_next_school_day(hass):
    """Today's and the next school day's lessons must not bleed into each other.

    The next school day is not literally tomorrow - it is whichever date the
    school's own calendar next marks as a School day, skipping weekends and
    holidays in between.
    """
    client = MagicMock()
    client.modules.return_value = {}
    client.attendance.return_value = AttendanceDay(day=None, periods=[])
    client.behaviour.return_value = []
    client.attendance_year.return_value = {}
    today_iso = date.today().isoformat()
    next_day_iso = (date.today() + timedelta(days=3)).isoformat()
    client.behaviour_year.return_value = {
        "calendar": {next_day_iso: "School day"},
        "events": [],
        "points": {},
        "year_name": None,
    }
    client.timetable.return_value = [
        {"date": today_iso, "subject": "Maths"},
        {"date": next_day_iso, "subject": "Art"},
        {"date": next_day_iso, "subject": "Music"},
    ]
    client.detentions.return_value = []
    coordinator = MCASCoordinator(hass, client)

    data = coordinator._fetch()

    assert [x["subject"] for x in data["lessons_today"]] == ["Maths"]
    assert data["next_school_day"] == next_day_iso
    assert [x["subject"] for x in data["lessons_next_school_day"]] == ["Art", "Music"]


async def test_fetch_filters_behaviour_points_to_this_week(hass):
    """The weekly behaviour list needs this week's events, with their point sign."""
    client = MagicMock()
    client.modules.return_value = {}
    client.attendance.return_value = AttendanceDay(day=None, periods=[])
    client.behaviour.return_value = []
    client.attendance_year.return_value = {}
    client.timetable.return_value = []
    client.detentions.return_value = []
    coordinator = MCASCoordinator(hass, client)
    in_window = coordinator._window()[0].isoformat()
    outside_window = (date.today() - timedelta(days=30)).isoformat()
    client.behaviour_year.return_value = {
        "calendar": {},
        "year_name": None,
        "points": {},
        "events": [
            {
                "date": f"{in_window}T09:00:00",
                "type": "Positive",
                "points": 1,
                "subject": "Maths",
            },
            {
                "date": f"{outside_window}T09:00:00",
                "type": "Negative",
                "points": -1,
                "subject": "Art",
            },
        ],
    }

    data = coordinator._fetch()

    assert [e["subject"] for e in data["behaviour_points_week"]] == ["Maths"]
