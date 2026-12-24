# Security controls V0-11 (AWS-06 to AWS-12): resources that must be detected.
# Off by default. Cost: ~$0.10/month (one 1 GB volume); Lambda and IAM are free.
#
# Nothing here weakens the account for real:
# - the IAM user has a console password but an explicit deny-all policy, so
#   signing in gives no permission at all;
# - the Lambda variables hold the AWS documentation example key and obviously
#   fake values, never a working secret.
#
# Account-level controls (AWS-06 root, AWS-09 CloudTrail, AWS-10 GuardDuty)
# read the state of the account itself: nothing to create, see the README.
# AWS-08 (keys older than 90 days) cannot be faked by Terraform.

variable "enable_security_traps" {
  description = "Create the resources that AWS-07, AWS-11 and AWS-12 must detect"
  type        = bool
  default     = false
}

# AWS-07: IAM user with console access and no MFA (but no permission).
resource "aws_iam_user" "console_no_mfa" {
  count = var.enable_security_traps ? 1 : 0
  name  = "${var.project_name}-console-no-mfa"

  tags = {
    TestScenario = "AWS-07 console user without MFA"
  }
}

resource "aws_iam_user_policy" "console_no_mfa_deny_all" {
  count = var.enable_security_traps ? 1 : 0
  name  = "deny-everything"
  user  = aws_iam_user.console_no_mfa[0].name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Deny"
      Action   = "*"
      Resource = "*"
    }]
  })
}

# Terraform keeps the generated password in its state (never printed). It
# opens nothing: deny-all policy, and a reset is required at first sign-in.
resource "aws_iam_user_login_profile" "console_no_mfa" {
  count                   = var.enable_security_traps ? 1 : 0
  user                    = aws_iam_user.console_no_mfa[0].name
  password_reset_required = true

  depends_on = [aws_iam_user_policy.console_no_mfa_deny_all]
}

# AWS-11: unencrypted EBS volume. If "EBS encryption by default" is on in the
# region, AWS encrypts it anyway and AWS-11 must then report nothing.
resource "aws_ebs_volume" "unencrypted" {
  count             = var.enable_security_traps ? 1 : 0
  availability_zone = var.availability_zones[0]
  size              = 1
  type              = "gp3"
  encrypted         = false

  tags = {
    Name         = "${var.project_name}-unencrypted-volume"
    TestScenario = "AWS-11 unencrypted EBS volume"
  }
}

# AWS-12: plain-text secrets in Lambda variables.
data "archive_file" "secret_trap" {
  count       = var.enable_security_traps ? 1 : 0
  type        = "zip"
  output_path = "${path.module}/.terraform/secret_trap.zip"

  source {
    filename = "index.py"
    content  = "def handler(event, context):\n    return {'statusCode': 200}\n"
  }
}

resource "aws_iam_role" "secret_trap" {
  count = var.enable_security_traps ? 1 : 0
  name  = "${var.project_name}-secret-trap-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action    = "sts:AssumeRole"
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

resource "aws_lambda_function" "secret_trap" {
  count            = var.enable_security_traps ? 1 : 0
  function_name    = "${var.project_name}-secret-trap"
  filename         = data.archive_file.secret_trap[0].output_path
  source_code_hash = data.archive_file.secret_trap[0].output_base64sha256
  role             = aws_iam_role.secret_trap[0].arn
  handler          = "index.handler"
  runtime          = "python3.12"
  memory_size      = 128
  timeout          = 3

  environment {
    variables = {
      # Must be detected (AWS-12):
      # (AWS_ACCESS_KEY_ID itself is reserved by Lambda and cannot be set.)
      PARTNER_AWS_KEY = "AKIAIOSFODNN7EXAMPLE" # AWS documentation example
      DB_PASSWORD     = "fake-trap-password-not-real"
      DATABASE_URL    = "postgres://app:fake-trap-pass@db.invalid:5432/app"
      # Must NOT be detected:
      DB_SECRET_ARN = "arn:aws:secretsmanager:eu-north-1:000000000000:secret:fake"
      TOKEN_TTL     = "3600"
      LOG_LEVEL     = "info"
    }
  }

  tags = {
    Name         = "${var.project_name}-secret-trap"
    TestScenario = "AWS-12 plain-text secret in Lambda variables"
  }
}
