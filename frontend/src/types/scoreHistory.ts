/** Health score history (V1-02). Mirrors backend/app/schemas/score_history.py. */
import type { HealthScore } from "@/types/actions";

export interface ScorePoint extends HealthScore {
  /** Monday of the week this score stands for. */
  week: string;
}

export interface ScoreChange {
  comparison: "compared" | "no_previous_week" | "not_comparable";
  previous_date: string | null;
  delta: number | null;
  /** Null when the score did not move. */
  reason: "findings_resolved" | "new_findings" | "savings_realized" | "other" | null;
  findings_resolved: number;
  new_findings: number;
  /** Per month, in `currency`. Null when an exchange rate is missing. */
  savings_realized: string | null;
  currency: string;
}

export interface ScoreHistory {
  /** Free plan: the latest score only, without the change. */
  redacted: boolean;
  /** Oldest first. A week without a scan is absent. */
  points: ScorePoint[];
  change: ScoreChange | null;
}
