/**
 * Cloud providers that accept NEW connections.
 *
 * GCP and Microsoft 365 are frozen until they can connect without a stored
 * secret, and Azure opens environment by environment: existing accounts keep working, new ones are refused by the
 * API. Keep this in sync with ENABLED_PROVIDERS on the backend.
 */
export const ALL_PROVIDERS = ["aws", "azure", "gcp", "microsoft365"] as const;
export type CloudProvider = (typeof ALL_PROVIDERS)[number];

/** Short names, the same in every language. */
const SHORT_NAMES: Record<string, string> = {
  aws: "AWS",
  azure: "Azure",
  gcp: "GCP",
  microsoft365: "Microsoft 365",
};

export function providerName(provider: string): string {
  return SHORT_NAMES[provider] ?? provider;
}

export function parseEnabledProviders(raw: string | undefined): CloudProvider[] {
  const wanted = (raw ?? "aws")
    .split(",")
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean);
  const enabled = ALL_PROVIDERS.filter((provider) => wanted.includes(provider));
  return enabled.length > 0 ? enabled : ["aws"];
}

export const ENABLED_PROVIDERS: CloudProvider[] = parseEnabledProviders(
  process.env.NEXT_PUBLIC_ENABLED_PROVIDERS
);

export function isProviderEnabled(provider: string): boolean {
  return ENABLED_PROVIDERS.includes(provider as CloudProvider);
}

/** True for an account that stores no key: AWS by role, Azure by consent. */
export function connectsWithoutKeys(account: { connection_method?: string }): boolean {
  return (account.connection_method ?? "legacy_keys") !== "legacy_keys";
}
