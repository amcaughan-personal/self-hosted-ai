# Our own copies of open models, and the role of the machine that copies them in
# (servers/models.sh). Private and HTTPS only.

data "aws_caller_identity" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
}

# Not force_destroy: a saved model may be the last copy, so destroying this fails until the bucket
# has been emptied by hand.
resource "aws_s3_bucket" "this" {
  #checkov:skip=CKV_AWS_21:Versioning isn't needed: each file is checked against its publisher's checksum and never changes
  #checkov:skip=CKV_AWS_18:Access logging isn't worth it for public models; CloudTrail covers the account
  #checkov:skip=CKV_AWS_144:A copy in another region would double the cost
  #checkov:skip=CKV_AWS_145:SSE-S3 is enough for public models; a customer-managed KMS key adds cost and can be lost
  #checkov:skip=CKV2_AWS_62:Nothing reacts to new objects
  bucket = "${var.name}-${local.account_id}"
}

resource "aws_s3_bucket_public_access_block" "this" {
  bucket                  = aws_s3_bucket.this.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "this" {
  bucket = aws_s3_bucket.this.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# An upload that was cut off is billed but invisible. Longer than a copy can take.
resource "aws_s3_bucket_lifecycle_configuration" "this" {
  bucket = aws_s3_bucket.this.id
  rule {
    id     = "abort-incomplete-uploads"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload {
      days_after_initiation = 2
    }
  }
}

resource "aws_s3_bucket_policy" "this" {
  bucket = aws_s3_bucket.this.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "DenyInsecureTransport"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.this.arn, "${aws_s3_bucket.this.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })

  depends_on = [aws_s3_bucket_public_access_block.this]
}

# The copying machine: it can see what's there and add to it, but not read or delete models.
resource "aws_iam_role" "saver" {
  name                 = var.saver_name
  permissions_boundary = "arn:aws:iam::${local.account_id}:policy/${var.permissions_boundary_name}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "ec2.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "saver" {
  name = "add-models"
  role = aws_iam_role.saver.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "s3:ListBucket"
        Resource = aws_s3_bucket.this.arn
      },
      {
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:AbortMultipartUpload"]
        Resource = "${aws_s3_bucket.this.arn}/*"
      },
    ]
  })
}

resource "aws_iam_instance_profile" "saver" {
  name = var.saver_name
  role = aws_iam_role.saver.name
}
