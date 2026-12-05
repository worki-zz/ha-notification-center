"""Websocket commands of Notification Center.

Every user can read the configuration, follow it and the live state of the
cards, and act on a card (Done, Snooze, Dismiss); only administrators can
change the configuration.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, time
from functools import wraps
from http import HTTPStatus
import logging
from typing import TYPE_CHECKING, Any, Final

from aiohttp import web
from homeassistant.components import websocket_api
from homeassistant.components.http import KEY_HASS, KEY_HASS_USER, HomeAssistantView
from homeassistant.core import Context, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .const import CLOSED_DISMISSED, CLOSED_DONE, DOMAIN, SOURCE_BUTTON
from .engine import async_get_engine
from .images import ImageView
from .model import (
    CHANNEL_PUSH,
    COLLECTIONS,
    SCHEDULE_SCHEMA,
    ConfigData,
    ConfigValidationError,
)
from .push import mobile_app_phones
from .render import render_text
from .schedule import (
    SCHEDULE_CALENDAR,
    add_units,
    after_last_done_due,
    calendar_after,
    every,
)
from .scheduler import HISTORY_SKIPPED
from .store import ConfigManager, async_people_view

if TYPE_CHECKING:
    from .cards import Card
    from .engine import Engine

_LOGGER = logging.getLogger(__name__)

ERR_INVALID: Final = "invalid_config"

# The address of the YAML export (opened through a signed path).
EXPORT_URL: Final = f"/api/{DOMAIN}/export"

CARD_DONE: Final = "done"
CARD_DISMISS: Final = "dismiss"
CARD_SNOOZE: Final = "snooze"
# Keep the card, stop its channels: a button with Mute.
CARD_MUTE: Final = "mute"
CARD_ACTIONS: Final = (CARD_DONE, CARD_DISMISS, CARD_SNOOZE, CARD_MUTE)

type Handler = Callable[
    [HomeAssistant, websocket_api.ActiveConnection, dict[str, Any], ConfigManager],
    Awaitable[None],
]


def _manager(hass: HomeAssistant) -> ConfigManager | None:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        return None
    manager: ConfigManager = entries[0].runtime_data.manager
    return manager


def _with_manager(
    handler: Handler,
) -> websocket_api.AsyncWebSocketCommandHandler:
    """Pass the manager to the handler, and turn errors into messages."""

    @wraps(handler)
    async def wrapper(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        manager = _manager(hass)
        if manager is None:
            connection.send_error(
                msg["id"], "not_loaded", "Notification Center is not loaded"
            )
            return
        try:
            await handler(hass, connection, msg, manager)
        except ConfigValidationError as err:
            connection.send_error(msg["id"], ERR_INVALID, str(err))

    return wrapper


def _view(hass: HomeAssistant, config: ConfigData) -> dict[str, Any]:
    """Return the configuration as the frontend sees it."""
    return {**config, "people": async_people_view(hass, config)}


@callback
def async_register(hass: HomeAssistant) -> None:
    """Register the websocket commands."""
    for command in (
        ws_get,
        ws_subscribe,
        ws_create,
        ws_update,
        ws_delete,
        ws_reorder,
        ws_duplicate,
        ws_set_enabled,
        ws_update_person,
        ws_push_services,
        ws_update_general,
        ws_set_mode_channels,
        ws_set_channel_modes,
        ws_channel_test,
        ws_export,
        ws_import,
        ws_state_subscribe,
        ws_card_action,
        ws_card_press,
        ws_step_done_early,
        ws_step_dismiss_early,
        ws_notification_dismiss,
        ws_step_press_early,
        ws_card_undo,
        ws_step_undo_early,
        ws_schedule_preview,
        ws_step_set_next,
        ws_text_preview,
    ):
        websocket_api.async_register_command(hass, command)
    hass.http.register_view(ExportView())
    hass.http.register_view(ImageView())


_SECTION = vol.In(COLLECTIONS)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/config/get"})
@websocket_api.async_response
@_with_manager
async def ws_get(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    manager: ConfigManager,
) -> None:
    """Return the whole configuration."""
    connection.send_result(
        msg["id"], {"config": _view(hass, manager.config), "has_data": manager.has_data}
    )


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/config/subscribe"})
@websocket_api.async_response
@_with_manager
async def ws_subscribe(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    manager: ConfigManager,
) -> None:
    """Send the configuration now and after every change."""

    @callback
    def send(config: ConfigData) -> None:
        connection.send_message(
            websocket_api.event_message(
                msg["id"], {"config": _view(hass, config), "has_data": manager.has_data}
            )
        )

    connection.subscriptions[msg["id"]] = manager.async_add_listener(send)
    connection.send_result(msg["id"])
    send(manager.config)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/item/create",
        vol.Required("section"): _SECTION,
        vol.Required("data"): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_manager
async def ws_create(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    manager: ConfigManager,
) -> None:
    """Add an item to a collection."""
    item = await manager.async_create(msg["section"], msg["data"])
    connection.send_result(msg["id"], item)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/item/update",
        vol.Required("section"): _SECTION,
        vol.Required("item_id"): str,
        vol.Required("data"): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_manager
async def ws_update(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    manager: ConfigManager,
) -> None:
    """Replace an item of a collection."""
    item = await manager.async_update(msg["section"], msg["item_id"], msg["data"])
    connection.send_result(msg["id"], item)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/item/delete",
        vol.Required("section"): _SECTION,
        vol.Required("item_id"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_manager
async def ws_delete(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    manager: ConfigManager,
) -> None:
    """Delete an item of a collection."""
    await manager.async_delete(msg["section"], msg["item_id"])
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/item/reorder",
        vol.Required("section"): _SECTION,
        vol.Required("item_ids"): [str],
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_manager
async def ws_reorder(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    manager: ConfigManager,
) -> None:
    """Put the items of a collection in a new order."""
    await manager.async_reorder(msg["section"], msg["item_ids"])
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/notification/duplicate",
        vol.Required("notification_id"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_manager
async def ws_duplicate(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    manager: ConfigManager,
) -> None:
    """Copy a notification."""
    item = await manager.async_duplicate(msg["notification_id"])
    connection.send_result(msg["id"], item)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/notification/set_enabled",
        vol.Required("notification_id"): str,
        vol.Optional("step_id"): str,
        vol.Required("enabled"): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_manager
async def ws_set_enabled(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    manager: ConfigManager,
) -> None:
    """Switch a notification or one of its steps on or off."""
    await manager.async_set_enabled(
        msg["notification_id"], msg["enabled"], msg.get("step_id")
    )
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/person/update", vol.Required("data"): dict}
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_manager
async def ws_update_person(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    manager: ConfigManager,
) -> None:
    """Save the settings of a person."""
    await manager.async_update_person(msg["data"])
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/push/services"})
@websocket_api.require_admin
@callback
def ws_push_services(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """List the notify actions a person's push can use, with the phone's type."""
    connection.send_result(msg["id"], {"services": mobile_app_phones(hass)})


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/general/update", vol.Required("data"): dict}
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_manager
async def ws_update_general(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    manager: ConfigManager,
) -> None:
    """Save the general settings."""
    await manager.async_update_general(msg["data"])
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/mode/set_channels",
        vol.Required("mode_id"): str,
        vol.Required("channels"): [str],
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_manager
async def ws_set_mode_channels(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    manager: ConfigManager,
) -> None:
    """Switch a new mode on for the chosen channels of every category."""
    await manager.async_set_mode_channels(msg["mode_id"], msg["channels"])
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/channel/set_modes",
        vol.Required("channel"): str,
        vol.Required("modes"): [str],
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_manager
async def ws_set_channel_modes(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    manager: ConfigManager,
) -> None:
    """Switch a new light, speaker or siren on in the modes of every category."""
    await manager.async_set_channel_modes(msg["channel"], msg["modes"])
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/channel/test",
        vol.Required("channel"): str,
        # The settings being edited, not saved yet: the device's, the
        # channel's, and the category's or notification's colour.
        vol.Optional("device"): vol.Any(None, dict),
        vol.Optional("settings"): vol.Any(None, dict),
        vol.Optional("category"): vol.Any(None, dict),
        vol.Optional("notification"): vol.Any(None, dict),
        vol.Optional("color"): vol.Any(None, str),
        vol.Optional("highlight"): bool,
        vol.Optional("name"): vol.Any(None, str),
        vol.Optional("message"): vol.Any(None, str),
        vol.Optional("info"): vol.Any(None, str),
        # The entity whose placeholders ({Device}, ...) a test push reads.
        vol.Optional("entity_id"): vol.Any(None, str),
        # Push: to whom (me, all, person), the step's audience being edited,
        # and the person's phone as the People dialog edits it.
        vol.Optional("scope"): vol.In(("me", "all", "person")),
        vol.Optional("step"): vol.Any(None, dict),
        vol.Optional("person"): vol.Any(None, dict),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_manager
async def ws_channel_test(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    manager: ConfigManager,
) -> None:
    """Run a light, speaker or siren once (the Test button), in the background."""
    engine = async_get_engine(hass)
    devices = engine.devices if engine else None
    if devices is None:
        connection.send_error(
            msg["id"], "not_loaded", "Notification Center is not loaded"
        )
        return
    data = {key: value for key, value in msg.items() if key not in ("id", "type")}
    key = data.pop("channel")
    # The step's texts as a notification shows them: templates rendered and
    # placeholders ({Device}, ...) read from the entity, as the preview.
    entity_id = data.pop("entity_id", None)
    variables = _preview_variables(entity_id, data.get("notification"))
    for text_key in ("message", "info"):
        if data.get(text_key):
            data[text_key], _ = render_text(hass, data[text_key], variables, entity_id)
    if key == CHANNEL_PUSH:
        # A push is sent at once: a missing phone is told back.
        data["user_id"] = connection.user.id if connection.user else None
        try:
            await devices.async_test(key, data)
        except HomeAssistantError as err:
            connection.send_error(msg["id"], ERR_INVALID, str(err))
            return
        connection.send_result(msg["id"])
        return
    if key not in devices.devices and not data.get("device"):
        connection.send_error(msg["id"], "not_found", f"No device '{key}'")
        return
    hass.async_create_background_task(
        devices.async_test(key, data), f"{DOMAIN} test {key}"
    )
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/config/export"})
@websocket_api.require_admin
@websocket_api.async_response
@_with_manager
async def ws_export(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    manager: ConfigManager,
) -> None:
    """Return the whole configuration as YAML."""
    connection.send_result(msg["id"], {"yaml": manager.export_yaml()})


class ExportView(HomeAssistantView):
    """Download the whole configuration as a YAML file.

    The panel opens it through a signed path: the Companion app downloads a
    file only from an address, not from the page's memory.
    """

    url = EXPORT_URL
    name = f"api:{DOMAIN}:export"
    requires_auth = True

    async def get(self, request: web.Request) -> web.Response:
        """Return the YAML export as an attachment."""
        hass: HomeAssistant = request.app[KEY_HASS]
        user = request.get(KEY_HASS_USER)
        if user is None or not user.is_admin:
            raise Unauthorized
        manager = _manager(hass)
        if manager is None:
            return web.Response(status=HTTPStatus.NOT_FOUND, text="Not loaded")
        stamp = dt_util.now().strftime("%Y-%m-%d-%H-%M-%S")
        return web.Response(
            text=manager.export_yaml(),
            content_type="text/yaml",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="notification_center_{stamp}.yaml"'
                )
            },
        )


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/config/import", vol.Required("yaml"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_manager
async def ws_import(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    manager: ConfigManager,
) -> None:
    """Replace the whole configuration with an imported YAML."""
    await manager.async_import_yaml(msg["yaml"])
    connection.send_result(msg["id"])


# -- Live state ---------------------------------------------------------------


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/state/subscribe"})
@callback
def ws_state_subscribe(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Send the cards and states now and after every change."""
    engine = async_get_engine(hass)
    if engine is None:
        connection.send_error(
            msg["id"], "not_loaded", "Notification Center is not loaded"
        )
        return

    @callback
    def send() -> None:
        connection.send_message(
            websocket_api.event_message(msg["id"], engine.snapshot())
        )

    connection.subscriptions[msg["id"]] = engine.async_add_listener(send)
    connection.send_result(msg["id"])
    send()


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/card/action",
        vol.Required("notification_id"): str,
        vol.Required("step_id"): str,
        vol.Optional("entity_id"): vol.Any(None, str),
        vol.Required("action"): vol.In(CARD_ACTIONS),
        vol.Optional("until"): str,
    }
)
@callback
def ws_card_action(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Mark a card done, dismiss, snooze or mute it (any user)."""
    engine = async_get_engine(hass)
    if engine is None:
        connection.send_error(
            msg["id"], "not_loaded", "Notification Center is not loaded"
        )
        return
    cards = [
        card
        for card in engine.select(msg["notification_id"], msg["step_id"], None)
        if card.entity_id == msg.get("entity_id")
    ]
    if not cards:
        connection.send_error(msg["id"], "not_found", "The notification is not open")
        return
    context = connection.context(msg)
    action = msg["action"]
    if action == CARD_DONE:
        engine.close_cards(cards, CLOSED_DONE, SOURCE_BUTTON, context)
    elif action == CARD_DISMISS:
        engine.close_cards(cards, CLOSED_DISMISSED, SOURCE_BUTTON, context)
    elif action == CARD_MUTE:
        engine.mute_cards(cards, SOURCE_BUTTON, context)
    else:
        until = dt_util.parse_datetime(msg["until"]) if msg.get("until") else None
        if msg.get("until") and until is None:
            connection.send_error(msg["id"], ERR_INVALID, "until is not a time")
            return
        engine.snooze_cards(cards, until, SOURCE_BUTTON, context)
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/card/press",
        vol.Required("notification_id"): str,
        vol.Required("step_id"): str,
        vol.Optional("entity_id"): vol.Any(None, str),
        vol.Required("button_id"): str,
        # A snooze time the user chose; left out, the button's own is used.
        vol.Optional("until"): str,
        # One of the Snooze button's times, which Home Assistant works out.
        vol.Optional("choice"): str,
    }
)
@websocket_api.async_response
async def ws_card_press(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Press a button of a card (any user)."""
    engine = async_get_engine(hass)
    if engine is None:
        connection.send_error(
            msg["id"], "not_loaded", "Notification Center is not loaded"
        )
        return
    card = next(
        (
            card
            for card in engine.select(msg["notification_id"], msg["step_id"], None)
            if card.entity_id == msg.get("entity_id")
        ),
        None,
    )
    if card is None:
        connection.send_error(msg["id"], "not_found", "The notification is not open")
        return
    until = None
    if msg.get("until"):
        until = dt_util.parse_datetime(msg["until"])
        if until is None:
            connection.send_error(msg["id"], ERR_INVALID, "until is not a time")
            return
    if engine.button_of(card, msg["button_id"]) is None:
        connection.send_error(msg["id"], ERR_INVALID, "The button is not there")
        return
    # The actions run one after the other; the panel does not wait for a
    # long one (a delay) before it goes on.
    hass.async_create_background_task(
        _async_press(engine, card, msg, until, connection.context(msg)),
        f"{DOMAIN} press {msg['button_id']}",
    )
    connection.send_result(msg["id"])


async def _async_press(
    engine: Engine,
    card: Card,
    msg: dict[str, Any],
    until: datetime | None,
    context: Context,
) -> None:
    try:
        await engine.async_press(
            card, msg["button_id"], until, context, choice=msg.get("choice")
        )
    except HomeAssistantError as err:
        _LOGGER.warning("Button %s: %s", msg["button_id"], err)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/step/done_early",
        vol.Required("notification_id"): str,
        vol.Required("step_id"): str,
    }
)
@callback
def ws_step_done_early(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Mark a scheduled step done before it is due (any user)."""
    engine = async_get_engine(hass)
    if engine is None:
        connection.send_error(
            msg["id"], "not_loaded", "Notification Center is not loaded"
        )
        return
    try:
        engine.done_early(
            msg["notification_id"], msg["step_id"], connection.context(msg)
        )
    except HomeAssistantError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/notification/dismiss",
        vol.Required("notification_id"): str,
        vol.Optional("step_id"): str,
    }
)
@websocket_api.require_admin
@callback
def ws_notification_dismiss(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Dismiss the open notifications of every step, or of one; leave the schedule."""
    engine = async_get_engine(hass)
    if engine is None:
        connection.send_error(
            msg["id"], "not_loaded", "Notification Center is not loaded"
        )
        return
    closed = engine.dismiss_open(
        msg["notification_id"], msg.get("step_id"), connection.context(msg)
    )
    connection.send_result(msg["id"], {"closed": closed})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/step/dismiss_early",
        vol.Required("notification_id"): str,
        vol.Required("step_id"): str,
    }
)
@callback
def ws_step_dismiss_early(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Skip the next occurrence of a scheduled step (any user)."""
    engine = async_get_engine(hass)
    if engine is None:
        connection.send_error(
            msg["id"], "not_loaded", "Notification Center is not loaded"
        )
        return
    try:
        engine.dismiss_early(
            msg["notification_id"], msg["step_id"], connection.context(msg)
        )
    except HomeAssistantError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/step/press_early",
        vol.Required("notification_id"): str,
        vol.Required("step_id"): str,
        vol.Required("button_id"): str,
        vol.Optional("choice"): str,
    }
)
@websocket_api.async_response
async def ws_step_press_early(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Press a button of a scheduled step before it is due (any user)."""
    engine = async_get_engine(hass)
    if engine is None:
        connection.send_error(
            msg["id"], "not_loaded", "Notification Center is not loaded"
        )
        return
    try:
        await engine.async_press_early(
            msg["notification_id"],
            msg["step_id"],
            msg["button_id"],
            msg.get("choice"),
            connection.context(msg),
        )
    except HomeAssistantError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/card/undo",
        vol.Required("notification_id"): str,
        vol.Required("step_id"): str,
        vol.Optional("entity_id"): vol.Any(None, str),
    }
)
@callback
def ws_card_undo(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Bring a card done or dismissed today back as active (any user)."""
    engine = async_get_engine(hass)
    if engine is None:
        connection.send_error(
            msg["id"], "not_loaded", "Notification Center is not loaded"
        )
        return
    try:
        engine.undo(
            msg["notification_id"],
            msg["step_id"],
            msg.get("entity_id"),
            connection.context(msg),
        )
    except HomeAssistantError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/step/undo_early",
        vol.Required("notification_id"): str,
        vol.Required("step_id"): str,
    }
)
@callback
def ws_step_undo_early(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Undo Done or Dismiss of a scheduled step before it was due (any user)."""
    engine = async_get_engine(hass)
    if engine is None:
        connection.send_error(
            msg["id"], "not_loaded", "Notification Center is not loaded"
        )
        return
    try:
        engine.undo_early(
            msg["notification_id"], msg["step_id"], connection.context(msg)
        )
    except HomeAssistantError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    connection.send_result(msg["id"])


_PREVIEW_COUNT: Final = 3


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/schedule/preview",
        vol.Required("schedule"): dict,
        vol.Optional("notification_id"): str,
        vol.Optional("step_id"): str,
        vol.Optional("count", default=_PREVIEW_COUNT): vol.All(int, vol.Range(1, 10)),
    }
)
@callback
def ws_schedule_preview(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return the next times of a schedule being edited.

    A calendar schedule gives its next occurrences. An after-last-done one
    gives only the next, counted from the step's last done (or from now, for
    a step that is not saved yet), and the last done itself.
    """
    try:
        schedule = SCHEDULE_SCHEMA(msg["schedule"])
    except vol.Invalid as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    now = dt_util.utcnow()
    n = every(hass, schedule)
    times: list[str] = []
    last_done = None
    skipped = None
    engine = async_get_engine(hass)
    if engine is not None and "notification_id" in msg and "step_id" in msg:
        # An occurrence closed early (Done or Dismiss on the Schedule) is
        # skipped, as the Schedule skips it.
        skipped = engine.last_reached(
            msg["notification_id"], msg["step_id"], HISTORY_SKIPPED
        )
        if skipped is not None and skipped <= now:
            skipped = None
    shown_skip = None
    if n > 0 and schedule["type"] == SCHEDULE_CALENDAR:
        after = now
        while len(times) < msg["count"]:
            due = calendar_after(schedule, n, after)
            if due is None:
                break
            if due == skipped:
                shown_skip = due
            else:
                times.append(due.isoformat())
            after = due
    elif n > 0:
        if engine is not None and "notification_id" in msg and "step_id" in msg:
            last_done = engine.last_reached(
                msg["notification_id"], msg["step_id"], CLOSED_DONE
            )
        due = after_last_done_due(schedule, n, last_done or now, None, now, skipped)
        times.append(due.isoformat())
        if skipped is not None and skipped < due:
            shown_skip = skipped
    connection.send_result(
        msg["id"],
        {
            "next": times,
            "every": n,
            "last_done": last_done.isoformat() if last_done else None,
            "skipped": shown_skip.isoformat() if shown_skip else None,
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/step/set_next",
        vol.Required("notification_id"): str,
        vol.Required("step_id"): str,
        vol.Required("next"): str,
    }
)
@websocket_api.require_admin
@callback
def ws_step_set_next(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Set when an after-last-done step is next due.

    It is stored as its last done: the next time minus the interval. With
    an At time only the date of the next time counts.
    """
    engine = async_get_engine(hass)
    if engine is None:
        connection.send_error(
            msg["id"], "not_loaded", "Notification Center is not loaded"
        )
        return
    notification = engine.notification_config(msg["notification_id"]) or {}
    step = next(
        (
            item
            for item in notification.get("steps", [])
            if item["id"] == msg["step_id"]
        ),
        None,
    )
    start = (step or {}).get("activation", {})
    schedule = start.get("schedule") if start.get("type") == "schedule" else None
    if step is None or schedule is None or schedule["type"] == SCHEDULE_CALENDAR:
        connection.send_error(
            msg["id"], ERR_INVALID, "the step does not repeat after it is done"
        )
        return
    wanted = dt_util.parse_datetime(msg["next"])
    if wanted is None:
        wanted_date = dt_util.parse_date(msg["next"])
        if wanted_date is None:
            connection.send_error(msg["id"], ERR_INVALID, "not a date or time")
            return
        wanted = datetime.combine(
            wanted_date, time(12), tzinfo=dt_util.get_default_time_zone()
        )
    local = dt_util.as_local(wanted)
    n = max(every(hass, schedule), 1)
    day = add_units(local.date(), -n, schedule["unit"])
    at = dt_util.parse_time(schedule["at"]) if schedule.get("at") else local.timetz()
    if at is None:
        at = local.timetz()
    last_done = datetime.combine(
        day, at.replace(tzinfo=None), tzinfo=dt_util.get_default_time_zone()
    )
    engine.set_last_done(msg["notification_id"], msg["step_id"], last_done)
    connection.send_result(msg["id"], {"last_done": last_done.isoformat()})


def _preview_variables(
    entity_id: str | None, notification: Mapping[str, Any] | None
) -> dict[str, Any]:
    """Return the template variables of a step's text outside a notification."""
    return {
        "entity": entity_id,
        "trigger": {"entity_id": entity_id} if entity_id else {},
        "data": {},
        "notification": {"id": (notification or {}).get("id")},
    }


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/text/preview",
        vol.Required("texts"): [vol.Any(str, None)],
        vol.Optional("entity_id"): vol.Any(str, None),
        vol.Optional("notification_id"): vol.Any(str, None),
    }
)
@callback
def ws_text_preview(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Render texts of a step being edited, for an entity of the list."""
    entity_id = msg.get("entity_id")
    variables = _preview_variables(entity_id, {"id": msg.get("notification_id")})
    results = []
    for text in msg["texts"]:
        rendered, error = render_text(hass, text, variables, entity_id)
        results.append({"text": rendered, "error": error})
    connection.send_result(msg["id"], results)
