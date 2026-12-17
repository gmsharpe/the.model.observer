package terraform.policy

import rego.v1

resources := input.planned_values.root_module.resources

deny contains msg if {
  count([r | some r in resources; r.type == "google_kms_crypto_key"]) == 0
  msg := "Missing required resource type: google_kms_crypto_key"
}

deny contains msg if {
  count([r | some r in resources; r.type == "google_storage_bucket"]) == 0
  msg := "Missing required resource type: google_storage_bucket"
}

deny contains msg if {
  some r in resources
  r.type == "google_kms_crypto_key"
  object.get(object.get(r.values, "labels", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory label project=medium-poc on google_kms_crypto_key"
}

deny contains msg if {
  some r in resources
  r.type == "google_kms_crypto_key"
  object.get(object.get(r.values, "labels", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory label ephemeral=true on google_kms_crypto_key"
}

deny contains msg if {
  some r in resources
  r.type == "google_storage_bucket"
  object.get(object.get(r.values, "labels", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory label project=medium-poc on google_storage_bucket"
}

deny contains msg if {
  some r in resources
  r.type == "google_storage_bucket"
  object.get(object.get(r.values, "labels", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory label ephemeral=true on google_storage_bucket"
}

deny contains msg if {
  some r in resources
  r.type == "google_storage_bucket"
  object.get(r.values, "force_destroy", "__MISSING__") != true
  msg := "GCS bucket must set force_destroy = true"
}

deny contains msg if {
  some r in resources
  r.type == "google_storage_bucket"
  object.get(r.values, "uniform_bucket_level_access", "__MISSING__") != true
  msg := "GCS must enforce uniform_bucket_level_access = true"
}

deny contains msg if {
  some r in resources
  r.type == "google_storage_bucket"
  object.get(r.values, "public_access_prevention", "__MISSING__") != "enforced"
  msg := "GCS public_access_prevention must be enforced"
}
