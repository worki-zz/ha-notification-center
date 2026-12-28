"""The Todo app channel: tasks for a todo app, and an event when one changes.

A step whose Todo app channel is on (ticked in a home mode, its own setting
or its category's) is given to a todo app as tasks. A card becomes a task
when the channel sends it, as a push is sent: its home mode is ticked, its
delay has passed and someone of its audience is in a ticked state. From then
on it stays a task until it closes (done or dismissed today stay too), even
when the home mode changes. A scheduled step is a task ahead of time: its
next occurrence while nothing is open, then its card. The
todo app reads them with the ``get_tasks`` action and follows the
``notification_center_task_updated`` event; it changes them with the usual
actions (done, clear, snooze, ...). Notification Center never depends on it.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import quote

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .cards import Card, to_iso
from .channels import channel_settings
from .const import (
    CLOSED_DONE,
    PANEL_ICON,
    PANEL_URL_PATH,
    STATE_ACTIVE,
    STATE_SCHEDULED,
    STATE_UPCOMING,
)
from .device_colors import color_of
from .model import CHANNEL_TODO, effective_buttons, snooze_options
from .push import color_hex
from .render import render_text

if TYPE_CHECKING:
    from .engine import Engine

EVENT_TASK_UPDATED: Final = "notification_center_task_updated"

_PANEL: Final = f"/{PANEL_URL_PATH}"

# How Notification Center itself looks in the todo app: its sidebar icon and
# the colour of its brand icon (Home Assistant's deep purple).
SOURCE: Final = {
    "name": "Notification Center",
    "icon": PANEL_ICON,
    "color": "#673ab7",
}


def _hex(color: str | None, colors: list[dict[str, Any]]) -> str | None:
    """Return a colour (a system colour's name or an own colour's id) as #rrggbb."""
    return color_hex(color, colors).lower() if color else None


def task_key(
    notification_id: str, step_id: str, entity_id: str | None, when: datetime
) -> str:
    """Return the key of a task: notification, step, entity and occurrence day."""
    day = dt_util.as_local(when).date().isoformat()
    return f"{notification_id}/{step_id}/{entity_id or ''}/{day}"


def details_path(notification_id: str, step_id: str, entity_id: str | None) -> str:
    """Return the Overview's address with the Notification details open."""
    path = f"{_PANEL}?details={quote(notification_id, safe='')}"
    path += f"&step={quote(step_id, safe='')}"
    if entity_id:
        path += f"&entity={quote(entity_id, safe='')}"
    return path


def editor_path(notification_id: str) -> str:
    """Return the address of a notification's editor (admins only)."""
    return f"{_PANEL}/settings/notifications/{quote(notification_id, safe='')}"


def _buttons(
    category: dict[str, Any] | None, step: dict[str, Any], weekend: bool
) -> dict[str, Any]:
    """Return which of Done, Dismiss and Snooze a step offers."""
    buttons = {
        button["type"]: button
        for button in effective_buttons(category, step)
        if button["type"] in ("done", "dismiss", "snooze")
    }

    def on(kind: str) -> bool:
        return bool(buttons.get(kind, {}).get("enabled", True)) and kind in buttons

    return {
        "done": on("done"),
        "dismiss": on("dismiss"),
        "snooze": snooze_options(buttons["snooze"], weekend) if on("snooze") else [],
    }


def tasks(engine: Engine) -> list[dict[str, Any]]:
    """Return every task of the notifications switched on for the todo app."""
    config = engine.config
    items: list[dict[str, Any]] = []
    for notification in config["notifications"]:
        if notification.get("enabled", True):
            items.extend(_notification_tasks(engine, notification))
    return items


def _notification_tasks(
    engine: Engine, notification: dict[str, Any]
) -> list[dict[str, Any]]:
    category = engine.category_of(notification)
    nid = notification["id"]
    steps: dict[str, tuple[int, dict[str, Any], dict[str, Any]]] = {}
    for number, step in enumerate(notification["steps"], start=1):
        settings = channel_settings(category, step, CHANNEL_TODO)
        if step.get("enabled", True) and settings and settings.get("modes"):
            steps[step["id"]] = (number, step, settings)
    if not steps:
        return []
    weekend = dt_util.now().weekday() >= 5
    end_of_today = dt_util.start_of_local_day() + timedelta(days=1)
    cat = category or {}
    colors = engine.config["colors"]
    base = {
        "notification_id": nid,
        "sensor": engine.entity_id_of(nid),
        "title": notification["name"],
        "icon": notification.get("icon") or cat.get("icon") or None,
        "color": _hex(color_of(notification, category), colors),
        "category": {
            "id": cat.get("id"),
            "name": cat.get("name"),
            "icon": cat.get("icon"),
            "color": _hex(cat.get("color"), colors),
        },
    }

    def step_fields(step_id: str, entity_id: str | None) -> dict[str, Any]:
        number, step, settings = steps[step_id]
        return {
            "step_id": step_id,
            "step": number,
            "entity": entity_id,
            "schedule": (step.get("activation") or {}).get("schedule"),
            "list": settings.get("list"),
            "assignee": settings.get("assignee"),
            "starred": bool(settings.get("starred")),
            # The category's name as a tag, when the step's channel says so.
            "category": {
                **base["category"],
                **({"tag": cat.get("name")} if settings.get("category_tag") else {}),
            },
            "last_done": to_iso(engine.last_reached(nid, step_id, CLOSED_DONE)),
            "buttons": _buttons(category, step, weekend),
            "details_path": details_path(nid, step_id, entity_id),
            "editor_path": editor_path(nid),
        }

    items: list[dict[str, Any]] = []
    cards = [
        card
        for card in engine.todo_cards(nid)
        if card.step_id in steps and _is_task(engine, card, steps[card.step_id][1])
    ]
    items.extend(
        {
            "key": task_key(nid, card.step_id, card.entity_id, card.since),
            **base,
            **step_fields(card.step_id, card.entity_id),
            **_card_fields(card),
        }
        for card in cards
    )
    open_steps = {card.step_id for card in engine.todo_cards(nid) if card.is_open}
    for step_id, due in engine.todo_due_steps(nid):
        if step_id in open_steps or step_id not in steps:
            continue
        step = steps[step_id][1]
        variables: dict[str, Any] = {"entity": None, "trigger": {}, "data": {}}
        message, _ = render_text(engine.hass, step["message"], variables, None)
        info, _ = render_text(engine.hass, step.get("info"), variables, None)
        items.append(
            {
                "key": task_key(nid, step_id, None, due),
                **base,
                **step_fields(step_id, None),
                "message": message,
                "info": info or None,
                "data": None,
                "status": STATE_UPCOMING if due < end_of_today else STATE_SCHEDULED,
                "due": to_iso(due),
                "active_since": None,
                "snoozed_until": None,
                "closed_at": None,
                "closed_by": None,
                "expires_at": None,
            }
        )
    return items


def _is_task(engine: Engine, card: Card, step: dict[str, Any]) -> bool:
    """Return whether a card is a task of the todo app (and remember it).

    A card of a scheduled step is one already: its occurrence was a task
    before it was due.
    """
    if card.todo_sent:
        return True
    scheduled = (step.get("activation") or {}).get("type") == "schedule"
    if scheduled and card.is_open:
        return True
    if card.status == STATE_ACTIVE and engine.channel_view(card, CHANNEL_TODO).sends:
        card.todo_sent = True
        engine.save_soon()
        return True
    return False


def _card_fields(card: Card) -> dict[str, Any]:
    return {
        "message": card.message,
        "info": card.info,
        "data": card.data_text,
        "status": card.status,
        "due": None,
        "active_since": to_iso(card.active_since or card.since),
        "snoozed_until": to_iso(card.snoozed_until),
        "closed_at": to_iso(card.closed_at),
        "closed_by": card.closed_by,
        "expires_at": to_iso(card.expires_at),
    }


class TodoFeed:
    """Fire the task updated event when a task changes or goes away.

    After each change of the engine the tasks are read again (once per loop
    turn) and compared with the last ones. Nothing is fired for the first
    reading: after a restart the todo app reads ``get_tasks``.
    """

    def __init__(self, hass: HomeAssistant, engine: Engine) -> None:
        """Remember the engine; nothing runs before ``async_start``."""
        self.hass = hass
        self.engine = engine
        self._last: dict[str, dict[str, Any]] | None = None
        self._pending = False
        self._unsub: CALLBACK_TYPE | None = None

    @callback
    def async_start(self) -> None:
        """Start following the engine."""
        self._unsub = self.engine.async_add_listener(self._changed, late=True)
        self._refresh()

    @callback
    def async_stop(self) -> None:
        """Stop following the engine."""
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    @callback
    def _changed(self) -> None:
        if self._pending:
            return
        self._pending = True
        self.hass.loop.call_soon(self._refresh)

    @callback
    def _refresh(self) -> None:
        self._pending = False
        if self._unsub is None:
            return
        current = {item["key"]: item for item in tasks(self.engine)}
        last, self._last = self._last, current
        if last is None:
            return
        for key, item in current.items():
            if last.get(key) != item:
                self.hass.bus.async_fire(
                    EVENT_TASK_UPDATED, {"key": key, "task": item, "removed": False}
                )
        for key in last.keys() - current.keys():
            self.hass.bus.async_fire(
                EVENT_TASK_UPDATED, {"key": key, "task": None, "removed": True}
            )
