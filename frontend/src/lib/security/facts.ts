/**
 * Facts shown on the public "Security & data" page (/security).
 *
 * Every value here is a public claim. Change it only when the code or the
 * infrastructure has changed first, never the other way round.
 */
import awsRolePermissions from "./aws-role-permissions.json";
import azureRolePermissions from "./azure-role-permissions.json";

/**
 * Permissions of the read-only role CutCosts assumes in a customer AWS account
 * (V0-04). Generated from infra/aws/cutcosts-readonly-role.yaml: change the
 * template, then run backend/scripts/sync_aws_role_permissions.py.
 */
export const AWS_ROLE = {
  managedPolicies: awsRolePermissions.managedPolicies,
  allow: awsRolePermissions.allow,
  deny: awsRolePermissions.deny,
} as const;

/**
 * Permissions of the custom role CutCosts gets on a customer subscription
 * (V1-10). Generated from backend/app/assets/azure/cutcosts-readonly-role.json:
 * change the template, then run backend/scripts/sync_azure_role_permissions.py.
 */
export const AZURE_ROLE = {
  actions: azureRolePermissions.actions,
  notActions: azureRolePermissions.notActions,
  dataActions: azureRolePermissions.dataActions as string[],
} as const;

/** Actions grouped by AWS service prefix (`ec2`, `s3`…), in their original order. */
export function awsActionsByService(actions: readonly string[]): [string, string[]][] {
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

/** Executive reports are kept this long: RETENTION_MONTHS in backend/app/domain/report.py. */
export const REPORT_RETENTION_MONTHS = 24;

/**
 * True while any cloud account still connects with long-lived keys
 * (`connection_method = legacy_keys`). Set to false only once the last
 * legacy_keys account is migrated (V0-04 for AWS, V1-10 / V2-13 / V3-04 for
 * the frozen providers). While true, the page must not claim that no secret
 * is stored.
 */
export const LEGACY_KEYS_IN_USE = true;
