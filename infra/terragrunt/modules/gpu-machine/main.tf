# Everything a rented GPU machine starts from, but no machine: servers/gpu.sh starts and deletes
# those. Nothing here costs anything while no machine is running.

data "aws_caller_identity" "current" {}
data "aws_region" "current" {}
data "aws_default_tags" "current" {}

data "aws_vpc" "default" {
  default = true
}

locals {
  account_id           = data.aws_caller_identity.current.account_id
  permissions_boundary = "arn:aws:iam::${local.account_id}:policy/${var.permissions_boundary_name}"

  models_arn = "arn:aws:s3:::${var.models_bucket}-${local.account_id}" # see modules/model-bucket

  # Machines and disks don't get the provider's tags, because Terraform doesn't create them. The
  # Repo tag is also what lets the timer's role delete a machine.
  machine_tags = merge(data.aws_default_tags.current.tags, { Name = var.name })
}

resource "aws_launch_template" "this" {
  name                   = var.name
  update_default_version = true

  # Amazon Linux with Docker and NVIDIA's drivers: the newest at each launch.
  image_id = "resolve:ssm:/aws/service/ecs/optimized-ami/amazon-linux-2023/gpu/recommended/image_id"

  # The machine deletes itself, disk included, by shutting down.
  instance_initiated_shutdown_behavior = "terminate"

  vpc_security_group_ids = [aws_security_group.this.id]

  iam_instance_profile {
    arn = aws_iam_instance_profile.machine.arn
  }

  # One hop: the machine itself can get its role's credentials, containers on it can't.
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      volume_type           = "gp3"
      volume_size           = var.disk_gb
      throughput            = 500 # MB/s: every start writes and reads the whole model
      encrypted             = true
      delete_on_termination = true
    }
  }

  dynamic "tag_specifications" {
    for_each = ["instance", "volume"]
    content {
      resource_type = tag_specifications.value
      tags          = local.machine_tags
    }
  }
}

# Nothing can connect in: Session Manager's agent on the machine connects out.
resource "aws_security_group" "this" {
  name        = var.name
  description = "Rented GPU machine: no way in, HTTPS out"
  vpc_id      = data.aws_vpc.default.id

  egress {
    description = "Session Manager, packages, the image and the model"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# The machine's role: a Session Manager tunnel, and reading our saved models.
resource "aws_iam_role" "machine" {
  name                 = var.name
  permissions_boundary = local.permissions_boundary
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "ec2.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "machine" {
  #checkov:skip=CKV_AWS_290:Session Manager's actions can't be limited to a resource
  #checkov:skip=CKV_AWS_355:Session Manager's actions can't be limited to a resource
  name = "session-manager"
  role = aws_iam_role.machine.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = [
        "ssm:UpdateInstanceInformation",
        "ssmmessages:CreateControlChannel", "ssmmessages:CreateDataChannel",
        "ssmmessages:OpenControlChannel", "ssmmessages:OpenDataChannel",
      ]
      Resource = "*"
    }]
  })
}

resource "aws_iam_role_policy" "models" {
  name = "read-models"
  role = aws_iam_role.machine.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["s3:ListBucket", "s3:GetObject"]
      Resource = [local.models_arn, "${local.models_arn}/*"]
    }]
  })
}

resource "aws_iam_instance_profile" "machine" {
  name = var.name
  role = aws_iam_role.machine.name
}

# The role of the timer that deletes a machine at its deadline. gpu.sh creates the timer with
# each machine, and moves it to extend.
resource "aws_iam_role" "stop" {
  name                 = "${var.name}-stop"
  permissions_boundary = local.permissions_boundary
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "scheduler.amazonaws.com" }
      Condition = { StringEquals = { "aws:SourceAccount" = local.account_id } }
    }]
  })
}

resource "aws_iam_role_policy" "stop" {
  name = "delete-machine"
  role = aws_iam_role.stop.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "ec2:TerminateInstances"
      Resource  = "arn:aws:ec2:${data.aws_region.current.region}:${local.account_id}:instance/*"
      Condition = { StringEquals = { "aws:ResourceTag/Repo" = local.machine_tags.Repo } }
    }]
  })
}
