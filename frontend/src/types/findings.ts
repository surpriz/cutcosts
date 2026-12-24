/** Unified findings (V0-09, V0-10). Mirrors backend/app/schemas/finding.py. */

export const FINDING_STATUSES = ["open", "acknowledged", "snoozed", "resolved", "ignored"] as const;
export type FindingStatus = (typeof FINDING_STATUSES)[number];

/** Statuses a user can set. "resolved" only comes from a scan. */
export type ManualFindingStatus = Exclude<FindingStatus, "resolved">;

export const ENVIRONMENTS = ["prod", "staging", "dev", "unknown"] as const;
export type Environment = (typeof ENVIRONMENTS)[number];

export type Severity = "critical" | "high" | "medium" | "low";
export type ActionType = "delete" | "optimize" | "secure" | "defend";

export interface Finding {
  id: string;
  cloud_account_id: string;
  resource_pk: string;
  resource_type: string;
  control_id: string;
  title_en: string;
  title_fr: string;
  action_type: ActionType;
  finding_category: string;
  severity: Severity;
  environment: Environment;
  environment_locked: boolean;
  status: FindingStatus;
  snoozed_until: string | null;
  ignore_reason: string | null;
  /** Decimal as a string. */
  monthly_saving: string;
  currency: string;
  priority_score: string;
  first_seen_at: string;
  last_seen_at: string;
  resolved_at: string | null;
  /** True on a free plan: the fields below are null. */
  redacted: boolean;
  resource_identifier: string | null;
  resource_name: string | null;
  region: string | null;
  owner: string | null;
  owner_locked: boolean | null;
  monthly_cost: string | null;
  evidence: Record<string, unknown> | null;
  fix_guidance: Record<string, unknown> | null;
}

export interface FindingPage {
  items: Finding[];
  total: number;
  limit: number;
  offset: number;
  redacted: boolean;
}

export interface FindingFilters {
  status?: FindingStatus[];
  action_type?: ActionType;
  environment?: Environment;
  cloud_account_id?: string;
  limit?: number;
  offset?: number;
}

export interface StatusChange {
  status: ManualFindingStatus;
  reason?: string;
  /** ISO 8601, in the future. */
  snoozed_until?: string;
}

export interface ResourceCorrection {
  environment?: Environment;
  owner?: string;
}

export interface CorrectedResource {
  id: string;
  resource_type: string;
  environment: Environment;
  environment_locked: boolean;
  owner: string;
  owner_locked: boolean;
  findings_updated: number;
}
