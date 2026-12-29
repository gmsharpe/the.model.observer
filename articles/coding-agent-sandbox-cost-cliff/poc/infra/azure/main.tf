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
  default     = "coding-agent-sandbox-idle-wait-costs"
}

variable "location" {
  description = "Azure region for ephemeral PoC resources"
  type        = string
  default     = "westus2"
}

variable "sandbox_container_image" {
  description = "Container image for the untrusted non-root sandbox bridge (override after pushing to registry)"
  type        = string
  default     = "mcr.microsoft.com/k8se/quickstart:latest"
}

variable "sandbox_hmac_secret_placeholder" {
  description = "HMAC-SHA256 shared secret injected at apply time via TF_VAR_sandbox_hmac_secret_placeholder"
  type        = string
  sensitive   = true
  default     = "override-via-tf-var-at-apply-time"
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-${substr(var.article_slug, 0, min(18, length(var.article_slug)))}-${random_id.suffix.hex}"
  # Azure Container App names have a strict 32-character lowercase limit
  ca_name = substr("ca-${local.name_prefix}", 0, 32)
  common_tags = {
    project     = "medium-poc"
    article     = var.article_slug
    cost_center = "the-model-observer"
    wave        = "wave-a"
    ephemeral   = "true"
    managed_by  = "terraform"
  }
}

# 1. Dedicated 1-RG-per-PoC ensures clean 1-command teardown to $0.00/mo
resource "azurerm_resource_group" "poc" {
  name     = "rg-${local.name_prefix}"
  location = var.location
  tags     = local.common_tags
}

# 2. Consumption-plan Azure Container Apps Environment ($0.00/mo idle floor)
resource "azurerm_container_app_environment" "sandbox" {
  name                = "cae-${local.name_prefix}"
  location            = azurerm_resource_group.poc.location
  resource_group_name = azurerm_resource_group.poc.name
  tags                = local.common_tags
}

# 3. Scale-to-Zero Untrusted Sandbox Container App (1.0 vCPU, 2Gi RAM, min_replicas = 0)
resource "azurerm_container_app" "sandbox" {
  name                         = local.ca_name
  container_app_environment_id = azurerm_container_app_environment.sandbox.id
  resource_group_name          = azurerm_resource_group.poc.name
  revision_mode                = "Single"
  tags                         = local.common_tags

  secret {
    name  = "sandbox-bridge-hmac"
    value = var.sandbox_hmac_secret_placeholder
  }

  template {
    min_replicas = 0
    max_replicas = 4

    container {
      name   = "untrusted-sandbox"
      image  = var.sandbox_container_image
      cpu    = 1.0
      memory = "2Gi"

      env {
        name  = "SANDBOX_ZONE"
        value = "untrusted"
      }

      env {
        name        = "SANDBOX_BRIDGE_HMAC_SECRET"
        secret_name = "sandbox-bridge-hmac"
      }
    }
  }

  ingress {
    external_enabled = true
    target_port      = 8080
    transport        = "auto"

    traffic_weight {
      percentage      = 100
      latest_revision = true
    }
  }
}

output "resource_group_name" {
  description = "Dedicated ephemeral Resource Group for this PoC"
  value       = azurerm_resource_group.poc.name
}

output "location" {
  description = "Deployed Azure region"
  value       = azurerm_resource_group.poc.location
}

output "container_app_name" {
  description = "Scale-to-zero Azure Container App name (min_replicas = 0)"
  value       = azurerm_container_app.sandbox.name
}

output "sandbox_https_fqdn" {
  description = "HMAC-SHA256 authenticated HTTPS ingress FQDN"
  value       = azurerm_container_app.sandbox.latest_revision_fqdn
}
