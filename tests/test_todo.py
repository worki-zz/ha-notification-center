"""Tests for the todo app: settings, get_tasks and the task updated event."""

from __future__ import annotations

from typing import Any

from homeassistant.core import Event, HomeAssistant
import pytest

from custom_components.notification_center.const import DOMAIN
from custom_components.notification_center.model import ConfigValidationError
from custom_components.notification_center.todo import EVENT_TASK_UPDATED

from .common import Center, state_trigger, step

DAILY = {
    "type": "schedule",
    "schedule": {"type": "calendar", "every": 1, "unit": "days", "at": "23:59"},
}


async def get_tasks(hass: HomeAssistant) -> list[dict[str, Any]]:
    response = await hass.services.async_call(
        DOMAIN, "get_tasks", {}, blocking=True, return_response=True
    )
    assert response is not None
    assert response["source"]["icon"] == "mdi:message-bulleted"  # type: ignore[index,call-overload]
    tasks: list[dict[str, Any]] = response["tasks"]  # type: ignore[assignment]
    return tasks


async def switch_general_on(center: Center, **todo: Any) -> None:
    general = center.manager.config["categories"][0]
    channels = {**general["channels"], "todo": {"modes": ["home"], **todo}}
    await center.manager.async_update(
        "categories", general["id"], {**general, "channels": channels}
    )
    await center.hass.async_block_till_done()


async def test_defaults_and_validation(center: Center) -> None:
    config = center.manager.config
    assert "todo" not in config["general"]
    assert "todo" not in config["categories"][0]["channels"]
    nid = await center.add("Bin", step())
    with pytest.raises(ConfigValidationError):
        await center.manager.async_update(
            "notifications",
            nid,
            {
                "name": "Bin",
                "steps": [step(channels={"todo": {"list": "sensor.x"}})],
            },
        )


async def test_switched_off_gives_no_tasks(hass: HomeAssistant, center: Center) -> None:
    await center.add("Bin", step(activation=DAILY))
    assert await get_tasks(hass) == []


async def test_scheduled_and_open_tasks(hass: HomeAssistant, center: Center) -> None:
    await switch_general_on(center, list="todo.home")
    bin_id = await center.add("Bin", step("Take out the bin", activation=DAILY))
    door_id = await center.add(
        "Door",
        step(
            "Door open",
            activation={
                "type": "triggers",
                "triggers": [state_trigger("input_boolean.door")],
            },
        ),
    )
    door_step = center.manager.config["notifications"][1]["steps"][0]
    door_step["channels"] = {"todo": {"assignee": "person.parent"}}
    door = center.manager.config["notifications"][1]
    await center.manager.async_update(
        "notifications", door_id, {**door, "steps": [door_step]}
    )
    await center.add("Hidden", step(channels={"todo": {"modes": []}}))

    tasks = await get_tasks(hass)
    assert [task["notification_id"] for task in tasks] == [bin_id]
    task = tasks[0]
    assert task["status"] == "upcoming"
    assert task["due"] is not None
    assert task["message"] == "Take out the bin"
    assert task["info"] is None
    assert task["title"] == "Bin"
    assert task["sensor"] == "sensor.nc_bin"
    assert task["step"] == 1
    assert task["list"] == "todo.home"
    assert task["assignee"] is None
    assert task["category"]["name"] == "General"
    # Colours as #rrggbb (General is blue), icons as mdi names.
    assert task["color"] == task["category"]["color"] == "#2196f3"
    assert task["icon"] == "mdi:bell"
    assert "tag" not in task["category"]
    # The buttons switched on in the category: only Done by default.
    assert task["buttons"] == {"done": True, "dismiss": False, "snooze": []}
    assert task["details_path"].startswith(f"/notification-center?details={bin_id}")
    editor = f"/notification-center/settings/notifications/{bin_id}"
    assert task["editor_path"] == editor
    assert task["key"].startswith(f"{bin_id}/")

    await center.set("input_boolean.door", "off")
    await center.set("input_boolean.door", "on")
    tasks = await get_tasks(hass)
    door = next(task for task in tasks if task["notification_id"] == door_id)
    assert door["status"] == "active"
    assert door["message"] == "Door open"
    assert door["assignee"] == "person.parent"
    assert door["list"] == "todo.home"  # the category's
    assert door["active_since"] is not None

    # A done card stays until midnight, as done.
    await center.call("done", "sensor.nc_door")
    door = next(
        task for task in await get_tasks(hass) if task["notification_id"] == door_id
    )
    assert door["status"] == "done"
    assert door["closed_at"] is not None


async def test_category_tag_and_starred(hass: HomeAssistant, center: Center) -> None:
    await switch_general_on(center)
    await center.add("Bin", step(activation=DAILY))
    task = (await get_tasks(hass))[0]
    assert "tag" not in task["category"]
    assert task["starred"] is False
    await switch_general_on(center, category_tag=True, starred=True)
    task = (await get_tasks(hass))[0]
    assert task["category"]["tag"] == "General"
    assert task["starred"] is True


async def test_task_updated_event(hass: HomeAssistant, center: Center) -> None:
    await switch_general_on(center)
    nid = await center.add(
        "Door",
        step(
            activation={
                "type": "triggers",
                "triggers": [state_trigger("input_boolean.door")],
            }
        ),
    )
    events: list[Event] = []
    hass.bus.async_listen(EVENT_TASK_UPDATED, events.append)

    await center.set("input_boolean.door", "off")
    await center.set("input_boolean.door", "on")
    assert len(events) == 1
    assert events[0].data["removed"] is False
    assert events[0].data["task"]["status"] == "active"
    key = events[0].data["key"]

    await center.call("snooze", "sensor.nc_door", duration={"minutes": 10})
    assert events[-1].data["key"] == key
    assert events[-1].data["task"]["status"] == "snoozed"

    # Switched off: the task goes away.
    notification = center.manager.config["notifications"][0]
    steps = [{**notification["steps"][0], "channels": {"todo": {"modes": []}}}]
    await center.manager.async_update(
        "notifications", nid, {**notification, "steps": steps}
    )
    await hass.async_block_till_done()
    assert events[-1].data == {"key": key, "task": None, "removed": True}


async def test_home_mode_decides_when_a_task_comes(
    hass: HomeAssistant, center: Center
) -> None:
    """As a push: sent in a ticked home mode, then it stays."""
    await center.set("input_boolean.night", "on")
    await center.manager.async_create(
        "modes",
        {
            "name": "Night",
            "condition": {
                "type": "state",
                "entity_id": "input_boolean.night",
                "state": "on",
            },
        },
    )
    await hass.async_block_till_done()
    await switch_general_on(center)
    current = center.engine.modes.current
    assert current is not None
    assert current["name"] == "Night"
    await center.add(
        "Door",
        step(
            activation={
                "type": "triggers",
                "triggers": [state_trigger("input_boolean.door")],
            }
        ),
    )
    await center.set("input_boolean.door", "off")
    await center.set("input_boolean.door", "on")
    # Ticked only in Home mode: not a task in Night mode.
    assert await get_tasks(hass) == []

    await center.set("input_boolean.night", "off")
    assert [task["status"] for task in await get_tasks(hass)] == ["active"]
    card = next(iter(center.engine.cards.values()))
    assert card.todo_sent

    # Back in Night mode it stays a task.
    await center.set("input_boolean.night", "on")
    assert [task["status"] for task in await get_tasks(hass)] == ["active"]
