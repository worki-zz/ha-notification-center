// The Todo app row of a category's and a notification's settings: whether
// its notifications show in the todo app as tasks, and the list and assignee
// a task starts with (the todo app may change both per task). In a
// notification each field starts with Default, the category's value.

import { html, nothing } from "lit";

import { type TodoSettings } from "../shared/config";
import type { HomeAssistant } from "../shared/types";
import { field, inheritField } from "./fields";

const ON_OFF = [
  { value: "on", label: "On" },
  { value: "off", label: "Off" },
];

function entityName(hass: HomeAssistant | undefined, entityId: string | null | undefined): string | undefined {
  if (!entityId) return undefined;
  const state = hass?.states?.[entityId] as { attributes?: { friendly_name?: string } } | undefined;
  return state?.attributes?.friendly_name ?? entityId;
}

/**
 * Todo app, List and Assignee. ``inherited``: the category's settings, in a
 * notification (then every field can be Default); left out in a category.
 */
export function todoRow(
  hass: HomeAssistant | undefined,
  value: Partial<TodoSettings> | null | undefined,
  changed: (value: Partial<TodoSettings>) => void,
  inherited?: TodoSettings | null,
) {
  const own = value ?? {};
  const inherits = inherited !== undefined;
  const set = (patch: Partial<TodoSettings>) => changed({ ...own, ...patch });
  const enabled = own.enabled ?? (inherits ? Boolean(inherited?.enabled) : false);
  const toggle = inherits
    ? inheritField(
        undefined,
        ON_OFF,
        own.enabled === undefined || own.enabled === null ? undefined : own.enabled ? "on" : "off",
        inherited?.enabled ? "On" : "Off",
        "Todo app",
        (picked) => set({ enabled: picked === undefined ? null : picked === "on" }),
      )
    : field(
        hass,
        { select: { mode: "dropdown", options: ON_OFF } },
        enabled ? "on" : "off",
        "Todo app",
        (picked) => set({ enabled: picked === "on" }),
      );
  const defaultText = (entityId: string | null | undefined, empty: string) =>
    inherits ? `Default: ${entityName(hass, entityId) ?? empty}` : `Empty: ${empty}`;
  // Home Assistant's entity pickers have their label above the field, so
  // List and Assignee get a row of their own under the Todo app choice.
  return html`<div class="row three">
      ${toggle}
      <div></div>
      <div></div>
    </div>
    ${enabled
      ? html`<div class="row">
          ${field(
            hass,
            { entity: { filter: { domain: "todo" } } },
            own.list ?? "",
            "Todo app list",
            (picked) => set({ list: (picked as string) || null }),
            { helper: own.list ? undefined : defaultText(inherited?.list, "the todo app's default list") },
          )}
          ${field(
            hass,
            { entity: { filter: { domain: "person" } } },
            own.assignee ?? "",
            "Todo app assignee",
            (picked) => set({ assignee: (picked as string) || null }),
            { helper: own.assignee ? undefined : defaultText(inherited?.assignee, "nobody") },
          )}
        </div>`
      : nothing}`;
}
