package terraform.policy

import rego.v1

resources := input.planned_values.root_module.resources

deny contains msg if {
  count([r | some r in resources; r.type == "aws_kms_key"]) == 0
  msg := "Missing required resource type: aws_kms_key"
}

deny contains msg if {
  count([r | some r in resources; r.type == "aws_sqs_queue"]) == 0
  msg := "Missing required resource type: aws_sqs_queue"
}

deny contains msg if {
  count([r | some r in resources; r.type == "aws_iam_role"]) == 0
  msg := "Missing required resource type: aws_iam_role"
}

deny contains msg if {
  count([r | some r in resources; r.type == "aws_lambda_function"]) == 0
  msg := "Missing required resource type: aws_lambda_function"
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
  r.type == "aws_sqs_queue"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on aws_sqs_queue"
}

deny contains msg if {
  some r in resources
  r.type == "aws_sqs_queue"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on aws_sqs_queue"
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
  r.type == "aws_lambda_function"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on aws_lambda_function"
}

deny contains msg if {
  some r in resources
  r.type == "aws_lambda_function"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on aws_lambda_function"
}

deny contains msg if {
  some r in resources
  r.type == "aws_lambda_function"
  object.get(r.values, "reserved_concurrent_executions", "__MISSING__") != 5
  msg := "Lambda must enforce reserved_concurrent_executions wallet cap (5)"
}
