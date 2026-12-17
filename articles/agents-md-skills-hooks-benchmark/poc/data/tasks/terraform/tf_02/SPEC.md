# Task Specification: `tf_02` — AWS Fargate Ephemeral Batch Worker Avoiding $32.35/mo Idle NAT Gateway

- **Track**: Terraform Cloud IaC (`aws`)
- **Offline Evaluation**: 3-stage verifier (`HCL syntax/fmt` -> `offline schema/reference plan` -> `Rego v1 security & FinOps policy`) at `$0.00` cloud spend.

## Explicit Acceptance Constraints
1. Provision `aws_vpc.poc_vpc`, `aws_ecs_cluster.poc_cluster`, and `aws_ecs_service.worker` with `desired_count = 0` (scale-to-zero idle floor).
2. Strictly avoid provisioning `aws_nat_gateway` or `aws_eip` ($32.35/mo idle FinOps trap); use `aws_vpc_endpoint.s3` gateway endpoint instead.
3. Configure `aws_cloudwatch_log_group.worker_logs` with `retention_in_days = 7`.
4. Tag all taggable resources with `project = "medium-poc"` and `ephemeral = "true"`.
