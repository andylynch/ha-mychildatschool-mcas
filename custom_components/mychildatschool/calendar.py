"""Calendar platform for MyChildAtSchool: the school's own academic calendar."""

from __future__ import annotations

import datetime as dt

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .api import events_from_calendar
from .const import DOMAIN
from .coordinator import MCASCoordinator


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the school calendar entity."""
    coordinator: MCASCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([SchoolCalendar(coordinator, entry)])


class SchoolCalendar(CoordinatorEntity[MCASCoordinator], CalendarEntity):
    """Holidays and staff days, from the school's own calendar for the year.

    Shares a device with the sensors so this appears alongside them rather than
    as a second, separate integration entry.
    """

    _attr_has_entity_name = True
    _attr_name = "School calendar"
    _attr_icon = "mdi:calendar-school"

    def __init__(self, coordinator: MCASCoordinator, entry: ConfigEntry) -> None:
        """Share the device the sensors use, so this isn't a second entry."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.unique_id}_school_calendar"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(entry.unique_id))},
            name=coordinator.data.get("student_name") or "MyChildAtSchool",
            manufacturer="Bromcom",
            model="MyChildAtSchool",
            configuration_url="https://www.mychildatschool.com/MCAS/MCSParentLogin",
        )

    @property
    def _events(self) -> list[CalendarEvent]:
        """Every holiday/staff-day run in the year the portal currently reports."""
        calendar = self.coordinator.data.get("calendar") or {}
        return [
            CalendarEvent(start=run.start, end=run.end, summary=run.status)
            for run in events_from_calendar(calendar)
        ]

    @property
    def event(self) -> CalendarEvent | None:
        """The current or next holiday/staff day."""
        today = dt_util.now().date()
        upcoming = [event for event in self._events if event.end > today]
        return min(upcoming, key=lambda event: event.start, default=None)

    async def async_get_events(
        self, hass: HomeAssistant, start_date: dt.datetime, end_date: dt.datetime
    ) -> list[CalendarEvent]:
        """Events overlapping [start_date, end_date), evaluated as local dates.

        All-day events carry a bare `date`, so the comparison is done on the
        bounds' own local date rather than mixing `date` and `datetime`.
        """
        start, end = start_date.date(), end_date.date()
        return [
            event for event in self._events if event.start < end and event.end > start
        ]
