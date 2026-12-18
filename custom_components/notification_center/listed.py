"""The Notification entities triggers and conditions.

A notification lists entities one by one (``entities``) and by group
(``entity_groups``: a domain with an optional device class, areas, floors
and labels).
The Notification entities state and numeric state triggers watch all of
them: when one starts to match (and keeps matching for the ``for`` time, if
any) it fires for that entity, so every entity gets its own card. It also
reports when an entity stops matching, which closes its card if the step
asks for it.

Groups are resolved live, so a new matching entity is picked up without
saving the notification again.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import timedelta
from typing import Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import (
    CALLBACK_TYPE,
    Context,
    Event,
    HomeAssistant,
    State,
    callback,
    split_entity_id,
)
from homeassistant.exceptions import TemplateError
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.event import (
    EventStateChangedData,
    TrackStates,
    async_call_later,
    async_track_state_change_filtered,
)
from homeassistant.helpers.template import Template
from homeassistant.util import dt as dt_util

from .model import TRIGGER_ENTITIES_NUMERIC, TRIGGER_ENTITIES_STATE

# How long a numeric entity with no value at the start (Home Assistant
# starting) keeps its card before it counts as no longer matching.
NO_VALUE_GRACE = timedelta(hours=1)

type MatchCallback = Callable[[str, dict[str, Any]], None]
type UnmatchCallback = Callable[[str, Context | None], None]


def _as_list(value: Any) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, list):
        return [str(item) for item in value]
    return [str(value)]


class ListedMatcher:
    """The test of a Notification entities trigger or condition.

    State: ``to`` (is) or ``not_to`` (is not), of the state or an attribute.
    Numeric state: ``above`` and ``below``, each a number or an entity whose
    state is the number, of the state, an attribute or ``value_template``
    (with ``state`` as the entity's state object).
    """

    def __init__(
        self, config: Mapping[str, Any], hass: HomeAssistant | None = None
    ) -> None:
        """Read the test from a trigger or condition."""
        self._hass = hass
        self.to = _as_list(config.get("to"))
        self.not_to = _as_list(config.get("not_to"))
        self.above: Any = config.get("above")
        self.below: Any = config.get("below")
        self.attribute: str | None = config.get("attribute")
        template = config.get("value_template")
        self.template: Template | None = (
            Template(template, hass) if template and hass is not None else None
        )
        period = config.get("for")
        self._for_template: Template | None = None
        self.for_: timedelta | None = None
        if isinstance(period, str) and "{" in period:
            self._for_template = Template(period, hass) if hass is not None else None
        else:
            self.for_ = _period(period)

    @property
    def threshold_entities(self) -> set[str]:
        """Return the entities whose states are the limits."""
        return {
            limit
            for limit in (self.above, self.below)
            if isinstance(limit, str) and _float(limit) is None
        }

    @property
    def has_for(self) -> bool:
        """Return whether the entity has to keep matching for a while."""
        return self.for_ is not None or self._for_template is not None

    def period(self, variables: Mapping[str, Any] | None = None) -> timedelta | None:
        """Return the ``for`` time, rendering its template if it has one."""
        if self._for_template is None:
            return self.for_
        try:
            rendered = self._for_template.async_render(dict(variables or {}))
            return _period(rendered) if rendered else None
        except TemplateError, ValueError, TypeError:
            return None

    def _limit(self, limit: Any) -> float | None:
        if limit is None:
            return None
        number = _float(limit)
        if number is not None or self._hass is None:
            return number
        state = self._hass.states.get(str(limit))
        return _float(state.state) if state is not None else None

    @property
    def numeric(self) -> bool:
        """Return whether this is a numeric state test (above and/or below)."""
        return self.above is not None or self.below is not None

    def matches(self, state: State | None) -> bool:
        """Return whether a state passes the test."""
        if state is None:
            return False
        value = state.attributes.get(self.attribute) if self.attribute else state.state
        if self.template is not None:
            try:
                value = self.template.async_render({"state": state})
            except TemplateError:
                return False
        if value is None:
            return False
        text = str(value)
        if self.to is not None and text not in self.to:
            return False
        if self.not_to is not None and text in self.not_to:
            return False
        if self.above is not None or self.below is not None:
            number = _float(value)
            if number is None:
                return False
            above = self._limit(self.above)
            below = self._limit(self.below)
            if self.above is not None and (above is None or number <= above):
                return False
            return not (self.below is not None and (below is None or number >= below))
        if self.to is None and self.not_to is None:
            # Without an explicit state, an entity that has no state does not
            # count, so a restart does not open a card for every entity.
            return text not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        return True


def _period(value: Any) -> timedelta | None:
    """Return a ``for`` time: a duration dict, a time text or a timedelta."""
    if not value:
        return None
    if isinstance(value, timedelta):
        return value
    if isinstance(value, dict):
        period: timedelta = cv.positive_time_period_dict(value)
        return period
    result: timedelta = cv.positive_time_period(value)
    return result


def _context(state: State | None) -> Context | None:
    """Return the context of a state change, the cause of what follows."""
    return state.context if state is not None else None


def _float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except TypeError, ValueError:
        return None


class EntityList:
    """The entities a notification lists, with its groups resolved."""

    def __init__(self, hass: HomeAssistant, notification: Mapping[str, Any]) -> None:
        """Read the lists of a notification."""
        self._hass = hass
        self.explicit: list[str] = [
            entity["entity_id"]
            for entity in notification.get("entities", [])
            if entity.get("enabled", True)
        ]
        self.groups: list[Mapping[str, Any]] = [
            group
            for group in notification.get("entity_groups", [])
            if group.get("enabled", True)
        ]

    @property
    def domains(self) -> set[str]:
        """Return the domains of the groups."""
        return {str(group["domain"]) for group in self.groups}

    @callback
    def contains(self, entity_id: str, state: State | None = None) -> bool:
        """Return whether an entity is on the list."""
        if entity_id in self.explicit:
            return True
        if not self.groups:
            return False
        if state is None:
            state = self._hass.states.get(entity_id)
        return any(self._in_group(group, entity_id, state) for group in self.groups)

    @callback
    def groups_of(self, entity_id: str) -> list[Mapping[str, Any]]:
        """Return the groups an entity belongs to."""
        state = self._hass.states.get(entity_id)
        return [
            group for group in self.groups if self._in_group(group, entity_id, state)
        ]

    @callback
    def members(self) -> list[str]:
        """Return every entity on the list now."""
        result = list(self.explicit)
        seen = set(result)
        for domain in sorted(self.domains):
            for state in self._hass.states.async_all(domain):
                if state.entity_id not in seen and self.contains(
                    state.entity_id, state
                ):
                    result.append(state.entity_id)
                    seen.add(state.entity_id)
        return result

    def _in_group(
        self, group: Mapping[str, Any], entity_id: str, state: State | None
    ) -> bool:
        if split_entity_id(entity_id)[0] != group["domain"]:
            return False
        if entity_id in group.get("excluded", []):
            return False
        entry = er.async_get(self._hass).async_get(entity_id)
        if entry is not None and entry.disabled_by is not None:
            return False
        device = (
            dr.async_get(self._hass).async_get(entry.device_id)
            if entry is not None and entry.device_id
            else None
        )
        if group.get("device_class"):
            device_class = state.attributes.get("device_class") if state else None
            if device_class is None and entry is not None:
                device_class = entry.device_class or entry.original_device_class
            if device_class != group["device_class"]:
                return False
        areas = list(group.get("areas") or [])
        floors = list(group.get("floors") or [])
        if (areas or floors) and not self._in_place(areas, floors, entry, device):
            return False
        if wanted_labels := group.get("labels"):
            labels: set[str] = set(entry.labels) if entry is not None else set()
            if device is not None:
                labels |= set(device.labels)
            if not labels.intersection(wanted_labels):
                return False
        if not group.get("add_new", True) and group.get("members") is not None:
            return entity_id in group["members"]
        return True

    def _in_place(
        self,
        areas: list[str],
        floors: list[str],
        entry: er.RegistryEntry | None,
        device: dr.BaseDeviceEntry | None,
    ) -> bool:
        """Return whether an entity is in one of the areas or floors."""
        area_id = (entry.area_id if entry is not None else None) or (
            device.area_id if device is not None else None
        )
        if area_id is None:
            return False
        area = ar.async_get(self._hass).async_get_area(area_id)
        if area_id in areas or (
            area is not None
            and area.name.casefold() in {name.casefold() for name in areas}
        ):
            return True
        return (
            area is not None and area.floor_id is not None and area.floor_id in floors
        )


class ListedTracker:
    """Watch the listed entities for one Listed entities trigger."""

    def __init__(
        self,
        hass: HomeAssistant,
        entities: EntityList,
        config: Mapping[str, Any],
        on_match: MatchCallback,
        on_unmatch: UnmatchCallback,
    ) -> None:
        """Set up the tracker; call ``async_start`` to begin."""
        self._hass = hass
        self._entities = entities
        self._config = dict(config)
        self.matcher = ListedMatcher(config, hass)
        self._on_match = on_match
        self._on_unmatch = on_unmatch
        # Entities that match now, whether or not their ``for`` time passed.
        self._matching: set[str] = set()
        self._timers: dict[str, CALLBACK_TYPE] = {}
        self._tracker: Any = None
        self._unsub_registry: list[CALLBACK_TYPE] = []
        # While true, entities that match are noted without firing.
        self._quiet = False
        # Numeric entities with no value when the tracker started (Home
        # Assistant starting): their card stays until their first value
        # decides, or for NO_VALUE_GRACE at most.
        self._no_value: dict[str, CALLBACK_TYPE] = {}

    @callback
    def async_start(self, *, fire_matching: bool = True) -> None:
        """Check every listed entity now and follow their changes.

        With ``fire_matching`` off, the entities that already match do not
        fire, like a Home Assistant state trigger when it is set up.
        """
        self._tracker = async_track_state_change_filtered(
            self._hass,
            TrackStates(
                False,
                set(self._entities.explicit) | self.matcher.threshold_entities,
                self._entities.domains,
            ),
            self._state_changed,
        )
        if self._entities.groups:
            for event_type in (
                er.EVENT_ENTITY_REGISTRY_UPDATED,
                dr.EVENT_DEVICE_REGISTRY_UPDATED,
            ):
                self._unsub_registry.append(
                    self._hass.bus.async_listen(event_type, self._registry_updated)
                )
        self._quiet = not fire_matching
        try:
            self._check_all()
        finally:
            self._quiet = False

    @callback
    def async_stop(self) -> None:
        """Stop following changes and cancel the waiting timers."""
        if self._tracker is not None:
            self._tracker.async_remove()
            self._tracker = None
        for unsub in self._unsub_registry:
            unsub()
        self._unsub_registry.clear()
        for cancel in self._timers.values():
            cancel()
        self._timers.clear()
        self._matching.clear()
        for cancel in self._no_value.values():
            cancel()
        self._no_value.clear()

    def is_matching(self, entity_id: str) -> bool:
        """Return whether an entity matches now (``for`` not counted)."""
        return entity_id in self._matching

    def has_no_value(self, entity_id: str) -> bool:
        """Return whether a numeric entity had no value since the start."""
        return entity_id in self._no_value

    @callback
    def _check_all(self) -> None:
        members = set(self._entities.members())
        for entity_id in sorted(members):
            self._evaluate(
                entity_id, None, self._hass.states.get(entity_id), initial=True
            )
        for entity_id in sorted(self._matching - members):
            self._stop_matching(entity_id)

    @callback
    def _registry_updated(self, _event: Event[Any]) -> None:
        self._check_all()

    @callback
    def _state_changed(self, event: Event[EventStateChangedData]) -> None:
        entity_id = event.data["entity_id"]
        new_state = event.data["new_state"]
        if entity_id in self.matcher.threshold_entities and not (
            self._entities.contains(entity_id, new_state)
        ):
            # A limit changed: every entity is tested again.
            self._check_all()
            return
        if not self._entities.contains(entity_id, new_state):
            if entity_id in self._matching or entity_id in self._no_value:
                self._stop_matching(entity_id, _context(new_state))
            return
        self._evaluate(entity_id, event.data["old_state"], new_state)

    @callback
    def _evaluate(
        self,
        entity_id: str,
        old_state: State | None,
        new_state: State | None,
        *,
        initial: bool = False,
    ) -> None:
        if (
            self.matcher.numeric
            and new_state is not None
            and new_state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        ):
            # Like Home Assistant's numeric_state trigger: no value is no
            # change. A match that is already active stays; one still waiting
            # for its ``for`` time is dropped, as it never became active.
            if entity_id in self._timers:
                self._matching.discard(entity_id)
                self._timers.pop(entity_id)()
            if initial and entity_id not in self._matching:
                self._wait_for_value(entity_id)
            return
        no_value = self._drop_no_value(entity_id)
        if not self.matcher.matches(new_state):
            if entity_id in self._matching or no_value:
                self._stop_matching(entity_id, _context(new_state))
            return
        if entity_id in self._matching:
            return
        self._matching.add(entity_id)
        if self._quiet:
            return
        variables = self._variables(entity_id, old_state, new_state)
        if initial:
            variables["initial"] = True
        period = self.matcher.period({"trigger": variables})
        if period is None:
            self._on_match(entity_id, variables)
            return

        @callback
        def fire(_now: Any) -> None:
            self._timers.pop(entity_id, None)
            current = self._hass.states.get(entity_id)
            self._on_match(
                entity_id, {**variables, "to_state": current or variables["to_state"]}
            )

        self._timers[entity_id] = async_call_later(self._hass, period, fire)

    @callback
    def _wait_for_value(self, entity_id: str) -> None:
        if entity_id in self._no_value:
            return

        @callback
        def give_up(_now: Any) -> None:
            if self._no_value.pop(entity_id, None) is not None:
                self._stop_matching(entity_id)

        self._no_value[entity_id] = async_call_later(
            self._hass, NO_VALUE_GRACE, give_up
        )

    def _drop_no_value(self, entity_id: str) -> bool:
        """Stop waiting for an entity's first value; return whether it waited."""
        if (cancel := self._no_value.pop(entity_id, None)) is None:
            return False
        cancel()
        return True

    @callback
    def _stop_matching(self, entity_id: str, context: Context | None = None) -> None:
        self._matching.discard(entity_id)
        self._drop_no_value(entity_id)
        if (cancel := self._timers.pop(entity_id, None)) is not None:
            cancel()
        self._on_unmatch(entity_id, context)

    def _variables(
        self, entity_id: str, old_state: State | None, new_state: State | None
    ) -> dict[str, Any]:
        return {
            "platform": TRIGGER_ENTITIES_NUMERIC
            if "above" in self._config or "below" in self._config
            else TRIGGER_ENTITIES_STATE,
            "entity_id": entity_id,
            "from_state": old_state,
            "to_state": new_state,
            "for": self.matcher.for_,
            "attribute": self.matcher.attribute,
        }


def matching_entities(
    hass: HomeAssistant, entities: EntityList, config: Mapping[str, Any]
) -> Iterable[str]:
    """Return the listed entities that match a Notification entities condition."""
    matcher = ListedMatcher(config, hass)
    for entity_id in entities.members():
        state = hass.states.get(entity_id)
        if not matcher.matches(state):
            continue
        period = matcher.period({"entity_id": entity_id})
        if (
            period is not None
            and state is not None
            and dt_util.utcnow() - state.last_changed < period
        ):
            continue
        yield entity_id


@callback
def group_members(hass: HomeAssistant, group: Mapping[str, Any]) -> list[str]:
    """Return the entities a group matches now, ignoring Add new matching."""
    probe = {**group, "add_new": True, "excluded": [], "enabled": True}
    entities = EntityList(hass, {"entity_groups": [probe]})
    return entities.members()
