package terraform.policy

import rego.v1

resources := input.planned_values.root_module.resources

deny contains msg if {
  count([r | some r in resources; r.type == "aws_kms_key"]) == 0
  msg := "Missing required resource type: aws_kms_key"
}

deny contains msg if {
  count([r | some r in resources; r.type == "aws_dynamodb_table"]) == 0
  msg := "Missing required resource type: aws_dynamodb_table"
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
  r.type == "aws_dynamodb_table"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on aws_dynamodb_table"
}

deny contains msg if {
  some r in resources
  r.type == "aws_dynamodb_table"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on aws_dynamodb_table"
}

deny contains msg if {
  some r in resources
  r.type == "aws_dynamodb_table"
  object.get(r.values, "billing_mode", "__MISSING__") != "PAY_PER_REQUEST"
  msg := "DynamoDB must use PAY_PER_REQUEST to avoid idle RCU/WCU charges"
}
