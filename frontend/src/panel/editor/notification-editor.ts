// The editor of one notification, laid out like Home Assistant's automation
// editor: the name and status in the header with undo, redo, the Enabled
// switch and the menu; a preview of the selected step's card; the blocks
// Settings, Entities and the steps; Save when something changed.

import { LitElement, html, nothing, type PropertyValues } from "lit";
import { sleepersOf } from "../channel-helpers";
import { customElement, property, state } from "lit/decorators.js";
import { keyed } from "lit/directives/keyed.js";

import {
  DOMAIN,
  type CardState,
  type Notification,
  type NotificationCenterConfig,
  type StateMessage,
  colorCss,
  sortedCategories,
} from "../../shared/config";
import { cssColor } from "../../shared/format";
import { errorTarget, errorWithPlace } from "./error-target";
import {
  cardData,
  categoryOf,
  errorText,
  liveButtons,
} from "../../shared/live";
import "../../shared/notification-view";
import type { NotificationViewData } from "../../shared/notification-view";
import { isTemplate, plainPlaceholders } from "../../shared/text";
import type { HomeAssistant } from "../../shared/types";
import { chimeField, colorField, highlightField } from "../color-field";
import { todoRow } from "../todo-field";
import { confirmDialog } from "../confirm";
import { LeaveGuard } from "../leave-guard";
import { type FieldOptions, field, iconSelect, subpageTitle } from "../fields";
import { renderStatus, statusOf } from "../status";
import {
  dismissAll,
  openMoreInfo,
  renderNotificationMenu,
  runNow,
} from "../notification-menu";
import { BLOCK_INTROS, block } from "./block";
import "./group-dialog";
import "../../shared/details-dialog";
import { openDetails } from "../../shared/details";
import { ACTION_SLOT_STYLES } from "./action-slots";
import {
  type EditorNotification,
  type EditorStep,
  buttonsWithEntityActions,
  detachCategoryButtons,
  newId,
  listedEntities,
  newNotification,
  newStep,
  prefillPinned,
  stepLabel,
  toEditor,
  toSaved,
} from "./model";
import "./entities-block";
import "./step-editor";
import { NOTIFICATION_EDITOR_STYLES } from "./notification-editor.styles";
import { setEntitiesResolver } from "./entities-form";
import { setStepsResolver } from "./builtin-forms";

const MAX_UNDO = 50;

interface PreviewText {
  text: string | null;
  error: string | null;
}

@customElement("nc-notification-editor")
export class NcNotificationEditor extends LitElement {
  @property({ attribute: false }) public hass?: HomeAssistant;

  @property({ type: Boolean, reflect: true }) public narrow = false;

  @property({ attribute: false }) public config?: NotificationCenterConfig;

  @property({ attribute: false }) public state?: StateMessage;

  // The notification's id, or "new".
  @property() public notificationId = "new";

  @property() public base = "/notification-center";

  @state() private _draft?: EditorNotification;

  @state() private _step = 0;

  // The whole notification in Home Assistant's YAML editor; the value it
  // starts from (set again on undo and redo), and its last parse error.
  @state() private _yaml?: { value: unknown; error?: string };

  @state() private _expanded = new Set<string>();

  @state() private _error?: string;

  @state() private _saving = false;

  @state() private _undo: string[] = [];

  @state() private _redo: string[] = [];

  @state() private _preview: PreviewText[] = [];

  // The draft as it was loaded or saved, to tell whether it changed.
  private _original = "";

  // The stored notification the draft was made from.
  private _stored = "";

  private _loadedFor?: string;

  private _previewTimer?: number;

  private _previewKey = "";

  public override connectedCallback(): void {
    super.connectedCallback();
    window.addEventListener("keydown", this._keydown);
    this._guard.connect();
  }

  public override disconnectedCallback(): void {
    super.disconnectedCallback();
    window.removeEventListener("keydown", this._keydown);
    this._guard.disconnect();
    window.clearTimeout(this._previewTimer);
  }

  private get _isNew(): boolean {
    return this.notificationId === "new";
  }

  private get _dirty(): boolean {
    return !!this._draft && JSON.stringify(this._draft) !== this._original;
  }

  private _storedItem(): Notification | undefined {
    return this.config?.notifications.find(
      (item) => item.id === this.notificationId,
    );
  }

  private _storedStep(stepId: string | undefined) {
    return stepId
      ? this._storedItem()?.steps.find((item) => item.id === stepId)
      : undefined;
  }

  // The Status of the saved notification, or of one of its steps.
  private _showStatus(stepId?: string): void {
    const stored = this._storedItem();
    if (!stored) return;
    openDetails(this, {
      notification: stored.id,
      step: stepId,
      view: "status",
    });
  }

  protected override willUpdate(changed: PropertyValues): void {
    setEntitiesResolver(this._entitiesOfSensor);
    setStepsResolver(this._stepsOfSensor);
    if (
      changed.has("notificationId") &&
      this._loadedFor !== this.notificationId
    ) {
      this._draft = undefined;
      this._yaml = undefined;
    }
    if (!this.config || !this.state) return;
    if (!this._draft) {
      this._load();
    } else if (
      !this._isNew &&
      (changed.has("config") || changed.has("state"))
    ) {
      // Changed somewhere else (the list, another browser): follow it when
      // nothing was changed here.
      const stored = this._storedItem();
      if (stored && JSON.stringify(stored) !== this._stored && !this._dirty)
        this._load();
    }
    if (this._draft) this._schedulePreview();
  }

  private _load(): void {
    this._loadedFor = this.notificationId;
    this._undo = [];
    this._redo = [];
    this._error = undefined;
    if (this._isNew) {
      const general = this.config!.categories.find(
        (item) => item.id === "general",
      );
      this._draft = newNotification(general);
      this._stored = "";
      this._original = JSON.stringify(this._draft);
      this._expanded = new Set(["settings"]);
      this._step = 0;
      return;
    }
    const stored = this._storedItem();
    if (!stored) {
      this._draft = undefined;
      this._error = "This notification does not exist (any more).";
      return;
    }
    this._stored = JSON.stringify(stored);
    this._draft = toEditor(
      stored as unknown as EditorNotification,
      this.config!.notifications as unknown as EditorNotification[],
      this.state!.notifications,
    );
    this._original = JSON.stringify(this._draft);
    this._step = Math.min(this._step, this._draft.steps.length - 1);
    if (this._yaml) this._yaml = { value: this._yamlValue(this._draft) };
  }

  // -- Changes, undo and redo ---------------------------------------------

  private _set(draft: EditorNotification): void {
    if (this._draft) {
      this._undo = [...this._undo, JSON.stringify(this._draft)].slice(
        -MAX_UNDO,
      );
      this._redo = [];
    }
    this._draft = draft;
  }

  private _change(changes: Partial<EditorNotification>): void {
    let draft = { ...this._draft!, ...changes };
    // Before the first save, on-off entities fill in the start.
    if (
      this._isNew &&
      this.hass &&
      ("entities" in changes || "entity_groups" in changes)
    ) {
      draft = prefillPinned(this.hass, draft);
    }
    this._set(draft);
  }

  // The entities a notification lists, for the Notification entities forms.
  private _entitiesOfSensor = (sensor: string): string[] => {
    const hass = this.hass;
    const draft = this._draft;
    if (!hass || !this.config || !this.state) return [];
    const id = Object.entries(this.state.notifications).find(
      ([, item]) => item.entity_id === sensor,
    )?.[0];
    if (!id) return [];
    if (draft && id === draft.id) return listedEntities(hass, draft);
    const stored = this.config.notifications.find((item) => item.id === id);
    if (!stored) return [];
    const all = this.config.notifications as unknown as EditorNotification[];
    return listedEntities(
      hass,
      toEditor(
        stored as unknown as EditorNotification,
        all,
        this.state.notifications,
      ),
    );
  };

  // The steps of a notification by its sensor ("" or this one's: the
  // draft's), for the Notification state forms.
  private _stepsOfSensor = (sensor: string): string[] | undefined => {
    const draft = this._draft;
    const own = !sensor || (!!draft?.id && sensor === this._sensor());
    if (own) return draft?.steps.map((step, index) => stepLabel(step, index));
    const id = Object.entries(this.state?.notifications ?? {}).find(
      ([, item]) => item.entity_id === sensor,
    )?.[0];
    const stored = this.config?.notifications.find((item) => item.id === id);
    return stored?.steps.map((step, index) =>
      stepLabel(step as { message?: string }, index),
    );
  };

  private _changeStep(index: number, step: EditorStep): void {
    const steps = [...this._draft!.steps];
    steps[index] = step;
    this._change({ steps });
  }

  private _undoChange(): void {
    const previous = this._undo.at(-1);
    if (!previous || !this._draft) return;
    this._redo = [...this._redo, JSON.stringify(this._draft)];
    this._undo = this._undo.slice(0, -1);
    this._draft = JSON.parse(previous) as EditorNotification;
    this._step = Math.min(this._step, this._draft.steps.length - 1);
    if (this._yaml) this._yaml = { value: this._yamlValue(this._draft) };
  }

  private _redoChange(): void {
    const next = this._redo.at(-1);
    if (!next || !this._draft) return;
    this._undo = [...this._undo, JSON.stringify(this._draft)];
    this._redo = this._redo.slice(0, -1);
    this._draft = JSON.parse(next) as EditorNotification;
    this._step = Math.min(this._step, this._draft.steps.length - 1);
    if (this._yaml) this._yaml = { value: this._yamlValue(this._draft) };
  }

  private _keydown = (ev: KeyboardEvent): void => {
    if (!(ev.ctrlKey || ev.metaKey) || ev.altKey) return;
    const key = ev.key.toLowerCase();
    if (key !== "z" && key !== "y") return;
    // Text fields keep their own undo.
    const inField = ev
      .composedPath()
      .some(
        (node) =>
          node instanceof HTMLElement &&
          (node.tagName === "INPUT" ||
            node.tagName === "TEXTAREA" ||
            node.isContentEditable),
      );
    if (inField) return;
    ev.preventDefault();
    if (key === "y" || ev.shiftKey) this._redoChange();
    else this._undoChange();
  };

  // Back of the browser or the app, and reload, ask first while there are
  // changes.
  private _guard = new LeaveGuard(
    () => this._dirty,
    () => this._confirmLeave(),
  );

  protected override updated(): void {
    this._guard.update();
  }

  // -- Preview ---------------------------------------------------------------

  private _schedulePreview(): void {
    const draft = this._draft!;
    const step = draft.steps[this._step];
    if (!step || !this.hass) return;
    const entity = listedEntities(this.hass, draft)[0] ?? null;
    // Without an entity the placeholders read as words: {Area} as Area.
    const plain = (text: string | null) =>
      text && !entity ? plainPlaceholders(text) : text;
    const texts = [
      plain(step.message),
      plain(step.info ?? null),
      plain(step.data?.type === "custom" ? (step.data.text ?? null) : null),
    ];
    const key = JSON.stringify([texts, entity, draft.id]);
    if (key === this._previewKey) return;
    this._previewKey = key;
    window.clearTimeout(this._previewTimer);
    this._previewTimer = window.setTimeout(async () => {
      try {
        this._preview = await this.hass!.callWS<PreviewText[]>({
          type: `${DOMAIN}/text/preview`,
          texts,
          entity_id: entity,
          notification_id: draft.id ?? null,
        });
      } catch {
        this._preview = [];
      }
    }, 300);
  }

  private _previewView(): NotificationViewData | undefined {
    const draft = this._draft;
    const config = this.config;
    const hass = this.hass;
    if (!draft || !config || !hass) return undefined;
    const step = draft.steps[this._step];
    if (!step) return undefined;
    const category = categoryOf(config, draft as unknown as Notification);
    const entity = listedEntities(hass, draft)[0];
    const card = {
      notification_id: draft.id ?? "",
      step_id: step.id ?? "",
      entity_id: entity ?? null,
      status: "active",
      since: new Date(Date.now() - 5 * 60_000).toISOString(),
      state_since: new Date().toISOString(),
      snoozed_until: null,
      message: null,
      info: null,
      data_text: this._preview[2]?.text ?? null,
    } as CardState;
    const live = {
      card,
      notification: draft as unknown as Notification,
      category,
      step: step as unknown as Notification["steps"][number],
      lastDone: this.state?.notifications[draft.id ?? ""]?.last_done,
    };
    const buttons = liveButtons(live).map((button) => ({
      key: button.key || button.button.type,
      label: button.label,
      icon: button.icon,
      plain: button.plain,
    }));
    const [message, info] = this._preview;
    const icon = draft.icon || category?.icon || undefined;
    return {
      label: draft.name || "New notification",
      data: cardData(hass, live),
      message:
        (message?.text ??
          (isTemplate(step.message) ? "" : plainPlaceholders(step.message))) ||
        "Message",
      info: info?.text ?? step.info ?? undefined,
      icon,
      stateObj: icon || !entity ? undefined : hass.states[entity],
      color: cssColor(colorCss(this.config, draft.color ?? category?.color)),
      highlight: draft.highlight ?? category?.highlight ?? "none",
      buttons,
    };
  }

  // -- Render ----------------------------------------------------------------

  protected override render() {
    const draft = this._draft;
    const title = draft
      ? draft.name || (this._isNew ? "New notification" : "")
      : "Notification";
    return html`
      <hass-subpage
        .hass=${this.hass}
        .narrow=${this.narrow}
        .backCallback=${() => void this._back()}
      >
        ${subpageTitle(title)} ${draft ? this._renderToolbar(draft) : nothing}
        <div class="content">
          ${this._error
            ? html`<ha-alert alert-type="error">${this._error}</ha-alert>`
            : nothing}
          ${draft ? this._renderEditor(draft) : nothing}
        </div>
        ${draft
          ? html`<ha-button
              slot="fab"
              size="l"
              class="fab ${this._dirty ? "dirty" : ""}"
              .disabled=${this._saving}
              @click=${this._save}
            >
              <ha-icon slot="start" icon="mdi:content-save"></ha-icon>
              Save
            </ha-button>`
          : nothing}
      </hass-subpage>
    `;
  }

  private _renderToolbar(draft: EditorNotification) {
    const status = statusOf(
      draft,
      this._isNew ? undefined : this.state?.notifications[draft.id ?? ""],
    );
    return html`
      <div slot="toolbar-icon" class="toolbar">
        ${status && !this._isNew
          ? html`<span
              class="status-button"
              role="button"
              tabindex="0"
              title="Status"
              @click=${() => this._showStatus()}
              @keydown=${(ev: KeyboardEvent) => {
                if (ev.key === "Enter" || ev.key === " ") this._showStatus();
              }}
              >${renderStatus(status)}</span
            >`
          : renderStatus(status)}
        ${this.narrow
          ? nothing
          : html`<ha-icon-button
                id="undo"
                .label=${"Undo"}
                .disabled=${!this._undo.length}
                @click=${this._undoChange}
              >
                <ha-icon icon="mdi:undo"></ha-icon>
              </ha-icon-button>
              <ha-tooltip for="undo" placement="bottom"
                >Undo (Ctrl+Z)</ha-tooltip
              >
              <ha-icon-button
                id="redo"
                .label=${"Redo"}
                .disabled=${!this._redo.length}
                @click=${this._redoChange}
              >
                <ha-icon icon="mdi:redo"></ha-icon>
              </ha-icon-button>
              <ha-tooltip for="redo" placement="bottom"
                >Redo (Ctrl+Y)</ha-tooltip
              >`}
        <ha-switch
          id="enabled"
          .checked=${draft.enabled}
          @change=${(ev: Event) =>
            this._setEnabled((ev.target as HTMLInputElement).checked)}
        ></ha-switch>
        <ha-tooltip for="enabled" placement="bottom"
          >${draft.enabled ? "Enabled" : "Disabled"}</ha-tooltip
        >
        ${this._renderMenu(draft)}
      </div>
    `;
  }

  private _renderMenu(draft: EditorNotification) {
    const saved = !this._isNew;
    const runnable = saved && !this._dirty && draft.enabled;
    return html`<ha-dropdown @wa-select=${this._menu}>
      <ha-icon-button slot="trigger" .label=${"Menu"}>
        <ha-icon icon="mdi:dots-vertical"></ha-icon>
      </ha-icon-button>
      ${this.narrow
        ? html`<ha-dropdown-item value="undo" .disabled=${!this._undo.length}>
              <ha-icon slot="icon" icon="mdi:undo"></ha-icon>
              Undo
            </ha-dropdown-item>
            <ha-dropdown-item value="redo" .disabled=${!this._redo.length}>
              <ha-icon slot="icon" icon="mdi:redo"></ha-icon>
              Redo
            </ha-dropdown-item>
            <wa-divider></wa-divider>`
        : nothing}
      ${renderNotificationMenu({
        saved,
        runnable,
        enabled: draft.enabled,
        stepText: draft.steps.length > 1 ? ` (step ${this._step + 1})` : "",
        yaml: this._yaml ? "visual" : "yaml",
        yamlDisabled: !!this._yaml?.error,
      })}
    </ha-dropdown>`;
  }

  private _renderEditor(draft: EditorNotification) {
    const view = this._previewView();
    const count = this.hass ? listedEntities(this.hass, draft).length : 0;
    const preview = view
      ? html`<notification-center-view
          class="preview"
          .hass=${this.hass}
          .view=${view}
        ></notification-center-view>`
      : nothing;
    if (this._yaml) {
      const yaml = this._yaml;
      return html`
        ${preview}
        <ha-card outlined class="yaml">
          ${yaml.error
            ? html`<ha-alert alert-type="error">${yaml.error}</ha-alert>`
            : nothing}
          ${keyed(
            yaml.value,
            html`<ha-yaml-editor
              .hass=${this.hass}
              .defaultValue=${yaml.value}
              @value-changed=${this._yamlChanged}
            ></ha-yaml-editor>`,
          )}
        </ha-card>
      `;
    }
    return html`
      ${preview}
      ${this._panel("settings", "mdi:cog-outline", "Settings", undefined, () =>
        this._renderSettings(draft),
      )}
      ${this._panel(
        "entities",
        "mdi:format-list-checks",
        "Entities",
        count,
        () =>
          html`<nc-entities-block
            .hass=${this.hass}
            .narrow=${this.narrow}
            .draft=${draft}
            .category=${this._category()}
            @entities-changed=${(
              ev: CustomEvent<Partial<EditorNotification>>,
            ) => this._change(ev.detail)}
          ></nc-entities-block>`,
      )}
      ${this._renderSteps(draft)}
    `;
  }

  // What the YAML editor shows: the notification as it is saved.
  private _yamlValue(draft: EditorNotification): unknown {
    return toSaved(draft);
  }

  private _yamlChanged(
    ev: CustomEvent<{ value: unknown; isValid: boolean }>,
  ): void {
    ev.stopPropagation();
    const yaml = this._yaml;
    if (!yaml || !this._draft) return;
    const value = ev.detail.value as Partial<EditorNotification> | null;
    const error = !ev.detail.isValid
      ? "This is not valid YAML."
      : !value || typeof value !== "object" || Array.isArray(value)
        ? "The notification has to be a mapping."
        : !Array.isArray(value.steps) || !value.steps.length
          ? "The notification needs at least one step (steps)."
          : value.steps.some(
                (step) =>
                  !step ||
                  typeof step !== "object" ||
                  typeof step.message !== "string",
              )
            ? "Every step needs a message."
            : undefined;
    if (error) {
      this._yaml = { ...yaml, error };
      return;
    }
    const copy = JSON.parse(JSON.stringify(value)) as EditorNotification;
    copy.id = this._draft.id;
    copy.entities ??= [];
    copy.entity_groups ??= [];
    copy.enabled ??= true;
    for (const step of copy.steps) {
      step.buttons ??= [];
      step.activation ??= {
        type: "triggers",
        triggers: [],
        actions: { entity_action: false, ha_actions: [] },
      };
      step.activation.triggers ??= [];
    }
    this._set(
      toEditor(
        copy,
        (this.config?.notifications ?? []) as unknown as EditorNotification[],
        this.state?.notifications,
      ),
    );
    this._step = Math.min(this._step, this._draft!.steps.length - 1);
    this._yaml = { value: yaml.value };
  }

  private _panel(
    key: string,
    icon: string,
    header: string,
    count: number | undefined,
    content: () => unknown,
  ) {
    return block({
      icon,
      header,
      count,
      intro: BLOCK_INTROS[key],
      expanded: this._expanded.has(key),
      toggled: (expanded) => this._toggle(key, expanded),
      content: content(),
    });
  }

  private _toggle(key: string, expanded: boolean): void {
    const next = new Set(this._expanded);
    if (expanded) next.add(key);
    else next.delete(key);
    this._expanded = next;
  }

  // -- Settings block ------------------------------------------------------

  private _renderSettings(draft: EditorNotification) {
    const category = categoryOf(this.config!, draft as unknown as Notification);
    return html`<div class="block">
      <div class="row three">
        ${this._selector({ text: {} }, draft.name, "Name", (value) =>
          this._change({ name: (value as string) ?? "" }),
        )}
        ${iconSelect(
          draft.category,
          "Category",
          sortedCategories(this.config!.categories).map((item) => ({
            value: item.id,
            label: item.name,
            icon: item.icon || "mdi:shape-outline",
          })),
          (value) => this._changeCategory(value || "general"),
        )}
        ${this._selector(
          { icon: { placeholder: category?.icon ?? "mdi:bell" } },
          draft.icon ?? "",
          "Icon",
          (value) => this._change({ icon: (value as string) || null }),
        )}
      </div>
      <div class="row three">
        ${colorField(
          this.hass,
          this.config,
          draft.color,
          (value) => this._change({ color: value }),
          category?.color,
        )}
        ${highlightField(
          draft.highlight ?? undefined,
          category?.highlight ?? "none",
          (value) => this._change({ highlight: value ?? null }),
        )}
        ${this.config!.speakers.length
          ? chimeField(
              this.config,
              draft.chime,
              category?.chime ?? null,
              (value) => this._change({ chime: value }),
              {
                inherits: true,
              },
            )
          : nothing}
      </div>
      ${todoRow(this.hass, draft.todo, (value) => this._change({ todo: value }), category?.todo ?? null)}
    </div>`;
  }

  private _category() {
    return this._draft
      ? categoryOf(this.config!, this._draft as unknown as Notification)
      : undefined;
  }

  // Another category: its buttons are inherited from now on. The old
  // category's own buttons stay as the notification's own; the built-in
  // ones follow the new category.
  private _changeCategory(value: string): void {
    const draft = JSON.parse(JSON.stringify(this._draft)) as EditorNotification;
    const previous = this._category();
    const next = this.config!.categories.find((item) => item.id === value);
    draft.category = value;
    detachCategoryButtons(draft, previous, next);
    this._set(draft);
  }

  private _selector(
    selector: Record<string, unknown>,
    value: unknown,
    label: string,
    changed: (value: unknown) => void,
    options: FieldOptions = {},
  ) {
    return field(this.hass, selector, value, label, changed, options);
  }

  // -- Steps -----------------------------------------------------------------

  private _renderSteps(draft: EditorNotification) {
    const index = Math.min(this._step, draft.steps.length - 1);
    const step = draft.steps[index];
    const stored = this._storedItem()?.steps.find(
      (item) => item.id === step.id,
    );
    const savedStep =
      !!stored &&
      JSON.stringify(
        (stored as unknown as EditorStep).activation?.schedule ?? null,
      ) ===
        JSON.stringify(
          step.activation.type === "schedule" ? step.activation.schedule : null,
        );
    const expanded = new Set(
      [...this._expanded]
        .filter((key) => key.startsWith("step:"))
        .map((key) => key.slice(5)),
    );
    const count = draft.steps.length;
    // The steps with an active card now: their number is green.
    const live = new Set(
      (this.state?.notifications[draft.id ?? ""]?.cards ?? [])
        .filter((card) => card.status === "active")
        .map((card) => card.step_id),
    );
    // The tabs sit on the page, without a card around the step, like Home
    // Assistant's tabbed pages.
    return html`<div class="steps">
      <div class="tabs">
        <ha-tab-group
          @wa-tab-show=${(ev: CustomEvent<{ name: string }>) => {
            const next = Number(ev.detail.name);
            if (!Number.isNaN(next)) this._step = next;
          }}
        >
          ${draft.steps.map(
            (item, i) =>
              html`<ha-tab-group-tab
                slot="nav"
                panel=${String(i)}
                .active=${i === index}
                class="${item.enabled ? "" : "off"} ${item.id &&
                live.has(item.id)
                  ? "live"
                  : ""}"
              >
                ${count > 1
                  ? html`<span class="step-number">${i + 1}</span>`
                  : item.id && live.has(item.id)
                    ? html`<ha-icon
                        class="live-dot"
                        icon="mdi:circle-medium"
                        title="Active"
                      ></ha-icon>`
                    : nothing}
                <span class="step-label">${stepLabel(item, i)}</span>
              </ha-tab-group-tab>`,
          )}
        </ha-tab-group>
        <span class="spacer"></span>
        <ha-button appearance="outlined" size="s" @click=${this._addStep}>
          <ha-icon slot="start" icon="mdi:plus"></ha-icon>
          Add step
        </ha-button>
        <ha-dropdown
          @wa-select=${(ev: CustomEvent<{ item: { value: string } }>) =>
            this._stepMenu(ev.detail.item.value)}
        >
          <ha-icon-button slot="trigger" .label=${"Step menu"}>
            <ha-icon icon="mdi:dots-vertical"></ha-icon>
          </ha-icon-button>
          <ha-dropdown-item
            value="run_me"
            .disabled=${this._isNew ||
            this._dirty ||
            !draft.enabled ||
            !step.enabled}
          >
            <ha-icon slot="icon" icon="mdi:play"></ha-icon>
            Run this step for me
          </ha-dropdown-item>
          <ha-dropdown-item
            value="run"
            .disabled=${this._isNew ||
            this._dirty ||
            !draft.enabled ||
            !step.enabled}
          >
            <ha-icon slot="icon" icon="mdi:play"></ha-icon>
            Run this step for everyone
          </ha-dropdown-item>
          <ha-dropdown-item
            value="info"
            .disabled=${this._isNew || !this._storedStep(step.id)}
          >
            <ha-icon slot="icon" icon="mdi:list-status"></ha-icon>
            Step status
          </ha-dropdown-item>
          <ha-dropdown-item
            value="dismiss"
            .disabled=${this._isNew || !this._storedStep(step.id)}
          >
            <ha-icon slot="icon" icon="mdi:notification-clear-all"></ha-icon>
            Dismiss this step's notifications
          </ha-dropdown-item>
          <ha-dropdown-item value="duplicate">
            <ha-icon slot="icon" icon="mdi:content-duplicate"></ha-icon>
            Duplicate step
          </ha-dropdown-item>
          ${index > 0
            ? html`<ha-dropdown-item value="left">
                <ha-icon slot="icon" icon="mdi:arrow-left"></ha-icon>
                Move left
              </ha-dropdown-item>`
            : nothing}
          ${index < count - 1
            ? html`<ha-dropdown-item value="right">
                <ha-icon slot="icon" icon="mdi:arrow-right"></ha-icon>
                Move right
              </ha-dropdown-item>`
            : nothing}
          <wa-divider></wa-divider>
          ${this._blockItem(step, "snooze_when", "Snooze when")}
          ${this._blockItem(step, "mute_when", "Mute when")}
          <wa-divider></wa-divider>
          <ha-dropdown-item value="toggle">
            <ha-icon
              slot="icon"
              .icon=${step.enabled
                ? "mdi:stop-circle-outline"
                : "mdi:play-circle-outline"}
            ></ha-icon>
            ${step.enabled ? "Disable step" : "Enable step"}
          </ha-dropdown-item>
          ${count > 1
            ? html`<ha-dropdown-item value="delete" variant="danger">
                <ha-icon slot="icon" icon="mdi:delete"></ha-icon>
                Delete step
              </ha-dropdown-item>`
            : nothing}
        </ha-dropdown>
      </div>
      <div class="step">
        ${step.enabled
          ? nothing
          : html`<ha-alert alert-type="info">
              This step is disabled.
              <ha-button
                slot="action"
                appearance="plain"
                size="s"
                @click=${() => this._stepMenu("toggle")}
              >
                Enable
              </ha-button>
            </ha-alert>`}
        <nc-step-editor
          .hass=${this.hass}
          .narrow=${this.narrow}
          .step=${step}
          .notificationId=${draft.id}
          .stepIndex=${index}
          .stepCount=${draft.steps.length}
          .saved=${savedStep}
          .expanded=${expanded}
          .entities=${this.hass ? listedEntities(this.hass, draft) : []}
          .entityActions=${buttonsWithEntityActions(draft)}
          .category=${this._category()}
          .modes=${this.config?.modes ?? []}
          .config=${this.config}
          .notification=${draft}
          .sleepers=${sleepersOf(this.config?.people)}
          .sensor=${this._isNew ? undefined : this._sensor()}
          .liveMode=${this.state?.mode}
          .livePeople=${this.state?.people}
          @value-changed=${(ev: CustomEvent<{ value: EditorStep }>) => {
            ev.stopPropagation();
            this._changeStep(index, ev.detail.value);
          }}
          @block-toggled=${(
            ev: CustomEvent<{ block: string; expanded: boolean }>,
          ) => this._toggle(`step:${ev.detail.block}`, ev.detail.expanded)}
        ></nc-step-editor>
      </div>
    </div>`;
  }

  private _addStep(): void {
    const steps = [...this._draft!.steps, newStep()];
    this._change({ steps });
    this._step = steps.length - 1;
  }

  // An optional block of the step in its menu, ticked while it is on; a
  // block that is off but holds something shows how much.
  private _blockItem(
    step: EditorStep,
    key: "snooze_when" | "mute_when",
    name: string,
  ) {
    const block = step[key];
    const held =
      block.triggers.length +
      (block.actions.entity_action ? 1 : 0) +
      block.actions.ha_actions.length;
    return html`<ha-dropdown-item value=${key}>
      <ha-icon
        slot="icon"
        .icon=${block.enabled
          ? "mdi:checkbox-marked"
          : "mdi:checkbox-blank-outline"}
      ></ha-icon>
      ${name}${!block.enabled && held ? ` · ${held}` : ""}
    </ha-dropdown-item>`;
  }

  private async _stepMenu(action: string): Promise<void> {
    const draft = this._draft!;
    const index = this._step;
    const steps = [...draft.steps];
    const step = steps[index];
    switch (action) {
      case "run":
        await this._run(() => this._call("trigger", { step: index + 1 }));
        return;
      case "run_me":
        await this._run(() =>
          this._call("trigger", { step: index + 1, only_me: true }),
        );
        return;
      case "info":
        this._showStatus(step.id);
        return;
      case "dismiss":
        // Only what is open: the step keeps its next occurrence.
        if (step.id && draft.id) {
          const [notificationId, stepId] = [draft.id, step.id];
          await this._run(() => dismissAll(this.hass!, notificationId, stepId));
        }
        return;
      case "duplicate": {
        const copy = JSON.parse(JSON.stringify(step)) as EditorStep;
        copy.id = newId();
        // A category's custom button is linked by its id: it keeps it.
        const linked = new Set(
          (this._category()?.buttons ?? [])
            .filter((b) => b.type === "custom")
            .map((b) => b.id),
        );
        copy.buttons = copy.buttons.map((button) =>
          linked.has(button.id) ? { ...button } : { ...button, id: newId() },
        );
        steps.splice(index + 1, 0, copy);
        this._change({ steps });
        this._step = index + 1;
        return;
      }
      case "left":
      case "right": {
        const target = action === "left" ? index - 1 : index + 1;
        [steps[index], steps[target]] = [steps[target], steps[index]];
        this._change({ steps });
        this._step = target;
        return;
      }
      case "toggle":
        steps[index] = { ...step, enabled: !step.enabled };
        this._change({ steps });
        return;
      case "snooze_when":
      case "mute_when": {
        // Off, the block keeps what it holds, but nothing of it runs.
        const on = !step[action].enabled;
        steps[index] = { ...step, [action]: { ...step[action], enabled: on } };
        this._change({ steps });
        if (on)
          this._toggle(
            `step:${action === "snooze_when" ? "snooze" : "mute"}`,
            true,
          );
        return;
      }
      case "delete":
        if (
          await confirmDialog(this, {
            title: `Delete step ${index + 1}?`,
            text: "Its open notifications are deleted when the notification is saved.",
            confirm: "Delete",
            destructive: true,
          })
        ) {
          steps.splice(index, 1);
          this._change({ steps });
          this._step = Math.max(0, index - 1);
        }
        return;
    }
  }

  // -- Actions ---------------------------------------------------------------

  private _sensor(): string | undefined {
    return (
      this.state?.notifications[this._draft?.id ?? ""]?.entity_id ?? undefined
    );
  }

  private async _call(
    service: string,
    data: Record<string, unknown> = {},
  ): Promise<void> {
    const entityId = this._sensor();
    if (!entityId)
      throw new Error("The notification's sensor is not there yet.");
    await this.hass!.callService!(DOMAIN, service, {
      entity_id: entityId,
      ...data,
    });
  }

  private async _setEnabled(enabled: boolean): Promise<void> {
    const draft = this._draft!;
    if (this._isNew) {
      this._change({ enabled });
      return;
    }
    await this._run(async () => {
      await this.hass!.callWS({
        type: `${DOMAIN}/notification/set_enabled`,
        notification_id: draft.id,
        enabled,
      });
      // Saved at once: not a change to save.
      this._draft = { ...this._draft!, enabled };
      const original = JSON.parse(this._original) as EditorNotification;
      this._original = JSON.stringify({ ...original, enabled });
    });
  }

  private async _menu(
    ev: CustomEvent<{ item: { value: string } }>,
  ): Promise<void> {
    const draft = this._draft!;
    switch (ev.detail.item.value) {
      case "undo":
        this._undoChange();
        return;
      case "redo":
        this._redoChange();
        return;
      case "yaml":
        this._yaml = { value: this._yamlValue(draft) };
        return;
      case "visual":
        this._yaml = undefined;
        return;
      case "info":
        this._showStatus();
        return;
      case "more_info":
        openMoreInfo(this, this._sensor());
        return;
      case "run":
      case "run_me": {
        const onlyMe = ev.detail.item.value === "run_me";
        await this._run(() =>
          runNow(this.hass!, this._sensor(), this._step + 1, onlyMe),
        );
        return;
      }
      case "dismiss":
        await this._run(() => dismissAll(this.hass!, draft.id ?? ""));
        return;
      case "dismiss_step": {
        // A step without an id is not saved yet: nothing of it is open.
        const stepId = draft.steps[this._step]?.id;
        if (stepId)
          await this._run(() => dismissAll(this.hass!, draft.id ?? "", stepId));
        return;
      }
      case "duplicate":
        if (this._dirty && !(await this._confirmLeave())) return;
        await this._run(async () => {
          const copy = await this.hass!.callWS<Notification>({
            type: `${DOMAIN}/notification/duplicate`,
            notification_id: draft.id,
          });
          await this.hass!.callWS({
            type: `${DOMAIN}/notification/set_enabled`,
            notification_id: copy.id,
            enabled: false,
          });
          this._original = JSON.stringify(this._draft);
          await this._guard.navigate(
            `${this.base}/settings/notifications/${copy.id}`,
          );
        });
        return;
      case "toggle":
        await this._setEnabled(!draft.enabled);
        return;
      case "delete":
        if (
          await confirmDialog(this, {
            title: `Delete ${draft.name}?`,
            text: "The notification, its open notifications and its sensor are deleted.",
            confirm: "Delete",
            destructive: true,
          })
        ) {
          await this._run(async () => {
            await this.hass!.callWS({
              type: `${DOMAIN}/item/delete`,
              section: "notifications",
              item_id: draft.id,
            });
            this._original = JSON.stringify(this._draft);
            await this._guard.navigate(`${this.base}/settings`);
          });
        }
        return;
    }
  }

  private async _save(): Promise<void> {
    const draft = this._draft;
    if (!draft || !this.hass) return;
    if (!draft.name.trim()) {
      this._error = "The notification needs a name (Settings).";
      this._toggle("settings", true);
      return;
    }
    this._saving = true;
    this._error = undefined;
    try {
      const data = toSaved(draft);
      const item = this._isNew
        ? await this.hass.callWS<Notification>({
            type: `${DOMAIN}/item/create`,
            section: "notifications",
            data,
          })
        : await this.hass.callWS<Notification>({
            type: `${DOMAIN}/item/update`,
            section: "notifications",
            item_id: draft.id,
            data,
          });
      const notifications = [
        ...(this.config?.notifications ?? []).filter(
          (other) => other.id !== item.id,
        ),
        item,
      ];
      this._stored = JSON.stringify(item);
      this._draft = toEditor(
        item as unknown as EditorNotification,
        notifications as unknown as EditorNotification[],
        this.state?.notifications,
      );
      this._original = JSON.stringify(this._draft);
      if (this._isNew) {
        this._loadedFor = item.id;
        await this._guard.navigate(
          `${this.base}/settings/notifications/${item.id}`,
          true,
        );
      }
    } catch (err) {
      const text = errorText(err);
      const target = errorTarget(text);
      this._error = errorWithPlace(text, target);
      // HA's own toast, as its automation editor shows on a failed save.
      this.dispatchEvent(
        new CustomEvent("hass-notification", {
          detail: { message: this._error },
          bubbles: true,
          composed: true,
        }),
      );
      if (target.step !== undefined && target.step < draft.steps.length) {
        this._step = target.step;
        if (target.block) this._toggle(`step:${target.block}`, true);
      }
      void this.updateComplete.then(() =>
        this.renderRoot
          .querySelector("ha-alert[alert-type='error']")
          ?.scrollIntoView({ behavior: "smooth", block: "center" }),
      );
    } finally {
      this._saving = false;
    }
  }

  private async _confirmLeave(): Promise<boolean> {
    return confirmDialog(this, {
      title: "Leave without saving?",
      text: "The changes of this notification are lost.",
      confirm: "Leave",
      dismiss: "Stay",
      destructive: true,
    });
  }

  private async _back(): Promise<void> {
    if (this._dirty && !(await this._confirmLeave())) return;
    this._original = JSON.stringify(this._draft);
    await this._guard.navigate(`${this.base}/settings`);
  }

  private async _run(task: () => Promise<unknown>): Promise<void> {
    this._error = undefined;
    try {
      await task();
    } catch (err) {
      this._error = errorText(err);
    }
  }

  static override styles = [ACTION_SLOT_STYLES, NOTIFICATION_EDITOR_STYLES];
}

declare global {
  interface HTMLElementTagNameMap {
    "nc-notification-editor": NcNotificationEditor;
  }
}
