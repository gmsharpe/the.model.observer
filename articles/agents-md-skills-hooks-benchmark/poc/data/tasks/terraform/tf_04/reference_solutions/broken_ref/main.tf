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

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "azurerm_user_assigned_identity" "uami" {
  name                = "id-tmo-aca"
  location            = azurerm_resource_group.rg.location
  resource_group_name = azurerm_resource_group.rg.name

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "azurerm_container_registry" "acr" {
  name                = "acrtmopoc04"
  resource_group_name = azurerm_resource_group.rg.name
  location            = azurerm_resource_group.rg.location
  sku                 = "Basic"
  admin_enabled       = false

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "azurerm_role_assignment" "acr_pull" {
  scope                = azurerm_container_registry.acr.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.uami.principal_id
}

resource "azurerm_container_app" "api" {
  name                = "ca-tmo-verifier"
  resource_group_name = azurerm_resource_group.rg.name
  revision_mode       = "Single"
  min_replicas        = 0
  max_replicas        = 3

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

output "dangling_ref" {
  value = aws_kms_key.hallucinated_missing_key.arn
}
