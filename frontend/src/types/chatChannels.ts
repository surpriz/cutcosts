import type { Locale } from "@/i18n/config";
import type { AlertPreferences } from "@/types/notifications";

export type ChatServiceName = "slack" | "teams";

/** A connected channel. Its address is a secret: the server never sends it. */
export interface ChatChannel {
  id: string;
  service: ChatServiceName;
  name: string;
  workspace_name: string | null;
  // "broken": it refused the last message, its alerts go to the owners by email.
  status: "connected" | "broken";
  preferences: AlertPreferences;
}

export interface ChatChannels {
  // False when the plan has no Slack or Teams alert: channels can only be removed.
  available: boolean;
  can_edit: boolean;
  services: ChatServiceName[];
  channels: ChatChannel[];
}

export interface TeamsConnection {
  name: string;
  url: string;
  locale: Locale;
}
