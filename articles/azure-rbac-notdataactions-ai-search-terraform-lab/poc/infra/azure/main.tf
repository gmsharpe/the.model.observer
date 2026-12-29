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
  default     = "azure-rbac-notdataactions-ai-search-terraform-lab"
}

variable "location" {
  description = "Azure region for ephemeral PoC resources"
  type        = string
  default     = "westus2"
}

variable "enable_notdataactions_fix" {
  description = "true = enforce explicit NotDataActions read-only guard; false = reproduce overly broad data-plane access"
  type        = bool
  default     = true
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

resource "azurerm_user_assigned_identity" "agent" {
  name                = "uami-${local.name_prefix}"
  location            = azurerm_resource_group.poc.location
  resource_group_name = azurerm_resource_group.poc.name
  tags                = local.common_tags
}

resource "azurerm_search_service" "lab" {
  name                         = "srch-${replace(local.name_prefix, "_", "-")}"
  resource_group_name          = azurerm_resource_group.poc.name
  location                     = azurerm_resource_group.poc.location
  sku                          = "free"
  local_authentication_enabled = false
  tags                         = local.common_tags
}

resource "azurerm_role_definition" "search_agent_role" {
  name        = "AI Search Agent Role (${local.name_prefix})"
  scope       = azurerm_search_service.lab.id
  description = "Demonstrates why NotDataActions is mandatory to prevent index document deletes"

  permissions {
    actions = ["Microsoft.Search/searchServices/read"]
    data_actions = var.enable_notdataactions_fix ? [
      "Microsoft.Search/searchServices/indexes/documents/read",
      "Microsoft.Search/searchServices/indexes/read"
      ] : [
      "Microsoft.Search/searchServices/indexes/documents/*"
    ]
    not_data_actions = var.enable_notdataactions_fix ? [
      "Microsoft.Search/searchServices/indexes/documents/write",
      "Microsoft.Search/searchServices/indexes/documents/delete",
      "Microsoft.Search/searchServices/indexes/delete"
    ] : []
  }

  assignable_scopes = [azurerm_search_service.lab.id]
}

resource "azurerm_role_assignment" "agent" {
  scope              = azurerm_search_service.lab.id
  role_definition_id = azurerm_role_definition.search_agent_role.role_definition_resource_id
  principal_id       = azurerm_user_assigned_identity.agent.principal_id
}

output "resource_group_name" { value = azurerm_resource_group.poc.name }
output "search_service_name" { value = azurerm_search_service.lab.name }
output "agent_principal_id" { value = azurerm_user_assigned_identity.agent.principal_id }
output "notdataactions_enforced" { value = var.enable_notdataactions_fix }
