"""Tests for the options flow that lets the poll interval be changed."""

import pytest
import voluptuous as vol
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mychildatschool.const import (
    CONF_SCAN_INTERVAL_MINUTES,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DOMAIN,
)


def _entry(hass, **options) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"email": "parent@example.com", "password": "hunter2"},
        options=options,
    )
    entry.add_to_hass(hass)
    return entry


async def test_options_form_shows_the_current_interval(hass):
    """Reopening the form must show whatever interval is already configured."""
    entry = _entry(hass, **{CONF_SCAN_INTERVAL_MINUTES: 120})

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert result["type"] == "form"
    assert result["data_schema"]({})[CONF_SCAN_INTERVAL_MINUTES] == 120


async def test_options_form_defaults_to_four_hours_when_unset(hass):
    """A freshly configured entry has no stored interval yet."""
    entry = _entry(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert (
        result["data_schema"]({})[CONF_SCAN_INTERVAL_MINUTES]
        == DEFAULT_SCAN_INTERVAL_MINUTES
    )


async def test_submitting_the_form_stores_the_new_interval(hass):
    """Confirming the form updates the entry's options."""
    entry = _entry(hass)
    init = await hass.config_entries.options.async_init(entry.entry_id)

    result = await hass.config_entries.options.async_configure(
        init["flow_id"], {CONF_SCAN_INTERVAL_MINUTES: 60}
    )

    assert result["type"] == "create_entry"
    assert entry.options[CONF_SCAN_INTERVAL_MINUTES] == 60


async def test_an_interval_outside_the_allowed_range_is_rejected(hass):
    """The schema itself must refuse a value outside 15 - 1440 minutes."""
    entry = _entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)

    with pytest.raises(vol.Invalid):
        result["data_schema"]({CONF_SCAN_INTERVAL_MINUTES: 1})
