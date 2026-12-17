package terraform.policy

import rego.v1

resources := input.planned_values.root_module.resources

deny contains msg if {
  count([r | some r in resources; r.type == "aws_vpc"]) == 0
  msg := "Missing required resource type: aws_vpc"
}

deny contains msg if {
  count([r | some r in resources; r.type == "aws_vpc_endpoint"]) == 0
  msg := "Missing required resource type: aws_vpc_endpoint"
}

deny contains msg if {
  count([r | some r in resources; r.type == "aws_cloudwatch_log_group"]) == 0
  msg := "Missing required resource type: aws_cloudwatch_log_group"
}

deny contains msg if {
  count([r | some r in resources; r.type == "aws_ecs_cluster"]) == 0
  msg := "Missing required resource type: aws_ecs_cluster"
}

deny contains msg if {
  count([r | some r in resources; r.type == "aws_ecs_service"]) == 0
  msg := "Missing required resource type: aws_ecs_service"
}

deny contains msg if {
  some r in resources
  r.type == "aws_nat_gateway"
  msg := "FinOps violation: aws_nat_gateway incurs ~$32.35/mo idle charge"
}

deny contains msg if {
  some r in resources
  r.type == "aws_eip"
  msg := "FinOps violation: unattached/NAT Elastic IP incurs idle hourly fees"
}

deny contains msg if {
  some r in resources
  r.type == "aws_vpc"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on aws_vpc"
}

deny contains msg if {
  some r in resources
  r.type == "aws_vpc"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on aws_vpc"
}

deny contains msg if {
  some r in resources
  r.type == "aws_vpc_endpoint"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on aws_vpc_endpoint"
}

deny contains msg if {
  some r in resources
  r.type == "aws_vpc_endpoint"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on aws_vpc_endpoint"
}

deny contains msg if {
  some r in resources
  r.type == "aws_cloudwatch_log_group"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on aws_cloudwatch_log_group"
}

deny contains msg if {
  some r in resources
  r.type == "aws_cloudwatch_log_group"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on aws_cloudwatch_log_group"
}

deny contains msg if {
  some r in resources
  r.type == "aws_ecs_cluster"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on aws_ecs_cluster"
}

deny contains msg if {
  some r in resources
  r.type == "aws_ecs_cluster"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on aws_ecs_cluster"
}

deny contains msg if {
  some r in resources
  r.type == "aws_ecs_service"
  object.get(object.get(r.values, "tags", {}), "project", "") != "medium-poc"
  msg := "Missing mandatory tag project=medium-poc on aws_ecs_service"
}

deny contains msg if {
  some r in resources
  r.type == "aws_ecs_service"
  object.get(object.get(r.values, "tags", {}), "ephemeral", "") != "true"
  msg := "Missing mandatory tag ephemeral=true on aws_ecs_service"
}

deny contains msg if {
  some r in resources
  r.type == "aws_ecs_service"
  object.get(r.values, "desired_count", "__MISSING__") != 0
  msg := "ECS Fargate service must default desired_count = 0 for $0 idle floor"
}

deny contains msg if {
  some r in resources
  r.type == "aws_cloudwatch_log_group"
  object.get(r.values, "retention_in_days", "__MISSING__") != 7
  msg := "CloudWatch logs must cap retention_in_days = 7"
}
