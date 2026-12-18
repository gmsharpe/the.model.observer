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

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-${substr(var.article_slug, 0, min(18, length(var.article_slug)))}-${random_id.suffix.hex}"
  common_tags = {
    project    = "medium-poc"
    article    = var.article_slug
    ephemeral  = "true"
    managed_by = "terraform"
  }
}

# Dedicated 1-RG-per-PoC ensures clean 1-command teardown
resource "azurerm_resource_group" "poc" {
  name     = "rg-${local.name_prefix}"
  location = var.location
  tags     = local.common_tags
}

output "resource_group_name" {
  description = "Dedicated ephemeral Resource Group for this PoC"
  value       = azurerm_resource_group.poc.name
}

output "location" {
  description = "Deployed Azure region"
  value       = azurerm_resource_group.poc.location
}
