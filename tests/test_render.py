"""Tests of the placeholders of a card's texts."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.notification_center.render import (
    entity_placeholders,
    replace_placeholders,
    strip_device_name,
)


async def test_device_class_placeholder(hass: HomeAssistant) -> None:
    """{Device class} is the device class by name; empty without one."""
    hass.states.async_set(
        "binary_sensor.bath_leak",
        "on",
        {"device_class": "moisture", "friendly_name": "Bath leak"},
    )
    hass.states.async_set("sensor.plain", "1", {"friendly_name": "Plain"})
    values = entity_placeholders(hass, "binary_sensor.bath_leak")
    assert values["Device class"] == "Moisture"
    assert (
        replace_placeholders("{Device class}: {Entity}", values)
        == "Moisture: Bath leak"
    )
    assert entity_placeholders(hass, "sensor.plain")["Device class"] == ""


def test_strip_device_name() -> None:
    """{Entity} leaves out the device's name in front, as HA's own pages."""
    assert (
        strip_device_name("Kitchen sensor Temperature", "Kitchen sensor")
        == "Temperature"
    )
    assert strip_device_name("Kitchen sensor: battery", "kitchen sensor") == "Battery"
    # Only the device's name, another name or a word that only starts alike.
    assert strip_device_name("Kitchen sensor", "Kitchen sensor") == "Kitchen sensor"
    assert strip_device_name("Front door", "Kitchen sensor") == "Front door"
    assert strip_device_name("Kitchenette", "Kitchen") == "Kitchenette"
    assert strip_device_name("Front door", None) == "Front door"


async def test_entity_placeholder_without_device_name(hass: HomeAssistant) -> None:
    """{Entity} is the entity's own name; {Device} the device's."""
    entry = MockConfigEntry(domain="test")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("test", "washer")},
        name="Washer",
    )
    er.async_get(hass).async_get_or_create(
        "sensor",
        "test",
        "washer_state",
        device_id=device.id,
        suggested_object_id="washer_state",
    )
    hass.states.async_set(
        "sensor.washer_state", "run", {"friendly_name": "Washer State"}
    )
    values = entity_placeholders(hass, "sensor.washer_state")
    assert values["Entity"] == "State"
    assert values["Device"] == "Washer"
