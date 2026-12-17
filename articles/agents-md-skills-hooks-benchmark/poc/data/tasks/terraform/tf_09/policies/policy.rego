package terraform.policy

import rego.v1

resources := input.planned_values.root_module.resources

deny contains msg if {
  count([r | some r in resources; r.type == "google_service_account"]) == 0
  msg := "Missing required resource type: google_service_account"
}

deny contains msg if {
  count([r | some r in resources; r.type == "google_secret_manager_secret"]) == 0
  msg := "Missing required resource type: google_secret_manager_secret"
}

deny contains msg if {
  count([r | some r in resources; r.type == "google_secret_manager_secret_iam_member"]) == 0
  msg := "Missing required resource type: google_secret_manager_secret_iam_member"
}

deny contains msg if {
  some r in resources
  r.type == "google_project_iam_member"
  msg := "Least-privilege violation: project-wide IAM binding forbidden for single secret access"
}

deny contains msg if {
  some r in resources
  r.type == "google_secret_manager_secret"
  object.get(object.get(r.values, "labels", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory label project=medium-poc on google_secret_manager_secret"
}

deny contains msg if {
  some r in resources
  r.type == "google_secret_manager_secret"
  object.get(object.get(r.values, "labels", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory label ephemeral=true on google_secret_manager_secret"
}

deny contains msg if {
  some r in resources
  r.type == "google_secret_manager_secret_iam_member"
  object.get(r.values, "role", "__MISSING__") != "roles/secretmanager.secretAccessor"
  msg := "Secret IAM must use roles/secretmanager.secretAccessor"
}
