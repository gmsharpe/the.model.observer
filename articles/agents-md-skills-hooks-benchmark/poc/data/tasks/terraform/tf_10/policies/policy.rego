package terraform.policy

import rego.v1

resources := input.planned_values.root_module.resources

deny contains msg if {
  count([r | some r in resources; r.type == "cloudflare_d1_database"]) == 0
  msg := "Missing required resource type: cloudflare_d1_database"
}

deny contains msg if {
  count([r | some r in resources; r.type == "cloudflare_r2_bucket"]) == 0
  msg := "Missing required resource type: cloudflare_r2_bucket"
}

deny contains msg if {
  count([r | some r in resources; r.type == "cloudflare_workers_script"]) == 0
  msg := "Missing required resource type: cloudflare_workers_script"
}

deny contains msg if {
  some r in resources
  r.type == "cloudflare_workers_script"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on cloudflare_workers_script"
}

deny contains msg if {
  some r in resources
  r.type == "cloudflare_workers_script"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on cloudflare_workers_script"
}
