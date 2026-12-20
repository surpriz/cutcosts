import { AWS_IAM_POLICY_JSON, AWS_POLICY_ACTIONS } from "../awsPolicy";

describe("AWS policy", () => {
  it("never grants access to the content of customer data", () => {
    const contentReads = AWS_POLICY_ACTIONS.filter((action) =>
      /^s3:Get\*$|^s3:GetObject|^s3:\*$|^lambda:GetFunction$|^lambda:Get\*$|^dynamodb:(GetItem|Query|Scan)$|^rds-data:/.test(
        action
      )
    );
    expect(contentReads).toEqual([]);
  });

  it("grants no write action", () => {
    const writes = AWS_POLICY_ACTIONS.filter(
      (action) => !/^[a-z0-9-]+:(Describe|List|Get)[A-Za-z0-9]*\*?$/.test(action)
    );
    expect(writes).toEqual([]);
  });

  it("has no duplicates", () => {
    expect(new Set(AWS_POLICY_ACTIONS).size).toBe(AWS_POLICY_ACTIONS.length);
  });

  it("produces a valid IAM policy document", () => {
    const policy = JSON.parse(AWS_IAM_POLICY_JSON);
    expect(policy.Version).toBe("2012-10-17");
    expect(policy.Statement).toEqual([
      { Effect: "Allow", Action: [...AWS_POLICY_ACTIONS], Resource: "*" },
    ]);
  });
});
