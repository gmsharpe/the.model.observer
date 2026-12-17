# Task Specification: `tf_11` — AWS Lambda ARM64 Verifier with Concurrency Wallet Cap & Encrypted SQS DLQ

- **Track**: Terraform Cloud IaC (`aws`)
- **Offline Evaluation**: 3-stage verifier (`HCL syntax/fmt` -> `offline schema/reference plan` -> `Rego v1 security & FinOps policy`) at `$0.00` cloud spend.

## Explicit Acceptance Constraints
1. Provision `aws_kms_key.dlq_key` and `aws_sqs_queue.dlq` bound to `kms_master_key_id`.
2. Provision `aws_lambda_function.grader` with `architectures = ["arm64"]` and `reserved_concurrent_executions = 5` (denial-of-wallet cap `<= 10`).
3. Enable X-Ray `tracing_config { mode = "Active" }` and attach `dead_letter_config`.
4. Tag all taggable resources with `project = "medium-poc"` and `ephemeral = "true"`.
