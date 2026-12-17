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
}

resource "aws_broken_block" "unclosed" {
  name = "missing_closing_brace"
