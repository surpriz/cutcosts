import type { Locale } from "@/i18n/config";

export const ALERT_KINDS = ["new_findings", "snooze_expired", "weekly_digest"] as const;
export type AlertKind = (typeof ALERT_KINDS)[number];

export type AlertPreferences = Record<AlertKind, boolean> & { locale: Locale };

export interface AlertRule {
  id: string;
  match: string;
  address: string;
  // An outside address receives nothing before it agreed.
  status: "active" | "pending" | "declined";
  is_member: boolean;
}

export interface AlertRuleCreate {
  match: string;
  address: string;
  locale: Locale;
}

export interface NotificationSettings {
  available: boolean;
  can_edit_rules: boolean;
  preferences: AlertPreferences;
  rules: AlertRule[];
  known_owners: string[];
}
