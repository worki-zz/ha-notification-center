"""When the activation is no longer true, for Home Assistant triggers.

A card activated by a State trigger with a target state (``to`` / ``not_to``),
a Numeric state trigger (``above`` / ``below``) or a Template trigger holds
while that target is still met: the entity that fired is still in the state or
range, the template is still true. Other triggers (time, event, webhook, a
State trigger without a target) have nothing to watch and never hold.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from homeassistant.const import (
    CONF_ABOVE,
    CONF_ATTRIBUTE,
    CONF_BELOW,
    CONF_ENTITY_ID,
    CONF_VALUE_TEMPLATE,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import ConditionError, TemplateError
from homeassistant.helpers.condition import async_numeric_state
from homeassistant.helpers.event import process_state_match
from homeassistant.helpers.template import Template, result_as_boolean

KIND_STATE: Final = "state"
KIND_NUMERIC: Final = "numeric_state"
KIND_TEMPLATE: Final = "template"
_CONF_TO: Final = "to"
_CONF_NOT_TO: Final = "not_to"


def trigger_kind(conf: Mapping[str, Any]) -> str | None:
    """Return the platform of a trigger config or of a fired trigger."""
    kind = conf.get("trigger", conf.get("platform"))
    return kind if isinstance(kind, str) else None


class ActivationHold:
    """Whether the activation of one trigger is still true."""

    def __init__(self, hass: HomeAssistant, conf: Mapping[str, Any]) -> None:
        """Read the target of a validated trigger config."""
        self._hass = hass
        self._conf = conf
        self.kind = trigger_kind(conf)
        self.template: Template | None = (
            conf.get(CONF_VALUE_TEMPLATE) if self.kind == KIND_TEMPLATE else None
        )
        # The entities whose changes may end the activation.
        self.entities: set[str] = set()
        if self.kind in (KIND_STATE, KIND_NUMERIC):
            self.entities |= set(conf.get(CONF_ENTITY_ID) or [])
        if self.kind == KIND_NUMERIC:
            for limit in (conf.get(CONF_ABOVE), conf.get(CONF_BELOW)):
                if isinstance(limit, str):
                    self.entities.add(limit)

    @staticmethod
    def qualifies(conf: Mapping[str, Any]) -> bool:
        """Return whether a trigger has a target that can stop being true."""
        kind = trigger_kind(conf)
        if kind == KIND_STATE:
            return conf.get(_CONF_TO) is not None or conf.get(_CONF_NOT_TO) is not None
        if kind == KIND_NUMERIC:
            return conf.get(CONF_ABOVE) is not None or conf.get(CONF_BELOW) is not None
        return kind == KIND_TEMPLATE and conf.get(CONF_VALUE_TEMPLATE) is not None

    def holds(self, fired: Mapping[str, Any]) -> bool | None:
        """Return whether the activation is still true; None if unknown."""
        if self.kind == KIND_TEMPLATE:
            if self.template is None:
                return None
            try:
                return result_as_boolean(self.template.async_render())
            except TemplateError:
                return None
        entity_id = fired.get("entity_id")
        if not isinstance(entity_id, str):
            return None
        state = self._hass.states.get(entity_id)
        if self.kind == KIND_NUMERIC:
            if not self._has_values(state):
                # No value (unavailable, unknown) is no change, as with the
                # Notification entities: the card stays.
                return None
            try:
                return async_numeric_state(
                    self._hass,
                    state,
                    self._conf.get(CONF_BELOW),
                    self._conf.get(CONF_ABOVE),
                    self._conf.get(CONF_VALUE_TEMPLATE),
                    None,
                    self._conf.get(CONF_ATTRIBUTE),
                )
            except ConditionError:
                return None
        if state is None:
            return False
        attribute = self._conf.get(CONF_ATTRIBUTE)
        value = state.attributes.get(attribute) if attribute else state.state
        if (target := self._conf.get(_CONF_TO)) is not None:
            return process_state_match(target)(value)
        return process_state_match(self._conf.get(_CONF_NOT_TO), invert=True)(value)

    def _has_values(self, state: State | None) -> bool:
        """Return whether the value and the limits of a Numeric state are known."""
        if state is None:
            return False
        if self._conf.get(CONF_VALUE_TEMPLATE) is None:
            attribute = self._conf.get(CONF_ATTRIBUTE)
            value = state.attributes.get(attribute) if attribute else state.state
            if value in (None, STATE_UNAVAILABLE, STATE_UNKNOWN):
                return False
        for limit in (self._conf.get(CONF_ABOVE), self._conf.get(CONF_BELOW)):
            if isinstance(limit, str):
                other = self._hass.states.get(limit)
                if other is None or other.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                    return False
        return True
