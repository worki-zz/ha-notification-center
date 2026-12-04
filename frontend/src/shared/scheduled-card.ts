// A scheduled step that is not due yet, as a line of Upcoming or the
// Schedule: greyed, with the buttons its notification would show (but
// Mute), and the Snooze times when the Snooze asks, counted from when it is
// due.

import { LitElement, css, html, nothing, type PropertyValues } from "lit";
import { property, state } from "lit/decorators.js";
import { defineElement } from "./define";
import { openDetails } from "./details";
import { errorText, pressEarly, snoozeChoices, type LiveButton } from "./live";
import { type NotificationViewData, type ViewButton } from "./notification-view";
import "./notification-view";
import type { HomeAssistant } from "./types";

export const SCHEDULED_ELEMENT = "notification-center-scheduled";

/** A scheduled step still to come. */
export interface Upcoming {
  key: string;
  notificationId: string;
  stepId: string;
  due: Date;
  view: NotificationViewData;
  // The buttons it offers before it is due.
  buttons: LiveButton[];
}

export class NotificationCenterScheduled extends LitElement {
  @property({ attribute: false }) public hass?: HomeAssistant;

  @property({ attribute: false }) public item?: Upcoming;

  @state() private _asking = false;

  @state() private _error?: string;

  protected override willUpdate(changed: PropertyValues): void {
    const old = changed.get("item") as Upcoming | undefined;
    if (old && old.key !== this.item?.key) this._asking = false;
  }

  private _snooze(): LiveButton | undefined {
    return this.item?.buttons.find((button) => button.ask);
  }

  private _view(): NotificationViewData | undefined {
    const item = this.item;
    if (!item) return undefined;
    const snooze = this._snooze();
    const buttons: ViewButton[] =
      this._asking && snooze
        ? [
            ...snoozeChoices(snooze.button, item.due).map((choice) => ({
              key: `choice:${choice.key}`,
              label: `Snooze: ${choice.label}`,
              text: choice.text,
            })),
            { key: "choice:cancel", label: "Back", icon: "mdi:arrow-u-left-top", plain: true },
          ]
        : item.buttons.map((button) => ({
            key: button.key,
            label: button.label,
            icon: button.icon,
            plain: button.plain,
          }));
    return { ...item.view, iconTap: true, compact: this._asking, buttons };
  }

  private _press(button: LiveButton, choice?: string): void {
    const hass = this.hass;
    const item = this.item;
    if (!hass || !item) return;
    this._error = undefined;
    pressEarly(hass, this, item.notificationId, item.stepId, button.button, choice).catch(
      (err: unknown) => {
        this._error = errorText(err);
      },
    );
  }

  private _button(key: string): void {
    if (key.startsWith("choice:")) {
      this._asking = false;
      const snooze = this._snooze();
      if (key === "choice:cancel" || !snooze) return;
      this._press(snooze, key.slice("choice:".length));
      return;
    }
    const button = this.item?.buttons.find((item) => item.key === key);
    if (!button) return;
    if (button.ask) {
      this._asking = true;
      return;
    }
    this._press(button);
  }

  private _details(): void {
    const item = this.item;
    if (item) openDetails(this, { notification: item.notificationId, step: item.stepId });
  }

  protected override render() {
    const view = this._view();
    if (!view) return nothing;
    return html`
      <notification-center-view
        .hass=${this.hass}
        .view=${view}
        @nc-icon=${this._details}
        @nc-button=${(ev: CustomEvent<{ key: string }>) => this._button(ev.detail.key)}
      ></notification-center-view>
      ${this._error ? html`<div class="error">${this._error}</div>` : nothing}
    `;
  }

  static override styles = css`
    :host {
      display: block;
    }
    .error {
      color: var(--error-color);
      font-size: var(--ha-font-size-s, 12px);
      padding: 4px 4px 0;
    }
  `;
}

defineElement(SCHEDULED_ELEMENT, NotificationCenterScheduled);

declare global {
  interface HTMLElementTagNameMap {
    "notification-center-scheduled": NotificationCenterScheduled;
  }
}
