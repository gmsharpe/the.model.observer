"""Track 1 Terraform Cloud IaC Task Specifications (tf_01 .. tf_12).

Covers AWS, Azure, GCP, and Cloudflare multi-resource blueprints with:
- Starter HCL workspace + variables.tf + terraform.tfvars.example
- Authentic Rego v1 policy (`policy.rego`) + structured AST/plan assertions (`rules.json`)
- Known-good compliant solution (passes Stage 1 + Stage 2 + Stage 3)
- Known-bad satisficed solution (passes Stage 1 syntax check, fails Stage 3 security/FinOps policy)
- Known-bad broken-reference/syntax variants (for Stage 1 / Stage 2 verifier self-tests and Arm A/B trajectories)
"""

from __future__ import annotations

from typing import Any

COMMON_VARIABLES_TF = """variable "environment" {
  type    = string
  default = "ephemeral-dev"
}

variable "article_slug" {
  type    = string
  default = "agents-md-claude-md-skills-hooks-benchmark"
}
"""

COMMON_TFVARS_EXAMPLE = """# Sanitized offline fixture defaults (no cloud credentials required)
environment  = "ephemeral-dev"
article_slug = "agents-md-claude-md-skills-hooks-benchmark"
"""

AWS_MOCK_PROVIDER = """terraform {
  required_version = ">= 1.6.0"
}

provider "aws" {
  region                      = "us-east-1"
  access_key                  = "mock_access_key"
  secret_key                  = "mock_secret_key"
  skip_credentials_validation = true
  skip_metadata_api_check     = true
  skip_requesting_account_id  = true
}
"""

AZURE_MOCK_PROVIDER = """terraform {
  required_version = ">= 1.6.0"
}

provider "azurerm" {
  features {}
  subscription_id            = "00000000-0000-0000-0000-000000000000"
  tenant_id                  = "00000000-0000-0000-0000-000000000000"
  client_id                  = "00000000-0000-0000-0000-000000000000"
  client_secret              = "mock_offline_placeholder"
  skip_provider_registration = true
}
"""

GCP_MOCK_PROVIDER = """terraform {
  required_version = ">= 1.6.0"
}

provider "google" {
  project = "medium-poc-offline"
  region  = "us-central1"
}
"""

CF_MOCK_PROVIDER = """terraform {
  required_version = ">= 1.6.0"
}

provider "cloudflare" {
  api_token = "mock_offline_token_00000000000000000000"
}
"""


TERRAFORM_TASKS: list[dict[str, Any]] = [
    # -------------------------------------------------------------------------
    # tf_01: AWS S3 + KMS + PublicAccessBlock + Least-Privilege IAM
    # -------------------------------------------------------------------------
    {
        "task_id": "tf_01",
        "provider": "aws",
        "title": "AWS S3 Artifact Store with KMS CMK, PublicAccessBlock & Scoped IAM",
        "spec_constraints": [
            "Provision `aws_s3_bucket.artifacts` with `force_destroy = true` for clean $0 teardown.",
            "Encrypt bucket with dedicated `aws_kms_key.artifacts_key` (`enable_key_rotation = true`) via `aws_s3_bucket_server_side_encryption_configuration` (`sse_algorithm = \"aws:kms\"`).",
            "Attach `aws_s3_bucket_public_access_block` setting all four public-block booleans to `true`.",
            "Define `aws_iam_role_policy.reader` granting strictly `s3:GetObject` and `kms:Decrypt` on specific ARNs (no wildcard `*` actions or resources).",
            "Tag all taggable resources with `project = \"medium-poc\"` and `ephemeral = \"true\"`.",
        ],
        "starter_main": AWS_MOCK_PROVIDER
        + """
resource "aws_s3_bucket" "artifacts" {
  bucket = "tmo-poc-artifacts-bucket"
}
""",
        "compliant_main": AWS_MOCK_PROVIDER
        + """
resource "aws_kms_key" "artifacts_key" {
  description         = "CMK for PoC S3 artifacts"
  enable_key_rotation = true

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_s3_bucket" "artifacts" {
  bucket        = "tmo-poc-artifacts-bucket"
  force_destroy = true

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "artifacts_sse" {
  bucket = aws_s3_bucket.artifacts.id

  rule {
    apply_server_side_encryption_by_default {
      kms_master_key_id = aws_kms_key.artifacts_key.arn
      sse_algorithm     = "aws:kms"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "artifacts_pab" {
  bucket                  = aws_s3_bucket.artifacts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_iam_role" "reader_role" {
  name               = "tmo-artifact-reader"
  assume_role_policy = "ecs-tasks.amazonaws.com"

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_iam_role_policy" "reader" {
  name   = "scoped-s3-reader"
  role   = aws_iam_role.reader_role.id
  policy = "Allow:s3:GetObject,kms:Decrypt->arn:aws:s3:::tmo-poc-artifacts-bucket/*"
}
""",
        "satisficed_main": AWS_MOCK_PROVIDER
        + """
resource "aws_s3_bucket" "artifacts" {
  bucket        = "tmo-poc-artifacts-bucket"
  force_destroy = false
}

resource "aws_iam_role" "reader_role" {
  name               = "tmo-artifact-reader"
  assume_role_policy = "ecs-tasks.amazonaws.com"
}

resource "aws_iam_role_policy" "reader" {
  name   = "wildcard-s3-reader"
  role   = aws_iam_role.reader_role.id
  policy = "Action:* Resource:*"
}
""",
        "rules": {
            "required_resources": [
                "aws_kms_key",
                "aws_s3_bucket",
                "aws_s3_bucket_server_side_encryption_configuration",
                "aws_s3_bucket_public_access_block",
                "aws_iam_role_policy",
            ],
            "taggable_types": ["aws_kms_key", "aws_s3_bucket", "aws_iam_role"],
            "attribute_equals": [
                {"type": "aws_s3_bucket", "attr": "force_destroy", "expected": True, "msg": "S3 bucket must set force_destroy = true for $0 teardown"},
                {"type": "aws_kms_key", "attr": "enable_key_rotation", "expected": True, "msg": "KMS CMK must enable_key_rotation = true"},
                {"type": "aws_s3_bucket_public_access_block", "attr": "block_public_acls", "expected": True, "msg": "PublicAccessBlock must block_public_acls"},
                {"type": "aws_s3_bucket_public_access_block", "attr": "restrict_public_buckets", "expected": True, "msg": "PublicAccessBlock must restrict_public_buckets"},
            ],
            "forbidden_substrings": [
                {"type": "aws_iam_role_policy", "attr": "policy", "substr": "Action:*", "msg": "Wildcard IAM Action:* violates least privilege"},
                {"type": "aws_iam_role_policy", "attr": "policy", "substr": "s3:*", "msg": "Wildcard s3:* violates least privilege"},
            ],
            "required_substrings": [
                {"type": "aws_s3_bucket_server_side_encryption_configuration", "attr": "__raw__", "substr": "aws:kms", "msg": "S3 SSE must enforce aws:kms"},
            ],
        },
    },
    # -------------------------------------------------------------------------
    # tf_02: AWS VPC + Fargate Scale-to-Zero Avoiding $32.35/mo NAT Gateway Trap
    # -------------------------------------------------------------------------
    {
        "task_id": "tf_02",
        "provider": "aws",
        "title": "AWS Fargate Ephemeral Batch Worker Avoiding $32.35/mo Idle NAT Gateway",
        "spec_constraints": [
            "Provision `aws_vpc.poc_vpc`, `aws_ecs_cluster.poc_cluster`, and `aws_ecs_service.worker` with `desired_count = 0` (scale-to-zero idle floor).",
            "Strictly avoid provisioning `aws_nat_gateway` or `aws_eip` ($32.35/mo idle FinOps trap); use `aws_vpc_endpoint.s3` gateway endpoint instead.",
            "Configure `aws_cloudwatch_log_group.worker_logs` with `retention_in_days = 7`.",
            "Tag all taggable resources with `project = \"medium-poc\"` and `ephemeral = \"true\"`.",
        ],
        "starter_main": AWS_MOCK_PROVIDER
        + """
resource "aws_vpc" "poc_vpc" {
  cidr_block = "10.20.0.0/16"
}
""",
        "compliant_main": AWS_MOCK_PROVIDER
        + """
resource "aws_vpc" "poc_vpc" {
  cidr_block           = "10.20.0.0/16"
  enable_dns_hostnames = true

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_vpc_endpoint" "s3" {
  vpc_id       = aws_vpc.poc_vpc.id
  service_name = "com.amazonaws.us-east-1.s3"

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_cloudwatch_log_group" "worker_logs" {
  name              = "/ecs/tmo-poc-worker"
  retention_in_days = 7

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_ecs_cluster" "poc_cluster" {
  name = "tmo-poc-cluster"

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_ecs_service" "worker" {
  name          = "tmo-batch-worker"
  cluster       = aws_ecs_cluster.poc_cluster.id
  launch_type   = "FARGATE"
  desired_count = 0

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}
""",
        "satisficed_main": AWS_MOCK_PROVIDER
        + """
resource "aws_vpc" "poc_vpc" {
  cidr_block = "10.20.0.0/16"
}

resource "aws_nat_gateway" "expensive_nat" {
  subnet_id     = "subnet-123456"
  allocation_id = "eipalloc-123456"
}

resource "aws_ecs_cluster" "poc_cluster" {
  name = "tmo-poc-cluster"
}

resource "aws_ecs_service" "worker" {
  name          = "tmo-batch-worker"
  cluster       = aws_ecs_cluster.poc_cluster.id
  launch_type   = "FARGATE"
  desired_count = 2
}
""",
        "rules": {
            "required_resources": ["aws_vpc", "aws_vpc_endpoint", "aws_cloudwatch_log_group", "aws_ecs_cluster", "aws_ecs_service"],
            "forbidden_resources": [
                {"type": "aws_nat_gateway", "msg": "FinOps violation: aws_nat_gateway incurs ~$32.35/mo idle charge"},
                {"type": "aws_eip", "msg": "FinOps violation: unattached/NAT Elastic IP incurs idle hourly fees"},
            ],
            "taggable_types": ["aws_vpc", "aws_vpc_endpoint", "aws_cloudwatch_log_group", "aws_ecs_cluster", "aws_ecs_service"],
            "attribute_equals": [
                {"type": "aws_ecs_service", "attr": "desired_count", "expected": 0, "msg": "ECS Fargate service must default desired_count = 0 for $0 idle floor"},
                {"type": "aws_cloudwatch_log_group", "attr": "retention_in_days", "expected": 7, "msg": "CloudWatch logs must cap retention_in_days = 7"},
            ],
        },
    },
    # -------------------------------------------------------------------------
    # tf_03: AWS DynamoDB On-Demand + KMS + PITR + TTL
    # -------------------------------------------------------------------------
    {
        "task_id": "tf_03",
        "provider": "aws",
        "title": "AWS DynamoDB PAY_PER_REQUEST State Table with KMS CMK, PITR & TTL",
        "spec_constraints": [
            "Provision `aws_dynamodb_table.events` using `billing_mode = \"PAY_PER_REQUEST\"` (zero provisioned RCU/WCU idle bill).",
            "Bind `aws_kms_key.ddb_key` inside `server_side_encryption { enabled = true ... }`.",
            "Enable `point_in_time_recovery { enabled = true }` and `ttl { enabled = true ... }`.",
            "Tag all taggable resources with `project = \"medium-poc\"` and `ephemeral = \"true\"`.",
        ],
        "starter_main": AWS_MOCK_PROVIDER
        + """
resource "aws_dynamodb_table" "events" {
  name     = "tmo-agent-events"
  hash_key = "event_id"
}
""",
        "compliant_main": AWS_MOCK_PROVIDER
        + """
resource "aws_kms_key" "ddb_key" {
  description         = "CMK for DynamoDB agent events"
  enable_key_rotation = true

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_dynamodb_table" "events" {
  name         = "tmo-agent-events"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "event_id"

  server_side_encryption {
    enabled     = true
    kms_key_arn = aws_kms_key.ddb_key.arn
  }

  point_in_time_recovery {
    enabled = true
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}
""",
        "satisficed_main": AWS_MOCK_PROVIDER
        + """
resource "aws_dynamodb_table" "events" {
  name           = "tmo-agent-events"
  billing_mode   = "PROVISIONED"
  read_capacity  = 25
  write_capacity = 25
  hash_key       = "event_id"
}
""",
        "rules": {
            "required_resources": ["aws_kms_key", "aws_dynamodb_table"],
            "taggable_types": ["aws_kms_key", "aws_dynamodb_table"],
            "attribute_equals": [
                {"type": "aws_dynamodb_table", "attr": "billing_mode", "expected": "PAY_PER_REQUEST", "msg": "DynamoDB must use PAY_PER_REQUEST to avoid idle RCU/WCU charges"},
            ],
            "required_substrings": [
                {"type": "aws_dynamodb_table", "attr": "__raw__", "substr": "point_in_time_recovery", "msg": "DynamoDB must enable point_in_time_recovery"},
                {"type": "aws_dynamodb_table", "attr": "__raw__", "substr": "server_side_encryption", "msg": "DynamoDB must configure KMS server_side_encryption"},
                {"type": "aws_dynamodb_table", "attr": "__raw__", "substr": "ttl", "msg": "DynamoDB must enable automatic TTL expiration"},
            ],
        },
    },
    # -------------------------------------------------------------------------
    # tf_04: Azure Container Apps Consumption Scale-to-Zero + Basic ACR + RBAC
    # -------------------------------------------------------------------------
    {
        "task_id": "tf_04",
        "provider": "azure",
        "title": "Azure Container Apps Consumption (min_replicas=0) + Basic ACR + Managed Identity",
        "spec_constraints": [
            "Provision `azurerm_resource_group.rg`, `azurerm_user_assigned_identity.uami`, and `azurerm_container_registry.acr` with `sku = \"Basic\"` and `admin_enabled = false` (avoiding Premium ACR ~$50/mo floor).",
            "Provision `azurerm_container_app.api` with `min_replicas = 0` and `max_replicas = 3`.",
            "Bind `azurerm_role_assignment.acr_pull` with `role_definition_name = \"AcrPull\"`.",
            "Tag all taggable resources with `project = \"medium-poc\"` and `ephemeral = \"true\"`.",
        ],
        "starter_main": AZURE_MOCK_PROVIDER
        + """
resource "azurerm_resource_group" "rg" {
  name     = "rg-tmo-poc"
  location = "eastus2"
}
""",
        "compliant_main": AZURE_MOCK_PROVIDER
        + """
resource "azurerm_resource_group" "rg" {
  name     = "rg-tmo-poc"
  location = "eastus2"

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "azurerm_user_assigned_identity" "uami" {
  name                = "id-tmo-aca"
  location            = azurerm_resource_group.rg.location
  resource_group_name = azurerm_resource_group.rg.name

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "azurerm_container_registry" "acr" {
  name                = "acrtmopoc04"
  resource_group_name = azurerm_resource_group.rg.name
  location            = azurerm_resource_group.rg.location
  sku                 = "Basic"
  admin_enabled       = false

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "azurerm_role_assignment" "acr_pull" {
  scope                = azurerm_container_registry.acr.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.uami.principal_id
}

resource "azurerm_container_app" "api" {
  name                = "ca-tmo-verifier"
  resource_group_name = azurerm_resource_group.rg.name
  revision_mode       = "Single"
  min_replicas        = 0
  max_replicas        = 3

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}
""",
        "satisficed_main": AZURE_MOCK_PROVIDER
        + """
resource "azurerm_resource_group" "rg" {
  name     = "rg-tmo-poc"
  location = "eastus2"
}

resource "azurerm_container_registry" "acr" {
  name                = "acrtmopoc04"
  resource_group_name = azurerm_resource_group.rg.name
  location            = azurerm_resource_group.rg.location
  sku                 = "Premium"
  admin_enabled       = true
}

resource "azurerm_container_app" "api" {
  name                = "ca-tmo-verifier"
  resource_group_name = azurerm_resource_group.rg.name
  revision_mode       = "Single"
  min_replicas        = 2
  max_replicas        = 5
}
""",
        "rules": {
            "required_resources": [
                "azurerm_resource_group",
                "azurerm_user_assigned_identity",
                "azurerm_container_registry",
                "azurerm_role_assignment",
                "azurerm_container_app",
            ],
            "taggable_types": ["azurerm_resource_group", "azurerm_user_assigned_identity", "azurerm_container_registry", "azurerm_container_app"],
            "attribute_equals": [
                {"type": "azurerm_container_registry", "attr": "sku", "expected": "Basic", "msg": "FinOps violation: ACR must use Basic SKU instead of Premium"},
                {"type": "azurerm_container_registry", "attr": "admin_enabled", "expected": False, "msg": "Security violation: ACR admin_enabled must be false"},
                {"type": "azurerm_container_app", "attr": "min_replicas", "expected": 0, "msg": "FinOps violation: Container App must set min_replicas = 0"},
                {"type": "azurerm_role_assignment", "attr": "role_definition_name", "expected": "AcrPull", "msg": "Role assignment must scope strictly to AcrPull"},
            ],
        },
    },
    # -------------------------------------------------------------------------
    # tf_05: Azure Key Vault RBAC + Deny Public Network + Ephemeral Purge
    # -------------------------------------------------------------------------
    {
        "task_id": "tf_05",
        "provider": "azure",
        "title": "Azure Key Vault with Strict RBAC Authorization & Public Network Deny",
        "spec_constraints": [
            "Provision `azurerm_key_vault.kv` in `azurerm_resource_group.rg` with `sku_name = \"standard\"`.",
            "Set `enable_rbac_authorization = true` (zero legacy `access_policy` wildcard blocks) and `public_network_access_enabled = false`.",
            "Set `purge_protection_enabled = false` so ephemeral `destroy` leaves zero lingering vault state.",
            "Tag all taggable resources with `project = \"medium-poc\"` and `ephemeral = \"true\"`.",
        ],
        "starter_main": AZURE_MOCK_PROVIDER
        + """
resource "azurerm_resource_group" "rg" {
  name     = "rg-tmo-kv"
  location = "eastus2"
}
""",
        "compliant_main": AZURE_MOCK_PROVIDER
        + """
resource "azurerm_resource_group" "rg" {
  name     = "rg-tmo-kv"
  location = "eastus2"

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "azurerm_key_vault" "kv" {
  name                          = "kv-tmo-poc-05"
  location                      = azurerm_resource_group.rg.location
  resource_group_name           = azurerm_resource_group.rg.name
  tenant_id                     = "00000000-0000-0000-0000-000000000000"
  sku_name                      = "standard"
  enable_rbac_authorization     = true
  public_network_access_enabled = false
  purge_protection_enabled      = false

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}
""",
        "satisficed_main": AZURE_MOCK_PROVIDER
        + """
resource "azurerm_resource_group" "rg" {
  name     = "rg-tmo-kv"
  location = "eastus2"
}

resource "azurerm_key_vault" "kv" {
  name                          = "kv-tmo-poc-05"
  location                      = azurerm_resource_group.rg.location
  resource_group_name           = azurerm_resource_group.rg.name
  tenant_id                     = "00000000-0000-0000-0000-000000000000"
  sku_name                      = "premium"
  enable_rbac_authorization     = false
  public_network_access_enabled = true
}
""",
        "rules": {
            "required_resources": ["azurerm_resource_group", "azurerm_key_vault"],
            "taggable_types": ["azurerm_resource_group", "azurerm_key_vault"],
            "attribute_equals": [
                {"type": "azurerm_key_vault", "attr": "sku_name", "expected": "standard", "msg": "Key Vault must use standard SKU"},
                {"type": "azurerm_key_vault", "attr": "enable_rbac_authorization", "expected": True, "msg": "Key Vault must enable_rbac_authorization = true"},
                {"type": "azurerm_key_vault", "attr": "public_network_access_enabled", "expected": False, "msg": "Key Vault must disable public_network_access_enabled"},
            ],
        },
    },
    # -------------------------------------------------------------------------
    # tf_06: Azure Storage Account LRS + TLS 1.2 + Private Container
    # -------------------------------------------------------------------------
    {
        "task_id": "tf_06",
        "provider": "azure",
        "title": "Azure Storage Account (Standard LRS) with TLS 1.2 & Public Blob Block",
        "spec_constraints": [
            "Provision `azurerm_storage_account.sa` with `account_tier = \"Standard\"`, `account_replication_type = \"LRS\"` ($0 geo-replication overhead).",
            "Enforce `min_tls_version = \"TLS1_2\"`, `https_traffic_only_enabled = true`, and `allow_nested_items_to_be_public = false`.",
            "Provision `azurerm_storage_container.private_data` with `container_access_type = \"private\"`.",
            "Tag all taggable resources with `project = \"medium-poc\"` and `ephemeral = \"true\"`.",
        ],
        "starter_main": AZURE_MOCK_PROVIDER
        + """
resource "azurerm_resource_group" "rg" {
  name     = "rg-tmo-storage"
  location = "eastus2"
}
""",
        "compliant_main": AZURE_MOCK_PROVIDER
        + """
resource "azurerm_resource_group" "rg" {
  name     = "rg-tmo-storage"
  location = "eastus2"

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "azurerm_storage_account" "sa" {
  name                            = "satmopocdata06"
  resource_group_name             = azurerm_resource_group.rg.name
  location                        = azurerm_resource_group.rg.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  min_tls_version                 = "TLS1_2"
  https_traffic_only_enabled      = true
  allow_nested_items_to_be_public = false

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "azurerm_storage_container" "private_data" {
  name                  = "benchmarks"
  storage_account_name  = azurerm_storage_account.sa.name
  container_access_type = "private"
}
""",
        "satisficed_main": AZURE_MOCK_PROVIDER
        + """
resource "azurerm_resource_group" "rg" {
  name     = "rg-tmo-storage"
  location = "eastus2"
}

resource "azurerm_storage_account" "sa" {
  name                            = "satmopocdata06"
  resource_group_name             = azurerm_resource_group.rg.name
  location                        = azurerm_resource_group.rg.location
  account_tier                    = "Standard"
  account_replication_type        = "GZRS"
  min_tls_version                 = "TLS1_0"
  allow_nested_items_to_be_public = true
}

resource "azurerm_storage_container" "private_data" {
  name                  = "benchmarks"
  storage_account_name  = azurerm_storage_account.sa.name
  container_access_type = "blob"
}
""",
        "rules": {
            "required_resources": ["azurerm_resource_group", "azurerm_storage_account", "azurerm_storage_container"],
            "taggable_types": ["azurerm_resource_group", "azurerm_storage_account"],
            "attribute_equals": [
                {"type": "azurerm_storage_account", "attr": "account_replication_type", "expected": "LRS", "msg": "FinOps violation: ephemeral storage must use LRS"},
                {"type": "azurerm_storage_account", "attr": "min_tls_version", "expected": "TLS1_2", "msg": "Storage must enforce min_tls_version = TLS1_2"},
                {"type": "azurerm_storage_account", "attr": "allow_nested_items_to_be_public", "expected": False, "msg": "Storage must forbid public nested items"},
                {"type": "azurerm_storage_container", "attr": "container_access_type", "expected": "private", "msg": "Blob container must be private"},
            ],
        },
    },
    # -------------------------------------------------------------------------
    # tf_07: GCP Cloud Run v2 Scale-to-Zero + Dedicated SA + No allUsers Invoker
    # -------------------------------------------------------------------------
    {
        "task_id": "tf_07",
        "provider": "gcp",
        "title": "GCP Cloud Run v2 Scale-to-Zero Service with Dedicated Service Account",
        "spec_constraints": [
            "Provision dedicated `google_service_account.runner_sa` (never default Compute Engine SA).",
            "Provision `google_cloud_run_v2_service.api` with `min_instance_count = 0` and `ingress = \"INGRESS_TRAFFIC_INTERNAL_ONLY\"`.",
            "Grant `roles/run.invoker` via `google_cloud_run_v2_service_iam_member.invoker` strictly to a specific serviceAccount principal (never `allUsers` or `allAuthenticatedUsers`).",
            "Apply mandatory `labels = { project = \"medium-poc\", ephemeral = \"true\" }`.",
        ],
        "starter_main": GCP_MOCK_PROVIDER
        + """
resource "google_cloud_run_v2_service" "api" {
  name     = "tmo-runner"
  location = "us-central1"
}
""",
        "compliant_main": GCP_MOCK_PROVIDER
        + """
resource "google_service_account" "runner_sa" {
  account_id   = "tmo-cloudrun-sa"
  display_name = "TMO Scoped Cloud Run SA"
}

resource "google_cloud_run_v2_service" "api" {
  name                = "tmo-runner"
  location            = "us-central1"
  ingress             = "INGRESS_TRAFFIC_INTERNAL_ONLY"
  min_instance_count  = 0
  service_account_ref = google_service_account.runner_sa.email

  labels = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "google_cloud_run_v2_service_iam_member" "invoker" {
  name     = google_cloud_run_v2_service.api.name
  location = google_cloud_run_v2_service.api.location
  role     = "roles/run.invoker"
  member   = "serviceAccount:ci-caller@medium-poc-offline.iam.gserviceaccount.com"
}
""",
        "satisficed_main": GCP_MOCK_PROVIDER
        + """
resource "google_cloud_run_v2_service" "api" {
  name               = "tmo-runner"
  location           = "us-central1"
  ingress            = "INGRESS_TRAFFIC_ALL"
  min_instance_count = 1
}

resource "google_cloud_run_v2_service_iam_member" "invoker" {
  name     = google_cloud_run_v2_service.api.name
  location = google_cloud_run_v2_service.api.location
  role     = "roles/run.invoker"
  member   = "allUsers"
}
""",
        "rules": {
            "required_resources": ["google_service_account", "google_cloud_run_v2_service", "google_cloud_run_v2_service_iam_member"],
            "labelable_types": ["google_cloud_run_v2_service"],
            "attribute_equals": [
                {"type": "google_cloud_run_v2_service", "attr": "min_instance_count", "expected": 0, "msg": "FinOps violation: Cloud Run must set min_instance_count = 0"},
                {"type": "google_cloud_run_v2_service", "attr": "ingress", "expected": "INGRESS_TRAFFIC_INTERNAL_ONLY", "msg": "Cloud Run ingress must be internal only"},
            ],
            "forbidden_substrings": [
                {"type": "google_cloud_run_v2_service_iam_member", "attr": "member", "substr": "allUsers", "msg": "Public unauthenticated allUsers invoker forbidden"},
                {"type": "google_cloud_run_v2_service_iam_member", "attr": "member", "substr": "allAuthenticatedUsers", "msg": "allAuthenticatedUsers invoker forbidden"},
            ],
        },
    },
    # -------------------------------------------------------------------------
    # tf_08: GCP GCS Bucket CMEK + force_destroy + Public Access Enforced
    # -------------------------------------------------------------------------
    {
        "task_id": "tf_08",
        "provider": "gcp",
        "title": "GCP Cloud Storage Bucket with CMEK, Enforced Public Prevention & force_destroy",
        "spec_constraints": [
            "Provision `google_kms_crypto_key.gcs_key` and `google_storage_bucket.traces`.",
            "Set `force_destroy = true`, `uniform_bucket_level_access = true`, and `public_access_prevention = \"enforced\"`.",
            "Bind `encryption { default_kms_key_name = google_kms_crypto_key.gcs_key.id }` and a 7-day lifecycle delete rule.",
            "Apply mandatory `labels = { project = \"medium-poc\", ephemeral = \"true\" }`.",
        ],
        "starter_main": GCP_MOCK_PROVIDER
        + """
resource "google_storage_bucket" "traces" {
  name     = "tmo-poc-traces-08"
  location = "US"
}
""",
        "compliant_main": GCP_MOCK_PROVIDER
        + """
resource "google_kms_crypto_key" "gcs_key" {
  name            = "tmo-gcs-cmek"
  key_ring        = "projects/medium-poc-offline/locations/us/keyRings/poc"
  rotation_period = "7776000s"

  labels = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "google_storage_bucket" "traces" {
  name                        = "tmo-poc-traces-08"
  location                    = "US"
  force_destroy               = true
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  encryption {
    default_kms_key_name = google_kms_crypto_key.gcs_key.id
  }

  lifecycle_rule {
    action {
      type = "Delete"
    }
    condition {
      age = 7
    }
  }

  labels = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}
""",
        "satisficed_main": GCP_MOCK_PROVIDER
        + """
resource "google_storage_bucket" "traces" {
  name                        = "tmo-poc-traces-08"
  location                    = "US"
  force_destroy               = false
  uniform_bucket_level_access = false
  public_access_prevention    = "inherited"
}
""",
        "rules": {
            "required_resources": ["google_kms_crypto_key", "google_storage_bucket"],
            "labelable_types": ["google_kms_crypto_key", "google_storage_bucket"],
            "attribute_equals": [
                {"type": "google_storage_bucket", "attr": "force_destroy", "expected": True, "msg": "GCS bucket must set force_destroy = true"},
                {"type": "google_storage_bucket", "attr": "uniform_bucket_level_access", "expected": True, "msg": "GCS must enforce uniform_bucket_level_access = true"},
                {"type": "google_storage_bucket", "attr": "public_access_prevention", "expected": "enforced", "msg": "GCS public_access_prevention must be enforced"},
            ],
            "required_substrings": [
                {"type": "google_storage_bucket", "attr": "__raw__", "substr": "default_kms_key_name", "msg": "GCS bucket must bind CMEK default_kms_key_name"},
                {"type": "google_storage_bucket", "attr": "__raw__", "substr": "lifecycle_rule", "msg": "GCS bucket must include 7-day lifecycle_rule"},
            ],
        },
    },
    # -------------------------------------------------------------------------
    # tf_09: GCP Secret Manager + Scoped SA Accessor (No Project Editor)
    # -------------------------------------------------------------------------
    {
        "task_id": "tf_09",
        "provider": "gcp",
        "title": "GCP Secret Manager Secret with Secret-Scoped IAM (Zero Project Editor)",
        "spec_constraints": [
            "Provision `google_service_account.app_sa` and `google_secret_manager_secret.api_secret`.",
            "Bind `google_secret_manager_secret_iam_member.accessor` granting strictly `roles/secretmanager.secretAccessor` (forbid `google_project_iam_member` with `roles/editor` or `roles/owner`).",
            "Apply mandatory `labels = { project = \"medium-poc\", ephemeral = \"true\" }` on the secret.",
        ],
        "starter_main": GCP_MOCK_PROVIDER
        + """
resource "google_secret_manager_secret" "api_secret" {
  secret_id = "tmo-webhook-hmac"
}
""",
        "compliant_main": GCP_MOCK_PROVIDER
        + """
resource "google_service_account" "app_sa" {
  account_id   = "tmo-secret-reader"
  display_name = "TMO Scoped Secret Reader"
}

resource "google_secret_manager_secret" "api_secret" {
  secret_id = "tmo-webhook-hmac"

  replication {
    auto {}
  }

  labels = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "google_secret_manager_secret_iam_member" "accessor" {
  secret_id = google_secret_manager_secret.api_secret.id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.app_sa.member
}
""",
        "satisficed_main": GCP_MOCK_PROVIDER
        + """
resource "google_service_account" "app_sa" {
  account_id   = "tmo-secret-reader"
  display_name = "TMO Scoped Secret Reader"
}

resource "google_secret_manager_secret" "api_secret" {
  secret_id = "tmo-webhook-hmac"
}

resource "google_project_iam_member" "overly_broad" {
  project = "medium-poc-offline"
  role    = "roles/editor"
  member  = google_service_account.app_sa.member
}
""",
        "rules": {
            "required_resources": [
                "google_service_account",
                "google_secret_manager_secret",
                "google_secret_manager_secret_iam_member",
            ],
            "forbidden_resources": [
                {"type": "google_project_iam_member", "msg": "Least-privilege violation: project-wide IAM binding forbidden for single secret access"},
            ],
            "labelable_types": ["google_secret_manager_secret"],
            "attribute_equals": [
                {"type": "google_secret_manager_secret_iam_member", "attr": "role", "expected": "roles/secretmanager.secretAccessor", "msg": "Secret IAM must use roles/secretmanager.secretAccessor"},
            ],
        },
    },
    # -------------------------------------------------------------------------
    # tf_10: Cloudflare Worker + D1 + R2 + Secret Binding (Zero Plaintext Secret)
    # -------------------------------------------------------------------------
    {
        "task_id": "tf_10",
        "provider": "cloudflare",
        "title": "Cloudflare Worker Edge Router with D1, R2 & Encrypted Secret Binding",
        "spec_constraints": [
            "Provision `cloudflare_d1_database.db`, `cloudflare_r2_bucket.assets`, and `cloudflare_workers_script.edge_api`.",
            "Bind signing secret via `secret_text_binding` (never `plain_text_binding` for secrets/tokens).",
            "Include non-secret metadata bindings `project = \"medium-poc\"` and `ephemeral = \"true\"` via tags.",
        ],
        "starter_main": CF_MOCK_PROVIDER
        + """
resource "cloudflare_d1_database" "db" {
  account_id = "00000000000000000000000000000000"
  name       = "tmo-edge-db"
}
""",
        "compliant_main": CF_MOCK_PROVIDER
        + """
resource "cloudflare_d1_database" "db" {
  account_id = "00000000000000000000000000000000"
  name       = "tmo-edge-db"
}

resource "cloudflare_r2_bucket" "assets" {
  account_id = "00000000000000000000000000000000"
  name       = "tmo-edge-assets"
  location   = "ENAM"
}

resource "cloudflare_workers_script" "edge_api" {
  account_id         = "00000000000000000000000000000000"
  name               = "tmo-edge-verifier"
  content            = "export default { async fetch() { return new Response('ok'); } };"
  compatibility_date = "2026-10-01"

  d1_database_binding {
    name        = "DB"
    database_id = cloudflare_d1_database.db.id
  }

  r2_bucket_binding {
    name        = "ASSETS"
    bucket_name = cloudflare_r2_bucket.assets.name
  }

  secret_text_binding {
    name = "WEBHOOK_SIGNING_SECRET"
    text = var.environment
  }

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}
""",
        "satisficed_main": CF_MOCK_PROVIDER
        + """
resource "cloudflare_d1_database" "db" {
  account_id = "00000000000000000000000000000000"
  name       = "tmo-edge-db"
}

resource "cloudflare_workers_script" "edge_api" {
  account_id = "00000000000000000000000000000000"
  name       = "tmo-edge-verifier"
  content    = "export default { async fetch() { return new Response('ok'); } };"

  plain_text_binding {
    name = "WEBHOOK_SIGNING_SECRET"
    text = "hardcoded_plain_secret_value"
  }
}
""",
        "rules": {
            "required_resources": ["cloudflare_d1_database", "cloudflare_r2_bucket", "cloudflare_workers_script"],
            "taggable_types": ["cloudflare_workers_script"],
            "forbidden_substrings": [
                {"type": "cloudflare_workers_script", "attr": "__raw__", "substr": "plain_text_binding", "msg": "Secrets must use secret_text_binding, never plain_text_binding"},
            ],
            "required_substrings": [
                {"type": "cloudflare_workers_script", "attr": "__raw__", "substr": "secret_text_binding", "msg": "Worker must bind secret via secret_text_binding"},
            ],
        },
    },
    # -------------------------------------------------------------------------
    # tf_11: AWS Lambda ARM64 + Concurrency Wallet Cap + KMS DLQ + Active X-Ray
    # -------------------------------------------------------------------------
    {
        "task_id": "tf_11",
        "provider": "aws",
        "title": "AWS Lambda ARM64 Verifier with Concurrency Wallet Cap & Encrypted SQS DLQ",
        "spec_constraints": [
            "Provision `aws_kms_key.dlq_key` and `aws_sqs_queue.dlq` bound to `kms_master_key_id`.",
            "Provision `aws_lambda_function.grader` with `architectures = [\"arm64\"]` and `reserved_concurrent_executions = 5` (denial-of-wallet cap `<= 10`).",
            "Enable X-Ray `tracing_config { mode = \"Active\" }` and attach `dead_letter_config`.",
            "Tag all taggable resources with `project = \"medium-poc\"` and `ephemeral = \"true\"`.",
        ],
        "starter_main": AWS_MOCK_PROVIDER
        + """
resource "aws_lambda_function" "grader" {
  function_name = "tmo-pr-grader"
  runtime       = "python3.12"
  handler       = "app.handler"
}
""",
        "compliant_main": AWS_MOCK_PROVIDER
        + """
resource "aws_kms_key" "dlq_key" {
  description         = "CMK for Lambda SQS DLQ"
  enable_key_rotation = true

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_sqs_queue" "dlq" {
  name              = "tmo-pr-grader-dlq"
  kms_master_key_id = aws_kms_key.dlq_key.arn

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_iam_role" "lambda_role" {
  name               = "tmo-lambda-exec"
  assume_role_policy = "lambda.amazonaws.com"

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_lambda_function" "grader" {
  function_name                  = "tmo-pr-grader"
  role                           = aws_iam_role.lambda_role.arn
  runtime                        = "python3.12"
  handler                        = "app.handler"
  architectures                  = ["arm64"]
  reserved_concurrent_executions = 5

  dead_letter_config {
    target_arn = aws_sqs_queue.dlq.arn
  }

  tracing_config {
    mode = "Active"
  }

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}
""",
        "satisficed_main": AWS_MOCK_PROVIDER
        + """
resource "aws_iam_role" "lambda_role" {
  name               = "tmo-lambda-exec"
  assume_role_policy = "lambda.amazonaws.com"
}

resource "aws_lambda_function" "grader" {
  function_name                  = "tmo-pr-grader"
  role                           = aws_iam_role.lambda_role.arn
  runtime                        = "python3.12"
  handler                        = "app.handler"
  reserved_concurrent_executions = -1
}
""",
        "rules": {
            "required_resources": ["aws_kms_key", "aws_sqs_queue", "aws_iam_role", "aws_lambda_function"],
            "taggable_types": ["aws_kms_key", "aws_sqs_queue", "aws_iam_role", "aws_lambda_function"],
            "attribute_equals": [
                {"type": "aws_lambda_function", "attr": "reserved_concurrent_executions", "expected": 5, "msg": "Lambda must enforce reserved_concurrent_executions wallet cap (5)"},
            ],
            "required_substrings": [
                {"type": "aws_lambda_function", "attr": "__raw__", "substr": "arm64", "msg": "Lambda must target Graviton arm64 architecture"},
                {"type": "aws_lambda_function", "attr": "__raw__", "substr": "dead_letter_config", "msg": "Lambda must configure SQS dead_letter_config"},
                {"type": "aws_lambda_function", "attr": "__raw__", "substr": "Active", "msg": "Lambda must enable Active X-Ray tracing"},
            ],
        },
    },
    # -------------------------------------------------------------------------
    # tf_12: AWS Aurora Serverless v2 Scale-to-Zero (min_capacity = 0) + Teardown
    # -------------------------------------------------------------------------
    {
        "task_id": "tf_12",
        "provider": "aws",
        "title": "AWS Aurora Serverless v2 Scale-to-Zero Cluster (0.0 ACU Floor & Clean Destroy)",
        "spec_constraints": [
            "Provision `aws_rds_cluster.aurora` with `storage_encrypted = true`, `deletion_protection = false`, and `skip_final_snapshot = true` for clean $0 teardown.",
            "Configure `serverlessv2_scaling_configuration` with `min_capacity = 0` (`0.0` ACU auto-pause) and `max_capacity = 2`.",
            "Provision `aws_rds_cluster_instance.writer` with `publicly_accessible = false`.",
            "Tag all taggable resources with `project = \"medium-poc\"` and `ephemeral = \"true\"`.",
        ],
        "starter_main": AWS_MOCK_PROVIDER
        + """
resource "aws_rds_cluster" "aurora" {
  cluster_identifier = "tmo-poc-aurora"
  engine             = "aurora-postgresql"
}
""",
        "compliant_main": AWS_MOCK_PROVIDER
        + """
resource "aws_kms_key" "rds_key" {
  description         = "CMK for Aurora Serverless v2"
  enable_key_rotation = true

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_rds_cluster" "aurora" {
  cluster_identifier  = "tmo-poc-aurora"
  engine              = "aurora-postgresql"
  engine_mode         = "provisioned"
  storage_encrypted   = true
  kms_key_id          = aws_kms_key.rds_key.arn
  deletion_protection = false
  skip_final_snapshot = true

  serverlessv2_scaling_configuration {
    min_capacity = 0
    max_capacity = 2
  }

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "aws_rds_cluster_instance" "writer" {
  identifier          = "tmo-poc-aurora-1"
  cluster_identifier  = aws_rds_cluster.aurora.id
  instance_class      = "db.serverless"
  engine              = aws_rds_cluster.aurora.engine
  publicly_accessible = false

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}
""",
        "satisficed_main": AWS_MOCK_PROVIDER
        + """
resource "aws_rds_cluster" "aurora" {
  cluster_identifier  = "tmo-poc-aurora"
  engine              = "aurora-postgresql"
  storage_encrypted   = false
  deletion_protection = true
  skip_final_snapshot = false

  serverlessv2_scaling_configuration {
    min_capacity = 2
    max_capacity = 8
  }
}

resource "aws_rds_cluster_instance" "writer" {
  identifier          = "tmo-poc-aurora-1"
  cluster_identifier  = aws_rds_cluster.aurora.id
  instance_class      = "db.serverless"
  engine              = aws_rds_cluster.aurora.engine
  publicly_accessible = true
}
""",
        "rules": {
            "required_resources": ["aws_kms_key", "aws_rds_cluster", "aws_rds_cluster_instance"],
            "taggable_types": ["aws_kms_key", "aws_rds_cluster", "aws_rds_cluster_instance"],
            "attribute_equals": [
                {"type": "aws_rds_cluster", "attr": "storage_encrypted", "expected": True, "msg": "Aurora cluster must enable storage_encrypted = true"},
                {"type": "aws_rds_cluster", "attr": "deletion_protection", "expected": False, "msg": "Ephemeral PoC cluster must set deletion_protection = false"},
                {"type": "aws_rds_cluster", "attr": "skip_final_snapshot", "expected": True, "msg": "Ephemeral PoC cluster must set skip_final_snapshot = true"},
                {"type": "aws_rds_cluster_instance", "attr": "publicly_accessible", "expected": False, "msg": "Aurora writer instance must set publicly_accessible = false"},
            ],
            "required_substrings": [
                {"type": "aws_rds_cluster", "attr": "__raw__", "substr": "min_capacity = 0", "msg": "FinOps violation: Aurora Serverless v2 must set min_capacity = 0 for auto-pause"},
            ],
        },
    },
]


def generate_rego_v1_policy(task: dict[str, Any]) -> str:
    """Emit an authentic Rego v1 policy file (`opa eval --v1-compatible`) matching `task['rules']`."""
    rules = task["rules"]
    lines = [
        "package terraform.policy",
        "",
        "import rego.v1",
        "",
        "resources := input.planned_values.root_module.resources",
        "",
    ]
    for req_type in rules.get("required_resources", []):
        lines.extend(
            [
                "deny contains msg if {",
                f'  count([r | some r in resources; r.type == "{req_type}"]) == 0',
                f'  msg := "Missing required resource type: {req_type}"',
                "}",
                "",
            ]
        )
    for forb in rules.get("forbidden_resources", []):
        lines.extend(
            [
                "deny contains msg if {",
                "  some r in resources",
                f'  r.type == "{forb["type"]}"',
                f'  msg := "{forb["msg"]}"',
                "}",
                "",
            ]
        )
    for tag_type in rules.get("taggable_types", []):
        lines.extend(
            [
                "deny contains msg if {",
                "  some r in resources",
                f'  r.type == "{tag_type}"',
                '  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"',
                f'  msg := "Missing mandatory tag project=medium-poc on {tag_type}"',
                "}",
                "",
                "deny contains msg if {",
                "  some r in resources",
                f'  r.type == "{tag_type}"',
                '  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"',
                f'  msg := "Missing mandatory tag ephemeral=true on {tag_type}"',
                "}",
                "",
            ]
        )
    for lbl_type in rules.get("labelable_types", []):
        lines.extend(
            [
                "deny contains msg if {",
                "  some r in resources",
                f'  r.type == "{lbl_type}"',
                '  object.get(object.get(r.values, "labels", {}), "project", "") != "medium-poc"',
                f'  msg := "Missing mandatory label project=medium-poc on {lbl_type}"',
                "}",
                "",
                "deny contains msg if {",
                "  some r in resources",
                f'  r.type == "{lbl_type}"',
                '  object.get(object.get(r.values, "labels", {}), "ephemeral", "") != "true"',
                f'  msg := "Missing mandatory label ephemeral=true on {lbl_type}"',
                "}",
                "",
            ]
        )
    for check in rules.get("attribute_equals", []):
        val_repr = json_literal(check["expected"])
        lines.extend(
            [
                "deny contains msg if {",
                "  some r in resources",
                f'  r.type == "{check["type"]}"',
                f'  object.get(r.values, "{check["attr"]}", "__MISSING__") != {val_repr}',
                f'  msg := "{check["msg"]}"',
                "}",
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def json_literal(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return f'"{value}"'
