import type { Locale } from "@/i18n/config";

export const ALERT_KINDS = ["new_findings", "snooze_expired", "weekly_digest"] as const;
export type AlertKind = (typeof ALERT_KINDS)[number];

export type AlertPreferences = Record<AlertKind, boolean> & { locale: Locale };

export interface AlertRule {
  id: string;
  match: string;
  address: string;
  // An outside address receives nothing before it agreed.
  // "broken": the chat channel refused the last message.
  status: "active" | "pending" | "declined" | "broken";
  channel: "email" | "slack" | "teams";
  is_member: boolean;
}

/** To an email address, or to a connected chat channel. */
export type AlertRuleCreate = { match: string; locale: Locale } & (
  | { address: string }
  | { channel_id: string }
);

export interface NotificationSettings {
  available: boolean;
  can_edit_rules: boolean;
  preferences: AlertPreferences;
  rules: AlertRule[];
  known_owners: string[];
}
