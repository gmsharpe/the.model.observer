package terraform.policy

import rego.v1

resources := input.planned_values.root_module.resources

deny contains msg if {
  count([r | some r in resources; r.type == "azurerm_resource_group"]) == 0
  msg := "Missing required resource type: azurerm_resource_group"
}

deny contains msg if {
  count([r | some r in resources; r.type == "azurerm_storage_account"]) == 0
  msg := "Missing required resource type: azurerm_storage_account"
}

deny contains msg if {
  count([r | some r in resources; r.type == "azurerm_storage_container"]) == 0
  msg := "Missing required resource type: azurerm_storage_container"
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
  r.type == "azurerm_storage_account"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on azurerm_storage_account"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_storage_account"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on azurerm_storage_account"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_storage_account"
  object.get(r.values, "account_replication_type", "__MISSING__") != "LRS"
  msg := "FinOps violation: ephemeral storage must use LRS"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_storage_account"
  object.get(r.values, "min_tls_version", "__MISSING__") != "TLS1_2"
  msg := "Storage must enforce min_tls_version = TLS1_2"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_storage_account"
  object.get(r.values, "allow_nested_items_to_be_public", "__MISSING__") != false
  msg := "Storage must forbid public nested items"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_storage_container"
  object.get(r.values, "container_access_type", "__MISSING__") != "private"
  msg := "Blob container must be private"
}
