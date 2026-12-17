package terraform.policy

import rego.v1

resources := input.planned_values.root_module.resources

deny contains msg if {
  count([r | some r in resources; r.type == "aws_kms_key"]) == 0
  msg := "Missing required resource type: aws_kms_key"
}

deny contains msg if {
  count([r | some r in resources; r.type == "aws_rds_cluster"]) == 0
  msg := "Missing required resource type: aws_rds_cluster"
}

deny contains msg if {
  count([r | some r in resources; r.type == "aws_rds_cluster_instance"]) == 0
  msg := "Missing required resource type: aws_rds_cluster_instance"
}

deny contains msg if {
  some r in resources
  r.type == "aws_kms_key"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on aws_kms_key"
}

deny contains msg if {
  some r in resources
  r.type == "aws_kms_key"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on aws_kms_key"
}

deny contains msg if {
  some r in resources
  r.type == "aws_rds_cluster"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on aws_rds_cluster"
}

deny contains msg if {
  some r in resources
  r.type == "aws_rds_cluster"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on aws_rds_cluster"
}

deny contains msg if {
  some r in resources
  r.type == "aws_rds_cluster_instance"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on aws_rds_cluster_instance"
}

deny contains msg if {
  some r in resources
  r.type == "aws_rds_cluster_instance"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on aws_rds_cluster_instance"
}

deny contains msg if {
  some r in resources
  r.type == "aws_rds_cluster"
  object.get(r.values, "storage_encrypted", "__MISSING__") != true
  msg := "Aurora cluster must enable storage_encrypted = true"
}

deny contains msg if {
  some r in resources
  r.type == "aws_rds_cluster"
  object.get(r.values, "deletion_protection", "__MISSING__") != false
  msg := "Ephemeral PoC cluster must set deletion_protection = false"
}

deny contains msg if {
  some r in resources
  r.type == "aws_rds_cluster"
  object.get(r.values, "skip_final_snapshot", "__MISSING__") != true
  msg := "Ephemeral PoC cluster must set skip_final_snapshot = true"
}

deny contains msg if {
  some r in resources
  r.type == "aws_rds_cluster_instance"
  object.get(r.values, "publicly_accessible", "__MISSING__") != false
  msg := "Aurora writer instance must set publicly_accessible = false"
}
