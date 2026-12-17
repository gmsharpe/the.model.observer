# Task Specification: `tf_03` — AWS DynamoDB PAY_PER_REQUEST State Table with KMS CMK, PITR & TTL

- **Track**: Terraform Cloud IaC (`aws`)
- **Offline Evaluation**: 3-stage verifier (`HCL syntax/fmt` -> `offline schema/reference plan` -> `Rego v1 security & FinOps policy`) at `$0.00` cloud spend.

## Explicit Acceptance Constraints
1. Provision `aws_dynamodb_table.events` using `billing_mode = "PAY_PER_REQUEST"` (zero provisioned RCU/WCU idle bill).
2. Bind `aws_kms_key.ddb_key` inside `server_side_encryption { enabled = true ... }`.
3. Enable `point_in_time_recovery { enabled = true }` and `ttl { enabled = true ... }`.
4. Tag all taggable resources with `project = "medium-poc"` and `ephemeral = "true"`.
