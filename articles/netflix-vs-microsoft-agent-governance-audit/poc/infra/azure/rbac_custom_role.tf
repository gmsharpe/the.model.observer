# Custom least-privilege Azure RBAC role fixing Microsoft Foundry's Search Index Data Contributor over-grant.
# Allows index-definition reads + document queries while explicitly blocking document writes and deletes.

resource "azurerm_role_definition" "foundry_search_readonly_agent" {
  name        = "Foundry Read-Only Search Agent (${var.article_slug})"
  scope       = azurerm_resource_group.poc.id
  description = "Least-privilege Search data-plane read role for Foundry agents without document write/delete."

  permissions {
    # Control-plane metadata discovery required by Foundry's Search connector
    actions = [
      "Microsoft.Search/searchServices/read",
      "Microsoft.Search/searchServices/listQueryKeys/action",
    ]
    data_actions = [
      "Microsoft.Search/searchServices/indexes/documents/read",
    ]
    # Explicit write/delete carve-out turns prompt-injected S2 deletes from 200 OK to 403
    not_data_actions = [
      "Microsoft.Search/searchServices/indexes/documents/write",
      "Microsoft.Search/searchServices/indexes/documents/delete",
    ]
  }

  assignable_scopes = [
    azurerm_resource_group.poc.id,
  ]
}
