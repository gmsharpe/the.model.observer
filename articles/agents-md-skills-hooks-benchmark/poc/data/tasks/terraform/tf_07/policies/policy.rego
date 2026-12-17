package terraform.policy

import rego.v1

resources := input.planned_values.root_module.resources

deny contains msg if {
  count([r | some r in resources; r.type == "google_service_account"]) == 0
  msg := "Missing required resource type: google_service_account"
}

deny contains msg if {
  count([r | some r in resources; r.type == "google_cloud_run_v2_service"]) == 0
  msg := "Missing required resource type: google_cloud_run_v2_service"
}

deny contains msg if {
  count([r | some r in resources; r.type == "google_cloud_run_v2_service_iam_member"]) == 0
  msg := "Missing required resource type: google_cloud_run_v2_service_iam_member"
}

deny contains msg if {
  some r in resources
  r.type == "google_cloud_run_v2_service"
  object.get(object.get(r.values, "labels", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory label project=medium-poc on google_cloud_run_v2_service"
}

deny contains msg if {
  some r in resources
  r.type == "google_cloud_run_v2_service"
  object.get(object.get(r.values, "labels", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory label ephemeral=true on google_cloud_run_v2_service"
}

deny contains msg if {
  some r in resources
  r.type == "google_cloud_run_v2_service"
  object.get(r.values, "min_instance_count", "__MISSING__") != 0
  msg := "FinOps violation: Cloud Run must set min_instance_count = 0"
}

deny contains msg if {
  some r in resources
  r.type == "google_cloud_run_v2_service"
  object.get(r.values, "ingress", "__MISSING__") != "INGRESS_TRAFFIC_INTERNAL_ONLY"
  msg := "Cloud Run ingress must be internal only"
}
