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
  # Local gitignored .tfstate for zero-bootstrap ephemeral PoCs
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
  default     = "netflix-vs-microsoft-agent-governance-audit"
}

variable "location" {
  description = "Azure region for ephemeral PoC resources"
  type        = string
  default     = "westus2"
}

variable "search_sku" {
  description = "Azure AI Search SKU (free = $0.00 smoke tier; basic for higher throughput)"
  type        = string
  default     = "free"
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

# Dedicated 1-RG-per-PoC ensures clean 1-command $0 teardown
resource "azurerm_resource_group" "poc" {
  name     = "rg-${local.name_prefix}"
  location = var.location
  tags     = local.common_tags
}

resource "azurerm_user_assigned_identity" "agent_identity" {
  name                = "uami-${local.name_prefix}"
  location            = azurerm_resource_group.poc.location
  resource_group_name = azurerm_resource_group.poc.name
  tags                = local.common_tags
}

# Zero-secret Azure AI Search (local_authentication_enabled = false disables admin API keys)
resource "azurerm_search_service" "foundry_rag" {
  name                         = "srch-${replace(local.name_prefix, "_", "-")}"
  resource_group_name          = azurerm_resource_group.poc.name
  location                     = azurerm_resource_group.poc.location
  sku                          = var.search_sku
  local_authentication_enabled = false
  tags                         = local.common_tags
}

# Assigns the custom NotDataActions role defined in rbac_custom_role.tf to the agent's Managed Identity
resource "azurerm_role_assignment" "agent_readonly" {
  scope              = azurerm_search_service.foundry_rag.id
  role_definition_id = azurerm_role_definition.foundry_search_readonly_agent.role_definition_resource_id
  principal_id       = azurerm_user_assigned_identity.agent_identity.principal_id
}

output "resource_group_name" { value = azurerm_resource_group.poc.name }
output "search_service_name" { value = azurerm_search_service.foundry_rag.name }
output "agent_principal_id" { value = azurerm_user_assigned_identity.agent_identity.principal_id }
output "custom_role_id" { value = azurerm_role_definition.foundry_search_readonly_agent.role_definition_resource_id }
