import type { Finding, FindingFilters, FindingStatus, ManualFindingStatus } from "@/types/findings";

/** Status filters offered in the list. "active" is what still needs work. */
export const STATUS_VIEWS = {
  active: ["open", "acknowledged", "snoozed"],
  ignored: ["ignored"],
  resolved: ["resolved"],
} as const satisfies Record<string, readonly FindingStatus[]>;
export type StatusView = keyof typeof STATUS_VIEWS;

/**
 * What a user may do from a given status. A resolved finding is closed by
 * the scan that no longer saw it: nothing to change by hand.
 */
export function availableStatusActions(status: FindingStatus): ManualFindingStatus[] {
  switch (status) {
    case "open":
      return ["acknowledged", "snoozed", "ignored"];
    case "acknowledged":
      return ["open", "snoozed", "ignored"];
    case "snoozed":
    case "ignored":
      return ["open"];
    case "resolved":
      return [];
  }
}

/** Value the API gives to a resource nobody owns. Never shown as is. */
export const UNASSIGNED_OWNER = "unassigned";

/** Name, identifier and region, without repeating a name the identifier holds. */
export function resourceLabel(
  finding: Pick<Finding, "resource_name" | "resource_identifier" | "region">
): string {
  const { resource_name: name, resource_identifier: id, region } = finding;
  const names =
    name && id ? (id.includes(name) ? [id] : name.includes(id) ? [name] : [name, id]) : [name, id];
  return [...names, region].filter(Boolean).join(" · ");
}

/** End of a snooze N days from `now`, as an ISO string in UTC. */
export function snoozeUntil(days: number, now: Date = new Date()): string {
  if (!Number.isInteger(days) || days < 1) {
    throw new RangeError("A snooze lasts at least one day");
  }
  return new Date(now.getTime() + days * 24 * 60 * 60 * 1000).toISOString();
}

/** Query string of the list endpoint. Repeated `status` for several values. */
export function findingsQuery(filters: FindingFilters = {}): string {
  const params = new URLSearchParams();
  for (const status of filters.status ?? []) params.append("status", status);
  if (filters.action_type) params.set("action_type", filters.action_type);
  if (filters.environment) params.set("environment", filters.environment);
  if (filters.cloud_account_id) params.set("cloud_account_id", filters.cloud_account_id);
  if (filters.limit !== undefined) params.set("limit", String(filters.limit));
  if (filters.offset !== undefined) params.set("offset", String(filters.offset));
  const query = params.toString();
  return query ? `?${query}` : "";
}
