/**
 * Facts shown on the public "Security & data" page (/security).
 *
 * Every value here is a public claim. Change it only when the code or the
 * infrastructure has changed first, never the other way round.
 */
import awsScanPolicy from "./aws-scan-policy.json";

/**
 * The IAM policy CutCosts asks for on AWS. Single source of truth: the
 * account setup screen copies it, /security lists it, and the CloudFormation
 * template of V0-04 must be generated from this file.
 */
export const AWS_SCAN_POLICY = awsScanPolicy;

export const AWS_SCAN_POLICY_JSON = JSON.stringify(awsScanPolicy, null, 2);

export function awsPolicyActions(policy: typeof awsScanPolicy = awsScanPolicy): string[] {
  return policy.Statement.flatMap((statement) => statement.Action);
}

/** Actions grouped by AWS service prefix (`ec2`, `s3`…), in policy order. */
export function awsActionsByService(actions: string[] = awsPolicyActions()): [string, string[]][] {
  const groups = new Map<string, string[]>();
  for (const action of actions) {
    const service = action.split(":")[0] ?? action;
    groups.set(service, [...(groups.get(service) ?? []), action]);
  }
  return Array.from(groups.entries());
}

/**
 * Production hosting, confirmed by Jérôme on 20/12/2026. `countryCode` is an
 * ISO 3166 code, translated on the page with Intl.DisplayNames.
 */
export const HOSTING = {
  provider: "Amazon Web Services (AWS)",
  region: "eu-north-1",
  city: "Stockholm",
  countryCode: "SE",
} as const;

/** Scan data is deleted at most this many days after the account is deleted. */
export const RETENTION_DAYS_AFTER_DELETION = 30;

/**
 * True while any cloud account still connects with long-lived keys
 * (`connection_method = legacy_keys`). Set to false only once the last
 * legacy_keys account is migrated (V0-04 for AWS, V1-10 / V2-13 / V3-04 for
 * the frozen providers). While true, the page must not claim that no secret
 * is stored.
 */
export const LEGACY_KEYS_IN_USE = true;
