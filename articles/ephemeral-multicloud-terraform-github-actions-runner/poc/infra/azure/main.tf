# Ephemeral Azure Smoke Stack for Local-to-GitHub-Actions PoC Runner
#
# Every PoC isolates into one dedicated Resource Group (`rg-poc-*`) stamped with the
# uniform 6-key lowercase FinOps tag taxonomy so post-destroy audits (`az group list --tag`)
# can prove zero lingering Azure resources in a single API call.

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
  }
}

provider "azurerm" {
  features {
    resource_group {
      prevent_deletion_if_contains_resources = false
    }
  }
}

variable "article_slug" {
  description = "Kebab-case article slug for uniform FinOps tagging and zero-orphan verification"
  type        = string
  default     = "ephemeral-multicloud-terraform-github-actions-runner"
}

variable "location" {
  description = "Azure region for ephemeral PoC smoke resources"
  type        = string
  default     = "westus2"
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix  = "poc-runner-${random_id.suffix.hex}"
  storage_name = "stpocrun${random_id.suffix.hex}"
  common_tags = {
    project     = "medium-poc"
    article     = var.article_slug
    cost_center = "the-model-observer"
    wave        = "wave-a"
    ephemeral   = "true"
    managed_by  = "terraform"
  }
}

resource "azurerm_resource_group" "poc" {
  name     = "rg-${local.name_prefix}"
  location = var.location
  tags     = local.common_tags
}

resource "azurerm_storage_account" "receipts" {
  name                            = local.storage_name
  resource_group_name             = azurerm_resource_group.poc.name
  location                        = azurerm_resource_group.poc.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = false
  tags                            = local.common_tags
}

output "resource_group_name" {
  description = "Dedicated ephemeral Resource Group for 1-command teardown"
  value       = azurerm_resource_group.poc.name
}

output "storage_account_name" {
  description = "Private Standard LRS storage account for smoke receipts"
  value       = azurerm_storage_account.receipts.name
}

output "location" {
  description = "Deployed Azure region"
  value       = azurerm_resource_group.poc.location
}

output "smoke_canary_secret" {
  description = "Sensitive output verifying CI redacts `sensitive: true` values"
  value       = "canary-${random_id.suffix.hex}"
  sensitive   = true
}
