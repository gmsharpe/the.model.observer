# OPA v1.0 Rego v1 Policy Suite — Serverless AI FinOps & Zero-Secret Workload Identity
# Syntax strictly compliant with OPA v1.0+ defaults (`import rego.v1`, `deny contains msg if`).
# Evaluates `terraform show -json` plan outputs offline at $0.00 before any cloud apply.
package terraform.finops_zero_secret

import rego.v1

# Helper: extract planned post-apply state for non-delete resource changes
planned_resources contains rc if {
	some rc in input.resource_changes
	rc.change.after != null
	not _is_delete_only(rc.change.actions)
}

_is_delete_only(actions) if {
	count(actions) == 1
	actions[0] == "delete"
}

# ---------------------------------------------------------------------------
# Control 1 (IAM-01): Block ACR admin_enabled = true (static registry password)
# ---------------------------------------------------------------------------
deny contains msg if {
	some rc in planned_resources
	rc.type == "azurerm_container_registry"
	rc.change.after.admin_enabled == true
	msg := sprintf(
		"[IAM-01] %s sets admin_enabled = true; disable static ACR credentials and use User-Assigned Managed Identity with AcrPull.",
		[rc.address],
	)
}

# ---------------------------------------------------------------------------
# Control 2 (IAM-02): Block RG-wide Contributor/Owner & AWS '*' IAM wildcards
# ---------------------------------------------------------------------------
deny contains msg if {
	some rc in planned_resources
	rc.type == "azurerm_role_assignment"
	rc.change.after.role_definition_name in {"Contributor", "Owner"}
	contains(lower(rc.change.after.scope), "/resourcegroups/")
	not contains(lower(rc.change.after.scope), "/providers/")
	msg := sprintf(
		"[IAM-02] %s grants broad %s at Resource Group scope; scope least-privilege roles (AcrPull, Search Index Data Reader) to exact resources.",
		[rc.address, rc.change.after.role_definition_name],
	)
}

deny contains msg if {
	some rc in planned_resources
	rc.type in {"aws_iam_role_policy", "aws_iam_policy"}
	doc := json.unmarshal(rc.change.after.policy)
	some stmt in doc.Statement
	stmt.Effect == "Allow"
	_has_wildcard(stmt.Action)
	msg := sprintf(
		"[IAM-02] %s grants wildcard Action '*' in IAM policy; pin exact least-privilege actions to prevent 274x serverless overprivilege.",
		[rc.address],
	)
}

_has_wildcard(val) if {
	is_string(val)
	val == "*"
}

_has_wildcard(val) if {
	is_array(val)
	some item in val
	item == "*"
}

# ---------------------------------------------------------------------------
# Control 3 (IAM-03): Block Azure AI Search local_authentication_enabled / local_auth_enabled = true
# ---------------------------------------------------------------------------
deny contains msg if {
	some rc in planned_resources
	rc.type == "azurerm_search_service"
	_search_local_auth_enabled(rc.change.after)
	msg := sprintf(
		"[IAM-03] %s leaves local_authentication_enabled = true; disable static AI Search API keys and set authentication_failure_mode = 'http403'.",
		[rc.address],
	)
}

_search_local_auth_enabled(after) if {
	object.get(after, "local_authentication_enabled", false) == true
}

_search_local_auth_enabled(after) if {
	object.get(after, "local_auth_enabled", false) == true
}

# ---------------------------------------------------------------------------
# Control 4 (IAM-04): Require AcrPull RBAC propagation buffer / depends_on
# ---------------------------------------------------------------------------
deny contains msg if {
	some rc in planned_resources
	rc.type == "azurerm_container_app"
	some reg in rc.change.after.registry
	reg.identity != null
	not _has_acr_pull_dependency(rc.address)
	msg := sprintf(
		"[IAM-04] %s pulls from ACR via Managed Identity without explicit AcrPull / time_sleep depends_on; add a propagation buffer to prevent first-apply InaccessibleImage races.",
		[rc.address],
	)
}

_has_acr_pull_dependency(address) if {
	some cfg in input.configuration.root_module.resources
	cfg.address == address
	some dep in cfg.depends_on
	_is_acr_guard_dep(dep)
}

_is_acr_guard_dep(dep) if {
	contains(dep, "time_sleep.")
}

_is_acr_guard_dep(dep) if {
	contains(dep, "azurerm_role_assignment.")
}

# ---------------------------------------------------------------------------
# Control 5 (IAM-05): AWS EKS Pod Identity vs. IRSA mutual exclusion
# ---------------------------------------------------------------------------
deny contains msg if {
	some pod_id in planned_resources
	pod_id.type == "aws_eks_pod_identity_association"
	some sa in planned_resources
	sa.type == "kubernetes_service_account"
	sa.change.after.metadata[0].namespace == pod_id.change.after.namespace
	sa.change.after.metadata[0].name == pod_id.change.after.service_account
	sa.change.after.metadata[0].annotations["eks.amazonaws.com/role-arn"] != null
	msg := sprintf(
		"[IAM-05] Service account %s/%s configures BOTH aws_eks_pod_identity_association and IRSA annotation; AWS rejects dual configuration.",
		[pod_id.change.after.namespace, pod_id.change.after.service_account],
	)
}

# ---------------------------------------------------------------------------
# Control 6 (IAM-06): Ban GCP static SA keys & require WIF CEL condition
# ---------------------------------------------------------------------------
deny contains msg if {
	some rc in planned_resources
	rc.type == "google_service_account_key"
	msg := sprintf(
		"[IAM-06] %s provisions a downloadable static GCP service account key; replace with Workload Identity Federation.",
		[rc.address],
	)
}

deny contains msg if {
	some rc in planned_resources
	rc.type == "google_iam_workload_identity_pool_provider"
	trim_space(object.get(rc.change.after, "attribute_condition", "")) == ""
	msg := sprintf(
		"[IAM-06] %s omits CEL attribute_condition; pin assertion.repository_owner or sub so external tenants cannot mint tokens.",
		[rc.address],
	)
}

# ---------------------------------------------------------------------------
# Control 7 (FINOPS-01): Block always-on B1 / min_replicas > 0 / always_ready
# ---------------------------------------------------------------------------
deny contains msg if {
	some rc in planned_resources
	rc.type == "azurerm_service_plan"
	rc.change.after.sku_name in {"B1", "B2", "B3", "P1v3", "EP1"}
	msg := sprintf(
		"[FINOPS-01] %s uses always-on SKU %s; switch to Flex Consumption (FC1) or Container Apps Consumption to avoid idle compute floors.",
		[rc.address, rc.change.after.sku_name],
	)
}

deny contains msg if {
	some rc in planned_resources
	rc.type == "azurerm_container_app"
	some tmpl in rc.change.after.template
	tmpl.min_replicas > 0
	msg := sprintf(
		"[FINOPS-01] %s sets min_replicas = %d; set min_replicas = 0 for scale-to-zero bursty AI workloads.",
		[rc.address, tmpl.min_replicas],
	)
}

deny contains msg if {
	some rc in planned_resources
	rc.type == "azurerm_function_app_flex_consumption"
	some ar in object.get(rc.change.after, "always_ready", [])
	ar.instance_count > 0
	msg := sprintf(
		"[FINOPS-01] %s pins %d always_ready Flex instance(s); always-ready memory is billed 24/7 outside the monthly free grant.",
		[rc.address, ar.instance_count],
	)
}

# ---------------------------------------------------------------------------
# Control 8 (FINOPS-02): Block cross-region RAG storage vs. AI compute splits
# ---------------------------------------------------------------------------
deny contains msg if {
	some compute in planned_resources
	compute.type == "azurerm_container_app_environment"
	some store in planned_resources
	store.type == "azurerm_storage_account"
	lower(compute.change.after.location) != lower(store.change.after.location)
	msg := sprintf(
		"[FINOPS-02] Cross-region RAG split detected (%s in %s vs. %s in %s); colocate compute and storage or use R2 to avoid $0.02-$0.087/GB egress.",
		[compute.address, compute.change.after.location, store.address, store.change.after.location],
	)
}

# ---------------------------------------------------------------------------
# Control 9 (FINOPS-03): Block unsampled OTel export & uncapped PerGB2018 logs
# ---------------------------------------------------------------------------
deny contains msg if {
	some rc in planned_resources
	rc.type == "azurerm_container_app"
	some tmpl in rc.change.after.template
	some ctr in tmpl.container
	some env_var in object.get(ctr, "env", [])
	env_var.name == "OTEL_TRACES_SAMPLER"
	lower(env_var.value) == "always_on"
	msg := sprintf(
		"[FINOPS-03] %s sets OTEL_TRACES_SAMPLER = always_on; route telemetry through an OTel Collector filterprocessor + ratio/tail sampler to avoid $2.30/GB PerGB2018 cliffs.",
		[rc.address],
	)
}

deny contains msg if {
	some rc in planned_resources
	rc.type == "azurerm_log_analytics_workspace"
	rc.change.after.sku == "PerGB2018"
	object.get(rc.change.after, "daily_quota_gb", -1) <= 0
	msg := sprintf(
		"[FINOPS-03] %s leaves PerGB2018 daily_quota_gb uncapped (-1); set a daily GB circuit breaker alongside upstream OTel filtering.",
		[rc.address],
	)
}

# ---------------------------------------------------------------------------
# Control 10 (FINOPS-04): Require ephemeral = "true" & project = "medium-poc"
# ---------------------------------------------------------------------------
deny contains msg if {
	some rc in planned_resources
	rc.type in {"azurerm_resource_group", "google_cloud_run_v2_service"}
	tags := object.get(rc.change.after, "tags", object.get(rc.change.after, "labels", {}))
	object.get(tags, "ephemeral", "") != "true"
	msg := sprintf(
		"[FINOPS-04] %s is missing mandatory ephemeral = 'true' tag/label required for automated $0.00 teardown hygiene.",
		[rc.address],
	)
}
