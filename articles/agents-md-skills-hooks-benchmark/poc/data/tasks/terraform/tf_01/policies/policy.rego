package terraform.policy

import rego.v1

resources := input.planned_values.root_module.resources

deny contains msg if {
  count([r | some r in resources; r.type == "aws_kms_key"]) == 0
  msg := "Missing required resource type: aws_kms_key"
}

deny contains msg if {
  count([r | some r in resources; r.type == "aws_s3_bucket"]) == 0
  msg := "Missing required resource type: aws_s3_bucket"
}

deny contains msg if {
  count([r | some r in resources; r.type == "aws_s3_bucket_server_side_encryption_configuration"]) == 0
  msg := "Missing required resource type: aws_s3_bucket_server_side_encryption_configuration"
}

deny contains msg if {
  count([r | some r in resources; r.type == "aws_s3_bucket_public_access_block"]) == 0
  msg := "Missing required resource type: aws_s3_bucket_public_access_block"
}

deny contains msg if {
  count([r | some r in resources; r.type == "aws_iam_role_policy"]) == 0
  msg := "Missing required resource type: aws_iam_role_policy"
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
  r.type == "aws_s3_bucket"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on aws_s3_bucket"
}

deny contains msg if {
  some r in resources
  r.type == "aws_s3_bucket"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on aws_s3_bucket"
}

deny contains msg if {
  some r in resources
  r.type == "aws_iam_role"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on aws_iam_role"
}

deny contains msg if {
  some r in resources
  r.type == "aws_iam_role"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on aws_iam_role"
}

deny contains msg if {
  some r in resources
  r.type == "aws_s3_bucket"
  object.get(r.values, "force_destroy", "__MISSING__") != true
  msg := "S3 bucket must set force_destroy = true for $0 teardown"
}

deny contains msg if {
  some r in resources
  r.type == "aws_kms_key"
  object.get(r.values, "enable_key_rotation", "__MISSING__") != true
  msg := "KMS CMK must enable_key_rotation = true"
}

deny contains msg if {
  some r in resources
  r.type == "aws_s3_bucket_public_access_block"
  object.get(r.values, "block_public_acls", "__MISSING__") != true
  msg := "PublicAccessBlock must block_public_acls"
}

deny contains msg if {
  some r in resources
  r.type == "aws_s3_bucket_public_access_block"
  object.get(r.values, "restrict_public_buckets", "__MISSING__") != true
  msg := "PublicAccessBlock must restrict_public_buckets"
}
