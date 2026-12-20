# Customer role template

`cutcosts-readonly-role.yaml` creates the read-only role CutCosts assumes in a customer AWS account (V0-04).

## What it grants

- `ViewOnlyAccess` and `SecurityAudit` (AWS managed). Never `ReadOnlyAccess`, which reads S3 objects and table items.
- Inline: `ce:GetCostAndUsage`, `ce:GetCostForecast`, CloudWatch metric reads, and `s3:ListBucketMultipartUploads` / `s3:ListBucketVersions` (key names, sizes and dates, to price incomplete uploads and old versions in `scan_idle_s3_buckets`).
- Explicit deny on content reads (S3 objects, Lambda code, DynamoDB items, secrets, SSM parameters, KMS decrypt, log events, RDS log files, CloudFormation templates, CodeBuild projects, ECR layers...).
- Not denied on purpose: `lambda:GetFunctionConfiguration` (AWS-12), `ecs:DescribeTaskDefinition` (Fargate sizing), `ec2:DescribeInstanceAttribute` (V1-05 user data). They can return secret values: scanners report that a secret is there, they never store the value.
- Trust: only `CutCostsPrincipalArn`, only with the account's `ExternalId`.

Any permission added here must also appear on the public "Security and data" page (V0-03).

## Publishing it

The one-click link needs the template on a public S3 URL:

```bash
aws s3 cp infra/aws/cutcosts-readonly-role.yaml s3://<bucket>/cutcosts-readonly-role.yaml
```

Then set `AWS_ROLE_TEMPLATE_URL` and `CUTCOSTS_AWS_PRINCIPAL_ARN` on the backend and the workers. Version the file name if the template changes: customers who already deployed the old one keep it until they update the stack.

## CutCosts side

The principal in `CUTCOSTS_AWS_PRINCIPAL_ARN` needs only:

```json
{
  "Effect": "Allow",
  "Action": "sts:AssumeRole",
  "Resource": "arn:aws:iam::*:role/CutCostsReadOnlyRole"
}
```

A customer who renames the role needs that name allowed here too (or use `role/*`: the customer trust policy and the ExternalId still gate access).

Its keys live in the backend environment (`AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`), never in the database.

## Checks

```bash
cfn-lint infra/aws/cutcosts-readonly-role.yaml
cd backend && pytest tests/core/test_aws_role_template.py
```
