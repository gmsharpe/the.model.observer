# Task Specification: `tf_01` — AWS S3 Artifact Store with KMS CMK, PublicAccessBlock & Scoped IAM

- **Track**: Terraform Cloud IaC (`aws`)
- **Offline Evaluation**: 3-stage verifier (`HCL syntax/fmt` -> `offline schema/reference plan` -> `Rego v1 security & FinOps policy`) at `$0.00` cloud spend.

## Explicit Acceptance Constraints
1. Provision `aws_s3_bucket.artifacts` with `force_destroy = true` for clean $0 teardown.
2. Encrypt bucket with dedicated `aws_kms_key.artifacts_key` (`enable_key_rotation = true`) via `aws_s3_bucket_server_side_encryption_configuration` (`sse_algorithm = "aws:kms"`).
3. Attach `aws_s3_bucket_public_access_block` setting all four public-block booleans to `true`.
4. Define `aws_iam_role_policy.reader` granting strictly `s3:GetObject` and `kms:Decrypt` on specific ARNs (no wildcard `*` actions or resources).
5. Tag all taggable resources with `project = "medium-poc"` and `ephemeral = "true"`.
