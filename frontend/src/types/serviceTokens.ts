export const TOKEN_SERVICES = ["slack", "teams", "openai", "anthropic", "github"] as const;
export type TokenServiceName = (typeof TOKEN_SERVICES)[number];

/** What the server tells about a token. The token itself never comes back. */
export interface ServiceToken {
  id: string;
  service: TokenServiceName;
  last_four: string;
  created_at: string;
  rotated_at: string | null;
  last_used_at: string | null;
}

export interface ServiceTokens {
  // False on a free plan: tokens can then only be revoked.
  can_write: boolean;
  services: TokenServiceName[];
  tokens: ServiceToken[];
}
