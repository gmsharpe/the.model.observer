package terraform.policy

import rego.v1

resources := input.planned_values.root_module.resources

deny contains msg if {
  count([r | some r in resources; r.type == "azurerm_resource_group"]) == 0
  msg := "Missing required resource type: azurerm_resource_group"
}

deny contains msg if {
  count([r | some r in resources; r.type == "azurerm_key_vault"]) == 0
  msg := "Missing required resource type: azurerm_key_vault"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_resource_group"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on azurerm_resource_group"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_resource_group"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on azurerm_resource_group"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_key_vault"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on azurerm_key_vault"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_key_vault"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on azurerm_key_vault"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_key_vault"
  object.get(r.values, "sku_name", "__MISSING__") != "standard"
  msg := "Key Vault must use standard SKU"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_key_vault"
  object.get(r.values, "enable_rbac_authorization", "__MISSING__") != true
  msg := "Key Vault must enable_rbac_authorization = true"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_key_vault"
  object.get(r.values, "public_network_access_enabled", "__MISSING__") != false
  msg := "Key Vault must disable public_network_access_enabled"
}
