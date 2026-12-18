output "eks_cluster_name" {
  description = "Ephemeral Amazon EKS cluster name"
  value       = aws_eks_cluster.agent_sandbox.name
}

output "al2023_node_group_name" {
  description = "Managed Amazon Linux 2023 node group supporting BTF + BPF LSM DaemonSets"
  value       = aws_eks_node_group.al2023_ebpf.node_group_name
}

output "fargate_contrast_enabled" {
  description = "Whether the AWS Fargate contrast profile (hard eBPF DaemonSet wall) is declared"
  value       = var.enable_fargate_contrast_profile
}

output "nat_gateway_count" {
  description = "Explicitly 0 to avoid the hidden $32.85/mo AWS NAT Gateway idle floor"
  value       = 0
}

output "kubeconfig_command" {
  description = "Command to configure kubectl if you choose to run the optional <$0.25 1-hour live smoke test"
  value       = "aws eks update-kubeconfig --region ${var.aws_region} --name ${aws_eks_cluster.agent_sandbox.name}"
}
