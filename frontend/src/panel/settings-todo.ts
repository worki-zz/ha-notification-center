// The Todo app page of the General settings: how the notifications switched
// on for the todo app (in a category's or a notification's Todo app row) are
// given to it. Each change is saved at once.

import { LitElement, css, html, nothing } from "lit";
import { customElement, property, state } from "lit/decorators.js";

import { DOMAIN, type NotificationCenterConfig } from "../shared/config";
import { errorText } from "../shared/live";
import type { HomeAssistant } from "../shared/types";

@customElement("nc-settings-todo")
export class NcSettingsTodo extends LitElement {
  @property({ attribute: false }) public hass?: HomeAssistant;

  @property({ attribute: false }) public config?: NotificationCenterConfig;

  @state() private _error?: string;

  protected override render() {
    const todo = this.config?.general?.todo ?? {};
    return html`
      ${this._error ? html`<ha-alert alert-type="error">${this._error}</ha-alert>` : nothing}
      <ha-card outlined>
        <label class="switch-row">
          <div>
            <div>Category as tag</div>
            <div class="secondary">The category's name goes to the todo app as a tag.</div>
          </div>
          <ha-switch
            .checked=${todo.category_tag ?? false}
            @change=${(ev: Event) => this._save({ category_tag: (ev.target as HTMLInputElement).checked })}
          ></ha-switch>
        </label>
      </ha-card>
    `;
  }

  private async _save(changes: { category_tag?: boolean }): Promise<void> {
    if (!this.hass || !this.config) return;
    this._error = undefined;
    const general = this.config.general ?? {};
    try {
      await this.hass.callWS({
        type: `${DOMAIN}/general/update`,
        data: { ...general, todo: { ...(general.todo ?? {}), ...changes } },
      });
    } catch (err) {
      this._error = errorText(err);
    }
  }

  static override styles = css`
    :host {
      display: flex;
      flex-direction: column;
      gap: 16px;
    }
    .switch-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
      padding: 16px;
      cursor: pointer;
    }
    .secondary {
      color: var(--secondary-text-color);
      font-size: var(--ha-font-size-s, 14px);
    }
  `;
}

declare global {
  interface HTMLElementTagNameMap {
    "nc-settings-todo": NcSettingsTodo;
  }
}
