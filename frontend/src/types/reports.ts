/** Executive reports (V1-03). Mirrors backend/app/schemas/report.py. */

export type ReportLocale = "en" | "fr";

export interface Report {
  id: string;
  /** Closed month, "2026-12". */
  period: string;
  locale: ReportLocale;
  status: "pending" | "ready" | "failed";
  requested_at: string;
}

export interface ReportSettings {
  locale: ReportLocale;
  can_change_locale: boolean;
  /** Null for a member who is not an owner: only owners get the email. */
  monthly_email: boolean | null;
}

export interface ReportList {
  redacted: boolean;
  items: Report[];
  settings: ReportSettings | null;
  next_period: string | null;
  can_generate: boolean;
}

export interface ReportSettingsChange {
  locale?: ReportLocale;
  monthly_email?: boolean;
}
