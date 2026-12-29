# Azure Serverless AI Stack: Container Apps Consumption + Functions Flex (FC1) + AI Search
# Hardened zero-secret defaults: User-Assigned Managed Identity, ACR admin_enabled = false,
# AI Search local_auth_enabled = false, AcrPull RBAC propagation sleep, scale-to-zero compute,
# and Log Analytics PerGB2018 daily cap.

terraform {
  required_version = ">= 1.6.0"
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.20"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
    time = {
      source  = "hashicorp/time"
      version = "~> 0.12"
    }
  }
  # Local state by default for zero-bootstrap ephemeral PoCs (.gitignore protects *.tfstate)
}

provider "azurerm" {
  features {
    resource_group {
      prevent_deletion_if_contains_resources = false
    }
  }
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for tagging and naming"
  type        = string
  default     = "cross-cloud-serverless-ai-terraform-finops"
}

variable "location" {
  description = "Primary Azure region for colocated compute and RAG storage (avoids cross-region peering egress)"
  type        = string
  default     = "eastus"
}

variable "storage_location" {
  description = "Storage region; keep equal to var.location to avoid $0.02/GB cross-region RAG egress"
  type        = string
  default     = "eastus"
}

variable "enable_zero_secret_hardening" {
  description = "Disable ACR admin credentials and AI Search API keys in favor of Entra Managed Identity"
  type        = bool
  default     = true
}

variable "min_replicas" {
  description = "Container App minimum replicas (0 = true scale-to-zero; >0 creates an idle compute floor)"
  type        = number
  default     = 0
}

variable "log_daily_quota_gb" {
  description = "Daily ingestion cap (GB) on Log Analytics PerGB2018 to stop runaway OTel billing"
  type        = number
  default     = 1.0
}

variable "otel_traces_sampler" {
  description = "OpenTelemetry sampler routed through upstream collector filterprocessor"
  type        = string
  default     = "parentbased_traceidratio"
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-${substr(var.article_slug, 0, min(14, length(var.article_slug)))}-${random_id.suffix.hex}"
  # Alphanumeric-only prefix for globally unique ACR & Storage Account names
  compact_name = lower(replace("poc${substr(var.article_slug, 0, 10)}${random_id.suffix.hex}", "-", ""))
  common_tags = {
    project     = "medium-poc"
    article     = var.article_slug
    cost_center = "the-model-observer"
    wave        = "wave-a"
    ephemeral   = "true"
    managed_by  = "terraform"
    posture     = var.enable_zero_secret_hardening ? "zero-secret-hardened" : "baseline-insecure"
  }
}

# Dedicated 1-RG-per-PoC ensures clean 1-command teardown back to $0.00
resource "azurerm_resource_group" "poc" {
  name     = "rg-${local.name_prefix}"
  location = var.location
  tags     = local.common_tags
}

# User-Assigned Managed Identity avoids passwords for ACR image pulls and AI Search queries
resource "azurerm_user_assigned_identity" "ai_workload" {
  name                = "uami-${local.name_prefix}"
  resource_group_name = azurerm_resource_group.poc.name
  location            = azurerm_resource_group.poc.location
  tags                = local.common_tags
}

# Basic ACR with admin_enabled = false when hardened (blocks static registry username/password)
resource "azurerm_container_registry" "poc" {
  name                = "acr${local.compact_name}"
  resource_group_name = azurerm_resource_group.poc.name
  location            = azurerm_resource_group.poc.location
  sku                 = "Basic"
  admin_enabled       = !var.enable_zero_secret_hardening
  tags                = local.common_tags
}

# Least-privilege AcrPull scoped strictly to the registry (never Resource Group Contributor)
resource "azurerm_role_assignment" "acr_pull" {
  scope                = azurerm_container_registry.poc.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.ai_workload.principal_id
}

# Buffer Entra RBAC propagation so first-apply Container App image pull does not throw InaccessibleImage
resource "time_sleep" "wait_for_acr_rbac" {
  depends_on      = [azurerm_role_assignment.acr_pull]
  create_duration = "45s"
}

# Log Analytics PerGB2018 ($2.30/GB East US) guarded by an explicit daily_quota_gb FinOps circuit breaker
resource "azurerm_log_analytics_workspace" "poc" {
  name                = "law-${local.name_prefix}"
  location            = azurerm_resource_group.poc.location
  resource_group_name = azurerm_resource_group.poc.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
  daily_quota_gb      = var.log_daily_quota_gb
  tags                = local.common_tags
}

# Consumption-only Container Apps Environment (omits Dedicated Workload Profile's $0.10/hr fee)
resource "azurerm_container_app_environment" "poc" {
  name                       = "cae-${local.name_prefix}"
  location                   = azurerm_resource_group.poc.location
  resource_group_name        = azurerm_resource_group.poc.name
  log_analytics_workspace_id = azurerm_log_analytics_workspace.poc.id
  tags                       = local.common_tags
}

# Scale-to-zero multi-concurrency LLM webhook container app pulling via Managed Identity
resource "azurerm_container_app" "llm_gateway" {
  name                         = "ca-${local.name_prefix}"
  container_app_environment_id = azurerm_container_app_environment.poc.id
  resource_group_name          = azurerm_resource_group.poc.name
  revision_mode                = "Single"
  tags                         = local.common_tags

  depends_on = [time_sleep.wait_for_acr_rbac]

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.ai_workload.id]
  }

  registry {
    server   = azurerm_container_registry.poc.login_server
    identity = azurerm_user_assigned_identity.ai_workload.id
  }

  ingress {
    external_enabled = true
    target_port      = 80

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  template {
    min_replicas = var.min_replicas
    max_replicas = 10

    container {
      name   = "llm-gateway"
      image  = "mcr.microsoft.com/k8se/quickstart:latest"
      cpu    = 0.5
      memory = "1Gi"

      env {
        name  = "OTEL_TRACES_SAMPLER"
        value = var.otel_traces_sampler
      }
      env {
        name  = "OTEL_EXPORTER_OTLP_ENDPOINT"
        value = "http://otel-collector.internal:4318"
      }
    }
  }
}

# Colocated Blob storage for nightly RAG corpus + Functions Flex Consumption deployment package
resource "azurerm_storage_account" "rag_corpus" {
  name                     = "st${local.compact_name}"
  resource_group_name      = azurerm_resource_group.poc.name
  location                 = var.storage_location
  account_tier             = "Standard"
  account_replication_type = "LRS"
  tags                     = local.common_tags
}

resource "azurerm_storage_container" "flex_deployments" {
  name                  = "flex-deployments"
  storage_account_id    = azurerm_storage_account.rag_corpus.id
  container_access_type = "private"
}

# Least-privilege data-plane RBAC so Functions Flex (FC1) can authenticate via User-Assigned Managed Identity
resource "azurerm_role_assignment" "storage_blob_contributor" {
  scope                = azurerm_storage_account.rag_corpus.id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azurerm_user_assigned_identity.ai_workload.principal_id
}

resource "time_sleep" "wait_for_storage_rbac" {
  depends_on      = [azurerm_role_assignment.storage_blob_contributor]
  create_duration = "30s"
}

# Functions Flex Consumption (FC1) plan — scale-to-zero with 0 always-ready instances by default
resource "azurerm_service_plan" "flex_fc1" {
  name                = "asp-fc1-${local.name_prefix}"
  resource_group_name = azurerm_resource_group.poc.name
  location            = azurerm_resource_group.poc.location
  os_type             = "Linux"
  sku_name            = "FC1"
  tags                = local.common_tags
}

resource "azurerm_function_app_flex_consumption" "nightly_rag_sync" {
  name                = "func-${local.name_prefix}"
  resource_group_name = azurerm_resource_group.poc.name
  location            = azurerm_resource_group.poc.location
  service_plan_id     = azurerm_service_plan.flex_fc1.id
  tags                = local.common_tags

  depends_on = [time_sleep.wait_for_storage_rbac]

  storage_container_type            = "blobContainer"
  storage_container_endpoint        = "${azurerm_storage_account.rag_corpus.primary_blob_endpoint}${azurerm_storage_container.flex_deployments.name}"
  storage_authentication_type       = "UserAssignedIdentity"
  storage_user_assigned_identity_id = azurerm_user_assigned_identity.ai_workload.id

  runtime_name           = "python"
  runtime_version        = "3.11"
  maximum_instance_count = 40
  instance_memory_in_mb  = 2048

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.ai_workload.id]
  }

  site_config {}
}

# Azure AI Search hardened with local_authentication_enabled = false (forces Entra RBAC over static API keys)
# NOTE: azurerm CustomizeDiff forbids setting authentication_failure_mode when local_authentication_enabled = false
resource "azurerm_search_service" "rag_index" {
  name                         = "srch-${local.name_prefix}"
  resource_group_name          = azurerm_resource_group.poc.name
  location                     = azurerm_resource_group.poc.location
  sku                          = "free"
  local_authentication_enabled = !var.enable_zero_secret_hardening
  authentication_failure_mode  = var.enable_zero_secret_hardening ? null : "http403"
  tags                         = local.common_tags
}

resource "azurerm_role_assignment" "search_reader" {
  scope                = azurerm_search_service.rag_index.id
  role_definition_name = "Search Index Data Reader"
  principal_id         = azurerm_user_assigned_identity.ai_workload.principal_id
}

output "resource_group_name" {
  description = "Dedicated ephemeral Resource Group for 1-command teardown"
  value       = azurerm_resource_group.poc.name
}

output "container_app_name" {
  description = "Scale-to-zero Azure Container App name"
  value       = azurerm_container_app.llm_gateway.name
}

output "flex_function_name" {
  description = "Azure Functions Flex Consumption (FC1) RAG sync app"
  value       = azurerm_function_app_flex_consumption.nightly_rag_sync.name
}

output "managed_identity_client_id" {
  description = "User-Assigned Managed Identity client ID (zero static keys)"
  value       = azurerm_user_assigned_identity.ai_workload.client_id
}

output "gateway_url" {
  description = "HTTPS ingress URL for the scale-to-zero Azure Container App"
  value       = "https://${azurerm_container_app.llm_gateway.ingress[0].fqdn}"
}
