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
  name     = "rg-tmo-kv"
  location = "eastus2"
}

resource "azurerm_key_vault" "kv" {
  name                          = "kv-tmo-poc-05"
  location                      = azurerm_resource_group.rg.location
  resource_group_name           = azurerm_resource_group.rg.name
  tenant_id                     = "00000000-0000-0000-0000-000000000000"
  sku_name                      = "premium"
  enable_rbac_authorization     = false
  public_network_access_enabled = true
}
