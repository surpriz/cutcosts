# Exposure controls AWS-01 to AWS-05 and AWS-13 (V0-11).
#
# Every control gets one resource that MUST be reported and one that must NOT.
# These resources are deliberately insecure: create them in a throwaway test
# account only, never in an account holding real data, and destroy them as soon
# as the check is done (terraform apply -var enable_exposure_controls=false).
#
# Cost while up: ~16 $/month, almost all of it the RDS instance.

variable "enable_exposure_controls" {
  description = "Create the deliberately exposed resources for AWS-01..05 and AWS-13"
  type        = bool
  default     = false
}

variable "dangling_ip" {
  description = "AWS-13: an address from an EC2 range of var.aws_region that the account does not hold"
  type        = string
  default     = "13.48.255.250"
}

locals {
  exposure = var.enable_exposure_controls ? 1 : 0
}

resource "random_id" "exposure" {
  count       = local.exposure
  byte_length = 4
}

# ---------------------------------------------------------------- AWS-01
# Positive: public read policy, static website. Expected severity: high
# (website), critical without the website block.
resource "aws_s3_bucket" "public" {
  count         = local.exposure
  bucket        = "${var.project_name}-public-${random_id.exposure[0].hex}"
  force_destroy = true
  tags          = { TestScenario = "AWS-01 positive" }
}

resource "aws_s3_bucket_public_access_block" "public" {
  count                   = local.exposure
  bucket                  = aws_s3_bucket.public[0].id
  block_public_acls       = false
  ignore_public_acls      = false
  block_public_policy     = false
  restrict_public_buckets = false
}

resource "aws_s3_bucket_website_configuration" "public" {
  count  = local.exposure
  bucket = aws_s3_bucket.public[0].id
  index_document { suffix = "index.html" }
}

resource "aws_s3_bucket_policy" "public" {
  count      = local.exposure
  bucket     = aws_s3_bucket.public[0].id
  depends_on = [aws_s3_bucket_public_access_block.public]
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "PublicRead"
      Effect    = "Allow"
      Principal = "*"
      Action    = "s3:GetObject"
      Resource  = "${aws_s3_bucket.public[0].arn}/*"
    }]
  })
}

# Negative: private bucket with every block on.
resource "aws_s3_bucket" "private" {
  count         = local.exposure
  bucket        = "${var.project_name}-private-${random_id.exposure[0].hex}"
  force_destroy = true
  tags          = { TestScenario = "AWS-01 negative" }
}

resource "aws_s3_bucket_public_access_block" "private" {
  count                   = local.exposure
  bucket                  = aws_s3_bucket.private[0].id
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true
}

# ---------------------------------------------------------------- AWS-02
# Positive: public snapshot of an empty 1 GB volume. Negative: the same
# snapshot shared with nobody.
resource "aws_ebs_volume" "exposure" {
  count             = local.exposure
  availability_zone = var.availability_zones[0]
  size              = 1
  tags              = { Name = "${var.project_name}-exposure-volume" }
}

resource "aws_ebs_snapshot" "public" {
  count     = local.exposure
  volume_id = aws_ebs_volume.exposure[0].id
  tags      = { Name = "${var.project_name}-public-snapshot", TestScenario = "AWS-02 positive" }
}

resource "aws_ebs_snapshot" "private" {
  count     = local.exposure
  volume_id = aws_ebs_volume.exposure[0].id
  tags      = { Name = "${var.project_name}-private-snapshot", TestScenario = "AWS-02 negative" }
}

# Fails if "block public access for EBS snapshots" is on in the region:
# turn it off for the test, or skip this positive case.
resource "null_resource" "make_snapshot_public" {
  count    = local.exposure
  triggers = { snapshot_id = aws_ebs_snapshot.public[0].id }

  provisioner "local-exec" {
    command = "aws ec2 modify-snapshot-attribute --snapshot-id ${aws_ebs_snapshot.public[0].id} --attribute createVolumePermission --operation-type add --group-names all --region ${var.aws_region}"
  }
}

# ------------------------------------------------------------ AWS-03 / 04
# Positive AWS-03 (high): SSH open to the world, attached to an interface.
resource "aws_security_group" "ssh_open" {
  count       = local.exposure
  name        = "${var.project_name}-ssh-open"
  description = "AWS-03 positive: SSH from anywhere"
  vpc_id      = aws_vpc.main.id

  ingress {
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  tags = { TestScenario = "AWS-03 positive" }
}

resource "aws_network_interface" "ssh_open" {
  count           = local.exposure
  subnet_id       = aws_subnet.public_1.id
  security_groups = [aws_security_group.ssh_open[0].id]
  tags            = { Name = "${var.project_name}-exposure-eni" }
}

# Positive AWS-04, attached to nothing: expected severity low.
resource "aws_security_group" "postgres_open" {
  count       = local.exposure
  name        = "${var.project_name}-postgres-open"
  description = "AWS-04 positive: PostgreSQL from anywhere, unattached"
  vpc_id      = aws_vpc.main.id

  ingress {
    from_port        = 5432
    to_port          = 5432
    protocol         = "tcp"
    ipv6_cidr_blocks = ["::/0"]
  }
  tags = { TestScenario = "AWS-04 positive (low)" }
}

# Negative AWS-03 and AWS-04: SSH and PostgreSQL from a documentation range only.
resource "aws_security_group" "restricted" {
  count       = local.exposure
  name        = "${var.project_name}-restricted"
  description = "AWS-03/04 negative: narrow sources"
  vpc_id      = aws_vpc.main.id

  ingress {
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = ["203.0.113.0/24"]
  }
  ingress {
    from_port   = 5432
    to_port     = 5432
    protocol    = "tcp"
    cidr_blocks = ["10.0.0.0/16"]
  }
  tags = { TestScenario = "AWS-03/04 negative" }
}

# ---------------------------------------------------------------- AWS-05
# Positive (high): publicly accessible, but its security group only lets the
# VPC in. The batch 1 database (publicly_accessible = false) is the negative.
resource "aws_db_subnet_group" "public" {
  count      = local.exposure
  name       = "${var.project_name}-public-db-subnets"
  subnet_ids = [aws_subnet.public_1.id, aws_subnet.public_2.id]
}

resource "aws_db_instance" "public" {
  count                       = local.exposure
  identifier                  = "${var.project_name}-public-db"
  engine                      = "postgres"
  instance_class              = "db.t4g.micro"
  allocated_storage           = 20
  storage_type                = "gp3"
  username                    = "dbadmin"
  manage_master_user_password = true
  db_subnet_group_name        = aws_db_subnet_group.public[0].name
  vpc_security_group_ids      = [aws_security_group.restricted[0].id]
  publicly_accessible         = true
  skip_final_snapshot         = true
  backup_retention_period     = 0
  tags                        = { TestScenario = "AWS-05 positive" }
}

# ---------------------------------------------------------------- AWS-13
# Public zone, never delegated: nothing here is reachable from the Internet.
resource "aws_route53_zone" "exposure" {
  count = local.exposure
  name  = "cutcosts-exposure-${random_id.exposure[0].hex}.com"
  tags  = { TestScenario = "AWS-13" }
}

# Positive: CNAME to the website endpoint of a bucket that does not exist.
resource "aws_route53_record" "dangling_s3" {
  count   = local.exposure
  zone_id = aws_route53_zone.exposure[0].zone_id
  name    = "old.${aws_route53_zone.exposure[0].name}"
  type    = "CNAME"
  ttl     = 300
  records = ["cutcosts-gone-${random_id.exposure[0].hex}.s3-website.${var.aws_region}.amazonaws.com"]
}

# Positive: A record on an EC2 address the account does not hold.
resource "aws_route53_record" "dangling_ip" {
  count   = local.exposure
  zone_id = aws_route53_zone.exposure[0].zone_id
  name    = "vpn.${aws_route53_zone.exposure[0].name}"
  type    = "A"
  ttl     = 300
  records = [var.dangling_ip]
}

# Negative: CNAME to the website endpoint of the bucket above, which exists.
resource "aws_route53_record" "live_s3" {
  count   = local.exposure
  zone_id = aws_route53_zone.exposure[0].zone_id
  name    = "www.${aws_route53_zone.exposure[0].name}"
  type    = "CNAME"
  ttl     = 300
  records = [aws_s3_bucket_website_configuration.public[0].website_endpoint]
}

output "exposure_expected" {
  description = "What the AWS-01..05 / AWS-13 controls should report after a scan"
  value = var.enable_exposure_controls ? {
    "AWS-01" = "report ${aws_s3_bucket.public[0].id} (high: website); not ${aws_s3_bucket.private[0].id}"
    "AWS-02" = "report ${aws_ebs_snapshot.public[0].id}; not ${aws_ebs_snapshot.private[0].id}"
    "AWS-03" = "report ${aws_security_group.ssh_open[0].id} (high); not ${aws_security_group.restricted[0].id}"
    "AWS-04" = "report ${aws_security_group.postgres_open[0].id} (low, unattached); not ${aws_security_group.restricted[0].id}"
    "AWS-05" = "report ${aws_db_instance.public[0].identifier} (high)"
    "AWS-13" = "report old. and vpn. in ${aws_route53_zone.exposure[0].name}; not www."
  } : null
}
