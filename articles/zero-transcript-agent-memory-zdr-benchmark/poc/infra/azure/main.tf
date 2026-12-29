# Ephemeral Azure PostgreSQL Flexible Server (Burstable B1ms) for Zero-Transcript Continuation State.
# Demonstrates the ~$12-$15/mo scale-minimal alternative to ~$200+/mo Azure Managed Redis HA.
# Always validate offline with CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 and destroy back to $0.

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

variable "pg_admin_password" {
  description = "Ephemeral PostgreSQL administrator password (supply via TF_VAR_pg_admin_password, never commit)"
  type        = string
  sensitive   = true
  default     = "EphemeralDemo!Pass2026"
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-${substr(var.article_slug, 0, min(18, length(var.article_slug)))}-${random_id.suffix.hex}"
  common_tags = {
    project     = "medium-poc"
    article     = var.article_slug
    cost_center = "the-model-observer"
    wave        = "wave-a"
    ephemeral   = "true"
    managed_by  = "terraform"
  }
}

# Dedicated 1-RG-per-PoC ensures clean 1-command teardown back to $0/mo.
resource "azurerm_resource_group" "poc" {
  name     = "rg-${local.name_prefix}"
  location = var.location
  tags     = local.common_tags
}

# Burstable B1ms (~$12-$15/mo) replaces ~$200+/mo provisioned Azure Managed Redis HA for <1 KB TTL slots.
resource "azurerm_postgresql_flexible_server" "continuation_store" {
  name                   = "pg-${local.name_prefix}"
  resource_group_name    = azurerm_resource_group.poc.name
  location               = azurerm_resource_group.poc.location
  version                = "16"
  administrator_login    = "zdradmin"
  administrator_password = var.pg_admin_password
  sku_name               = "B_Standard_B1ms"
  storage_mb             = 32768
  backup_retention_days  = 7
  zone                   = "1"
  tags                   = local.common_tags
}

# Dedicated database hosting the indexed `continuation_state (scope_hash, expires_at_epoch, payload_json)` table.
resource "azurerm_postgresql_flexible_server_database" "continuation_db" {
  name      = "zdr_continuation"
  server_id = azurerm_postgresql_flexible_server.continuation_store.id
  collation = "en_US.utf8"
  charset   = "utf8"
}

output "resource_group_name" {
  description = "Dedicated ephemeral Resource Group for this PoC"
  value       = azurerm_resource_group.poc.name
}

output "postgres_server_fqdn" {
  description = "FQDN of the ephemeral Burstable B1ms continuation database"
  value       = azurerm_postgresql_flexible_server.continuation_store.fqdn
}
