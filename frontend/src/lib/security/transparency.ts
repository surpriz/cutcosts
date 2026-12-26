/**
 * Groups the permissions of the AWS role into plain-language categories for
 * the onboarding transparency screen (V0-05).
 *
 * Only the wording lives here. The permissions come from AWS_ROLE, generated
 * from the CloudFormation template. An action whose service has no category is
 * still shown, under "other", and a test fails so that someone names it.
 */
export const READ_CATEGORIES: Record<string, string> = {
  ce: "costs",
  pricing: "costs",
  cloudwatch: "metrics",
  s3: "storage",
};

export const NEVER_CATEGORIES: Record<string, string> = {
  s3: "files",
  dynamodb: "databases",
  athena: "databases",
  secretsmanager: "secrets",
  ssm: "secrets",
  kms: "secrets",
  glue: "secrets",
  cloudformation: "secrets",
  logs: "logs",
  rds: "logs",
  kinesis: "logs",
  sqs: "logs",
  lambda: "code",
  codecommit: "code",
  codebuild: "code",
  ecr: "code",
  bedrock: "other",
  lex: "other",
  datapipeline: "other",
  config: "sideEffects",
  "aws-external-anthropic": "sideEffects",
  "bedrock-mantle": "sideEffects",
};

export function serviceOf(action: string): string {
  return action.split(":")[0] ?? action;
}

/** Actions grouped by category, "other" last. */
export function groupByCategory(
  actions: readonly string[],
  categories: Record<string, string>
): [string, string[]][] {
  const groups = new Map<string, string[]>();
  for (const action of actions) {
    const category = categories[serviceOf(action)] ?? "other";
    groups.set(category, [...(groups.get(category) ?? []), action]);
  }
  return Array.from(groups.entries()).sort(
    ([a], [b]) => Number(a === "other") - Number(b === "other")
  );
}

/** True when every action only reads. A wildcard counts as a write. */
export function isReadOnly(actions: readonly string[]): boolean {
  return actions.every((action) => /^[a-z0-9-]+:(Get|List|Describe)[A-Za-z]*$/.test(action));
}
