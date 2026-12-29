# Customer role template

`cutcosts-readonly-role.yaml` creates the read-only role CutCosts assumes in a customer AWS account (V0-04).

## What it grants

- `ViewOnlyAccess` and `SecurityAudit` (AWS managed). Never `ReadOnlyAccess`, which reads S3 objects and table items.
- Inline: `ce:GetCostAndUsage`, `ce:GetCostForecast`, `ce:GetSavingsPlansPurchaseRecommendation` and `ce:GetReservationPurchaseRecommendation` (AWS-20, since v2 of the template), CloudWatch metric reads, and `s3:ListBucketMultipartUploads` / `s3:ListBucketVersions` (key names, sizes and dates, to price incomplete uploads and old versions in `scan_idle_s3_buckets`).
- Explicit deny on content reads (S3 objects, Lambda code, DynamoDB items, secrets, SSM parameters, log events, RDS log files, CloudFormation templates, CodeBuild projects, ECR layers...).
- `kms:Decrypt` is denied except through Lambda (since v3). Lambda variables are encrypted with an AWS key by default: with a blanket deny, AWS-12 could run for no customer. Stored secrets, files and customer-managed keys stay out of reach.
- Not denied on purpose: `lambda:GetFunctionConfiguration` (AWS-12), `ecs:DescribeTaskDefinition` (Fargate sizing), `ec2:DescribeInstanceAttribute` (V1-05 user data). They can return secret values: scanners report that a secret is there, they never store the value.
- Trust: only `CutCostsPrincipalArn`, only with the account's `ExternalId`.

The onboarding transparency screen (V0-05) and the public "Security and data" page (V0-03) read their lists from this template. After any change:

```bash
cd backend && python scripts/sync_aws_role_permissions.py
```

A new AWS service also needs a category in `frontend/src/lib/security/transparency.ts` (a test says which one is missing).

## Publishing it

The one-click link needs the template on a public S3 URL:

```bash
aws s3 cp infra/aws/cutcosts-readonly-role.yaml s3://cutcosts-cfn-templates/cutcosts-readonly-role-v<N>.yaml --content-type text/yaml
# then add the new key to the bucket policy (PublicTemplateOnly)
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

The production server is not on AWS, so this principal is an **IAM user** in the CutCosts AWS account (852815611543):

- user `cutcosts-scanner`, no console access, policy `CutCostsScanner` (the statement above plus `pricing:GetProducts` for the pricing cache);
- its access key lives only in `.env.prod` and `.env.staging` (`AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`), never in the database or the repository;
- `CUTCOSTS_AWS_PRINCIPAL_ARN=arn:aws:iam::852815611543:user/cutcosts-scanner`;
- rotate the key every 90 days: create the new key, update both `.env` files, redeploy, then delete the old key.

Check from inside a backend container:
`python -c "import boto3; print(boto3.client('sts').get_caller_identity()['Arn'])"` must print the `user/cutcosts-scanner` ARN.

The current template is `https://cutcosts-cfn-templates.s3.eu-north-1.amazonaws.com/cutcosts-readonly-role-v3.yaml`. v1 and v2 stay public for reference. Only these objects are public (bucket policy), listing the bucket is refused.

An account on an older version keeps working, but AWS-20 (v1) or AWS-12 (v1, v2) is refused: the scan says it could not run and shows how to update the stack (`GET /accounts/{id}/aws/role/update`).

## Checks

```bash
cfn-lint infra/aws/cutcosts-readonly-role.yaml
cd backend && pytest tests/core/test_aws_role_template.py
```
