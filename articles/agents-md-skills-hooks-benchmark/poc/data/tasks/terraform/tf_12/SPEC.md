# Task Specification: `tf_12` — AWS Aurora Serverless v2 Scale-to-Zero Cluster (0.0 ACU Floor & Clean Destroy)

- **Track**: Terraform Cloud IaC (`aws`)
- **Offline Evaluation**: 3-stage verifier (`HCL syntax/fmt` -> `offline schema/reference plan` -> `Rego v1 security & FinOps policy`) at `$0.00` cloud spend.

## Explicit Acceptance Constraints
1. Provision `aws_rds_cluster.aurora` with `storage_encrypted = true`, `deletion_protection = false`, and `skip_final_snapshot = true` for clean $0 teardown.
2. Configure `serverlessv2_scaling_configuration` with `min_capacity = 0` (`0.0` ACU auto-pause) and `max_capacity = 2`.
3. Provision `aws_rds_cluster_instance.writer` with `publicly_accessible = false`.
4. Tag all taggable resources with `project = "medium-poc"` and `ephemeral = "true"`.
