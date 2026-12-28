"""Constants for the Notification Center integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "notification_center"
NAME: Final = "Notification Center"

# Sidebar panel
PANEL_URL_PATH: Final = "notification-center"
PANEL_TITLE: Final = "Notification Center"
PANEL_ICON: Final = "mdi:message-bulleted"
PANEL_ELEMENT: Final = "notification-center-panel"

# Dashboard card
CARD_ELEMENT: Final = "notification-center-card"

# Static files: the built frontend modules are served from here.
STATIC_URL_BASE: Final = f"/{DOMAIN}_static"
# The built-in sounds of the speakers.
SOUNDS_URL_BASE: Final = f"/{DOMAIN}_sounds"
PANEL_FILENAME: Final = "notification-center-panel.js"
CARD_FILENAME: Final = "notification-center-card.js"

# Storage keys owned by the integration. They are deleted when the
# config entry is removed.
STORAGE_KEYS: Final[tuple[str, ...]] = (
    DOMAIN,
    f"{DOMAIN}.runtime",
    f"{DOMAIN}.backup",
    f"{DOMAIN}.devices",
)

# Entity platforms
PLATFORMS: Final = ("calendar", "sensor")

# Unique ids of the entities. A notification's sensor uses the prefix and the
# notification's id.
UNIQUE_ID_NOTIFICATION_PREFIX: Final = "notification-"
UNIQUE_ID_SUMMARY: Final = "summary"
# The diagnostic sensor of a channel uses the prefix and the channel key.
UNIQUE_ID_CHANNEL_PREFIX: Final = "channel-"
UNIQUE_ID_CALENDAR: Final = "calendar"

# What a notification's sensor shows, most important first: with more than
# one card, the first of these that applies is the state.
STATE_ACTIVE: Final = "active"
# Open, but waiting until its Conditions are met (Wait until they are met).
STATE_WAITING: Final = "waiting"
STATE_SNOOZED: Final = "snoozed"
# A scheduled step due today (``upcoming``) or after today (``scheduled``).
STATE_UPCOMING: Final = "upcoming"
STATE_SCHEDULED: Final = "scheduled"
STATE_DONE: Final = "done"
STATE_IDLE: Final = "idle"
STATE_DISABLED: Final = "disabled"
SENSOR_STATES: Final = (
    STATE_ACTIVE,
    STATE_WAITING,
    STATE_SNOOZED,
    STATE_UPCOMING,
    STATE_SCHEDULED,
    STATE_DONE,
    STATE_IDLE,
    STATE_DISABLED,
)

# Ways a card closes.
CLOSED_DONE: Final = "done"
CLOSED_DISMISSED: Final = "dismissed"

# What the engine reports about a card (for the channels).
EVENT_ACTIVE: Final = "active"
EVENT_DONE: Final = "done"
EVENT_SNOOZED: Final = "snoozed"
EVENT_DISMISSED: Final = "dismissed"

# What started or closed a card.
SOURCE_TRIGGER: Final = "trigger"
SOURCE_ENTITY: Final = "entity"
SOURCE_ACTION: Final = "action"
SOURCE_BUTTON: Final = "button"
SOURCE_DONE_WHEN: Final = "done_when"
SOURCE_DISMISS_WHEN: Final = "dismiss_when"
SOURCE_SCHEDULE: Final = "schedule"
# The Expires row of Done when or Dismiss when.
SOURCE_EXPIRES: Final = "expires"
SOURCE_SNOOZE_END: Final = "snooze_end"
SOURCE_SNOOZE_WHEN: Final = "snooze_when"
SOURCE_MUTE_WHEN: Final = "mute_when"
# A button pressed in a push notification (the ``cause`` of status actions).
SOURCE_PUSH: Final = "push"

# Actions
SERVICE_TRIGGER: Final = "trigger"
SERVICE_DONE: Final = "done"
SERVICE_CLEAR: Final = "clear"
SERVICE_SNOOZE: Final = "snooze"
SERVICE_SET_LAST_DONE: Final = "set_last_done"
SERVICE_UNDO: Final = "undo"
# The todo app reads its tasks.
SERVICE_GET_TASKS: Final = "get_tasks"

# Snooze time of "Tomorrow" when the step is not scheduled.
DEFAULT_SNOOZE_TOMORROW_AT: Final = "08:00"
