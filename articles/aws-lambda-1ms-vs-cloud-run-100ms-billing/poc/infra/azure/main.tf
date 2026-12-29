terraform {
  required_version = ">= 1.6.0"
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = ">= 4.46.0, < 6.0.0"
    }
  }
}

provider "azurerm" {
  features {}
}

variable "location" {
  type    = string
  default = "eastus"
}

variable "name_prefix" {
  type    = string
  default = "finops-granularity"
}

variable "aca_min_replicas" {
  type        = number
  default     = 0
  description = "Set 0 for scale-to-zero; setting 1 adds an $11.83/mo idle floor (66.7% non-discounted RAM)."
}

variable "container_image" {
  type    = string
  default = "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest"
}

locals {
  common_tags = {
    project     = "medium-poc"
    article     = "aws-lambda-1ms-vs-cloud-run-100ms-billing"
    cost_center = "the-model-observer"
    wave        = "wave-a"
    ephemeral   = "true"
    managed_by  = "terraform"
  }
}

resource "azurerm_resource_group" "poc" {
  name     = "rg-${var.name_prefix}"
  location = var.location
  tags     = local.common_tags
}

resource "azurerm_user_assigned_identity" "runtime" {
  name                = "uami-${var.name_prefix}"
  location            = azurerm_resource_group.poc.location
  resource_group_name = azurerm_resource_group.poc.name
  tags                = local.common_tags
}

resource "azurerm_storage_account" "fc1" {
  name                            = "stfinopsgranularity01"
  resource_group_name             = azurerm_resource_group.poc.name
  location                        = azurerm_resource_group.poc.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  allow_nested_items_to_be_public = false
  shared_access_key_enabled       = false
  tags                            = local.common_tags
}

resource "azurerm_storage_container" "fc1_deploy" {
  name                  = "app-package-fc1"
  storage_account_id    = azurerm_storage_account.fc1.id
  container_access_type = "private"
}

# 1 ms billing granularity, scale-to-zero, zero always-on App Service B1 ($13.14-$54.75/mo) tax
resource "azurerm_service_plan" "fc1" {
  name                = "asp-${var.name_prefix}-fc1"
  resource_group_name = azurerm_resource_group.poc.name
  location            = azurerm_resource_group.poc.location
  os_type             = "Linux"
  sku_name            = "FC1"
  tags                = local.common_tags
}

resource "azurerm_function_app_flex_consumption" "hotpath_fc1" {
  name                = "func-${var.name_prefix}-fc1"
  resource_group_name = azurerm_resource_group.poc.name
  location            = azurerm_resource_group.poc.location
  service_plan_id     = azurerm_service_plan.fc1.id

  storage_container_type            = "blobContainer"
  storage_container_endpoint        = "${azurerm_storage_account.fc1.primary_blob_endpoint}${azurerm_storage_container.fc1_deploy.name}"
  storage_authentication_type       = "UserAssignedIdentity"
  storage_user_assigned_identity_id = azurerm_user_assigned_identity.runtime.id

  runtime_name           = "python"
  runtime_version        = "3.12"
  instance_memory_in_mb  = 512
  maximum_instance_count = 40
  http_concurrency       = 16

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.runtime.id]
  }

  site_config {}

  app_settings = {
    BILLING_GRANULARITY = "1ms"
  }

  tags = local.common_tags
}

# 1 s billing granularity + non-discounted idle RAM ($0.000003/GiB-s) whenever min_replicas >= 1
resource "azurerm_container_app_environment" "aca_env" {
  name                = "cae-${var.name_prefix}"
  location            = azurerm_resource_group.poc.location
  resource_group_name = azurerm_resource_group.poc.name
  tags                = local.common_tags
}

resource "azurerm_container_app" "hotpath_aca" {
  name                         = "ca-${var.name_prefix}"
  container_app_environment_id = azurerm_container_app_environment.aca_env.id
  resource_group_name          = azurerm_resource_group.poc.name
  revision_mode                = "Single"
  tags                         = local.common_tags

  template {
    min_replicas = var.aca_min_replicas
    max_replicas = 5

    container {
      name   = "hotpath"
      image  = var.container_image
      cpu    = 0.5
      memory = "1Gi"

      env {
        name  = "BILLING_GRANULARITY"
        value = "1s"
      }
    }
  }
}
