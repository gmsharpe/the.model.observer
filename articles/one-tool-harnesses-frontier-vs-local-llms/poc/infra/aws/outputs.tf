output "name_prefix" {
  description = "Unique ephemeral resource prefix for this PoC deployment"
  value       = local.name_prefix
}

output "aws_region" {
  description = "Target AWS region"
  value       = var.aws_region
}

output "security_group_id" {
  description = "Zero-NAT strict Security Group ID protecting ephemeral benchmark runners"
  value       = aws_security_group.benchmark_runner.id
}

output "ecr_repository_url" {
  description = "Ephemeral ECR repository URL for hardened sandbox images (if enabled)"
  value       = try(aws_ecr_repository.sandbox_runner[0].repository_url, null)
}

output "gpu_runner_public_ip" {
  description = "Public IP of ephemeral g6.xlarge 24GB L4 runner (if enabled)"
  value       = try(aws_instance.gpu_runner[0].public_ip, null)
}

output "cpu_runner_public_ip" {
  description = "Public IP of ephemeral c7i.xlarge AVX-512 runner (if enabled)"
  value       = try(aws_instance.cpu_runner[0].public_ip, null)
}

output "teardown_command" {
  description = "Exact command to tear down all ephemeral AWS resources back to $0.00"
  value       = ".\\shared\\infra_templates\\poc-infra.ps1 -Article ${var.article_slug} -Provider aws -Action destroy"
}
