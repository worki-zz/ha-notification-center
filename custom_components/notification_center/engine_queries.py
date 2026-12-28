"""What the engine says about the cards: states, summaries and the calendar."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

from .cards import (
    PHASE_SNOOZED,
    Card,
    as_period,
    to_iso,
)
from .channels import channel_settings
from .const import (
    CLOSED_DISMISSED,
    CLOSED_DONE,
    STATE_ACTIVE,
    STATE_DISABLED,
    STATE_DONE,
    STATE_IDLE,
    STATE_SCHEDULED,
    STATE_SNOOZED,
    STATE_UPCOMING,
    STATE_WAITING,
)
from .device_colors import color_of
from .listed import ListedMatcher, matching_entities
from .model import (
    CHANNEL_DASHBOARD,
    CHANNEL_PUSH,
    CHANNEL_TODO,
    DEVICE_PREFIXES,
    ENTITIES_KINDS,
    notification_states,
)
from .render import render_text
from .schedule import calendar_between
from .scheduler import HISTORY_SKIPPED

if TYPE_CHECKING:
    from .engine import Engine
    from .runner import NotificationRunner, StepRunner


_LOGGER = logging.getLogger(__name__)

# The colour of a notification sensor's icon by state (Active: the
# notification's colour); the status chips of the Overview use the same.
STATE_COLORS: dict[str, str] = {
    STATE_SNOOZED: "orange",
    STATE_UPCOMING: "purple",
    STATE_SCHEDULED: "purple",
    STATE_DONE: "green",
}


class EngineQueries:
    """Methods of the engine, kept in their own module."""

    # -- Own conditions -----------------------------------------------------

    def check_own_condition(
        self: Engine,
        condition: Mapping[str, Any],
        notification: NotificationRunner,
        variables: Mapping[str, Any],
        at: datetime | None = None,
        *,
        own_step: str | None = None,
    ) -> bool:
        """Check a Notification entities or Notification state condition.

        ``at``: a later time to check a Notification state's time window
        (Within, done today) for, such as when a scheduled step is due.
        ``own_step``: the step whose conditions these are.
        """
        kind = condition["condition"]
        if kind in ENTITIES_KINDS:
            entities = notification.entities_of(condition.get("notification"))
            entity_id = variables.get("entity")
            if isinstance(entity_id, str) and entities.contains(entity_id):
                return ListedMatcher(condition, self.hass).matches(
                    self.hass.states.get(entity_id)
                )
            return any(True for _ in matching_entities(self.hass, entities, condition))
        if (
            own_step is not None
            and self.resolve_notification(condition["notification"]) != notification.id
        ):
            own_step = None
        return self.check_notification_state(condition, at, own_step=own_step)

    def check_notification_state(
        self: Engine,
        condition: Mapping[str, Any],
        at: datetime | None = None,
        *,
        own_step: str | None = None,
    ) -> bool:
        """Check a Notification state condition, now or at a later time.

        Is (``state``): a step is in one of the states. Is not
        (``not_state``): no step is in any of them. ``own_step``: the step
        whose conditions these are; Any step leaves it out, or the step
        would change its own condition by activating.
        """
        notification_id = self.resolve_notification(condition["notification"])
        if notification_id is None:
            return False
        negate = "not_state" in condition
        states = notification_states(
            condition["not_state"] if negate else condition["state"]
        )
        step = condition.get("step")
        step_id: str | None
        if isinstance(step, int):
            notification = self.notification_config(notification_id) or {"steps": []}
            if not 1 <= step <= len(notification["steps"]):
                return False
            step_id = notification["steps"][step - 1]["id"]
        else:
            step_id = step
        if (within := as_period(condition.get("within"))) is not None:
            now = at or dt_util.utcnow()
            reached = any(
                (time := self._last_reached(notification_id, step_id, state, own_step))
                is not None
                and now - time <= within
                for state in states
            )
            return reached != negate
        # Is not: no "for at least" (it would not be clear what it means).
        needed = (
            timedelta() if negate else as_period(condition.get("for")) or timedelta()
        )
        now = at or dt_util.utcnow()
        start = dt_util.start_of_local_day(
            dt_util.as_local(at).date() if at is not None else None
        )
        found = False
        for card in self.cards_of(notification_id, step_id):
            if step_id is None and card.step_id == own_step:
                continue
            if card.status not in states:
                continue
            if card.status == CLOSED_DONE and (
                card.closed_at is None or card.closed_at < start
            ):
                continue
            if now - card.state_since >= needed:
                found = True
                break
        return found != negate

    def _last_reached(
        self: Engine,
        notification_id: str,
        step_id: str | None,
        state: str,
        own_step: str | None,
    ) -> datetime | None:
        """Return when a step (or any step but ``own_step``) last reached a state."""
        if step_id is not None or own_step is None:
            return self.last_reached(notification_id, step_id, state)
        times = [
            time
            for sid in self.history.get(notification_id, {})
            if sid != own_step
            and (time := self.last_reached(notification_id, sid, state)) is not None
        ]
        return max(times) if times else None

    # -- Views for entities and the websocket API ---------------------------

    def notification_state(self: Engine, notification_id: str) -> str:
        """Return the state of a notification's sensor."""
        notification = self.notification_config(notification_id)
        if notification is None or not notification.get("enabled", True):
            return STATE_DISABLED
        statuses = {card.status for card in self._visible_cards(notification_id)}
        next_due = self.next_due(notification_id)
        if next_due is not None:
            end = dt_util.start_of_local_day() + timedelta(days=1)
            statuses.add(STATE_UPCOMING if next_due < end else STATE_SCHEDULED)
        # One order everywhere (the badge and the Details too).
        for state in (
            STATE_ACTIVE,
            STATE_WAITING,
            STATE_SNOOZED,
            STATE_UPCOMING,
            STATE_DONE,
            STATE_SCHEDULED,
        ):
            if state in statuses:
                return state
        return STATE_IDLE

    def next_due(self: Engine, notification_id: str) -> datetime | None:
        """Return when a scheduled step of a notification is next due."""
        runner = self.runners.get(notification_id)
        if runner is None:
            return None
        times = [due for _, due in self._due_steps(notification_id)]
        return min(times) if times else None

    def _due_steps(
        self: Engine, notification_id: str
    ) -> list[tuple[StepRunner, datetime]]:
        """Return the scheduled steps of a notification and when each is due.

        A step whose Notification state or Notification entities conditions
        are not met when it is due is left out, as it would be held back or
        skipped then. Other conditions (entity states, templates, time) decide
        only at the due time, so they do not leave it out.
        """
        runner = self.runners.get(notification_id)
        if runner is None:
            return []
        variables = self._step_variables(notification_id)
        return [
            (step, step.schedule.next)
            for step in runner.steps.values()
            if step.schedule is not None
            and step.schedule.next is not None
            and not step.waits_for_conditions(variables, step.schedule.next)
        ]

    def _step_variables(self: Engine, notification_id: str) -> dict[str, Any]:
        """Return the variables of a step's conditions while it has no card."""
        runner = self.runners.get(notification_id)
        return {
            "entity": None,
            "trigger": {},
            "data": {},
            "notification": {
                "id": notification_id,
                "name": runner.name if runner is not None else "",
                "entity_id": self.entity_id_of(notification_id),
            },
        }

    def upcoming(self: Engine, notification_id: str) -> list[dict[str, Any]]:
        """Return when each scheduled step of a notification is next due.

        ``met_now``: false when its other conditions (entity states) are not
        met now; the Details says so, as they decide at the due time.
        """
        variables = self._step_variables(notification_id)
        return [
            {
                "step_id": step.step_id,
                "due": dt_util.as_utc(due).isoformat(),
                "met_now": step.conditions_met_now(variables),
            }
            for step, due in self._due_steps(notification_id)
        ]

    def _visible_cards(self: Engine, notification_id: str) -> list[Card]:
        """Return the open cards and the ones done today, in step order."""
        notification = self.notification_config(notification_id) or {"steps": []}
        order = {step["id"]: index for index, step in enumerate(notification["steps"])}
        start = dt_util.start_of_local_day()
        cards = [
            card
            for card in self.cards_of(notification_id)
            if card.is_open
            or (
                card.closed_reason == CLOSED_DONE
                and not card.transient
                and card.closed_at is not None
                and card.closed_at >= start
            )
        ]
        return sorted(cards, key=lambda card: (order.get(card.step_id, 0), card.since))

    def _details_cards(self: Engine, notification_id: str) -> list[Card]:
        """Return the visible cards and the ones dismissed today, in step order.

        The Notification details shows a dismissed card (and its Undo) until
        midnight; the sensors and the Dashboard do not count it.
        """
        cards = self._visible_cards(notification_id)
        keys = {card.key for card in cards}
        start = dt_util.start_of_local_day()
        for card in [
            *self.cards_of(notification_id),
            *(
                card
                for card in self.dismissed.values()
                if card.notification_id == notification_id
            ),
        ]:
            if (
                card.key not in keys
                and not card.is_open
                and card.closed_reason == CLOSED_DISMISSED
                and not card.transient
                and card.closed_at is not None
                and card.closed_at >= start
            ):
                keys.add(card.key)
                cards.append(card)
        notification = self.notification_config(notification_id) or {"steps": []}
        order = {step["id"]: index for index, step in enumerate(notification["steps"])}
        return sorted(cards, key=lambda card: (order.get(card.step_id, 0), card.since))

    # -- Todo app -------------------------------------------------------------

    @property
    def config(self: Engine) -> dict[str, Any]:
        """Return the configuration the engine runs."""
        return self._config

    def category_of(
        self: Engine, notification: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        """Return a notification's category (General when it has none)."""
        return self._category_of(notification)

    def save_soon(self: Engine) -> None:
        """Save the cards after a short delay."""
        self._save()

    def todo_cards(self: Engine, notification_id: str) -> list[Card]:
        """Return the cards a todo app sees: open, done or dismissed today."""
        return self._details_cards(notification_id)

    def todo_due_steps(
        self: Engine, notification_id: str
    ) -> list[tuple[str, datetime]]:
        """Return the scheduled steps as Upcoming and Schedule show them."""
        return [(step.step_id, due) for step, due in self._due_steps(notification_id)]

    def top_card(self: Engine, notification_id: str) -> Card | None:
        """Return the card a notification shows first."""
        cards = self._visible_cards(notification_id)
        for state in (STATE_ACTIVE, STATE_WAITING, STATE_SNOOZED, STATE_DONE):
            for card in cards:
                if card.status == state:
                    return card
        return None

    def notification_attributes(self: Engine, notification_id: str) -> dict[str, Any]:
        """Return the attributes of a notification's sensor."""
        cards = self._visible_cards(notification_id)
        top = self.top_card(notification_id)
        snoozed = [
            card.snoozed_until
            for card in cards
            if card.phase == PHASE_SNOOZED and card.snoozed_until
        ]
        notification = self.notification_config(notification_id) or {}
        category_item = next(
            (
                item
                for item in self._config["categories"]
                if item["id"] == notification.get("category")
            ),
            None,
        )
        category = category_item["name"] if category_item else None
        last_done = self.last_reached(notification_id, None, CLOSED_DONE)
        return {
            "active_count": sum(card.status == STATE_ACTIVE for card in cards),
            "active_step": (
                self.step_number(notification_id, top.step_id)
                if top is not None and top.is_open
                else None
            ),
            "active_since": (
                top.since.isoformat() if top is not None and top.is_open else None
            ),
            "entities": [
                card.entity_id for card in cards if card.is_open and card.entity_id
            ],
            "message": top.message if top is not None else None,
            "snoozed_until": min(snoozed).isoformat() if snoozed else None,
            "next_due": to_iso(self.next_due(notification_id)),
            "last_done": last_done.isoformat() if last_done else None,
            "category": category,
            "icon_color": self.icon_color(notification_id, notification, category_item),
        }

    def icon_color(
        self: Engine,
        notification_id: str,
        notification: Mapping[str, Any],
        category: Mapping[str, Any] | None,
    ) -> str:
        """Return the colour of the sensor's icon for its state.

        Active: the notification's colour (a system colour's name, an own
        colour as ``#rrggbb``); Snoozed orange, Upcoming purple, Done green,
        the rest grey.
        Home Assistant does not read it; cards and templates can.
        """
        state = self.notification_state(notification_id)
        if state == STATE_ACTIVE:
            color = color_of(notification, category)
            own = next(
                (item for item in self._config["colors"] if item["id"] == color), None
            )
            if own is None:
                return color
            red, green, blue = (int(value) for value in own["rgb"])
            return f"#{red:02x}{green:02x}{blue:02x}"
        return STATE_COLORS.get(state, "grey")

    def summary(self: Engine) -> dict[str, Any]:
        """Return the state and attributes of the summary sensor."""
        counts: dict[str, int] = {}
        categories = {item["id"]: item["name"] for item in self._config["categories"]}
        total = 0
        top: dict[str, Any] | None = None
        for notification in self._config["notifications"]:
            if not notification.get("enabled", True):
                continue
            active = [
                card
                for card in self._visible_cards(notification["id"])
                if card.status == STATE_ACTIVE
            ]
            if not active:
                continue
            total += len(active)
            name = categories.get(notification["category"], notification["category"])
            counts[name] = counts.get(name, 0) + len(active)
            if top is None:
                top = {
                    "notification": self.entity_id_of(notification["id"]),
                    "message": active[0].message,
                }
        return {
            "state": total,
            "mode": self.modes.current["name"] if self.modes.current else None,
            # By name (A to Z), as the categories show everywhere.
            "categories": dict(
                sorted(counts.items(), key=lambda item: item[0].casefold())
            ),
            "top_notification": top["notification"] if top else None,
            "top_message": top["message"] if top else None,
            **self.later_counts(),
        }

    def later_counts(self: Engine, key: str | None = None) -> dict[str, int]:
        """Return what comes later, as the Overview's Upcoming and Schedule.

        ``upcoming``: the cards waiting for their Conditions, the cards
        snoozed until a time today (or with no time) and the scheduled steps
        due today; ``scheduled``: the same after
        today. With a channel, only those the channel is on for in some home
        mode. A step with an open card counts by that card, not as due.
        """
        end = dt_util.start_of_local_day() + timedelta(days=1)
        today = later = 0

        def on(notification: Mapping[str, Any], step: dict[str, Any] | None) -> bool:
            if key is None:
                return True
            settings = channel_settings(self._category_of(notification), step, key)
            return bool(settings and settings.get("modes"))

        for notification in self._config["notifications"]:
            if not notification.get("enabled", True):
                continue
            nid = notification["id"]
            cards = self._visible_cards(nid)
            for card in cards:
                if card.status not in (STATE_SNOOZED, STATE_WAITING) or not on(
                    notification, self._step_config(nid, card.step_id)
                ):
                    continue
                if card.snoozed_until is not None and card.snoozed_until >= end:
                    later += 1
                else:
                    today += 1
            open_steps = {card.step_id for card in cards if card.is_open}
            for step, due in self._due_steps(nid):
                if step.step_id in open_steps or not on(notification, step.step):
                    continue
                if due >= end:
                    later += 1
                else:
                    today += 1
        return {"upcoming": today, "scheduled": later}

    def _card_state(self: Engine, card: Card) -> dict[str, Any]:
        data = card.as_dict()
        # For a card not active, only who it is for counts (``audience``).
        data["dashboard"] = self.channel_view(card).as_dict()
        if card.status == STATE_ACTIVE:
            data["channels"] = self._channel_views(card)
        return data

    def _channel_views(self: Engine, card: Card) -> dict[str, dict[str, Any]]:
        """Return whether each channel sends an active card now, for the Info.

        Push also lists the people it would go to who have no phone set.
        """
        config = self._config
        keys = [CHANNEL_DASHBOARD, CHANNEL_PUSH, CHANNEL_TODO]
        for section, prefix in DEVICE_PREFIXES.items():
            keys.extend(prefix + item["id"] for item in config.get(section, []))
        phones = {
            item["person"]
            for item in config.get("people", [])
            if any(device.get("enabled", True) for device in item["push_devices"])
        }
        views: dict[str, dict[str, Any]] = {}
        for key in keys:
            view = self.channel_view(card, key).as_dict()
            if key == CHANNEL_PUSH:
                view["no_phone"] = [
                    person for person in view["people"] if person not in phones
                ]
            views[key] = view
        return views

    def snapshot(self: Engine) -> dict[str, Any]:
        """Return every notification's state and cards for the websocket API."""
        return {
            "mode": self.modes.current["id"] if self.modes.current else None,
            "people": self.person_states,
            "notifications": {
                notification["id"]: {
                    "state": self.notification_state(notification["id"]),
                    "entity_id": self.entity_id_of(notification["id"]),
                    "cards": [
                        self._card_state(card)
                        for card in self._details_cards(notification["id"])
                    ],
                    "last_done": to_iso(
                        self.last_reached(notification["id"], None, CLOSED_DONE)
                    ),
                    "next_due": to_iso(self.next_due(notification["id"])),
                    "upcoming": self.upcoming(notification["id"]),
                    # When each step last reached each state, for the Info.
                    "history": {
                        step_id: dict(states)
                        for step_id, states in self.history.get(
                            notification["id"], {}
                        ).items()
                    },
                    # The steps closed early whose occurrence has not come
                    # yet: Undo puts them back on the Schedule.
                    "early": {
                        step_id: {"due": record["due"], "reason": record["reason"]}
                        for step_id in runner.steps
                        if (record := self.early_record(notification["id"], step_id))
                        is not None
                    }
                    if (runner := self.runners.get(notification["id"])) is not None
                    else {},
                }
                for notification in self._config["notifications"]
            },
        }

    # -- Calendar -----------------------------------------------------------

    def calendar_events(
        self: Engine, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        """Return the occurrences of the scheduled steps between two times.

        A calendar schedule lists every occurrence; an after-last-done one
        only the next, because the later ones depend on when it is done.
        As the Schedule: a skipped occurrence (closed early, or not activated
        by its Conditions) is left out, and one snoozed before it was due
        shows at the time it comes. Conditions are not predicted here.
        """
        events: list[dict[str, Any]] = []
        for runner in self.runners.values():
            for step in runner.steps.values():
                schedule = step.schedule
                if schedule is None or schedule.n == 0:
                    continue
                if schedule.is_calendar:
                    skipped = self.last_reached(
                        runner.id, step.step_id, HISTORY_SKIPPED
                    )
                    pending = schedule.postponed()
                    times = [
                        when
                        for when in calendar_between(
                            schedule.config, schedule.n, start, end
                        )
                        if when != skipped and (pending is None or when != pending[0])
                    ]
                    if pending is not None and start <= pending[1] < end:
                        times = sorted([*times, pending[1]])
                else:
                    due = schedule.next
                    times = [due] if due is not None and start <= due < end else []
                message, _ = render_text(
                    self.hass,
                    step.step["message"],
                    {"entity": None, "trigger": {}, "data": {}},
                    None,
                )
                events.extend(
                    {
                        "notification_id": runner.id,
                        "step_id": step.step_id,
                        "summary": runner.name,
                        "description": message,
                        "start": when,
                        "end": when + timedelta(days=1),
                        "all_day": True,
                    }
                    for when in times
                )
        return sorted(events, key=lambda event: event["start"])
