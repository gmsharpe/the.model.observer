# Ephemeral Azure Container Apps (Consumption, scale-to-zero) stack for the
# MCP Apps vs. Hardcoded React Tool Renderers streaming benchmark.
# Validates offline with zero credentials:
#   terraform -chdir=infra/azure init -backend=false && terraform -chdir=infra/azure validate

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
  default     = "mcp-apps-vs-react-tool-renderers-benchmark"
}

variable "location" {
  description = "Azure region for ephemeral PoC resources"
  type        = string
  default     = "westus2"
}

variable "container_image" {
  description = "Public container image serving the FastMCP SSE endpoint"
  type        = string
  default     = "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest"
}

variable "allowed_parent_origin" {
  description = "Approved SaaS/LMS parent origin injected into CSP frame-ancestors"
  type        = string
  default     = "https://lms-portal.example"
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-${substr(var.article_slug, 0, min(14, length(var.article_slug)))}-${random_id.suffix.hex}"
  common_tags = {
    project     = "medium-poc"
    article     = var.article_slug
    cost_center = "the-model-observer"
    wave        = "wave-a"
    ephemeral   = "true"
    managed_by  = "terraform"
  }
}

# Dedicated 1-RG-per-PoC ensures clean 1-command teardown back to $0.00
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

# Scale-to-zero Consumption container app: min_replicas = 0 ensures $0 idle compute
resource "azurerm_container_app" "mcp_sse_host" {
  name                         = "ca-${local.name_prefix}"
  container_app_environment_id = azurerm_container_app_environment.poc.id
  resource_group_name          = azurerm_resource_group.poc.name
  revision_mode                = "Single"
  tags                         = local.common_tags

  template {
    min_replicas = 0
    max_replicas = 3

    container {
      name   = "fastmcp-ui-server"
      image  = var.container_image
      cpu    = 0.5
      memory = "1Gi"

      env {
        name  = "MCP_ALLOWED_PARENT_ORIGIN"
        value = var.allowed_parent_origin
      }
      env {
        name  = "MCP_CHIPS_PARTITIONED"
        value = "true"
      }
    }
  }

  ingress {
    external_enabled = true
    target_port      = 80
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
  description = "HTTPS endpoint for the scale-to-zero Azure Container Apps SSE host"
  value       = azurerm_container_app.mcp_sse_host.ingress[0].fqdn
}
