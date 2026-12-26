import type { OrphanResource } from "@/types";

/**
 * Findings that show a resource serves nothing. Only these may lead to the word
 * "delete": everything else is a sizing, pricing or configuration remark about
 * something that may well be in production.
 */
const UNUSED = new Set([
  "deleted_instance_snapshot",
  "empty",
  "empty_table",
  "fargate_no_profiles",
  "idle_running",
  "idle_task_no_traffic",
  "inactive",
  "inactive_service_zero_desired",
  "never_connected",
  "never_invoked",
  "never_used",
  "no_healthy_targets",
  "no_listeners",
  "no_routes",
  "no_target_groups",
  "no_worker_nodes",
  "routes_not_associated",
  "unassociated",
  "unattached",
  "unused_file_shares",
  "volume_deleted",
  "zero_traffic",
]);

/** AWS types that name the finding themselves. */
const UNUSED_TYPES = new Set([
  "ebs_snapshot_orphaned",
  "ebs_volume_unattached",
  "elastic_ip_unassociated",
]);

type Advised = Pick<OrphanResource, "resource_type" | "resource_metadata">;

export function looksUnused({ resource_type, resource_metadata }: Advised): boolean {
  return UNUSED.has(resource_metadata?.orphan_type) || UNUSED_TYPES.has(resource_type);
}

/** What to do about a detection, when the scanner gives no advice of its own. */
export function adviceFor(resource: Advised): string {
  if (looksUnused(resource)) {
    return "Check with its owner that nothing needs it, back up what matters, then delete it.";
  }
  if (resource.resource_metadata?.orphan_type === "zero_invocations") {
    return "Ask its owner before anything else: some functions only run on rare events, such as a deployment or an incident.";
  }
  const reason = String(
    resource.resource_metadata?.orphan_reason ?? resource.resource_metadata?.why_orphaned ?? ""
  ).trim();
  const remark = reason && !/[.!?]$/.test(reason) ? `${reason}.` : reason;
  return `${remark} Nothing shows that this resource is unused: do not delete it.`.trim();
}

/** In dollars a month. Below this, reading the line costs more than it saves. */
export const MINOR_SAVING = 1;

/** A free plan does not receive the amount: unknown is not minor. */
export function isMinor({
  estimated_monthly_cost: saving,
}: Pick<OrphanResource, "estimated_monthly_cost">): boolean {
  return saving !== null && saving < MINOR_SAVING;
}
