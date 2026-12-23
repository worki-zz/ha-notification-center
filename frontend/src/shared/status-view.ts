// The Status of one card, in the Notification details dialog: what it is
// now, what starts and ends it, its steps, and for an active card what
// every channel does now and why.

import { html, nothing } from "lit";

import { STATE_NAMES, haPeople } from "../panel/channel-helpers";
import { avatar } from "./avatar";
import { channelIcon, channelsOf, type ChannelInfo, type ChannelKind } from "./channel-info";
import { effectiveChannel, modeColumns } from "./channels";
import type { AudienceState, CardState, ChannelView } from "./config";
import { detailsOf, statusLabel, upcomingName, type DetailsData, type DetailsTarget } from "./details";
import { entityState, formatTime, formatWhen } from "./format";
import { audienceOf, inAudience } from "./live";
import type { StoreData } from "./store";
import type { HomeAssistant } from "./types";

export interface StatusContext {
  hass: HomeAssistant;
  store: StoreData;
  data: DetailsData;
  now: number;
  // Open the Status of another step.
  select: (target: DetailsTarget) => void;
  // Open an entity's more info.
  moreInfo: (entityId: string) => void;
  // A step's own text ready to show (templates rendered, no placeholders).
  text: (text: string | undefined) => string;
  // Undo Done or Dismiss of a scheduled step before it was due.
  undoEarly: (stepId: string) => void;
  // Dismiss the open notifications of a step; absent when the user may not.
  dismissStep?: (stepId: string) => void;
}

type Tone = "sends" | "waits" | "off";

const TONE_ICONS: Record<Tone, string> = {
  sends: "mdi:check-circle",
  waits: "mdi:pause-circle-outline",
  off: "mdi:close-circle-outline",
};

const OPEN = ["active", "waiting", "snoozed"];

const STATUS_ICONS: Record<DetailsData["status"], string> = {
  active: "mdi:play-circle-outline",
  waiting: "mdi:timer-sand-paused",
  snoozed: "mdi:alarm-snooze",
  done: "mdi:check-circle-outline",
  dismissed: "mdi:close-circle-outline",
  upcoming: "mdi:clock-outline",
  idle: "mdi:circle-outline",
  disabled: "mdi:stop-circle-outline",
};

const KIND_TITLES: Record<ChannelKind, string> = {
  dashboard: "Dashboard",
  push: "Push",
  light: "Lights",
  speaker: "Speakers",
  siren: "Sirens",
};

const WEEKDAY_NAMES: Record<string, string> = {
  mon: "Monday",
  tue: "Tuesday",
  wed: "Wednesday",
  thu: "Thursday",
  fri: "Friday",
  sat: "Saturday",
  sun: "Sunday",
};

const MONTHS = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

// The parts of a stored step the Status reads (the shared type is smaller).
interface StoredSchedule {
  type: "calendar" | "after_last_done";
  every: number | string;
  unit: "days" | "weeks" | "months" | "years";
  weekdays?: string[];
  day_of_month?: number | "last";
  month?: number;
  at?: string | null;
}

interface StoredStep {
  activation?: { type?: string; triggers?: unknown[]; schedule?: StoredSchedule };
  conditions?: { conditions?: unknown[] };
}

/** "a", "a or b", "a, b or c". */
function orList(items: string[]): string {
  return items.length < 2
    ? (items[0] ?? "")
    : `${items.slice(0, -1).join(", ")} or ${items[items.length - 1]}`;
}

/** "a", "a and b", "a, b and c". */
function andList(items: string[]): string {
  return items.length < 2
    ? (items[0] ?? "")
    : `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

function plural(count: number, word: string): string {
  return `${count} ${word}${count === 1 ? "" : "s"}`;
}

function entityName(hass: HomeAssistant, entityId: string): string {
  return String(hass.states[entityId]?.attributes.friendly_name ?? entityId);
}

/** An entity's name and state, as a row's second line says it. */
function entityText(hass: HomeAssistant, entityId: string): string {
  const stateObj = hass.states[entityId];
  return stateObj ? `${entityName(hass, entityId)} · ${entityState(hass, stateObj)}` : entityId;
}

/** A schedule in words: "Every 2 weeks on Tuesday at 19:00". */
export function scheduleText(hass: HomeAssistant, schedule: StoredSchedule): string {
  const unit = schedule.unit;
  const singular = unit.slice(0, -1);
  let every: string;
  // From an entity: its number now (its unit is the schedule's).
  const count =
    typeof schedule.every === "string" ? Number.parseFloat(hass.states[schedule.every]?.state ?? "") : schedule.every;
  if (Number.isNaN(count)) every = `Every ? ${unit}`;
  else every = count === 1 ? `Every ${singular}` : `Every ${count} ${unit}`;
  const parts = [every];
  if (schedule.type === "calendar") {
    if (unit === "weeks" && schedule.weekdays?.length) {
      parts.push(`on ${andList(schedule.weekdays.map((day) => WEEKDAY_NAMES[day] ?? day))}`);
    }
    const day =
      schedule.day_of_month === "last" ? "the last day" : schedule.day_of_month ? `day ${schedule.day_of_month}` : "";
    if (unit === "months" && day) parts.push(`on ${day}`);
    if (unit === "years" && schedule.month) {
      parts.push(`on ${day ? `${day} of ` : ""}${MONTHS[schedule.month - 1] ?? schedule.month}`);
    }
  } else {
    parts.push("after it was done");
  }
  if (schedule.at) {
    const [hours, minutes] = schedule.at.split(":").map(Number);
    const at = new Date();
    at.setHours(hours || 0, minutes || 0, 0, 0);
    parts.push(`at ${formatTime(hass, at, "time")}`);
  }
  return parts.join(" ");
}

function row(icon: string, headline: string, text: string, tone?: Tone) {
  return html`<ha-list-item-base>
    <ha-icon slot="start" class="row-icon ${tone ?? ""}" .icon=${icon}></ha-icon>
    <span slot="headline">${headline}</span>
    ${text ? html`<span slot="supporting-text">${text}</span>` : nothing}
  </ha-list-item-base>`;
}

function linkRow(icon: string, headline: string, text: string, click: () => void) {
  return html`<ha-list-item-button @click=${click}>
    <ha-icon slot="start" class="row-icon" .icon=${icon}></ha-icon>
    <span slot="headline">${headline}</span>
    ${text ? html`<span slot="supporting-text">${text}</span>` : nothing}
    <ha-icon slot="end" class="chevron" icon="mdi:chevron-right"></ha-icon>
  </ha-list-item-button>`;
}

function block(title: string, rows: unknown[]) {
  if (!rows.length) return nothing;
  return html`<ha-card outlined class="block">
    ${title ? html`<div class="block-title">${title}</div>` : nothing}
    <ha-list-base>${rows}</ha-list-base>
  </ha-card>`;
}

/** The status's name and what goes with it: "Snoozed", "until 13:00". */
function statusValue(ctx: StatusContext): [string, string] {
  const { hass, data, now } = ctx;
  const card = data.card;
  const time = (iso: string | null | undefined) =>
    iso ? formatTime(hass, new Date(iso), "time", now) : "";
  switch (data.status) {
    case "active":
      return ["Active", card?.muted ? "Muted" : ""];
    case "waiting":
      return ["Waiting", "The conditions are not met"];
    case "snoozed":
      return ["Snoozed", card?.snoozed_until ? `Until ${formatWhen(hass, new Date(card.snoozed_until), now)}` : ""];
    case "done":
      return ["Done", time(card?.closed_at)];
    case "dismissed":
      return ["Dismissed", time(card?.closed_at)];
    case "upcoming":
      return [
        upcomingName(data, now),
        [data.due ? formatWhen(hass, data.due, now) : "", data.metNow === false ? "Conditions not met now" : ""]
          .filter(Boolean)
          .join(" · "),
      ];
    case "disabled":
      return ["Disabled", ""];
    default:
      return ["Idle", ""];
  }
}

// Block 1: the status, since when it is active, when it was last done.
function renderStatusBlock(ctx: StatusContext) {
  const { hass, store, data, now } = ctx;
  const card = data.card;
  const [name, text] = statusValue(ctx);
  // The step has open notifications (this entity's or another's): Dismiss
  // them all, at the right of the status row.
  const cards = store.state?.notifications[data.notification.id]?.cards ?? [];
  const stepOpen = cards.some((item) => item.step_id === data.target.stepId && OPEN.includes(item.status));
  const dismiss = ctx.dismissStep;
  const rows = [
    dismiss && stepOpen
      ? html`<ha-list-item-base>
          <ha-icon slot="start" class="row-icon" .icon=${STATUS_ICONS[data.status]}></ha-icon>
          <span slot="headline">${name}</span>
          ${text ? html`<span slot="supporting-text">${text}</span>` : nothing}
          <ha-button slot="end" appearance="plain" @click=${() => dismiss(data.target.stepId)}>Dismiss</ha-button>
        </ha-list-item-base>`
      : row(STATUS_ICONS[data.status], name, text),
  ];
  const open = card && OPEN.includes(card.status);
  const since = open ? (card.active_since ?? card.state_since) : undefined;
  if (since) rows.push(row("mdi:clock-start", "Active since", formatWhen(hass, new Date(since), now)));
  const history = store.state?.notifications[data.notification.id]?.history ?? {};
  const lastDone = history[data.target.stepId]?.done;
  if (lastDone) rows.push(row("mdi:history", "Last done", formatWhen(hass, new Date(lastDone), now)));
  // An occurrence closed early from the Schedule, until it comes: Undo.
  const early = store.state?.notifications[data.notification.id]?.early?.[data.target.stepId];
  if (early && new Date(early.due).getTime() > now) {
    const when = formatWhen(hass, new Date(early.due), now);
    const done = early.reason === "done";
    rows.push(html`<ha-list-item-base>
      <ha-icon slot="start" class="row-icon" .icon=${done ? "mdi:calendar-check" : "mdi:calendar-remove"}></ha-icon>
      <span slot="headline">${done ? "Done early" : "Skipped"}</span>
      <span slot="supporting-text">${done ? `Before ${when}` : when}</span>
      <ha-button slot="end" appearance="plain" @click=${() => ctx.undoEarly(data.target.stepId)}>Undo</ha-button>
    </ha-list-item-base>`);
  }
  return block("", rows);
}

// Block 2: what starts the step and when it ends by itself.
function renderStartBlock(ctx: StatusContext) {
  const { hass, data, now } = ctx;
  const card = data.card;
  const step = data.live.step as unknown as StoredStep | undefined;
  const activation = step?.activation;
  const rows: unknown[] = [];
  const trigger = card?.trigger as { entity_id?: unknown } | null | undefined;
  if (activation?.type === "schedule" && activation.schedule) {
    const schedule = activation.schedule;
    const repeat = schedule.type === "after_last_done";
    const icon = repeat ? "mdi:repeat" : "mdi:calendar-clock";
    const title = repeat ? "Repeat" : "Schedule";
    const every = schedule.every;
    // How often comes from an entity: the row opens it.
    rows.push(
      typeof every === "string" && every
        ? linkRow(icon, title, scheduleText(hass, schedule), () => ctx.moreInfo(every))
        : row(icon, title, scheduleText(hass, schedule)),
    );
  } else if (typeof trigger?.entity_id === "string" && hass.states[trigger.entity_id]) {
    const entityId = trigger.entity_id;
    rows.push(linkRow("mdi:flash-outline", "Trigger", entityText(hass, entityId), () => ctx.moreInfo(entityId)));
  } else {
    const triggers = activation?.triggers?.length ?? 0;
    rows.push(row("mdi:flash-outline", "Trigger", triggers ? plural(triggers, "trigger") : "No trigger"));
  }
  // The Conditions, under what starts the step.
  const conditions = step?.conditions;
  const count = conditions?.conditions?.length ?? 0;
  if (count) {
    const text = [plural(count, "condition"), card?.status === "waiting" || (data.status === "upcoming" && data.metNow === false) ? "Not met now" : ""].filter(Boolean).join(" · ");
    rows.push(row("mdi:filter-outline", "Conditions", text));
  }
  const entityId = data.target.entityId;
  if (entityId && entityId !== trigger?.entity_id) {
    rows.push(linkRow("mdi:shape-outline", "Entity", entityText(hass, entityId), () => ctx.moreInfo(entityId)));
  }
  const open = card && (card.status === "active" || card.status === "waiting" || card.status === "snoozed");
  if (open && card.expires_at) {
    const verb = card.expires_as === "done" ? "Done" : "Dismiss";
    rows.push(row("mdi:timer-sand", "Expiration", `${verb} at ${formatWhen(hass, new Date(card.expires_at), now)}`));
  }
  return block("", rows);
}

/** The card of another step the Steps rows show: the same entity's, else an open one. */
function stepTarget(ctx: StatusContext, stepId: string): DetailsTarget {
  const { data, store } = ctx;
  const cards = store.state?.notifications[data.notification.id]?.cards ?? [];
  const own = cards.filter((card) => card.step_id === stepId);
  const card =
    own.find((item) => item.entity_id === data.target.entityId) ??
    own.find((item) => item.status === "active" || item.status === "snoozed" || item.status === "waiting") ??
    own[0];
  return { notificationId: data.notification.id, stepId, entityId: card?.entity_id ?? null };
}

// Block 3: the steps (with two or more), the current one marked.
function renderSteps(ctx: StatusContext) {
  const { hass, store, data, now } = ctx;
  const steps = data.notification.steps;
  if (steps.length < 2) return nothing;
  const rows = steps.map((step, index) => {
    const target = step.id === data.target.stepId ? data.target : stepTarget(ctx, step.id);
    const item = detailsOf(store, target);
    const message = item?.card ? item.message : ctx.text(step.message);
    const headline = `${index + 1}. ${message || `Step ${index + 1}`}`;
    const text = item ? statusLabel(hass, item, now) : "";
    const icon = STATUS_ICONS[item?.status ?? "idle"];
    if (step.id === data.target.stepId) {
      return html`<ha-list-item-base class="current">
        <ha-icon slot="start" class="row-icon" .icon=${icon}></ha-icon>
        <span slot="headline">${headline}</span>
        <span slot="supporting-text">${text}</span>
      </ha-list-item-base>`;
    }
    return linkRow(icon, headline, text, () => ctx.select(target));
  });
  return block("Steps", rows);
}

/** The home modes a channel is ticked in, for the card's step, by name. */
function modesOf(ctx: StatusContext, key: string): string[] {
  const { data, store } = ctx;
  const settings = effectiveChannel(data.live.category?.channels?.[key], data.live.step?.channels?.[key]);
  return modeColumns(store.config?.modes)
    .filter((mode) => settings.modes?.includes(mode.id))
    .map((mode) => mode.name);
}

/** What the channel itself says (home mode, delay, off, muted); empty: it sends. */
function channelText(ctx: StatusContext, channel: ChannelInfo, view: ChannelView, card: CardState): { text: string; tone?: Tone } {
  switch (view.reason) {
    case "off":
      return { text: "Off", tone: "off" };
    case "mode": {
      const modes = modesOf(ctx, channel.key);
      return {
        text: modes.length ? `Waits for ${orList(modes)} mode` : "Waits for another home mode",
        tone: "waits",
      };
    }
    case "delay":
      return {
        text: view.until ? `Waits until ${formatWhen(ctx.hass, new Date(view.until), ctx.now)}` : "Waits for its delay",
        tone: "waits",
      };
    default:
      break;
  }
  if (card.muted && channel.kind !== "dashboard") return { text: "Muted", tone: "off" };
  return { text: "" };
}

// Dashboard and Push: a row per person, the channel's text and the
// audience's side by side.
function personRows(ctx: StatusContext, channel: ChannelInfo, view: ChannelView, card: CardState) {
  const { hass, store, data } = ctx;
  const people = haPeople(hass);
  const own = channelText(ctx, channel, view, card);
  if (!people.length || view.reason === "off") {
    const tone = own.tone ?? "sends";
    return [
      html`<ha-list-item-base>
        <span slot="start" class="channel-icon">${channelIcon(hass, channel)}</span>
        <span slot="headline">${channel.name}</span>
        <span slot="supporting-text">${own.text || (channel.kind === "dashboard" ? "Shows" : "Sends")}</span>
        <ha-icon slot="end" class="row-icon ${tone}" .icon=${TONE_ICONS[tone]}></ha-icon>
      </ha-list-item-base>`,
    ];
  }
  const states = store.state?.people ?? {};
  const ids = people.map((person) => person.id);
  const audience = audienceOf(data.live.category, data.live.step, ids);
  return people.map((person) => {
    const state: AudienceState = states[person.id] ?? "away";
    const inAny = inAudience(data.live.category, data.live.step, person.id, ids);
    const inNow = audience[person.id]?.[state] ?? true;
    const noPhone = channel.kind === "push" && !!view.no_phone?.includes(person.id);
    let audienceText: string = STATE_NAMES[state];
    let tone: Tone = own.tone ?? "sends";
    if (!inAny) {
      audienceText = "Not in the audience";
      tone = "off";
    } else if (!inNow) {
      audienceText = `Not in the audience while ${STATE_NAMES[state].toLowerCase()}`;
      if (tone === "sends") tone = "waits";
    } else if (noPhone) {
      audienceText = `${STATE_NAMES[state]} · No phone set`;
      tone = "off";
    }
    const text = [own.text, audienceText].filter(Boolean).join(" · ");
    return html`<ha-list-item-base>
      <span slot="start" class="person-avatar">${avatar(person)}</span>
      <span slot="headline">${person.name}</span>
      <span slot="supporting-text">${text}</span>
      <ha-icon slot="end" class="row-icon ${tone}" .icon=${TONE_ICONS[tone]}></ha-icon>
    </ha-list-item-base>`;
  });
}

// A light, speaker or siren: one row, what it does now.
function deviceRow(ctx: StatusContext, channel: ChannelInfo, view: ChannelView, card: CardState) {
  const own = channelText(ctx, channel, view, card);
  let text = own.text;
  let tone = own.tone;
  if (!text && view.reason === "audience") {
    text = "Waits for someone of the audience";
    tone = "waits";
  }
  return html`<ha-list-item-base>
    <span slot="start" class="channel-icon">${channelIcon(ctx.hass, channel)}</span>
    <span slot="headline">${channel.name}</span>
    <span slot="supporting-text">${text || "Sends"}</span>
    <ha-icon slot="end" class="row-icon ${tone ?? "sends"}" .icon=${TONE_ICONS[tone ?? "sends"]}></ha-icon>
  </ha-list-item-base>`;
}

// The channel blocks of an active card, one per channel type.
function renderChannels(ctx: StatusContext) {
  const card = ctx.data.card;
  if (!card || card.status !== "active" || !card.channels) return nothing;
  const groups = new Map<ChannelKind, unknown[]>();
  for (const channel of channelsOf(ctx.hass, ctx.store.config)) {
    const view = card.channels[channel.key];
    const kind = channel.kind;
    if (!view || !kind) continue;
    const rows =
      kind === "dashboard" || kind === "push"
        ? personRows(ctx, channel, view, card)
        : [deviceRow(ctx, channel, view, card)];
    groups.set(kind, [...(groups.get(kind) ?? []), ...rows]);
  }
  return [...groups.entries()].map(([kind, rows]) => block(KIND_TITLES[kind], rows));
}

/** The Status of a card: its blocks, under the summary row. */
export function renderStatus(ctx: StatusContext) {
  return html`${renderStatusBlock(ctx)} ${renderStartBlock(ctx)} ${renderSteps(ctx)} ${renderChannels(ctx)}`;
}
