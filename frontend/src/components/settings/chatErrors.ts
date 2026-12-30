import { APIError } from "@/lib/api";

/** Refusals the server explains with a code. Anything else is "other". */
const CODES = [
  "plan_without_chat",
  "service_closed",
  "vault_unavailable",
  "too_many_channels",
  "channel_gone",
  "channel_unreachable",
  "slack_unreachable",
  "slack_refused",
  "slack_scope",
  "slack_expired",
  "teams_address",
  "teams_retired",
  "teams_not_open",
] as const;

export function chatErrorKey(cause: unknown): `errors.${(typeof CODES)[number] | "other"}` {
  const code = cause instanceof APIError && CODES.find((known) => known === cause.message);
  return `errors.${code || "other"}`;
}
