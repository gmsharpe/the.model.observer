# Ephemeral Azure Container Apps (Consumption, scale-to-zero) streaming AI agent gateway.
# Designed for offline validation (`poc-infra.ps1 -Provider azure -Action validate-offline`)
# and 1-command $0 teardown (`-Action destroy`) via a dedicated Resource Group.

terraform {
  required_version = ">= 1.6.0"
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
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
}

variable "location" {
  description = "Azure region for ephemeral PoC resources"
  type        = string
  default     = "westus2"
}

variable "container_image" {
  description = "Container image running the FastAPI streaming agent gateway"
  type        = string
  default     = "mcr.microsoft.com/k8se/quickstart:latest"
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-${substr(var.article_slug, 0, min(16, length(var.article_slug)))}-${random_id.suffix.hex}"
  common_tags = {
    project     = "medium-poc"
    article     = var.article_slug
    cost_center = "the-model-observer"
    wave        = "wave-a"
    ephemeral   = "true"
    managed_by  = "terraform"
  }
}

# Dedicated 1-RG-per-PoC guarantees clean 1-command teardown back to $0.00.
resource "azurerm_resource_group" "poc" {
  name     = "rg-${local.name_prefix}"
  location = var.location
  tags     = local.common_tags
}

resource "azurerm_log_analytics_workspace" "poc" {
  name                = "law-${local.name_prefix}"
  location            = azurerm_resource_group.poc.location
  resource_group_name = azurerm_resource_group.poc.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
  tags                = local.common_tags
}

resource "azurerm_container_app_environment" "poc" {
  name                       = "cae-${local.name_prefix}"
  location                   = azurerm_resource_group.poc.location
  resource_group_name        = azurerm_resource_group.poc.name
  log_analytics_workspace_id = azurerm_log_analytics_workspace.poc.id
  tags                       = local.common_tags
}

# Scale-to-zero Consumption Container App (min_replicas = 0 avoids idle $ burn;
# max_replicas = 2 mirrors our 2-replica cross-replica continuation probe).
resource "azurerm_container_app" "streaming_gateway" {
  name                         = "ca-${local.name_prefix}"
  container_app_environment_id = azurerm_container_app_environment.poc.id
  resource_group_name          = azurerm_resource_group.poc.name
  revision_mode                = "Single"
  tags                         = local.common_tags

  template {
    min_replicas = 0
    max_replicas = 2

    container {
      name   = "streaming-agent-gateway"
      image  = var.container_image
      cpu    = 1.0
      memory = "2Gi"

      env {
        name  = "SCRAM_ADMISSION_MODE"
        value = "aimd_scram"
      }

      env {
        name  = "WATCHDOG_TIMEOUT_SECONDS"
        value = "15"
      }
    }
  }

  ingress {
    external_enabled = true
    target_port      = 8000
    transport        = "http"

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }
}

output "resource_group_name" {
  description = "Dedicated ephemeral Resource Group for this PoC"
  value       = azurerm_resource_group.poc.name
}

output "container_app_fqdn" {
  description = "HTTPS ingress FQDN for SSE streaming smoke validation"
  value       = azurerm_container_app.streaming_gateway.ingress[0].fqdn
}
