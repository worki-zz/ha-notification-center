// What comes on the Overview's Upcoming (and on the Notification Center
// card with Upcoming): the active cards the Dashboard holds back, the
// snoozed cards and the scheduled steps, with the line that says when each
// shows.

import { html } from "lit";
import { repeat } from "lit/directives/repeat.js";

import { effectiveChannel, modeColumns, sleepersOf } from "./channels";
import { CHANNEL_DASHBOARD, colorCss, type AudienceEntry, type AudienceState } from "./config";
import { cssColor, formatWhen } from "./format";
import {
  audienceOf,
  cardKey,
  categoryOf,
  earlyButtons,
  inAudience,
  liveCards,
  onDashboard,
  personOf,
  stepOf,
  type LiveCard,
} from "./live";
import "./live-card";
import { type Upcoming } from "./scheduled-card";
import "./scheduled-card";
import type { StoreData } from "./store";
import { isTemplate, replacePlaceholders } from "./text";
import type { HomeAssistant } from "./types";

export type { Upcoming };

/** Which notifications: the categories (empty: all), and everyone's. */
export interface UpcomingFilter {
  categories?: string[];
  ignoreAudience?: boolean;
  // A card or badge placed for one notification: the channels do not count.
  ignoreChannels?: boolean;
}

/** One line of Upcoming: a held, waiting or snoozed card, or a scheduled step. */
export interface UpcomingEntry {
  at: number;
  key: string;
  live?: LiveCard;
  item?: Upcoming;
}

/** The end of the day of ``now``, in ms. */
export function endOfToday(now: number): number {
  const end = new Date(now);
  end.setHours(24, 0, 0, 0);
  return end.getTime();
}

/** The scheduled steps still to come, soonest first. */
export function scheduledSteps(
  hass: HomeAssistant,
  store: StoreData,
  now: number,
  filter: UpcomingFilter = {},
): Upcoming[] {
  const { config, state } = store;
  if (!config || !state) return [];
  const person = personOf(hass);
  const people = Object.keys(state.people ?? {});
  const result: Upcoming[] = [];
  for (const notification of config.notifications) {
    if (!notification.enabled) continue;
    if (filter.categories?.length && !filter.categories.includes(notification.category)) continue;
    const entry = state.notifications[notification.id];
    const category = categoryOf(config, notification);
    for (const item of entry?.upcoming ?? []) {
      const step = stepOf(notification, item.step_id);
      if (!step) continue;
      // Shown when the Dashboard gets it in some home mode and the viewer
      // in some state (the home mode and person state now do not count).
      if (!filter.ignoreChannels && !onDashboard(category, step)) continue;
      if (!filter.ignoreAudience && !inAudience(category, step, person, people)) continue;
      // A step with an open card shows that card instead.
      if (
        entry.cards.some(
          (card) =>
            card.step_id === step.id && card.status !== "done" && card.status !== "dismissed",
        )
      ) {
        continue;
      }
      const due = new Date(item.due);
      const message = isTemplate(step.message) ? "" : replacePlaceholders(step.message, {});
      result.push({
        key: `${notification.id}|${step.id}`,
        notificationId: notification.id,
        stepId: step.id,
        due,
        view: {
          label: notification.name,
          message,
          when: formatWhen(hass, due, now),
          icon: notification.icon || category?.icon || "mdi:calendar-clock",
          color: cssColor(colorCss(config, notification.color ?? category?.color)),
          muted: true,
        },
        buttons: earlyButtons(category, step, due),
      });
    }
  }
  return result.sort((a, b) => a.due.getTime() - b.due.getTime());
}

/** When a snoozed card comes back, in ms (0: no time, it waits for something else). */
function snoozedAt(live: LiveCard): number {
  return live.card.snoozed_until ? new Date(live.card.snoozed_until).getTime() : 0;
}

/** The snoozed cards the Dashboard shows, as lines of Upcoming or Schedule. */
function snoozedEntries(
  hass: HomeAssistant,
  store: StoreData,
  filter: UpcomingFilter,
): UpcomingEntry[] {
  const { config, state } = store;
  if (!config || !state) return [];
  return liveCards(config, state, {
    person: personOf(hass),
    categories: filter.categories,
    ignoreAudience: filter.ignoreAudience,
    statuses: ["snoozed"],
  })
    .filter((live) => onDashboard(live.category, live.step))
    .map((live) => ({ at: snoozedAt(live), key: cardKey(live.card), live }));
}

/** The cards waiting until their Conditions are met, as lines of Upcoming. */
function waitingEntries(
  hass: HomeAssistant,
  store: StoreData,
  now: number,
  filter: UpcomingFilter,
): UpcomingEntry[] {
  const { config, state } = store;
  if (!config || !state) return [];
  return liveCards(config, state, {
    person: personOf(hass),
    categories: filter.categories,
    ignoreAudience: filter.ignoreAudience,
    statuses: ["waiting"],
  })
    .filter((live) => onDashboard(live.category, live.step))
    .map((live) => ({ at: now, key: cardKey(live.card), live }));
}

/**
 * Upcoming today: the active cards the Dashboard holds back for the viewer,
 * the cards waiting for their Conditions, the cards snoozed until a time
 * today (or with no time) and the scheduled steps due today, by their time.
 */
export function upcomingToday(
  hass: HomeAssistant,
  store: StoreData,
  now: number,
  filter: UpcomingFilter = {},
): UpcomingEntry[] {
  const { config, state } = store;
  if (!config || !state) return [];
  const common = {
    person: personOf(hass),
    categories: filter.categories,
    ignoreAudience: filter.ignoreAudience,
  };
  const held = liveCards(config, state, { ...common, statuses: ["active"], withHeld: true }).filter(
    (live) => live.held,
  );
  const end = endOfToday(now);
  return [
    ...held.map((live) => ({
      at: live.held?.until ? new Date(live.held.until).getTime() : now,
      key: cardKey(live.card),
      live,
    })),
    ...waitingEntries(hass, store, now, filter),
    ...snoozedEntries(hass, store, filter).filter((entry) => entry.at < end),
    ...scheduledSteps(hass, store, now, filter)
      .filter((item) => item.due.getTime() < end)
      .map((item) => ({ at: item.due.getTime(), key: item.key, item })),
  ].sort((a, b) => a.at - b.at);
}

/**
 * The Schedule: the cards snoozed until after today and the scheduled steps
 * due after today, by their time.
 */
export function scheduleLater(
  hass: HomeAssistant,
  store: StoreData,
  now: number,
  filter: UpcomingFilter = {},
): UpcomingEntry[] {
  const end = endOfToday(now);
  return [
    ...snoozedEntries(hass, store, filter).filter((entry) => entry.at >= end),
    ...scheduledSteps(hass, store, now, filter)
      .filter((item) => item.due.getTime() >= end)
      .map((item) => ({ at: item.due.getTime(), key: item.key, item })),
  ].sort((a, b) => a.at - b.at);
}

/** Render scheduled steps, each with the buttons it offers before it is due. */
export function renderScheduled(hass: HomeAssistant, items: Upcoming[]) {
  return repeat(
    items,
    (item) => item.key,
    (item) => html`<notification-center-scheduled .hass=${hass} .item=${item}></notification-center-scheduled>`,
  );
}

/**
 * Render the lines of Upcoming today (or of the Schedule, whose ``whenOf``
 * says each time its own way).
 */
export function renderUpcoming(
  hass: HomeAssistant,
  store: StoreData,
  entries: UpcomingEntry[],
  now: number,
  whenOf: (at: Date) => string = (at) => formatWhen(hass, at, now),
) {
  return repeat(
    entries,
    (entry) => entry.key,
    (entry) => {
      if (!entry.live) {
        const item = entry.item!;
        return renderScheduled(hass, [{ ...item, view: { ...item.view, when: whenOf(item.due) } }]);
      }
      const live = entry.live;
      const until = live.card.snoozed_until;
      const when = live.held
        ? heldText(hass, store, live, now)
        : live.card.status === "waiting"
          ? waitingText(store, live)
          : until
          ? `Snoozed until ${whenOf(new Date(until)).replace(/^Tomorrow\b/, "tomorrow")}`
          : "Snoozed";
      return html`
        <notification-center-live-card
          class="upcoming"
          .hass=${hass}
          .live=${live}
          .now=${now}
          .data=${""}
          .when=${when}
          .muted=${true}
        ></notification-center-live-card>
      `;
    },
  );
}

interface StoredCondition {
  condition?: string;
  notification?: string;
  step?: string | number;
  state?: string | string[];
  not_state?: string | string[];
}

/**
 * What a waiting card waits for: "Shows when Put out the bin is done" for
 * one Notification state condition, else "Shows when the conditions are met".
 */
export function waitingText(store: StoreData, live: LiveCard): string {
  const stored = live.step as unknown as { conditions?: { conditions?: StoredCondition[] } } | undefined;
  const conditions = stored?.conditions?.conditions ?? [];
  const fallback = "Shows when the conditions are met";
  const only = conditions.length === 1 ? conditions[0] : undefined;
  if (only?.condition !== "notification_center.notification_state" || !only.notification) return fallback;
  const config = store.config;
  const ref = only.notification;
  const notification = config?.notifications.find(
    (item) => item.id === ref || store.state?.notifications[item.id]?.entity_id === ref,
  );
  if (!notification) return fallback;
  // A step of it: its own message names it best (a template does not).
  const step =
    typeof only.step === "number"
      ? notification.steps[only.step - 1]
      : only.step
        ? stepOf(notification, only.step)
        : undefined;
  const message = step && !isTemplate(step.message) ? replacePlaceholders(step.message, {}) : "";
  const name = message || notification.name;
  const negate = only.not_state !== undefined;
  const raw = negate ? only.not_state : only.state;
  const states = (Array.isArray(raw) ? raw : raw ? [raw] : []).map((item) => item.toLowerCase());
  if (!states.length) return fallback;
  return `Shows when ${name} is ${negate ? "not " : ""}${orList(states)}`;
}

/** Why a card is held back, as the line under it says. */
export function heldText(hass: HomeAssistant, store: StoreData, live: LiveCard, now: number): string {
  const held = live.held!;
  if (held.reason === "delay" && held.until) {
    return `Shows ${formatWhen(hass, new Date(held.until), now)}`;
  }
  const config = store.config;
  if (held.reason === "mode") {
    // The modes the Dashboard sends this card in, in the table's order.
    const settings = effectiveChannel(
      live.category?.channels?.[CHANNEL_DASHBOARD],
      live.step?.channels?.[CHANNEL_DASHBOARD],
    );
    const names = modeColumns(config?.modes)
      .filter((mode) => settings.modes?.includes(mode.id))
      .map((mode) => mode.name);
    return names.length ? `Shows in ${orList(names)} home mode` : "Shows when the home mode changes";
  }
  // The audience: what would make the card show (arrive, wake up, ...),
  // with the names of the people who would have to do it.
  const states = store.state?.people ?? {};
  const sleepers = sleepersOf(config?.people);
  const viewer = personOf(hass);
  const people = viewer && viewer in states ? [viewer] : Object.keys(states);
  const audience = audienceOf(live.category, live.step, people);
  const byChange = new Map<StateChange, string[]>();
  for (const person of people) {
    for (const change of stateChanges(states[person], audience[person], sleepers.includes(person))) {
      byChange.set(change, [...(byChange.get(change) ?? []), person]);
    }
  }
  const list = CHANGE_ORDER.filter((change) => byChange.has(change));
  if (!list.length) return "Shows when the audience can get it";
  if (viewer && people.length === 1) return `Shows when you ${orList(list)}`;
  const involved = new Set([...byChange.values()].flat());
  if (involved.size > MAX_NAMES) {
    return `Shows when someone ${orList(list.map((change) => THIRD_PERSON[change]))}`;
  }
  const name = (person: string) =>
    String(hass.states[person]?.attributes.friendly_name ?? person.replace(/^person\./, ""));
  return `Shows when ${orList(
    list.map((change) => `${orList(byChange.get(change)!.map(name))} ${THIRD_PERSON[change]}`),
  )}`;
}

/** "a", "a or b", "a, b or c". */
function orList(items: string[]): string {
  return items.length < 2 ? (items[0] ?? "") : `${items.slice(0, -1).join(", ")} or ${items[items.length - 1]}`;
}

type StateChange = "arrive home" | "wake up" | "go to sleep" | "arrive home and go to sleep" | "leave home";

// The order the changes are listed in, and how they read after a name.
const CHANGE_ORDER: StateChange[] = ["arrive home", "wake up", "go to sleep", "arrive home and go to sleep", "leave home"];
const THIRD_PERSON: Record<StateChange, string> = {
  "arrive home": "arrives home",
  "wake up": "wakes up",
  "go to sleep": "goes to sleep",
  "arrive home and go to sleep": "arrives home and goes to sleep",
  "leave home": "leaves home",
};

// With more people than this the Upcoming line says "someone".
const MAX_NAMES = 3;

/**
 * What a person has to do for a card to show to them: from their state now
 * to a state ticked for them (asleep only with a sleep condition).
 */
function stateChanges(now: AudienceState | undefined, entry: AudienceEntry | undefined, canSleep: boolean): StateChange[] {
  if (!now || !entry) return [];
  const changes: StateChange[] = [];
  if (entry.home && now !== "home") changes.push(now === "away" ? "arrive home" : "wake up");
  if (entry.sleep && canSleep && now !== "sleep") {
    changes.push(now === "away" ? "arrive home and go to sleep" : "go to sleep");
  }
  if (entry.away && now !== "away") changes.push("leave home");
  return changes;
}
