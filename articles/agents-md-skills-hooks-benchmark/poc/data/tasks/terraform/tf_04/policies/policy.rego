package terraform.policy

import rego.v1

resources := input.planned_values.root_module.resources

deny contains msg if {
  count([r | some r in resources; r.type == "azurerm_resource_group"]) == 0
  msg := "Missing required resource type: azurerm_resource_group"
}

deny contains msg if {
  count([r | some r in resources; r.type == "azurerm_user_assigned_identity"]) == 0
  msg := "Missing required resource type: azurerm_user_assigned_identity"
}

deny contains msg if {
  count([r | some r in resources; r.type == "azurerm_container_registry"]) == 0
  msg := "Missing required resource type: azurerm_container_registry"
}

deny contains msg if {
  count([r | some r in resources; r.type == "azurerm_role_assignment"]) == 0
  msg := "Missing required resource type: azurerm_role_assignment"
}

deny contains msg if {
  count([r | some r in resources; r.type == "azurerm_container_app"]) == 0
  msg := "Missing required resource type: azurerm_container_app"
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
  r.type == "azurerm_user_assigned_identity"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on azurerm_user_assigned_identity"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_user_assigned_identity"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on azurerm_user_assigned_identity"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_container_registry"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on azurerm_container_registry"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_container_registry"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on azurerm_container_registry"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_container_app"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on azurerm_container_app"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_container_app"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on azurerm_container_app"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_container_registry"
  object.get(r.values, "sku", "__MISSING__") != "Basic"
  msg := "FinOps violation: ACR must use Basic SKU instead of Premium"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_container_registry"
  object.get(r.values, "admin_enabled", "__MISSING__") != false
  msg := "Security violation: ACR admin_enabled must be false"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_container_app"
  object.get(r.values, "min_replicas", "__MISSING__") != 0
  msg := "FinOps violation: Container App must set min_replicas = 0"
}

deny contains msg if {
  some r in resources
  r.type == "azurerm_role_assignment"
  object.get(r.values, "role_definition_name", "__MISSING__") != "AcrPull"
  msg := "Role assignment must scope strictly to AcrPull"
}
