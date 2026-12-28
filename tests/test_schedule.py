"""Tests for scheduled steps: due times, expiry, upcoming and the calendar."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
import zoneinfo

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.notification_center import schedule as sched

from .common import Center, load

ZONE = "Europe/Budapest"


def _local(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=zoneinfo.ZoneInfo(ZONE))


def _fmt(value: datetime | str | None) -> str:
    if isinstance(value, str):
        value = dt_util.parse_datetime(value)
    assert value is not None
    return dt_util.as_local(value).strftime("%Y-%m-%d %a %H:%M")


@pytest.fixture
async def budapest(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await hass.config.async_set_time_zone(ZONE)
    # A Monday morning.
    freezer.move_to(_local("2026-11-16 09:00"))


async def _move(hass: HomeAssistant, freezer: FrozenDateTimeFactory, when: str) -> None:
    freezer.move_to(_local(when))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


def _scheduled(schedule: dict[str, Any], **extra: Any) -> dict[str, Any]:
    # A test schedule's expires is the Expires row of Dismiss when.
    schedule = dict(schedule)
    if (expires := schedule.pop("expires", None)) is not None:
        extra.setdefault("dismiss_when", {"expires": expires})
    return {
        "message": extra.pop("message", "Do it"),
        "activation": {"type": "schedule", "schedule": schedule},
        # If the conditions are not met: Wait until they are met, or with
        # skip=True Don't activate.
        "conditions": {
            "activate_only_while_met": (skip := extra.pop("skip", False)),
            "hide_while_not_met": not skip,
            "conditions": extra.pop("conditions", []),
        },
        **extra,
    }


WEEKLY_WASTE = {
    "type": "calendar",
    "every": 1,
    "unit": "weeks",
    "weekdays": ["wed"],
    "at": "19:00",
    "expires": {"hours": 14},
}


# -- Due times ----------------------------------------------------------------


def test_rotating_three_weekly_tasks(budapest: None) -> None:
    """Three tasks every 3 weeks from different Sundays take turns."""
    after = _local("2026-11-16 09:00")
    firsts = {}
    for name, starting in (
        ("bedding", "2026-11-01"),
        ("bottles", "2026-11-08"),
        ("bin", "2026-11-15"),
    ):
        schedule = {
            "type": "calendar",
            "every": 3,
            "unit": "weeks",
            "weekdays": ["sat"],
            "at": "10:00",
            "starting": starting,
        }
        first = sched.calendar_after(schedule, 3, after)
        assert first is not None
        second = sched.calendar_after(schedule, 3, first)
        firsts[name] = (_fmt(first), _fmt(second))
    assert firsts == {
        "bedding": ("2026-11-21 Sat 10:00", "2026-12-12 Sat 10:00"),
        "bottles": ("2026-11-28 Sat 10:00", "2026-12-19 Sat 10:00"),
        "bin": ("2026-12-05 Sat 10:00", "2026-12-26 Sat 10:00"),
    }


@pytest.mark.parametrize(
    ("schedule", "expected"),
    [
        (
            {"type": "calendar", "every": 2, "unit": "weeks", "weekdays": ["tue"],
             "at": "19:00", "starting": "2026-11-03"},
            ["2026-11-17 Tue 19:00", "2026-12-01 Tue 19:00"],
        ),
        (
            {"type": "calendar", "every": 1, "unit": "years", "month": 4,
             "day_of_month": 5, "at": "09:00"},
            ["2027-04-05 Mon 09:00", "2028-04-05 Wed 09:00"],
        ),
        (
            {"type": "calendar", "every": 3, "unit": "months", "day_of_month": 1,
             "at": "10:00", "starting": "2026-12-01"},
            ["2026-12-01 Tue 10:00", "2027-03-01 Mon 10:00"],
        ),
        (
            {"type": "calendar", "every": 1, "unit": "months",
             "day_of_month": "last", "at": "20:00"},
            ["2026-11-30 Mon 20:00", "2026-12-31 Thu 20:00"],
        ),
        (
            {"type": "calendar", "every": 1, "unit": "months", "day_of_month": 31,
             "at": "08:00", "starting": "2027-01-31"},
            ["2027-01-31 Sun 08:00", "2027-02-28 Sun 08:00"],
        ),
        (
            {"type": "calendar", "every": 2, "unit": "days", "at": "07:00",
             "starting": "2026-11-15"},
            ["2026-11-17 Tue 07:00", "2026-11-19 Thu 07:00"],
        ),
    ],
)  # fmt: skip
def test_calendar_due_times(
    budapest: None, schedule: dict[str, Any], expected: list[str]
) -> None:
    """Weeks, months, years and days are counted from the starting date."""
    first = sched.calendar_after(
        schedule, schedule["every"], _local("2026-11-16 09:00")
    )
    assert first is not None
    second = sched.calendar_after(schedule, schedule["every"], first)
    assert [_fmt(first), _fmt(second)] == expected


def test_daylight_saving(budapest: None) -> None:
    """A step at 10:00 stays at 10:00 across both daylight saving changes."""
    schedule = {"type": "calendar", "every": 1, "unit": "days", "at": "10:00"}
    when: datetime | None = _local("2026-03-28 12:00")
    days = []
    for _ in range(2):
        assert when is not None
        when = sched.calendar_after(schedule, 1, when)
        assert when is not None
        days.append(dt_util.as_local(when).isoformat())
    assert days == ["2026-03-29T10:00:00+02:00", "2026-03-30T10:00:00+02:00"]
    when = sched.calendar_after(schedule, 1, _local("2026-10-24 12:00"))
    assert when is not None
    assert dt_util.as_local(when).isoformat() == "2026-10-25T10:00:00+01:00"
    # 02:30 does not exist on the spring forward day: it comes an hour later.
    night = {"type": "calendar", "every": 1, "unit": "days", "at": "02:30"}
    when = sched.calendar_after(night, 1, _local("2026-03-28 12:00"))
    assert when is not None
    assert dt_util.as_local(when).isoformat() == "2026-03-29T03:30:00+02:00"


def test_after_last_done(budapest: None) -> None:
    """N days after it was done, at the time; never done: at the next time."""
    schedule = {"type": "after_last_done", "every": 3, "unit": "days", "at": "22:00"}
    now = _local("2026-11-16 09:00")
    assert _fmt(sched.after_last_done_due(schedule, 3, None, None, now)) == (
        "2026-11-16 Mon 22:00"
    )
    done = _local("2026-11-14 23:30")
    due = sched.after_last_done_due(schedule, 3, done, None, now)
    assert _fmt(due) == "2026-11-17 Tue 22:00"
    # Due but not done (expired or dismissed): again the next day.
    assert _fmt(sched.after_last_done_due(schedule, 3, done, due, now)) == (
        "2026-11-18 Wed 22:00"
    )
    no_time = {"type": "after_last_done", "every": 1, "unit": "months"}
    assert _fmt(sched.after_last_done_due(no_time, 1, done, None, now)) == (
        "2026-12-14 Mon 23:30"
    )


# -- The engine ------------------------------------------------------------------


async def test_calendar_step_upcoming_active_dismissed(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """A weekly step is scheduled, upcoming on the day, active, then dismissed."""
    center = await load(hass, config_entry)
    await center.add("Mixed waste", _scheduled(WEEKLY_WASTE))
    assert center.state("sensor.nc_mixed_waste") == "scheduled"
    assert _fmt(center.attrs("sensor.nc_mixed_waste")["next_due"]) == (
        "2026-11-18 Wed 19:00"
    )

    await _move(hass, freezer, "2026-11-18 00:00")
    assert center.state("sensor.nc_mixed_waste") == "upcoming"

    await _move(hass, freezer, "2026-11-18 19:00")
    assert center.state("sensor.nc_mixed_waste") == "active"
    assert center.events[-1][1]["source"] == "schedule"
    assert _fmt(center.attrs("sensor.nc_mixed_waste")["active_since"]) == (
        "2026-11-18 Wed 19:00"
    )
    assert _fmt(center.attrs("sensor.nc_mixed_waste")["next_due"]) == (
        "2026-11-25 Wed 19:00"
    )

    await _move(hass, freezer, "2026-11-19 09:00")
    assert center.state("sensor.nc_mixed_waste") == "scheduled"
    assert center.kinds() == ["active", "dismissed"]
    assert center.events[-1][1]["source"] == "expires"
    assert center.attrs("sensor.nc_mixed_waste")["last_done"] is None


async def test_sensors_count_upcoming_and_scheduled(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """The summary and the Dashboard sensor count Upcoming and Schedule."""
    center = await load(hass, config_entry)
    await center.add("Mixed waste", _scheduled(WEEKLY_WASTE))

    def counts(entity_id: str) -> tuple[int, int]:
        attrs = center.attrs(entity_id)
        return attrs["upcoming"], attrs["scheduled"]

    for entity_id in ("sensor.notification_center", "sensor.nc_channel_dashboard"):
        assert counts(entity_id) == (0, 1)

    await _move(hass, freezer, "2026-11-18 00:00")
    for entity_id in ("sensor.notification_center", "sensor.nc_channel_dashboard"):
        assert counts(entity_id) == (1, 0)

    # Active: counted by its card, not as due.
    await _move(hass, freezer, "2026-11-18 19:00")
    assert counts("sensor.notification_center") == (0, 0)

    # Snoozed until a time today, then until tomorrow.
    engine = center.engine
    card = next(card for card in engine.cards.values() if card.is_open)
    engine.snooze(card, dt_util.utcnow() + timedelta(hours=1), "button")
    await hass.async_block_till_done()
    assert counts("sensor.notification_center") == (1, 0)
    assert counts("sensor.nc_channel_dashboard") == (1, 0)
    engine.snooze(card, engine.snooze_tomorrow(card), "button")
    await hass.async_block_till_done()
    assert counts("sensor.notification_center") == (0, 1)
    assert counts("sensor.nc_channel_dashboard") == (0, 1)


async def test_scheduled_card_waits_for_conditions(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """A due card is hidden while the Start conditions are not true."""
    center = await load(hass, config_entry)
    await center.set("sensor.rain_today", "10")
    await center.add(
        "Watering",
        _scheduled(
            {"type": "calendar", "every": 1, "unit": "days", "at": "22:00"},
            conditions=[
                {"condition": "numeric_state", "entity_id": "sensor.rain_today",
                 "below": 5}
            ],
        ),
    )  # fmt: skip
    await _move(hass, freezer, "2026-11-16 22:00")
    assert center.state("sensor.nc_watering") == "waiting"
    await center.set("sensor.rain_today", "1")
    assert center.state("sensor.nc_watering") == "active"


async def test_scheduled_step_skips_when_conditions_are_not_met(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """Don't activate: an occurrence whose Conditions are not met is skipped."""
    center = await load(hass, config_entry)
    await center.set("sensor.rain_today", "10")
    dry = [{"condition": "numeric_state", "entity_id": "sensor.rain_today", "below": 5}]
    nid = await center.add(
        "Watering",
        _scheduled(
            {"type": "calendar", "every": 1, "unit": "days", "at": "22:00"},
            conditions=dry,
            skip=True,
        ),
    )
    # Not met now: still under Upcoming (an entity state decides only when
    # it is due), marked as not met now for the Details.
    assert [item["met_now"] for item in center.engine.upcoming(nid)] == [False]
    await _move(hass, freezer, "2026-11-16 22:00")
    assert center.state("sensor.nc_watering") == "scheduled"
    assert center.kinds() == []
    # Met at the next due time: it activates, and stays when no longer met.
    await center.set("sensor.rain_today", "1")
    assert _fmt(center.attrs("sensor.nc_watering")["next_due"]) == (
        "2026-11-17 Tue 22:00"
    )
    await _move(hass, freezer, "2026-11-17 22:00")
    assert center.state("sensor.nc_watering") == "active"
    await center.set("sensor.rain_today", "10")
    assert center.state("sensor.nc_watering") == "active"


async def test_after_last_done_not_met_tries_the_next_day(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """An after-last-done occurrence not met is tried again the next day."""
    center = await load(hass, config_entry)
    await center.set("input_boolean.cleaning", "off")
    await center.add(
        "Vacuum",
        _scheduled(
            {"type": "after_last_done", "every": 2, "unit": "days", "at": "10:00"},
            conditions=[
                {"condition": "state", "entity_id": "input_boolean.cleaning",
                 "state": "off"}
            ],
            skip=True,
        ),
    )  # fmt: skip
    assert _fmt(center.attrs("sensor.nc_vacuum")["next_due"]) == (
        "2026-11-18 Wed 10:00"
    )
    # The robot is cleaning at the due time: not activated, due again the
    # next day at its time (not a full interval later).
    await center.set("input_boolean.cleaning", "on")
    await _move(hass, freezer, "2026-11-18 10:00")
    assert center.state("sensor.nc_vacuum") == "scheduled"
    assert center.kinds() == []
    await center.set("input_boolean.cleaning", "off")
    assert _fmt(center.attrs("sensor.nc_vacuum")["next_due"]) == (
        "2026-11-19 Thu 10:00"
    )
    # Not opened again on a restart.
    assert await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    center = Center(hass, config_entry)
    assert center.kinds() == []
    assert _fmt(center.attrs("sensor.nc_vacuum")["next_due"]) == (
        "2026-11-19 Thu 10:00"
    )
    await _move(hass, freezer, "2026-11-19 10:00")
    assert center.state("sensor.nc_vacuum") == "active"


async def test_after_last_donestep(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """Done moves the next due time; N can come from an entity."""
    center = await load(hass, config_entry)
    await center.set("input_number.interval", "3")
    await center.add(
        "Watering",
        _scheduled(
            {"type": "after_last_done", "every": "input_number.interval",
             "unit": "days", "at": "22:00", "expires": {"hours": 6}},
        ),
    )  # fmt: skip
    # Never done: counted from when the notification was made.
    assert _fmt(center.attrs("sensor.nc_watering")["next_due"]) == (
        "2026-11-19 Thu 22:00"
    )
    await center.call(
        "set_last_done",
        "sensor.nc_watering",
        datetime=_local("2026-11-13 21:00").isoformat(),
    )
    assert _fmt(center.attrs("sensor.nc_watering")["next_due"]) == (
        "2026-11-16 Mon 22:00"
    )
    assert center.state("sensor.nc_watering") == "upcoming"

    await _move(hass, freezer, "2026-11-16 22:00")
    assert center.state("sensor.nc_watering") == "active"
    await center.call("done", "sensor.nc_watering")
    assert _fmt(center.attrs("sensor.nc_watering")["next_due"]) == (
        "2026-11-19 Thu 22:00"
    )

    await center.set("input_number.interval", "5")
    assert _fmt(center.attrs("sensor.nc_watering")["next_due"]) == (
        "2026-11-21 Sat 22:00"
    )
    await center.set("input_number.interval", "0")
    assert center.attrs("sensor.nc_watering")["next_due"] is None
    await center.set("input_number.interval", "1")

    # Not done: it is dismissed, and it is due again the next evening.
    await _move(hass, freezer, "2026-11-17 22:00")
    assert center.state("sensor.nc_watering") == "active"
    await _move(hass, freezer, "2026-11-18 04:00")
    assert center.events[-1][0] == "dismissed"
    assert _fmt(center.attrs("sensor.nc_watering")["next_due"]) == (
        "2026-11-18 Wed 22:00"
    )


async def test_missed_while_stopped(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """An occurrence that fell while stopped shows after the start."""
    center = await load(hass, config_entry)
    await center.add("Mixed waste", _scheduled(WEEKLY_WASTE))
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    freezer.move_to(_local("2026-11-18 20:00"))
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    center = Center(hass, config_entry)
    assert center.state("sensor.nc_mixed_waste") == "active"
    assert _fmt(center.attrs("sensor.nc_mixed_waste")["active_since"]) == (
        "2026-11-18 Wed 19:00"
    )

    # Restarting again does not open it a second time.
    await center.call("done", "sensor.nc_mixed_waste")
    assert await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    # Done today comes before the next occurrence (scheduled).
    assert Center(hass, config_entry).state("sensor.nc_mixed_waste") == "done"

    # An occurrence already dismissed by Expires while stopped does not show.
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    freezer.move_to(_local("2026-11-26 10:00"))
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert Center(hass, config_entry).state("sensor.nc_mixed_waste") == "scheduled"


async def test_expiry_survives_a_restart(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """A snoozed scheduled card still closes at its Expires after a restart."""
    center = await load(hass, config_entry)
    await center.add("Mixed waste", _scheduled(WEEKLY_WASTE))
    await _move(hass, freezer, "2026-11-18 19:00")
    await center.call("snooze", "sensor.nc_mixed_waste")
    until = center.attrs("sensor.nc_mixed_waste")["snoozed_until"]
    # Tomorrow at the time it appeared today.
    assert _fmt(until) == "2026-11-19 Thu 19:00"

    assert await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    center = Center(hass, config_entry)
    await _move(hass, freezer, "2026-11-19 09:00")
    assert center.state("sensor.nc_mixed_waste") == "scheduled"
    assert center.kinds() == ["dismissed"]


async def test_calendar_entity(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    budapest: None,
) -> None:
    """The calendar lists the occurrences as all-day events on the due day."""
    center = await load(hass, config_entry)
    await center.add("Mixed waste", _scheduled(WEEKLY_WASTE, message="Put it out"))
    await center.add(
        "Filter",
        _scheduled({"type": "after_last_done", "every": 1, "unit": "months"}),
    )
    state = hass.states.get("calendar.notification_center")
    assert state is not None
    # The state never changes, so the calendar stays out of the Activity log.
    assert state.state == "off"

    result = await hass.services.async_call(
        "calendar",
        "get_events",
        {
            "entity_id": "calendar.notification_center",
            "start_date_time": _local("2026-11-16 00:00").isoformat(),
            "end_date_time": _local("2026-12-01 00:00").isoformat(),
        },
        blocking=True,
        return_response=True,
    )
    assert result is not None
    response: Any = result
    events: list[dict[str, Any]] = response["calendar.notification_center"]["events"]
    waste = [event for event in events if event["summary"] == "Mixed waste"]
    assert [event["start"] for event in waste] == ["2026-11-18", "2026-11-25"]
    assert waste[0]["end"] == "2026-11-19"
    assert waste[0]["description"] == "Put it out"
    filters = [event for event in events if event["summary"] == "Filter"]
    # Never done: a month after it was made.
    assert [event["start"] for event in filters] == []


async def test_example_config_runs_for_a_week(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The example notifications run hour by hour for a week without errors."""
    center = await load(hass, config_entry)
    text = (Path(__file__).parent / "fixtures" / "example_config.yaml").read_text()
    await center.manager.async_import_yaml(text)
    await hass.async_block_till_done()
    seen: set[str] = set()
    for _ in range(8 * 24):
        freezer.tick(timedelta(hours=1))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
        seen |= {
            state.entity_id
            for state in hass.states.async_all("sensor")
            if state.entity_id.startswith("sensor.nc_") and state.state == "active"
        }
    assert {"sensor.nc_mixed_waste", "sensor.nc_recycling"} <= seen
    assert not [
        record
        for record in caplog.records
        if record.levelname in ("ERROR", "CRITICAL")
        and record.name.startswith("custom_components")
    ]


async def test_done_early(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """Done early skips a calendar occurrence and restarts an interval."""
    center = await load(hass, config_entry)
    waste = await center.add("Mixed waste", _scheduled(WEEKLY_WASTE))
    watering = await center.add(
        "Watering",
        _scheduled(
            {"type": "after_last_done", "every": 3, "unit": "days", "at": "22:00"}
        ),
    )
    step_id = center.engine.step_id_of(waste, 1)
    snapshot = center.engine.snapshot()["notifications"][waste]
    assert [_fmt(item["due"]) for item in snapshot["upcoming"]] == [
        "2026-11-18 Wed 19:00"
    ]

    center.engine.done_early(waste, step_id)
    await hass.async_block_till_done()
    # It counts as done today, like a card done on the day.
    assert center.state("sensor.nc_mixed_waste") == "done"
    assert center.kinds()[-1] == "done"
    done = center.engine.cards_of(waste)[0]
    assert done.status == "done"
    assert done.message == "Do it"
    assert _fmt(center.attrs("sensor.nc_mixed_waste")["next_due"]) == (
        "2026-11-25 Wed 19:00"
    )
    assert center.attrs("sensor.nc_mixed_waste")["last_done"] is not None
    await _move(hass, freezer, "2026-11-18 19:00")
    assert center.state("sensor.nc_mixed_waste") != "active"
    await _move(hass, freezer, "2026-11-25 19:00")
    assert center.state("sensor.nc_mixed_waste") == "active"

    # After last done: counted from the early done.
    freezer.move_to(_local("2026-11-26 09:00"))
    watering_step = center.engine.step_id_of(watering, 1)
    with pytest.raises(ServiceValidationError):
        # Its card from last night is still open.
        center.engine.done_early(watering, watering_step)
    await center.call("done", "sensor.nc_watering")
    center.engine.done_early(watering, watering_step)
    await hass.async_block_till_done()
    assert _fmt(center.attrs("sensor.nc_watering")["next_due"]) == (
        "2026-11-29 Sun 22:00"
    )


async def test_dismiss_early_calendar(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """Dismiss early skips a calendar occurrence without marking it done."""
    center = await load(hass, config_entry)
    waste = await center.add("Mixed waste", _scheduled(WEEKLY_WASTE))
    step_id = center.engine.step_id_of(waste, 1)
    center.engine.dismiss_early(waste, step_id)
    await hass.async_block_till_done()
    assert center.state("sensor.nc_mixed_waste") == "scheduled"
    assert center.attrs("sensor.nc_mixed_waste")["last_done"] is None
    assert _fmt(center.attrs("sensor.nc_mixed_waste")["next_due"]) == (
        "2026-11-25 Wed 19:00"
    )
    await _move(hass, freezer, "2026-11-18 19:00")
    assert center.state("sensor.nc_mixed_waste") != "active"
    await _move(hass, freezer, "2026-11-25 19:00")
    assert center.state("sensor.nc_mixed_waste") == "active"


async def test_dismiss_early_after_last_done(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """Dismiss early moves the next due one interval on from the original due."""
    center = await load(hass, config_entry)
    watering = await center.add(
        "Watering",
        _scheduled(
            {"type": "after_last_done", "every": 3, "unit": "days", "at": "22:00"}
        ),
    )
    step_id = center.engine.step_id_of(watering, 1)
    due = center.attrs("sensor.nc_watering")["next_due"]
    last_done = center.attrs("sensor.nc_watering")["last_done"]
    original = _local(_fmt(due)[:10] + " 22:00")
    freezer.move_to(original - timedelta(days=2))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    center.engine.dismiss_early(watering, step_id)
    await hass.async_block_till_done()
    attrs = center.attrs("sensor.nc_watering")
    assert attrs["last_done"] == last_done
    expected = _fmt(original + timedelta(days=3))
    assert _fmt(attrs["next_due"]) == expected

    # A restart keeps it.
    assert await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    center = Center(hass, config_entry)
    assert _fmt(center.attrs("sensor.nc_watering")["next_due"]) == expected

    # A later Done counts from its own time.
    center.engine.done_early(watering, step_id)
    await hass.async_block_till_done()
    assert _fmt(center.attrs("sensor.nc_watering")["next_due"]) == _fmt(
        _local(_fmt(dt_util.utcnow())[:10] + " 22:00") + timedelta(days=3)
    )


async def test_done_and_clear_services_on_a_scheduled_step(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """With nothing open, done and clear work like the Upcoming buttons."""
    center = await load(hass, config_entry)
    waste = await center.add("Mixed waste", _scheduled(WEEKLY_WASTE))
    await center.call("done", "sensor.nc_mixed_waste")
    assert center.state("sensor.nc_mixed_waste") == "done"
    assert _fmt(center.attrs("sensor.nc_mixed_waste")["next_due"]) == (
        "2026-11-25 Wed 19:00"
    )
    await _move(hass, freezer, "2026-11-24 12:00")
    await center.call("clear", "sensor.nc_mixed_waste")
    assert _fmt(center.attrs("sensor.nc_mixed_waste")["next_due"]) == (
        "2026-12-02 Wed 19:00"
    )
    await _move(hass, freezer, "2026-11-25 19:00")
    assert center.state("sensor.nc_mixed_waste") != "active"
    # An open notification is closed as before.
    await _move(hass, freezer, "2026-12-02 19:00")
    assert center.state("sensor.nc_mixed_waste") == "active"
    await center.call("clear", "sensor.nc_mixed_waste")
    assert center.state("sensor.nc_mixed_waste") == "scheduled"
    assert center.engine.has_schedule(waste, center.engine.step_id_of(waste, 1))


async def test_switched_on_again_reopens_a_due_card(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """Off forgets the cards; on again brings back what is still due."""
    center = await load(hass, config_entry)
    nid = await center.add("Mixed waste", _scheduled(WEEKLY_WASTE))
    await _move(hass, freezer, "2026-11-18 19:00")
    assert center.state("sensor.nc_mixed_waste") == "active"

    await center.manager.async_set_enabled(nid, False)
    await hass.async_block_till_done()
    assert center.engine.cards_of(nid) == []
    await _move(hass, freezer, "2026-11-18 20:00")
    await center.manager.async_set_enabled(nid, True)
    await hass.async_block_till_done()
    assert center.state("sensor.nc_mixed_waste") == "active"
    assert _fmt(center.attrs("sensor.nc_mixed_waste")["active_since"]) == (
        "2026-11-18 Wed 19:00"
    )

    # Done, it does not come back.
    await center.call("done", "sensor.nc_mixed_waste")
    await center.manager.async_set_enabled(nid, False)
    await hass.async_block_till_done()
    await center.manager.async_set_enabled(nid, True)
    await hass.async_block_till_done()
    assert center.state("sensor.nc_mixed_waste") != "active"


async def test_snooze_wins_over_a_new_occurrence(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """A new occurrence of a snoozed card keeps the snooze and the expiry."""
    center = await load(hass, config_entry)
    nid = await center.add(
        "Plants",
        _scheduled(
            {"type": "calendar", "every": 1, "unit": "days", "at": "10:00"},
            dismiss_when={"expires": {"days": 3}},
        ),
    )
    await _move(hass, freezer, "2026-11-16 10:00")
    assert center.state("sensor.nc_plants") == "active"
    expires_at = center.engine.cards_of(nid)[0].expires_at
    await center.call("snooze", "sensor.nc_plants", duration={"days": 2})
    await _move(hass, freezer, "2026-11-17 10:00")
    assert center.state("sensor.nc_plants") == "snoozed"
    card = center.engine.cards_of(nid)[0]
    assert card.expires_at == expires_at
    await _move(hass, freezer, "2026-11-18 10:01")
    assert center.state("sensor.nc_plants") == "active"


async def test_upcoming_leaves_out_steps_whose_own_conditions_are_not_met(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """A scheduled step shows under Upcoming only while its Conditions are met.

    Conditions that change with time are checked when the step is due.
    """
    center = await load(hass, config_entry)
    hass.states.async_set("input_boolean.bins", "off")
    bring_back = {**WEEKLY_WASTE, "weekdays": ["thu"], "at": "07:00"}
    bin_id = await center.add(
        "Bin",
        _scheduled(WEEKLY_WASTE, message="Put out the bin"),
        _scheduled(
            bring_back,
            message="Bring back the bin",
            conditions=[
                {
                    "condition": "notification_center.notification_state",
                    "notification": "bin",
                    "step": 1,
                    "state": "done",
                    "within": {"hours": 24},
                },
                {
                    "condition": "state",
                    "entity_id": "input_boolean.bins",
                    "state": "on",
                },
                {"condition": "time", "after": "23:00:00"},
            ],
        ),
        id="bin",
    )
    put_out = center.engine.step_id_of(bin_id, 1)
    bring = center.engine.step_id_of(bin_id, 2)

    def upcoming() -> list[str]:
        items = center.engine.snapshot()["notifications"][bin_id]["upcoming"]
        return [item["step_id"] for item in items]

    assert upcoming() == [put_out]
    hass.states.async_set("input_boolean.bins", "on")
    await hass.async_block_till_done()
    # Put out the bin is not done yet.
    assert upcoming() == [put_out]

    await _move(hass, freezer, "2026-11-18 19:00")
    await center.call("done", "sensor.nc_bin")
    # The time condition (after 23:00) does not count before it is due.
    assert upcoming() == [put_out, bring]
    assert _fmt(center.attrs("sensor.nc_bin")["next_due"]) == "2026-11-19 Thu 07:00"

    # An entity state decides only when it is due: the step stays.
    hass.states.async_set("input_boolean.bins", "off")
    await hass.async_block_till_done()
    assert upcoming() == [put_out, bring]
    assert _fmt(center.attrs("sensor.nc_bin")["next_due"]) == "2026-11-19 Thu 07:00"


async def test_upcoming_checks_within_for_the_due_time(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """A Notification state's Within is checked for when the step is due."""
    center = await load(hass, config_entry)
    bring_back = {**WEEKLY_WASTE, "weekdays": ["thu"], "at": "07:00"}
    bin_id = await center.add(
        "Bin",
        _scheduled(WEEKLY_WASTE, message="Put out the bin"),
        _scheduled(
            bring_back,
            message="Bring back the bin",
            conditions=[
                {
                    "condition": "notification_center.notification_state",
                    "notification": "bin",
                    "step": 1,
                    "state": "done",
                    "within": {"hours": 6},
                }
            ],
        ),
        id="bin",
    )
    put_out = center.engine.step_id_of(bin_id, 1)
    bring = center.engine.step_id_of(bin_id, 2)

    def upcoming() -> list[str]:
        items = center.engine.snapshot()["notifications"][bin_id]["upcoming"]
        return [item["step_id"] for item in items]

    await _move(hass, freezer, "2026-11-18 19:00")
    await center.call("done", "sensor.nc_bin")
    # Done within 6 hours now, but not any more at 7:00 tomorrow.
    assert upcoming() == [put_out]

    # Done at 2:00: within 6 hours of 7:00.
    await _move(hass, freezer, "2026-11-25 19:00")
    await _move(hass, freezer, "2026-11-26 02:00")
    await center.call("done", "sensor.nc_bin")
    assert bring in upcoming()


async def test_snooze_early(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """Snooze before it is due moves the occurrence, counted from its due time."""
    center = await load(hass, config_entry)
    calls = async_mock_service(hass, "test", "ring")
    buttons = [
        {
            "type": "snooze",
            "id": "snooze",
            "enabled": True,
            "snooze": ["3h", "tomorrow"],
        },
        {"type": "mute", "id": "mute", "enabled": True},
        {
            "type": "custom",
            "id": "out",
            "label": "Taken out",
            "actions": {
                "notification_state": {"type": "done"},
                "ha_actions": [
                    {"action": "test.ring", "data": {"who": "{{ notification.name }}"}}
                ],
            },
        },
    ]
    waste = await center.add("Mixed waste", _scheduled(WEEKLY_WASTE, buttons=buttons))
    step_id = center.engine.step_id_of(waste, 1)
    sensor = "sensor.nc_mixed_waste"
    await center.engine.async_press_early(waste, step_id, "snooze", "3h")
    await hass.async_block_till_done()
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-11-18 Wed 22:00"
    # Snoozed again: from the time it now comes.
    await center.engine.async_press_early(waste, step_id, "snooze", "tomorrow")
    await hass.async_block_till_done()
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-11-19 Thu 22:00"

    # A restart keeps it.
    assert await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    center = Center(hass, config_entry)
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-11-19 Thu 22:00"

    # Mute does nothing before it is due.
    await center.engine.async_press_early(waste, step_id, "mute")
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-11-19 Thu 22:00"

    await _move(hass, freezer, "2026-11-18 19:00")
    assert center.state(sensor) != "active"
    await _move(hass, freezer, "2026-11-19 22:00")
    assert center.state(sensor) == "active"
    assert _fmt(center.engine.cards_of(waste)[0].since) == "2026-11-19 Thu 22:00"
    await center.call("done", sensor)
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-11-25 Wed 19:00"

    # A custom button: its actions, then its state (done early).
    await center.engine.async_press_early(waste, step_id, "out")
    await hass.async_block_till_done()
    assert calls[-1].data == {"who": "Mixed waste"}
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-12-02 Wed 19:00"


async def test_dismiss_early_ends_a_snooze_early(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """Dismissed after a snooze before it was due, the occurrence is skipped."""
    center = await load(hass, config_entry)
    buttons = [{"type": "snooze", "id": "snooze", "enabled": True, "snooze": ["3h"]}]
    waste = await center.add("Mixed waste", _scheduled(WEEKLY_WASTE, buttons=buttons))
    step_id = center.engine.step_id_of(waste, 1)
    await center.engine.async_press_early(waste, step_id, "snooze", "3h")
    center.engine.dismiss_early(waste, step_id)
    await hass.async_block_till_done()
    sensor = "sensor.nc_mixed_waste"
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-11-25 Wed 19:00"
    # Undo brings the snoozed occurrence back at its new time.
    center.engine.undo_early(waste, step_id)
    await hass.async_block_till_done()
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-11-18 Wed 22:00"
    center.engine.dismiss_early(waste, step_id)
    await hass.async_block_till_done()
    await _move(hass, freezer, "2026-11-18 22:00")
    assert center.state(sensor) != "active"


async def test_undo_early(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """Undo brings back an occurrence closed early, until it comes."""
    center = await load(hass, config_entry)
    waste = await center.add("Mixed waste", _scheduled(WEEKLY_WASTE))
    step_id = center.engine.step_id_of(waste, 1)
    engine = center.engine

    engine.dismiss_early(waste, step_id)
    await hass.async_block_till_done()
    early = engine.snapshot()["notifications"][waste]["early"]
    assert _fmt(early[step_id]["due"]) == "2026-11-18 Wed 19:00"
    assert early[step_id]["reason"] == "dismissed"
    engine.undo_early(waste, step_id)
    await hass.async_block_till_done()
    assert _fmt(center.attrs("sensor.nc_mixed_waste")["next_due"]) == (
        "2026-11-18 Wed 19:00"
    )
    assert engine.snapshot()["notifications"][waste]["early"] == {}
    assert "skipped" not in engine.history[waste][step_id]
    assert not engine.cards_of(waste)
    with pytest.raises(ServiceValidationError):
        engine.undo_early(waste, step_id)

    # Done early, undone from its card: not done any more.
    engine.done_early(waste, step_id)
    await hass.async_block_till_done()
    assert center.state("sensor.nc_mixed_waste") == "done"
    engine.undo(waste, step_id, None)
    await hass.async_block_till_done()
    assert center.state("sensor.nc_mixed_waste") == "scheduled"
    assert center.attrs("sensor.nc_mixed_waste")["last_done"] is None
    assert _fmt(center.attrs("sensor.nc_mixed_waste")["next_due"]) == (
        "2026-11-18 Wed 19:00"
    )

    # A skip from before these records: only the skip is taken back.
    engine.dismiss_early(waste, step_id)
    await hass.async_block_till_done()
    engine.early.clear()
    early = engine.snapshot()["notifications"][waste]["early"]
    assert _fmt(early[step_id]["due"]) == "2026-11-18 Wed 19:00"
    engine.undo_early(waste, step_id)
    await hass.async_block_till_done()
    assert "skipped" not in engine.history[waste][step_id]
    assert _fmt(center.attrs("sensor.nc_mixed_waste")["next_due"]) == (
        "2026-11-18 Wed 19:00"
    )

    # Kept over a restart, and gone once the occurrence has come.
    engine.dismiss_early(waste, step_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    center = Center(hass, config_entry)
    assert step_id in center.engine.snapshot()["notifications"][waste]["early"]
    await _move(hass, freezer, "2026-11-18 19:00")
    assert center.engine.snapshot()["notifications"][waste]["early"] == {}
    with pytest.raises(ServiceValidationError):
        center.engine.undo_early(waste, step_id)


async def test_calendar_follows_the_schedule(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """The calendar leaves out a skipped occurrence and moves a postponed one."""
    center = await load(hass, config_entry)
    waste = await center.add("Mixed waste", _scheduled(WEEKLY_WASTE))
    step_id = center.engine.step_id_of(waste, 1)
    start, end = _local("2026-11-16 00:00"), _local("2026-12-03 00:00")

    def days() -> list[str]:
        return [
            _fmt(event["start"])
            for event in center.engine.calendar_events(start, end)
            if event["notification_id"] == waste
        ]

    assert days() == [
        "2026-11-18 Wed 19:00",
        "2026-11-25 Wed 19:00",
        "2026-12-02 Wed 19:00",
    ]
    center.engine.dismiss_early(waste, step_id)
    await hass.async_block_till_done()
    assert days() == ["2026-11-25 Wed 19:00", "2026-12-02 Wed 19:00"]

    # Undone, then snoozed before it is due: shown at the time it comes.
    center.engine.undo_early(waste, step_id)
    await hass.async_block_till_done()
    step = center.engine.runners[waste].steps[step_id]
    assert step.schedule is not None
    step.schedule.postpone(_local("2026-11-20 08:00"))
    await hass.async_block_till_done()
    assert days() == [
        "2026-11-20 Fri 08:00",
        "2026-11-25 Wed 19:00",
        "2026-12-02 Wed 19:00",
    ]


async def test_scheduled_step_closes_when_conditions_no_longer_met(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """Don't activate + no longer true: opening the window closes it as done."""
    center = await load(hass, config_entry)
    await center.set("binary_sensor.window", "off")
    closed = [
        {"condition": "state", "entity_id": "binary_sensor.window", "state": "off"}
    ]
    await center.add(
        "Ventilate",
        _scheduled(
            {"type": "calendar", "every": 1, "unit": "days", "at": "08:00"},
            conditions=closed,
            skip=True,
            done_when={"activation_conditions_no_longer_true": True},
        ),
    )
    await _move(hass, freezer, "2026-11-17 08:00")
    assert center.state("sensor.nc_ventilate") == "active"
    await center.set("binary_sensor.window", "on")
    assert center.kinds()[-1] == "done"
    assert center.attrs("sensor.nc_ventilate")["last_done"] is not None


async def test_waiting_card_and_conditions_met_now(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """Wait: an unmet entity state keeps the step on the Schedule, then waits."""
    center = await load(hass, config_entry)
    await center.set("switch.watering", "on")
    idle = [{"condition": "state", "entity_id": "switch.watering", "state": "off"}]
    nid = await center.add(
        "Watering",
        _scheduled(
            {"type": "calendar", "every": 1, "unit": "days", "at": "22:00"},
            conditions=idle,
        ),
    )
    assert center.engine.upcoming(nid)[0]["met_now"] is False
    assert center.state("sensor.nc_watering") == "upcoming"
    await center.set("switch.watering", "off")
    assert center.engine.upcoming(nid)[0]["met_now"] is True
    await center.set("switch.watering", "on")
    await _move(hass, freezer, "2026-11-16 22:00")
    assert center.state("sensor.nc_watering") == "waiting"
    # Waiting comes before upcoming and scheduled.
    assert center.engine.top_card(nid) is not None
    await center.set("switch.watering", "off")
    assert center.state("sensor.nc_watering") == "active"


async def test_dismiss_notification_keeps_the_schedule(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
    hass_ws_client: Any,
) -> None:
    """Dismiss notifications closes the open steps; a scheduled one keeps its date."""
    center = await load(hass, config_entry)
    waste = await center.add(
        "Mixed waste", _scheduled(WEEKLY_WASTE), {"message": "Bring it back"}
    )
    await center.call("trigger", "sensor.nc_mixed_waste", step=2)
    assert center.state("sensor.nc_mixed_waste") == "active"
    ws = await hass_ws_client(hass)
    await ws.send_json_auto_id(
        {"type": "notification_center/notification/dismiss", "notification_id": waste}
    )
    response = await ws.receive_json()
    assert response["success"], response
    assert response["result"] == {"closed": 1}
    await hass.async_block_till_done()
    assert center.state("sensor.nc_mixed_waste") == "scheduled"
    assert _fmt(center.attrs("sensor.nc_mixed_waste")["next_due"]) == (
        "2026-11-18 Wed 19:00"
    )


async def test_dismiss_one_step(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    hass_ws_client: Any,
) -> None:
    """Dismiss notifications of one step leaves the other steps open."""
    center = await load(hass, config_entry)
    nid = await center.add("Bins", {"message": "Put out"}, {"message": "Bring back"})
    await center.call("trigger", "sensor.nc_bins", step=1)
    await center.call("trigger", "sensor.nc_bins", step=2)
    first = center.engine.step_id_of(nid, 1)
    ws = await hass_ws_client(hass)
    await ws.send_json_auto_id(
        {
            "type": "notification_center/notification/dismiss",
            "notification_id": nid,
            "step_id": first,
        }
    )
    response = await ws.receive_json()
    assert response["success"], response
    assert response["result"] == {"closed": 1}
    await hass.async_block_till_done()
    assert not center.engine.select(nid, first, None)
    assert center.engine.select(nid, center.engine.step_id_of(nid, 2), None)


async def test_done_and_clear_with_due(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """A repeated Done or Dismiss with its due fails instead of closing the next one."""
    center = await load(hass, config_entry)
    await center.add("Mixed waste", _scheduled(WEEKLY_WASTE))
    sensor = "sensor.nc_mixed_waste"

    # Early Done with the next occurrence works.
    await center.call("done", sensor, due="2026-11-18")
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-11-25 Wed 19:00"
    # The same call again (a retry): nothing changes.
    with pytest.raises(ServiceValidationError):
        await center.call("done", sensor, due="2026-11-18")
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-11-25 Wed 19:00"
    # A time on that day counts as that day.
    with pytest.raises(ServiceValidationError):
        await center.call("clear", sensor, due="2026-11-18T19:00:00")
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-11-25 Wed 19:00"

    # An open notification: its own occurrence closes it, once.
    await _move(hass, freezer, "2026-11-25 19:00")
    assert center.state(sensor) == "active"
    with pytest.raises(ServiceValidationError):
        await center.call("clear", sensor, due="2026-12-02")
    assert center.state(sensor) == "active"
    await center.call("clear", sensor, due="2026-11-25")
    assert center.state(sensor) != "active"
    with pytest.raises(ServiceValidationError):
        await center.call("clear", sensor, due="2026-11-25")
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-12-02 Wed 19:00"

    # Without due: as before, the next occurrence is skipped.
    await center.call("clear", sensor)
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-12-09 Wed 19:00"


async def test_due_after_last_done_and_only_open(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """After last done: a late Done with a past due changes nothing; only_open."""
    center = await load(hass, config_entry)
    await center.add(
        "Watering",
        _scheduled(
            {"type": "after_last_done", "every": 3, "unit": "days", "at": "22:00"}
        ),
    )
    await center.add("Plain", {"message": "Do it"})
    sensor = "sensor.nc_watering"
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-11-19 Thu 22:00"
    await _move(hass, freezer, "2026-11-19 22:00")
    await center.call("done", sensor, due="2026-11-19")
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-11-22 Sun 22:00"
    last_done = center.attrs(sensor)["last_done"]
    # Sent again the next morning: the last done stays.
    await _move(hass, freezer, "2026-11-20 08:00")
    with pytest.raises(ServiceValidationError):
        await center.call("done", sensor, due="2026-11-19")
    assert center.attrs(sensor)["last_done"] == last_done
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-11-22 Sun 22:00"

    # only_open: nothing is open, so it fails and nothing moves.
    with pytest.raises(ServiceValidationError):
        await center.call("done", sensor, only_open=True)
    assert center.attrs(sensor)["last_done"] == last_done
    with pytest.raises(ServiceValidationError):
        await center.call("done", "sensor.nc_plain", only_open=True)
    assert center.attrs("sensor.nc_plain")["last_done"] is None
    # A step without a schedule has no due.
    with pytest.raises(ServiceValidationError):
        await center.call("done", "sensor.nc_plain", due="2026-11-20")


async def test_snooze_action_before_due(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """The snooze action moves a scheduled step that is not due yet."""
    center = await load(hass, config_entry)
    await center.add("Mixed waste", _scheduled(WEEKLY_WASTE))
    sensor = "sensor.nc_mixed_waste"
    # A duration counts from when it is due.
    await center.call("snooze", sensor, duration={"hours": 3}, due="2026-11-18")
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-11-18 Wed 22:00"
    # Snoozed again: it keeps the occurrence it was first due at.
    await center.call("snooze", sensor, until="2026-11-20 10:00:00", due="2026-11-18")
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-11-20 Fri 10:00"
    with pytest.raises(ServiceValidationError):
        await center.call("snooze", sensor, duration={"hours": 1}, due="2026-11-20")
    # Without a time: the next day at the same time.
    await center.call("snooze", sensor)
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-11-21 Sat 10:00"
    with pytest.raises(ServiceValidationError):
        await center.call("snooze", sensor, only_open=True)

    await _move(hass, freezer, "2026-11-18 19:00")
    assert center.state(sensor) != "active"
    await _move(hass, freezer, "2026-11-21 10:00")
    assert center.state(sensor) == "active"


async def test_undo_action(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    budapest: None,
) -> None:
    """The undo action takes back an early Done and a Done of today, once."""
    center = await load(hass, config_entry)
    await center.add("Mixed waste", _scheduled(WEEKLY_WASTE))
    sensor = "sensor.nc_mixed_waste"

    # Done early, then undone: the occurrence is back on the Schedule.
    await center.call("done", sensor, due="2026-11-18")
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-11-25 Wed 19:00"
    with pytest.raises(ServiceValidationError):
        await center.call("undo", sensor, due="2026-11-25")
    await center.call("undo", sensor, due="2026-11-18")
    assert _fmt(center.attrs(sensor)["next_due"]) == "2026-11-18 Wed 19:00"
    assert center.attrs(sensor)["last_done"] is None
    with pytest.raises(ServiceValidationError):
        await center.call("undo", sensor)

    # Done while open, then undone the same day: open again.
    await _move(hass, freezer, "2026-11-18 19:00")
    await center.call("done", sensor, due="2026-11-18")
    assert center.state(sensor) == "done"
    with pytest.raises(ServiceValidationError):
        await center.call("undo", sensor, due="2026-11-25")
    await center.call("undo", sensor, due="2026-11-18")
    assert center.state(sensor) == "active"
    # Open: nothing to undo.
    with pytest.raises(ServiceValidationError):
        await center.call("undo", sensor)

    # The next day it can no longer be undone.
    await center.call("done", sensor)
    await _move(hass, freezer, "2026-11-19 08:00")
    with pytest.raises(ServiceValidationError):
        await center.call("undo", sensor)
