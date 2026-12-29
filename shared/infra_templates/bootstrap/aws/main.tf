# Stage 0 AWS Least-Privilege Bootstrap: Admin Account -> Permission-Bounded Runner Role
#
# Run ONCE with your single AWS admin session (`aws sso login` or `AWS_PROFILE=admin`).
# Creates:
#   1. IAM Permission Boundary (`tmo-poc-benchmark-boundary`) capping allowed regions,
#      instance types, and blocking IAM privilege escalation / billing / org mutations.
#   2. Scoped IAM Runner Role (`tmo-poc-benchmark-runner`) with 1-hour STS session TTL
#      (ZERO long-lived IAM users or static access keys created).
#   3. Optional AWS Budgets alert (`$25/mo` default) for runaway spend protection.
#
# Stage 1 (all 40 article PoCs) assumes this role via `poc-infra.ps1 -UseRunnerRole`
# or `poc-bootstrap.ps1 -Provider aws -Action assume`.

terraform {
  required_version = ">= 1.6.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.80"
    }
  }
  # Local gitignored .tfstate for zero-bootstrap friction
}

variable "aws_region" {
  description = "Primary AWS region for bootstrap execution"
  type        = string
  default     = "us-west-2"
}

variable "admin_principal_arn" {
  description = "Exact ARN of your single AWS admin user or SSO role allowed to sts:AssumeRole into the PoC runner role"
  type        = string
}

variable "runner_role_name" {
  description = "Name of the least-privilege IAM role assumed by all article PoCs"
  type        = string
  default     = "tmo-poc-benchmark-runner"
}

variable "allowed_regions" {
  description = "AWS regions where PoC resources are permitted to be created"
  type        = list(string)
  default     = ["us-west-2", "us-east-1", "us-east-2"]
}

variable "allowed_ec2_instance_types" {
  description = "Strict EC2 instance type allowlist (prevents accidental multi-GPU / bare-metal bills)"
  type        = list(string)
  default     = ["t3.micro", "t3.small", "t3.medium", "c7g.large", "g6.xlarge", "g5.xlarge"]
}

variable "allow_nat_gateway_trap_demo" {
  description = "Keep false to hard-deny ec2:CreateNatGateway ($32.85/mo trap); set true only when testing the NAT trap article"
  type        = bool
  default     = false
}

variable "enable_gpu_and_eks_permissions" {
  description = "Enable Wave C/D EKS & EC2 GPU instance permissions (set false for Wave A/B serverless-only least privilege)"
  type        = bool
  default     = true
}

variable "monthly_budget_alert_usd" {
  description = "Mandatory PoC-only AWS Budgets monthly ceiling in USD (sum of all medium-poc work; ignores non-PoC spend)"
  type        = number
  default     = 25
  validation {
    condition     = var.monthly_budget_alert_usd > 0 && var.monthly_budget_alert_usd <= 500
    error_message = "monthly_budget_alert_usd must be > 0 and <= 500 USD."
  }
}

variable "account_total_ceiling_usd" {
  description = "Whole-account AWS monthly hard ceiling in USD covering ALL PoC work + all non-PoC account spend combined"
  type        = number
  default     = 100
  validation {
    condition     = var.account_total_ceiling_usd > 0 && var.account_total_ceiling_usd <= 1000
    error_message = "account_total_ceiling_usd must be > 0 and <= 1000 USD."
  }
}

variable "budget_alert_email" {
  description = "Email address for 70% / 90% / 100% AWS Budgets alerts (loaded automatically from centralized admin.env)"
  type        = string
}

variable "budget_warn_close_pct" {
  description = "First budget warning threshold % (Warn when close)"
  type        = number
  default     = 70
}

variable "budget_warn_closer_pct" {
  description = "Second escalated budget warning threshold % (Warn again when even closer)"
  type        = number
  default     = 90
}

variable "enable_hard_stop_budget_action" {
  description = "Attach an automatic DenyAll IAM policy to the PoC runner role when AWS actual spend hits 100%"
  type        = bool
  default     = true
}

variable "enable_github_oidc" {
  description = "Allow GitHub Actions jobs in the protected github_environment to assume the PoC runner role via OIDC (zero static keys)"
  type        = bool
  default     = false
}

variable "create_github_oidc_provider" {
  description = "Create the account-level GitHub OIDC provider (set false if token.actions.githubusercontent.com already exists in this AWS account)"
  type        = bool
  default     = true
}

variable "github_repository" {
  description = "Exact GitHub repository (owner/repo) allowed to assume the runner role via OIDC"
  type        = string
  default     = "your-org/your-repo"
}

variable "github_environment" {
  description = "Protected GitHub Actions Environment required by the OIDC sub claim (enforces manual approval before apply)"
  type        = string
  default     = "live-cloud-poc"
}

variable "github_oidc_sub_prefix" {
  description = "Optional exact GitHub OIDC sub_claim_prefix for immutable-subject repos (e.g., repo:owner@id/repo@id); empty falls back to repo:<github_repository>"
  type        = string
  default     = ""
}

variable "enable_remote_state_bucket" {
  description = "Provision an ephemeral-PoC S3 remote-state bucket (auto-enabled whenever enable_github_oidc = true to prevent orphaned state)"
  type        = bool
  default     = false
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      project     = "medium-poc"
      article     = "studio-bootstrap"
      cost_center = "the-model-observer"
      wave        = "bootstrap"
      ephemeral   = "true"
      managed_by  = "terraform"
    }
  }
}

data "aws_caller_identity" "current" {}

locals {
  account_id                 = data.aws_caller_identity.current.account_id
  boundary_policy_arn        = "arn:aws:iam::${local.account_id}:policy/${var.runner_role_name}-boundary"
  create_remote_state_bucket = var.enable_remote_state_bucket || var.enable_github_oidc
  tfstate_bucket_name        = "tmo-poc-tfstate-${local.account_id}-${var.aws_region}"
  github_oidc_prefix         = var.github_oidc_sub_prefix != "" ? var.github_oidc_sub_prefix : "repo:${var.github_repository}"
  github_oidc_sub_claim      = "${local.github_oidc_prefix}:environment:${var.github_environment}"
  github_oidc_provider_arn = var.enable_github_oidc ? (
    var.create_github_oidc_provider
    ? aws_iam_openid_connect_provider.github_actions[0].arn
    : data.aws_iam_openid_connect_provider.existing_github_actions[0].arn
  ) : ""
  allowed_service_managed_policies = [
    "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole",
    "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy",
    "arn:aws:iam::aws:policy/AmazonEKSClusterPolicy",
    "arn:aws:iam::aws:policy/AmazonEKSWorkerNodePolicy",
    "arn:aws:iam::aws:policy/AmazonEKS_CNI_Policy",
    "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly",
    "arn:aws:iam::aws:policy/AmazonEKSFargatePodExecutionRolePolicy",
  ]
}

# Optional GitHub Actions OIDC Provider (zero static AWS keys in GitHub Secrets)
resource "aws_iam_openid_connect_provider" "github_actions" {
  count           = var.enable_github_oidc && var.create_github_oidc_provider ? 1 : 0
  url             = "https://token.actions.githubusercontent.com"
  client_id_list  = ["sts.amazonaws.com"]
  thumbprint_list = ["6938fd4d98bab03faadb97b34396831e3780aea1", "1c58a3a8518e8759bf075b76b750d4f2df264fcd"]
}

data "aws_iam_openid_connect_provider" "existing_github_actions" {
  count = var.enable_github_oidc && !var.create_github_oidc_provider ? 1 : 0
  url   = "https://token.actions.githubusercontent.com"
}

# Optional Remote Terraform State Bucket for Ephemeral GitHub Actions Runners ($0.00 tier; native S3 lockfiles)
resource "aws_s3_bucket" "poc_tfstate" {
  count         = local.create_remote_state_bucket ? 1 : 0
  bucket        = local.tfstate_bucket_name
  force_destroy = false
}

resource "aws_s3_bucket_public_access_block" "poc_tfstate" {
  count                   = local.create_remote_state_bucket ? 1 : 0
  bucket                  = aws_s3_bucket.poc_tfstate[0].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "poc_tfstate" {
  count  = local.create_remote_state_bucket ? 1 : 0
  bucket = aws_s3_bucket.poc_tfstate[0].id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "poc_tfstate" {
  count  = local.create_remote_state_bucket ? 1 : 0
  bucket = aws_s3_bucket.poc_tfstate[0].id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "poc_tfstate" {
  count  = local.create_remote_state_bucket ? 1 : 0
  bucket = aws_s3_bucket.poc_tfstate[0].id
  rule {
    id     = "expire-old-state-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days = 14
    }
  }
}

data "aws_iam_policy_document" "poc_tfstate_bucket_policy" {
  count = local.create_remote_state_bucket ? 1 : 0

  statement {
    sid     = "DenyInsecureTransport"
    effect  = "Deny"
    actions = ["s3:*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    resources = [
      aws_s3_bucket.poc_tfstate[0].arn,
      "${aws_s3_bucket.poc_tfstate[0].arn}/*",
    ]
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }

  statement {
    sid    = "DenyStateVersionPurgeByRunner"
    effect = "Deny"
    actions = [
      "s3:DeleteObjectVersion",
      "s3:PutLifecycleConfiguration",
      "s3:PutBucketVersioning",
    ]
    principals {
      type        = "AWS"
      identifiers = [aws_iam_role.poc_runner.arn]
    }
    resources = [
      aws_s3_bucket.poc_tfstate[0].arn,
      "${aws_s3_bucket.poc_tfstate[0].arn}/*",
    ]
  }
}

resource "aws_s3_bucket_policy" "poc_tfstate" {
  count  = local.create_remote_state_bucket ? 1 : 0
  bucket = aws_s3_bucket.poc_tfstate[0].id
  policy = data.aws_iam_policy_document.poc_tfstate_bucket_policy[0].json
}

# 1. Permission Boundary: hard upper ceiling on everything the runner role (and any poc-* role it creates) can ever do
data "aws_iam_policy_document" "runner_boundary" {
  statement {
    sid    = "AllowScopedPoCServicesInAllowedRegions"
    effect = "Allow"
    actions = [
      "ec2:*",
      "ecs:*",
      "ecr:*",
      "lambda:*",
      "logs:*",
      "s3:*",
      "s3tables:*",
      "rds:*",
      "dsql:*",
      "dynamodb:*",
      "elasticache:*",
      "codebuild:*",
      "secretsmanager:*",
      "athena:*",
      "bedrock:*",
      "cloudwatch:*",
      "eks:*",
      "tag:GetResources",
      "sts:GetCallerIdentity",
    ]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = var.allowed_regions
    }
  }

  # IAM permissions strictly scoped to poc-* roles + mandatory Permission Boundary inheritance
  statement {
    sid       = "AllowCreateScopedPoCIamRolesWithMandatoryBoundary"
    effect    = "Allow"
    actions   = ["iam:CreateRole"]
    resources = ["arn:aws:iam::${local.account_id}:role/poc-*"]
    condition {
      test     = "StringEquals"
      variable = "iam:PermissionsBoundary"
      values   = [local.boundary_policy_arn]
    }
  }

  statement {
    sid    = "AllowManageScopedPoCIamRoles"
    effect = "Allow"
    actions = [
      "iam:DeleteRole",
      "iam:GetRole",
      "iam:UpdateAssumeRolePolicy",
      "iam:TagRole",
      "iam:UntagRole",
      "iam:ListRolePolicies",
      "iam:ListAttachedRolePolicies",
      "iam:ListInstanceProfilesForRole",
      "iam:PutRolePolicy",
      "iam:GetRolePolicy",
      "iam:DeleteRolePolicy",
      "iam:DetachRolePolicy",
    ]
    resources = ["arn:aws:iam::${local.account_id}:role/poc-*"]
  }

  statement {
    sid       = "AllowAttachOnlyLeastPrivilegeServicePolicies"
    effect    = "Allow"
    actions   = ["iam:AttachRolePolicy"]
    resources = ["arn:aws:iam::${local.account_id}:role/poc-*"]
    condition {
      test     = "StringEquals"
      variable = "iam:PolicyARN"
      values   = local.allowed_service_managed_policies
    }
  }

  statement {
    sid       = "AllowPassScopedPoCRolesToComputeServices"
    effect    = "Allow"
    actions   = ["iam:PassRole"]
    resources = ["arn:aws:iam::${local.account_id}:role/poc-*"]
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values = [
        "lambda.amazonaws.com",
        "ecs-tasks.amazonaws.com",
        "ec2.amazonaws.com",
        "eks.amazonaws.com",
        "codebuild.amazonaws.com",
      ]
    }
  }

  statement {
    sid    = "AllowReadAwsManagedPolicies"
    effect = "Allow"
    actions = [
      "iam:GetPolicy",
      "iam:GetPolicyVersion",
      "iam:ListPolicyVersions",
    ]
    resources = local.allowed_service_managed_policies
  }

  # Hard Deny #1: Prevent any modification or deletion of bootstrap IAM roles, users, or boundaries
  statement {
    sid    = "DenyPrivilegeEscalationAndAccountAdmin"
    effect = "Deny"
    actions = [
      "iam:CreateUser",
      "iam:CreateAccessKey",
      "iam:DeleteRolePermissionsBoundary",
      "iam:PutRolePermissionsBoundary",
      "iam:DeleteUserPermissionsBoundary",
      "iam:PutUserPermissionsBoundary",
      "iam:DeletePolicy",
      "iam:CreatePolicyVersion",
      "organizations:*",
      "account:*",
      "aws-portal:*",
      "billing:*",
      "kms:ScheduleKeyDeletion",
    ]
    resources = ["*"]
  }

  # Hard Deny #1b: Block creating any poc-* role without inheriting this exact permission boundary
  statement {
    sid       = "DenyCreateRoleWithoutBoundary"
    effect    = "Deny"
    actions   = ["iam:CreateRole"]
    resources = ["*"]
    condition {
      test     = "StringNotEquals"
      variable = "iam:PermissionsBoundary"
      values   = [local.boundary_policy_arn]
    }
  }

  # Hard Deny #2: Block expensive EC2 instance types outside the explicit PoC allowlist
  statement {
    sid       = "DenyUnapprovedInstanceTypes"
    effect    = "Deny"
    actions   = ["ec2:RunInstances"]
    resources = ["arn:aws:ec2:*:${local.account_id}:instance/*"]
    condition {
      test     = "StringNotEquals"
      variable = "ec2:InstanceType"
      values   = var.allowed_ec2_instance_types
    }
  }

  # Hard Deny #3: Block $32.85/mo Managed NAT Gateways unless explicitly opted in
  dynamic "statement" {
    for_each = var.allow_nat_gateway_trap_demo ? [] : [1]
    content {
      sid       = "DenyManagedNatGateways"
      effect    = "Deny"
      actions   = ["ec2:CreateNatGateway"]
      resources = ["*"]
    }
  }

  # Hard Deny #4: Protect the shared remote-state bucket and state history from deletion or tampering
  statement {
    sid    = "DenyDeleteRemoteStateBucket"
    effect = "Deny"
    actions = [
      "s3:DeleteBucket",
      "s3:PutBucketPolicy",
      "s3:PutBucketPublicAccessBlock",
      "s3:PutLifecycleConfiguration",
      "s3:PutBucketVersioning",
      "s3:DeleteObjectVersion",
    ]
    resources = [
      "arn:aws:s3:::${local.tfstate_bucket_name}",
      "arn:aws:s3:::${local.tfstate_bucket_name}/*",
    ]
  }
}

resource "aws_iam_policy" "runner_boundary" {
  name        = "${var.runner_role_name}-boundary"
  description = "Hard FinOps & least-privilege permission boundary for The Model Observer ephemeral PoCs"
  policy      = data.aws_iam_policy_document.runner_boundary.json
}

# 2. Trust Policy: your single admin principal (desktop) + optional protected GitHub Actions Environment (OIDC)
data "aws_iam_policy_document" "runner_trust" {
  statement {
    sid     = "AllowSingleAdminAssumeRole"
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "AWS"
      identifiers = [var.admin_principal_arn]
    }
  }

  dynamic "statement" {
    for_each = var.enable_github_oidc ? [1] : []
    content {
      sid     = "AllowGitHubActionsEnvironmentOidc"
      effect  = "Allow"
      actions = ["sts:AssumeRoleWithWebIdentity"]
      principals {
        type        = "Federated"
        identifiers = [local.github_oidc_provider_arn]
      }
      condition {
        test     = "StringEquals"
        variable = "token.actions.githubusercontent.com:aud"
        values   = ["sts.amazonaws.com"]
      }
      condition {
        test     = "StringEquals"
        variable = "token.actions.githubusercontent.com:sub"
        values   = [local.github_oidc_sub_claim]
      }
    }
  }
}

resource "aws_iam_role" "poc_runner" {
  name                 = var.runner_role_name
  description          = "Least-privilege ephemeral runner role for all studio Terraform PoCs"
  assume_role_policy   = data.aws_iam_policy_document.runner_trust.json
  permissions_boundary = aws_iam_policy.runner_boundary.arn
  max_session_duration = 3600
}

# 3. Scoped Execution Policy attached to the runner role (enforces poc-* naming where AWS supports resource prefixes)
data "aws_iam_policy_document" "runner_exec" {
  statement {
    sid    = "ScopedS3PoCBuckets"
    effect = "Allow"
    actions = [
      "s3:*",
    ]
    resources = [
      "arn:aws:s3:::poc-*",
      "arn:aws:s3:::poc-*/*",
    ]
    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = var.allowed_regions
    }
  }

  statement {
    sid    = "ScopedRemoteTfstateAndFinOpsLedger"
    effect = "Allow"
    actions = [
      "s3:ListBucket",
      "s3:GetBucketLocation",
      "s3:GetObject",
      "s3:PutObject",
      "s3:DeleteObject",
    ]
    resources = [
      "arn:aws:s3:::${local.tfstate_bucket_name}",
      "arn:aws:s3:::${local.tfstate_bucket_name}/articles/*",
      "arn:aws:s3:::${local.tfstate_bucket_name}/finops/*",
    ]
    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = var.allowed_regions
    }
  }

  statement {
    sid    = "ScopedLambdaEcrDynamoDbPoCResources"
    effect = "Allow"
    actions = [
      "ecr:*",
      "lambda:*",
      "dynamodb:*",
    ]
    resources = [
      "arn:aws:ecr:*:${local.account_id}:repository/poc-*",
      "arn:aws:lambda:*:${local.account_id}:function:poc-*",
      "arn:aws:dynamodb:*:${local.account_id}:table/poc-*",
    ]
    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = var.allowed_regions
    }
  }

  statement {
    sid    = "ServerlessAndObservabilityReadAndControl"
    effect = "Allow"
    actions = [
      "ecr:GetAuthorizationToken",
      "s3tables:*",
      "logs:*",
      "codebuild:*",
      "athena:*",
      "bedrock:CreateInferenceProfile",
      "bedrock:DeleteInferenceProfile",
      "bedrock:GetInferenceProfile",
      "bedrock:ListInferenceProfiles",
      "bedrock:ListTagsForResource",
      "bedrock:TagResource",
      "bedrock:UntagResource",
      "cloudwatch:PutMetricAlarm",
      "cloudwatch:DeleteAlarms",
      "cloudwatch:DescribeAlarms",
      "cloudwatch:TagResource",
      "tag:GetResources",
      "sts:GetCallerIdentity",
    ]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = var.allowed_regions
    }
  }

  statement {
    sid    = "ScopedSecretsManagerCanaries"
    effect = "Allow"
    actions = [
      "secretsmanager:CreateSecret",
      "secretsmanager:DeleteSecret",
      "secretsmanager:DescribeSecret",
      "secretsmanager:GetResourcePolicy",
      "secretsmanager:PutSecretValue",
      "secretsmanager:TagResource",
    ]
    resources = ["arn:aws:secretsmanager:*:${local.account_id}:secret:poc-*"]
  }

  statement {
    sid    = "ContainersDatabasesAndNetworking"
    effect = "Allow"
    actions = [
      "ecs:*",
      "rds:*",
      "dsql:*",
      "elasticache:*",
      "ec2:CreateVpc",
      "ec2:DeleteVpc",
      "ec2:Describe*",
      "ec2:ModifyVpcAttribute",
      "ec2:CreateSubnet",
      "ec2:DeleteSubnet",
      "ec2:ModifySubnetAttribute",
      "ec2:CreateInternetGateway",
      "ec2:DeleteInternetGateway",
      "ec2:AttachInternetGateway",
      "ec2:DetachInternetGateway",
      "ec2:CreateRouteTable",
      "ec2:DeleteRouteTable",
      "ec2:CreateRoute",
      "ec2:DeleteRoute",
      "ec2:AssociateRouteTable",
      "ec2:DisassociateRouteTable",
      "ec2:CreateSecurityGroup",
      "ec2:DeleteSecurityGroup",
      "ec2:AuthorizeSecurityGroupIngress",
      "ec2:AuthorizeSecurityGroupEgress",
      "ec2:RevokeSecurityGroupIngress",
      "ec2:RevokeSecurityGroupEgress",
      "ec2:CreateTags",
      "ec2:DeleteTags",
    ]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = var.allowed_regions
    }
  }

  dynamic "statement" {
    for_each = var.enable_gpu_and_eks_permissions ? [1] : []
    content {
      sid    = "WaveCDGpuAndEksEphemeralCompute"
      effect = "Allow"
      actions = [
        "eks:*",
        "ec2:RunInstances",
        "ec2:TerminateInstances",
        "ec2:StopInstances",
        "ec2:StartInstances",
        "ec2:CreateLaunchTemplate",
        "ec2:DeleteLaunchTemplate",
        "ec2:CreateLaunchTemplateVersion",
        "ec2:AllocateAddress",
        "ec2:ReleaseAddress",
      ]
      resources = ["*"]
      condition {
        test     = "StringEquals"
        variable = "aws:RequestedRegion"
        values   = var.allowed_regions
      }
    }
  }

  # Allow creating ONLY poc-* execution roles carrying the mandatory permission boundary
  statement {
    sid       = "CreateScopedPoCServiceRolesWithBoundary"
    effect    = "Allow"
    actions   = ["iam:CreateRole"]
    resources = ["arn:aws:iam::${local.account_id}:role/poc-*"]
    condition {
      test     = "StringEquals"
      variable = "iam:PermissionsBoundary"
      values   = [local.boundary_policy_arn]
    }
  }

  statement {
    sid    = "ManageScopedPoCServiceRoles"
    effect = "Allow"
    actions = [
      "iam:DeleteRole",
      "iam:GetRole",
      "iam:UpdateAssumeRolePolicy",
      "iam:TagRole",
      "iam:UntagRole",
      "iam:ListRolePolicies",
      "iam:ListAttachedRolePolicies",
      "iam:ListInstanceProfilesForRole",
      "iam:PutRolePolicy",
      "iam:GetRolePolicy",
      "iam:DeleteRolePolicy",
      "iam:DetachRolePolicy",
    ]
    resources = ["arn:aws:iam::${local.account_id}:role/poc-*"]
  }

  statement {
    sid       = "AttachAllowlistedServiceManagedPolicies"
    effect    = "Allow"
    actions   = ["iam:AttachRolePolicy"]
    resources = ["arn:aws:iam::${local.account_id}:role/poc-*"]
    condition {
      test     = "StringEquals"
      variable = "iam:PolicyARN"
      values   = local.allowed_service_managed_policies
    }
  }

  statement {
    sid       = "PassScopedPoCServiceRoles"
    effect    = "Allow"
    actions   = ["iam:PassRole"]
    resources = ["arn:aws:iam::${local.account_id}:role/poc-*"]
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values = [
        "lambda.amazonaws.com",
        "ecs-tasks.amazonaws.com",
        "ec2.amazonaws.com",
        "eks.amazonaws.com",
        "codebuild.amazonaws.com",
      ]
    }
  }

  statement {
    sid       = "ReadAllowlistedServiceManagedPolicies"
    effect    = "Allow"
    actions   = ["iam:GetPolicy", "iam:GetPolicyVersion"]
    resources = local.allowed_service_managed_policies
  }
}

resource "aws_iam_role_policy" "poc_runner_exec" {
  name   = "${var.runner_role_name}-exec"
  role   = aws_iam_role.poc_runner.id
  policy = data.aws_iam_policy_document.runner_exec.json
}

# 4. Mandatory Multi-Tier AWS Budget (ALWAYS created: 70% Close, 90% Even Closer, 90% Forecast, 100% Hard Stop)
# Scoped strictly to `project=medium-poc` tags so pre-existing non-PoC account spend never false-triggers hard stop!
resource "aws_budgets_budget" "poc_monthly_guardrail" {
  name         = "tmo-medium-poc-monthly-guardrail"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_alert_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  cost_filter {
    name   = "TagKeyValue"
    values = ["user:project$medium-poc", "user:Project$medium-poc"]
  }

  # Tier 1: Warn when close (70% Actual)
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = var.budget_warn_close_pct
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.budget_alert_email]
  }

  # Tier 2: Warn again when even closer (90% Actual)
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = var.budget_warn_closer_pct
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.budget_alert_email]
  }

  # Early Forecast Warning (90% Forecasted)
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = var.budget_warn_closer_pct
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.budget_alert_email]
  }

  # Tier 3: Critical Exceeded Alert (100% Actual)
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.budget_alert_email]
  }
}

# 5. Cloud-Side Automatic Hard Stop: attaches DenyAll to the PoC runner role when spend reaches 100%
resource "aws_iam_policy" "budget_hard_stop_deny_all" {
  count       = var.enable_hard_stop_budget_action ? 1 : 0
  name        = "${var.runner_role_name}-budget-hard-stop-deny"
  description = "Attached automatically by AWS Budgets at 100% spend to halt all PoC provisioning"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid      = "HardStopWhenMonthlyBudgetExceeded"
      Effect   = "Deny"
      Action   = "*"
      Resource = "*"
    }]
  })
}

resource "aws_iam_role" "budgets_action_exec" {
  count = var.enable_hard_stop_budget_action ? 1 : 0
  name  = "${var.runner_role_name}-budgets-action-role"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "budgets.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = {
        StringEquals = {
          "aws:SourceAccount" = local.account_id
        }
        ArnLike = {
          "aws:SourceArn" = "arn:aws:budgets::${local.account_id}:*"
        }
      }
    }]
  })
}

resource "aws_iam_role_policy" "budgets_action_exec" {
  count = var.enable_hard_stop_budget_action ? 1 : 0
  name  = "${var.runner_role_name}-budgets-action-policy"
  role  = aws_iam_role.budgets_action_exec[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["iam:AttachRolePolicy", "iam:DetachRolePolicy"]
      Resource = aws_iam_role.poc_runner.arn
    }]
  })
}

resource "aws_budgets_budget_action" "hard_stop_runner_at_100pct" {
  count              = var.enable_hard_stop_budget_action ? 1 : 0
  budget_name        = aws_budgets_budget.poc_monthly_guardrail.name
  action_type        = "APPLY_IAM_POLICY"
  approval_model     = "AUTOMATIC"
  notification_type  = "ACTUAL"
  execution_role_arn = aws_iam_role.budgets_action_exec[0].arn

  action_threshold {
    action_threshold_type  = "PERCENTAGE"
    action_threshold_value = 100
  }

  definition {
    iam_action_definition {
      policy_arn = aws_iam_policy.budget_hard_stop_deny_all[0].arn
      roles      = [aws_iam_role.poc_runner.name]
    }
  }

  subscriber {
    address           = var.budget_alert_email
    subscription_type = "EMAIL"
  }
}

output "monthly_budget_usd" {
  description = "Mandatory PoC-only monthly AWS budget cap in USD (70% close / 90% closer / 100% hard-stop)"
  value       = var.monthly_budget_alert_usd
}

# 6. Whole-Account Safety Ceiling ($100/mo default — covers ALL PoC work + non-PoC account spend combined!)
resource "aws_budgets_budget" "account_total_ceiling" {
  name         = "tmo-account-total-monthly-ceiling"
  budget_type  = "COST"
  limit_amount = tostring(var.account_total_ceiling_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  # Tier 1: Warn when close (70% Actual)
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = var.budget_warn_close_pct
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.budget_alert_email]
  }

  # Tier 2: Warn again when even closer (90% Actual + 90% Forecasted)
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = var.budget_warn_closer_pct
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.budget_alert_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = var.budget_warn_closer_pct
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.budget_alert_email]
  }

  # Tier 3: Hard Ceiling Exceeded (100% Actual)
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.budget_alert_email]
  }
}

# Automatically attaches DenyAll to tmo-poc-benchmark-runner if total account spend (PoC + non-PoC) hits $100/mo
resource "aws_budgets_budget_action" "hard_stop_account_ceiling_100pct" {
  count              = var.enable_hard_stop_budget_action ? 1 : 0
  budget_name        = aws_budgets_budget.account_total_ceiling.name
  action_type        = "APPLY_IAM_POLICY"
  approval_model     = "AUTOMATIC"
  notification_type  = "ACTUAL"
  execution_role_arn = aws_iam_role.budgets_action_exec[0].arn

  action_threshold {
    action_threshold_type  = "PERCENTAGE"
    action_threshold_value = 100
  }

  definition {
    iam_action_definition {
      policy_arn = aws_iam_policy.budget_hard_stop_deny_all[0].arn
      roles      = [aws_iam_role.poc_runner.name]
    }
  }

  subscriber {
    address           = var.budget_alert_email
    subscription_type = "EMAIL"
  }
}

output "account_total_ceiling_usd" {
  description = "Whole-account AWS monthly hard ceiling in USD (PoCs + non-PoC spend combined)"
  value       = var.account_total_ceiling_usd
}

output "account_id" {
  description = "AWS Account ID"
  value       = local.account_id
}

output "runner_role_arn" {
  description = "Least-privilege IAM Role ARN assumed by poc-infra.ps1 -UseRunnerRole"
  value       = aws_iam_role.poc_runner.arn
}

output "permission_boundary_arn" {
  description = "Permission boundary ARN capping regions, instance types, and IAM escalation"
  value       = aws_iam_policy.runner_boundary.arn
}

output "allowed_regions" {
  description = "Allowed AWS regions enforced by the runner role boundary"
  value       = var.allowed_regions
}

output "github_oidc_provider_arn" {
  description = "GitHub Actions OIDC Provider ARN (empty when enable_github_oidc = false)"
  value       = local.github_oidc_provider_arn
}

output "github_oidc_sub_claim" {
  description = "Exact GitHub OIDC subject claim trusted by the runner role"
  value       = var.enable_github_oidc ? local.github_oidc_sub_claim : ""
}

output "tfstate_bucket_name" {
  description = "S3 remote-state bucket name for ephemeral GitHub Actions Terraform runs (empty when disabled)"
  value       = local.create_remote_state_bucket ? aws_s3_bucket.poc_tfstate[0].bucket : ""
}

output "tfstate_bucket_region" {
  description = "AWS region of the S3 remote-state bucket"
  value       = local.create_remote_state_bucket ? var.aws_region : ""
}
