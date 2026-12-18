variable "article_slug" {
  description = "Kebab-case Medium article slug for mandatory ephemeral tagging and naming"
  type        = string
  default     = "cilium-tetragon-ebpf-kernel-agent-sandbox"
}

variable "aws_region" {
  description = "AWS region for optional ephemeral EKS AL2023 smoke run"
  type        = string
  default     = "us-east-2"
}

variable "kubernetes_version" {
  description = "Amazon EKS Kubernetes version supporting AL2023 Linux 6.1+ BTF & BPF LSM"
  type        = string
  default     = "1.31"
}

variable "al2023_instance_type" {
  description = "Low-cost EC2 instance type for 1-hour ephemeral AL2023 smoke node (~$0.0416/hr)"
  type        = string
  default     = "t3.medium"
}

variable "enable_fargate_contrast_profile" {
  description = "Provision an optional EKS Fargate profile to demonstrate the AWS Fargate eBPF DaemonSet hard wall"
  type        = bool
  default     = true
}

variable "vpc_cidr" {
  description = "CIDR block for the zero-NAT ephemeral public-subnet VPC"
  type        = string
  default     = "10.42.0.0/16"
}
