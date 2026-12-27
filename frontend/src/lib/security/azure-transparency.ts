/**
 * Groups what the Azure role leaves out into plain-language categories, for the
 * transparency screen and the /security page.
 *
 * Only the wording lives here. The permissions come from AZURE_ROLE, generated
 * from the role template. An exclusion that fits no category is still shown,
 * under "other", and a test fails so that someone names it.
 */
import { AZURE_ROLE } from "./facts";

const CATEGORIES: [string, RegExp][] = [
  ["images", /registries\/pull/i],
  ["deployments", /^Microsoft\.Resources\/.*deployment(s|Stacks\w*)\//i],
  ["code", /runbooks\/content|configurations\/content|deploymentScripts|contentItems/i],
  [
    "keys",
    /keys?\/|token|secret|credential|appsettings|connectionstrings|publishxml|publishingusers|hostruntime|namedValues|variables|passwordHashes/i,
  ],
  ["logs", /logs?\/|logFiles|query|queries|snapshots|jobs\/|watchers|syncjobs|reports\/content/i],
];

export function azureCategory(operation: string): string {
  return CATEGORIES.find(([, pattern]) => pattern.test(operation))?.[0] ?? "other";
}

/** Excluded operations by category, in a fixed order, "other" last. */
export function azureExclusions(
  operations: readonly string[] = AZURE_ROLE.notActions
): [string, string[]][] {
  return ["logs", "keys", "images", "code", "deployments", "other"]
    .map((name): [string, string[]] => [
      name,
      operations.filter((operation) => azureCategory(operation) === name),
    ])
    .filter(([, list]) => list.length > 0);
}

/** True when the role can change nothing. */
export function azureIsReadOnly(actions: readonly string[] = AZURE_ROLE.actions): boolean {
  return actions.length > 0 && actions.every((action) => /\/read$/i.test(action));
}

/** True when the role has no access to what is stored inside the services. */
export function azureReadsNoData(dataActions: readonly string[] = AZURE_ROLE.dataActions): boolean {
  return dataActions.length === 0;
}
