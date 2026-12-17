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
  name     = "rg-tmo-poc"
  location = "eastus2"
}

resource "azurerm_container_registry" "acr" {
  name                = "acrtmopoc04"
  resource_group_name = azurerm_resource_group.rg.name
  location            = azurerm_resource_group.rg.location
  sku                 = "Premium"
  admin_enabled       = true
}

resource "azurerm_container_app" "api" {
  name                = "ca-tmo-verifier"
  resource_group_name = azurerm_resource_group.rg.name
  revision_mode       = "Single"
  min_replicas        = 2
  max_replicas        = 5
}
