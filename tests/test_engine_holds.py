"""Tests for the engine: When the activation is no longer true with HA triggers."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .common import DOOR_GROUP, Center, load, state_trigger, step

NO_LONGER_TRUE = {"activation_conditions_no_longer_true": True}


def _step(*triggers: dict[str, Any], closes: bool = True) -> dict[str, Any]:
    return step(
        activation={"type": "triggers", "triggers": list(triggers)},
        done_when=NO_LONGER_TRUE if closes else {},
    )


async def test_state_trigger_closes_when_left(center: Center) -> None:
    """A State trigger's card is done when its entity leaves the target state."""
    await center.set("binary_sensor.door", "off")
    await center.add("Door", _step(state_trigger("binary_sensor.door")))
    await center.set("binary_sensor.door", "on")
    assert center.state("sensor.nc_door") == "active"
    await center.set("binary_sensor.door", "on", other=1)
    assert center.state("sensor.nc_door") == "active"
    await center.set("binary_sensor.door", "off")
    assert center.state("sensor.nc_door") == "idle"
    assert center.events[-1][0] == "done"
    # True again: a new card.
    await center.set("binary_sensor.door", "on")
    assert center.state("sensor.nc_door") == "active"


async def test_switch_off_keeps_card(center: Center) -> None:
    """Without the switch, the card stays when the entity leaves the state."""
    await center.set("binary_sensor.door", "off")
    await center.add(
        "Door",
        _step(
            {"trigger": "state", "entity_id": "binary_sensor.door", "to": "on"},
            closes=False,
        ),
    )
    await center.set("binary_sensor.door", "on")
    await center.set("binary_sensor.door", "off")
    assert center.state("sensor.nc_door") == "active"


async def test_state_trigger_attribute_and_not_to(center: Center) -> None:
    """The attribute is watched; not_to ends when a left-out state comes."""
    await center.set("climate.room", "heat", hvac_action="idle")
    await center.set("sensor.mode", "a")
    await center.add(
        "Heating",
        _step(
            {
                "trigger": "state",
                "entity_id": "climate.room",
                "attribute": "hvac_action",
                "to": "heating",
            }
        ),
    )
    await center.add(
        "Mode", _step({"trigger": "state", "entity_id": "sensor.mode", "not_to": "a"})
    )
    await center.set("climate.room", "heat", hvac_action="heating")
    await center.set("sensor.mode", "b")
    assert center.state("sensor.nc_heating") == "active"
    assert center.state("sensor.nc_mode") == "active"
    await center.set("sensor.mode", "c")
    assert center.state("sensor.nc_mode") == "active"
    await center.set("climate.room", "off", hvac_action="heating")
    assert center.state("sensor.nc_heating") == "active"
    await center.set("climate.room", "heat", hvac_action="idle")
    await center.set("sensor.mode", "a")
    assert center.state("sensor.nc_heating") == "idle"
    assert center.state("sensor.nc_mode") == "idle"


async def test_only_the_entity_that_fired(center: Center) -> None:
    """With several entities, only the one that fired is watched."""
    await center.set("binary_sensor.a", "off")
    await center.set("binary_sensor.b", "on")
    await center.add(
        "Door",
        _step(
            {
                "trigger": "state",
                "entity_id": ["binary_sensor.a", "binary_sensor.b"],
                "to": "on",
            }
        ),
    )
    await center.set("binary_sensor.a", "on")
    assert center.state("sensor.nc_door") == "active"
    await center.set("binary_sensor.b", "off")
    assert center.state("sensor.nc_door") == "active"
    await center.set("binary_sensor.a", "off")
    assert center.state("sensor.nc_door") == "idle"


async def test_numeric_state_trigger(center: Center) -> None:
    """Numeric state: done when the value leaves the range; no value keeps it."""
    await center.set("sensor.temp", "20")
    await center.set("input_number.limit", "25")
    await center.add(
        "Hot",
        _step(
            {
                "trigger": "numeric_state",
                "entity_id": "sensor.temp",
                "above": "input_number.limit",
            }
        ),
    )
    await center.set("sensor.temp", "30")
    assert center.state("sensor.nc_hot") == "active"
    await center.set("sensor.temp", "unavailable")
    assert center.state("sensor.nc_hot") == "active"
    # The limit moves above the value.
    await center.set("sensor.temp", "30")
    await center.set("input_number.limit", "35")
    assert center.state("sensor.nc_hot") == "idle"


async def test_template_trigger(center: Center) -> None:
    """Template: done when the template is no longer true."""
    await center.set("sensor.temp", "20")
    await center.add(
        "Hot",
        _step(
            {
                "trigger": "template",
                "value_template": "{{ states('sensor.temp') | float(0) > 25 }}",
            }
        ),
    )
    await center.set("sensor.temp", "30")
    assert center.state("sensor.nc_hot") == "active"
    await center.set("sensor.temp", "20")
    assert center.state("sensor.nc_hot") == "idle"


async def test_other_trigger_never_closes(center: Center) -> None:
    """A card activated by an event trigger stays; the state one is watched."""
    await center.set("binary_sensor.door", "off")
    await center.add(
        "Door",
        _step(
            {"trigger": "event", "event_type": "ring"},
            {"trigger": "state", "entity_id": "binary_sensor.door", "to": "on"},
        ),
    )
    center.hass.bus.async_fire("ring")
    await center.hass.async_block_till_done()
    assert center.state("sensor.nc_door") == "active"
    await center.set("binary_sensor.door", "on")
    await center.set("binary_sensor.door", "off")
    # The state trigger fired last: its card closes.
    assert center.state("sensor.nc_door") == "idle"
    center.hass.bus.async_fire("ring")
    await center.hass.async_block_till_done()
    # A change of the door does not close the card of the event.
    await center.set("binary_sensor.door", "off", other=1)
    assert center.state("sensor.nc_door") == "active"


async def test_closes_after_restart(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """No longer true while stopped: the card closes when loaded again."""
    center = await load(hass, config_entry)
    await center.set("binary_sensor.door", "off")
    await center.add("Door", _step(state_trigger("binary_sensor.door")))
    await center.set("binary_sensor.door", "on")
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    hass.states.async_set("binary_sensor.door", "off")
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert Center(hass, config_entry).state("sensor.nc_door") == "idle"


async def test_unlisted_entity_survives_restart(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """A card from a State trigger of an unlisted entity stays after a restart."""
    center = await load(hass, config_entry)
    await center.set("binary_sensor.front", "off", device_class="door")
    await center.set("binary_sensor.window", "off")
    await center.add(
        "Doors",
        _step(
            {"trigger": "notification_center.entities_state", "to": "on"},
            {"trigger": "state", "entity_id": "binary_sensor.window", "to": "on"},
        ),
        entity_groups=[DOOR_GROUP],
    )
    await center.set("binary_sensor.window", "on")
    assert center.attrs("sensor.nc_doors")["entities"] == ["binary_sensor.window"]
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    center = Center(hass, config_entry)
    assert center.state("sensor.nc_doors") == "active"
    await center.set("binary_sensor.window", "off")
    assert center.state("sensor.nc_doors") == "idle"
