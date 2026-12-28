"""Tests for the todo app: settings, get_tasks and the task updated event."""

from __future__ import annotations

from typing import Any

from homeassistant.core import Event, HomeAssistant
import pytest

from custom_components.notification_center.const import DOMAIN
from custom_components.notification_center.model import (
    ConfigValidationError,
    todo_settings,
)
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
    await center.manager.async_update(
        "categories", general["id"], {**general, "todo": {"enabled": True, **todo}}
    )
    await center.hass.async_block_till_done()


def test_todo_settings_inherit_key_by_key() -> None:
    category = {"todo": {"enabled": True, "list": "todo.home", "assignee": None}}
    assert todo_settings({}, category) == {
        "enabled": True,
        "list": "todo.home",
        "assignee": None,
    }
    own = {"todo": {"enabled": None, "assignee": "person.parent"}}
    assert todo_settings(own, category) == {
        "enabled": True,
        "list": "todo.home",
        "assignee": "person.parent",
    }
    assert not todo_settings({"todo": {"enabled": False}}, category)["enabled"]
    # Off when nothing sets it.
    assert todo_settings({}, {}) == {"enabled": False, "list": None, "assignee": None}


async def test_defaults_and_validation(center: Center) -> None:
    config = center.manager.config
    assert config["general"]["todo"] == {"category_tag": False}
    assert config["categories"][0]["todo"] == {"enabled": False}
    nid = await center.add("Bin", step())
    assert "todo" not in center.manager.config["notifications"][0]
    with pytest.raises(ConfigValidationError):
        await center.manager.async_update(
            "notifications",
            nid,
            {"name": "Bin", "steps": [step()], "todo": {"list": "sensor.x"}},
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
        todo={"assignee": "person.parent", "list": None},
    )
    await center.add("Hidden", step(), todo={"enabled": False})

    tasks = await get_tasks(hass)
    assert [task["notification_id"] for task in tasks] == [bin_id]
    task = tasks[0]
    assert task["status"] == "upcoming"
    assert task["due"] is not None
    assert task["message"] == "Take out the bin"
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
    assert door["list"] == "todo.home"
    assert door["active_since"] is not None

    # A done card stays until midnight, as done.
    await center.call("done", "sensor.nc_door")
    door = next(
        task for task in await get_tasks(hass) if task["notification_id"] == door_id
    )
    assert door["status"] == "done"
    assert door["closed_at"] is not None


async def test_category_tag(hass: HomeAssistant, center: Center) -> None:
    await switch_general_on(center)
    await center.add("Bin", step(activation=DAILY))
    general = dict(center.manager.config["general"])
    general["todo"] = {"category_tag": True}
    await center.manager.async_update_general(general)
    await hass.async_block_till_done()
    assert (await get_tasks(hass))[0]["category"]["tag"] == "General"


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
    await center.manager.async_update(
        "notifications", nid, {**notification, "todo": {"enabled": False}}
    )
    await hass.async_block_till_done()
    assert events[-1].data == {"key": key, "task": None, "removed": True}
