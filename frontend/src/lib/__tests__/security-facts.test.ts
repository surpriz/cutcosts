import en from "../../../messages/en.json";
import {
  AWS_SCAN_POLICY,
  AWS_SCAN_POLICY_JSON,
  HOSTING,
  LEGACY_KEYS_IN_USE,
  RETENTION_DAYS_AFTER_DELETION,
  awsActionsByService,
  awsPolicyActions,
} from "../security/facts";

// Verbs that change something in the customer's account.
const WRITE_VERBS =
  /^(Create|Delete|Put|Update|Modify|Attach|Detach|Start|Stop|Terminate|Reboot|Run|Invoke|Tag|Untag|Associate|Disassociate|Authorize|Revoke|Enable|Disable|Restore|Copy|Import|Export|Pass|Set|Add|Remove|Reset|Release|Allocate|Register|Deregister|Send|Publish|Execute|Assume)/;

// Actions, or wildcards, that read the contents of customer data.
const CONTENT_READS = [
  /^s3:Get\*$/,
  /^s3:GetObject/,
  /^lambda:GetFunction$/,
  /^lambda:Get\*$/,
  /^dynamodb:(GetItem|BatchGetItem|Query|Scan|\*)$/,
  /^rds-data:/,
  /^logs:(GetLogEvents|FilterLogEvents|StartQuery|\*)$/,
  /^secretsmanager:GetSecretValue$/,
  /^ssm:GetParameter/,
  /^kinesis:GetRecords$/,
];

describe("AWS scan policy", () => {
  const actions = awsPolicyActions();

  it("only allows, on every resource", () => {
    for (const statement of AWS_SCAN_POLICY.Statement) {
      expect(statement.Effect).toBe("Allow");
    }
    expect(actions.length).toBeGreaterThan(0);
  });

  it("has no full wildcard and no duplicate", () => {
    expect(actions).not.toContain("*");
    expect(actions.filter((a) => a.endsWith(":*"))).toEqual([]);
    expect(new Set(actions).size).toBe(actions.length);
  });

  it("contains no write action", () => {
    const writes = actions.filter((a) => WRITE_VERBS.test(a.split(":")[1] ?? ""));
    expect(writes).toEqual([]);
  });

  it("never reads the contents of customer data", () => {
    const contentReads = actions.filter((a) => CONTENT_READS.some((re) => re.test(a)));
    expect(contentReads).toEqual([]);
  });

  it("is listed in full on the security page", () => {
    const listed = awsActionsByService().flatMap(([, group]) => group);
    expect(listed).toEqual(actions);
    expect(JSON.parse(AWS_SCAN_POLICY_JSON)).toEqual(AWS_SCAN_POLICY);
  });

  it("groups actions by service prefix", () => {
    const groups = awsActionsByService(["s3:List*", "ec2:Describe*", "s3:GetBucketTagging"]);
    expect(groups).toEqual([
      ["s3", ["s3:List*", "s3:GetBucketTagging"]],
      ["ec2", ["ec2:Describe*"]],
    ]);
  });
});

describe("security page facts", () => {
  it("states hosting in the EU", () => {
    expect(HOSTING.region).toBe("eu-north-1");
    expect(HOSTING.countryCode).toBe("SE");
  });

  it("has a retention period", () => {
    expect(RETENTION_DAYS_AFTER_DELETION).toBe(30);
  });

  it("says that keys are stored while legacy connections exist", () => {
    // Turning this off needs a new text for role-based connections first.
    expect(LEGACY_KEYS_IN_USE).toBe(true);
    expect(en.security.connection.stored).toMatch(/stored/);
    expect(JSON.stringify(en.security).toLowerCase()).not.toMatch(/no secret (is )?stored|never store(s)? (your )?(keys|secrets|credentials)/);
  });

  it("does not claim certifications CutCosts does not hold", () => {
    expect(JSON.stringify(en.security)).not.toMatch(/ISO 27001|SOC 2/);
  });
});
