# One small Graviton instance running two containers: the bot and Caddy (TLS).
#
# Security posture:
# - No SSH: no key pair, port 22 closed. Shell access is SSM Session Manager,
#   which is IAM-authenticated and logged in CloudTrail.
# - Inbound: only 80 (ACME challenge + redirect) and 443. Caddy forwards only
#   /linq to the bot; the bot verifies every webhook's signature.
# - Secrets: SecureString parameters under var.ssm_prefix, readable only by
#   this instance's role, loaded into the bot's memory at start. Not on disk.
# - IMDSv2 required (hop limit 2 so the container can reach it). A firewall
#   rule lets only the bot's container reach it; Caddy cannot.
# - The instance role has a minimal Session Manager policy, not AWS's managed
#   AmazonSSMManagedInstanceCore, which can read every parameter in the account.
# - Encrypted root volume, snapshotted daily (kept 7 days). Daily OS security
#   updates. sshd is disabled.
# - Deploys: GitHub Actions assumes a role via OIDC (no stored AWS keys) that
#   can only send Run Command to this one instance.

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

data "aws_ssm_parameter" "al2023_arm64" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64"
}

locals {
  account   = data.aws_caller_identity.current.account_id
  arn       = data.aws_partition.current.partition
  domain    = var.domain != "" ? var.domain : "${replace(aws_eip.bot.public_ip, ".", "-")}.sslip.io"
  param_arn = "arn:${local.arn}:ssm:${var.region}:${local.account}:parameter${trimsuffix(var.ssm_prefix, "/")}"
}

# --- network -------------------------------------------------------------------

resource "aws_eip" "bot" {
  domain = "vpc"
  tags   = { Name = var.name }
}

resource "aws_security_group" "bot" {
  name        = var.name
  description = "HTTPS in for the webhook; everything out. No SSH."

  ingress {
    description      = "HTTP (ACME challenge, redirect to HTTPS)"
    from_port        = 80
    to_port          = 80
    protocol         = "tcp"
    cidr_blocks      = ["0.0.0.0/0"]
    ipv6_cidr_blocks = ["::/0"]
  }
  ingress {
    description      = "HTTPS (Linq webhook)"
    from_port        = 443
    to_port          = 443
    protocol         = "tcp"
    cidr_blocks      = ["0.0.0.0/0"]
    ipv6_cidr_blocks = ["::/0"]
  }
  egress {
    description      = "Model, Composio, Linq, Braintrust, image pulls, OS updates"
    from_port        = 0
    to_port          = 0
    protocol         = "-1"
    cidr_blocks      = ["0.0.0.0/0"]
    ipv6_cidr_blocks = ["::/0"]
  }
}

# --- instance role ---------------------------------------------------------------

resource "aws_iam_role" "instance" {
  name = "${var.name}-instance"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

# Session Manager shell + Run Command (used by deploys). No SSH needed.
# AmazonSSMManagedInstanceCore minus ssm:GetParameter(s): the managed policy
# grants those on every parameter in the account.
resource "aws_iam_role_policy" "ssm_agent" {
  name = "ssm-agent"
  role = aws_iam_role.instance.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "ssm:DescribeAssociation",
          "ssm:GetDeployablePatchSnapshotForInstance",
          "ssm:GetDocument",
          "ssm:DescribeDocument",
          "ssm:GetManifest",
          "ssm:ListAssociations",
          "ssm:ListInstanceAssociations",
          "ssm:PutInventory",
          "ssm:PutComplianceItems",
          "ssm:PutConfigurePackageResult",
          "ssm:UpdateAssociationStatus",
          "ssm:UpdateInstanceAssociationStatus",
          "ssm:UpdateInstanceInformation",
        ]
        Resource = "*"
      },
      {
        Effect = "Allow"
        Action = [
          "ssmmessages:CreateControlChannel",
          "ssmmessages:CreateDataChannel",
          "ssmmessages:OpenControlChannel",
          "ssmmessages:OpenDataChannel",
        ]
        Resource = "*"
      },
      {
        Effect = "Allow"
        Action = [
          "ec2messages:AcknowledgeMessage",
          "ec2messages:DeleteMessage",
          "ec2messages:FailMessage",
          "ec2messages:GetEndpoint",
          "ec2messages:GetMessages",
          "ec2messages:SendReply",
        ]
        Resource = "*"
      },
    ]
  })
}

# Read only this bot's secrets.
resource "aws_iam_role_policy" "read_secrets" {
  name = "read-bot-secrets"
  role = aws_iam_role.instance.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["ssm:GetParametersByPath", "ssm:GetParameters", "ssm:GetParameter"]
        Resource = [local.param_arn, "${local.param_arn}/*"]
      },
      {
        Effect    = "Allow"
        Action    = "kms:Decrypt"
        Resource  = "*"
        Condition = { StringEquals = { "kms:ViaService" = "ssm.${var.region}.amazonaws.com" } }
      }
    ]
  })
}

resource "aws_iam_instance_profile" "instance" {
  name = "${var.name}-instance"
  role = aws_iam_role.instance.name
}

# --- instance --------------------------------------------------------------------

resource "aws_instance" "bot" {
  ami                    = data.aws_ssm_parameter.al2023_arm64.value
  instance_type          = var.instance_type
  iam_instance_profile   = aws_iam_instance_profile.instance.name
  vpc_security_group_ids = [aws_security_group.bot.id]

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required" # IMDSv2 only
    http_put_response_hop_limit = 2          # reachable from the container
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = 20
    encrypted   = true
    tags        = { Name = var.name, Snapshots = var.name }
  }

  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    bot_image  = var.bot_image
    region     = var.region
    ssm_prefix = var.ssm_prefix
    domain     = local.domain
    caddyfile  = file("${path.module}/../Caddyfile")
  })

  tags = { Name = var.name }

  lifecycle {
    # A newer AMI or edited bootstrap must not silently replace the instance
    # (and its data volume). Replace deliberately with -replace.
    ignore_changes = [ami, user_data]
  }
}

# --- daily snapshots of the disk (memory, history, approvals) ------------------------

resource "aws_iam_role" "dlm" {
  name = "${var.name}-snapshots"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "dlm.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "dlm" {
  role       = aws_iam_role.dlm.name
  policy_arn = "arn:${local.arn}:iam::aws:policy/service-role/AWSDataLifecycleManagerServiceRole"
}

resource "aws_dlm_lifecycle_policy" "daily" {
  description        = "${var.name} daily disk snapshots kept 7 days"
  execution_role_arn = aws_iam_role.dlm.arn
  state              = "ENABLED"

  policy_details {
    resource_types = ["VOLUME"]
    target_tags    = { Snapshots = var.name }

    schedule {
      name = "daily"
      create_rule {
        interval      = 24
        interval_unit = "HOURS"
        times         = ["09:00"] # UTC; quiet hours in the US
      }
      retain_rule {
        count = 7
      }
      copy_tags = true
    }
  }
}

resource "aws_eip_association" "bot" {
  instance_id   = aws_instance.bot.id
  allocation_id = aws_eip.bot.id
}

# --- deploys from GitHub Actions (OIDC, no stored keys) -----------------------------

resource "aws_iam_openid_connect_provider" "github" {
  count           = var.github_repo != "" && var.create_github_oidc_provider ? 1 : 0
  url             = "https://token.actions.githubusercontent.com"
  client_id_list  = ["sts.amazonaws.com"]
  thumbprint_list = ["6938fd4d98bab03faadb97b34396831e3780aea1", "1c58a3a8518e8759bf075b76b750d4f2df264fcd"]
}

locals {
  # Repos using GitHub's immutable subject send repo:owner@ID/repo@ID; older
  # ones send repo:owner/repo. `gh api repos/OWNER/REPO/actions/oidc/customization/sub`
  # shows which (sub_claim_prefix).
  github_sub_prefix = var.github_subject_prefix != "" ? var.github_subject_prefix : "repo:${var.github_repo}"
  github_oidc_arn   = "arn:${local.arn}:iam::${local.account}:oidc-provider/token.actions.githubusercontent.com"
}

resource "aws_iam_role" "deploy" {
  count = var.github_repo != "" ? 1 : 0
  name  = "${var.name}-deploy"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = local.github_oidc_arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = {
          "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
          # Only the main branch of this one repo can deploy.
          "token.actions.githubusercontent.com:sub" = "${local.github_sub_prefix}:ref:refs/heads/main"
        }
      }
    }]
  })
  depends_on = [aws_iam_openid_connect_provider.github]
}

resource "aws_iam_role_policy" "deploy" {
  count = var.github_repo != "" ? 1 : 0
  name  = "run-deploy-command"
  role  = aws_iam_role.deploy[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = "ssm:SendCommand"
        Resource = [
          aws_instance.bot.arn,
          "arn:${local.arn}:ssm:${var.region}::document/AWS-RunShellScript",
        ]
      },
      {
        Effect   = "Allow"
        Action   = ["ssm:GetCommandInvocation", "ssm:ListCommandInvocations"]
        Resource = "*"
      }
    ]
  })
}
