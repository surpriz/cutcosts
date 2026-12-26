/** Priority actions (V0-12). Mirrors backend/app/schemas/action.py. */
import type { Finding, Severity } from "@/types/findings";

export interface HealthScore {
  score: number;
  risk_penalty: string;
  waste_penalty: string;
  /** The monthly bill is unknown: the score only reflects risk. */
  partial: boolean;
  /** Some checks could not run: the real score may be lower. */
  checks_incomplete: boolean;
  date: string;
}

export interface ClosedFlaw {
  control_id: string;
  title_en: string;
  title_fr: string;
  severity: Severity;
}

export interface PriorityAction {
  finding: Finding;
  /** Flaws of the same resource that disappear with it. */
  closes: ClosedFlaw[];
  /** Decimal as a string, in `currency`. */
  monthly_saving: string;
  currency: string;
  priority_score: string;
}

export interface TypeSaving {
  resource_type: string;
  findings: number;
  /** Null when an exchange rate is missing. */
  monthly_saving: string | null;
}

export interface ActionPage {
  items: PriorityAction[];
  total: number;
  limit: number;
  offset: number;
  redacted: boolean;
  /** Actions withheld from a free account. */
  hidden: number;
  health_score: HealthScore | null;
  currency: string;
  /** Null when an exchange rate is missing. */
  total_monthly_saving: string | null;
  /** Part of the saving that comes from resources of no use. */
  total_monthly_waste: string | null;
  /** In `currency`, biggest first. Same content on every plan. */
  saving_by_resource_type: TypeSaving[];
  flaws_by_severity: Record<Severity, number>;
  /** Day of the ECB rates used, null when nothing was converted. */
  fx_date: string | null;
}
