terraform {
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

output "dangling_ref" {
  value = aws_kms_key.hallucinated_missing_key.arn
}
