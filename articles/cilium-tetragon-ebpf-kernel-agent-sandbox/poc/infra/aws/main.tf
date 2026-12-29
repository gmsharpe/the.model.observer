# Ephemeral AWS EKS Stack: Amazon Linux 2023 (BTF + BPF LSM) vs. AWS Fargate eBPF Hard Wall
# Cost Hygiene Guardrails:
#   - Local gitignored `.tfstate` (zero remote-state bootstrap friction)
#   - ZERO Managed NAT Gateways (avoids the hidden $32.85/mo idle VPC tax via public subnets)
#   - Single t3.medium AL2023 node (~$0.0416/hr) + EKS control plane ($0.10/hr) = <$0.25 for a 1-hr smoke run
#   - Mandatory ephemeral tags (`project`, `article`, `ephemeral`) for zero-straggler teardown audits

terraform {
  required_version = ">= 1.6.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

variable "permissions_boundary_arn" {
  description = "Optional IAM permission boundary ARN (auto-injected by poc-infra.ps1 / run_cloud_poc.py under Stage 0 runner role)"
  type        = string
  default     = ""
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      project     = "medium-poc"
      article     = var.article_slug
      cost_center = "the-model-observer"
      wave        = "wave-a"
      ephemeral   = "true"
      managed_by  = "terraform"
    }
  }
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  # Keep cluster/resource prefix compact while encoding article + unique suffix
  name_prefix = "poc-ebpf-agent-${random_id.suffix.hex}"
  azs         = ["${var.aws_region}a", "${var.aws_region}b"]
}

# ── 1. Zero-NAT Ephemeral Public VPC (Saves $32.85/mo Idle NAT Floor) ────────
resource "aws_vpc" "eks_ephemeral" {
  cidr_block           = var.vpc_cidr
  enable_dns_hostnames = true
  enable_dns_support   = true

  tags = {
    Name = "${local.name_prefix}-vpc"
  }
}

resource "aws_internet_gateway" "igw" {
  vpc_id = aws_vpc.eks_ephemeral.id

  tags = {
    Name = "${local.name_prefix}-igw"
  }
}

resource "aws_subnet" "public" {
  count                   = 2
  vpc_id                  = aws_vpc.eks_ephemeral.id
  cidr_block              = cidrsubnet(var.vpc_cidr, 8, count.index + 1)
  availability_zone       = local.azs[count.index]
  map_public_ip_on_launch = true

  tags = {
    Name                                         = "${local.name_prefix}-public-${count.index}"
    "kubernetes.io/role/elb"                     = "1"
    "kubernetes.io/cluster/${local.name_prefix}" = "shared"
  }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.eks_ephemeral.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.igw.id
  }

  tags = {
    Name = "${local.name_prefix}-public-rt"
  }
}

resource "aws_route_table_association" "public" {
  count          = 2
  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

# ── 2. IAM Roles (Least-Privilege Scoped for Ephemeral PoC) ──────────────────
data "aws_iam_policy_document" "eks_cluster_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "eks_cluster" {
  permissions_boundary = var.permissions_boundary_arn != "" ? var.permissions_boundary_arn : null
  name               = "${local.name_prefix}-cluster-role"
  assume_role_policy = data.aws_iam_policy_document.eks_cluster_assume.json
}

resource "aws_iam_role_policy_attachment" "eks_cluster_policy" {
  role       = aws_iam_role.eks_cluster.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEKSClusterPolicy"
}

data "aws_iam_policy_document" "eks_node_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "eks_node" {
  permissions_boundary = var.permissions_boundary_arn != "" ? var.permissions_boundary_arn : null
  name               = "${local.name_prefix}-al2023-node-role"
  assume_role_policy = data.aws_iam_policy_document.eks_node_assume.json
}

resource "aws_iam_role_policy_attachment" "eks_worker_node" {
  role       = aws_iam_role.eks_node.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEKSWorkerNodePolicy"
}

resource "aws_iam_role_policy_attachment" "eks_cni" {
  role       = aws_iam_role.eks_node.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEKS_CNI_Policy"
}

resource "aws_iam_role_policy_attachment" "ecr_readonly" {
  role       = aws_iam_role.eks_node.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly"
}

data "aws_iam_policy_document" "fargate_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["eks-fargate-pods.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "fargate_pod_execution" {
  permissions_boundary = var.permissions_boundary_arn != "" ? var.permissions_boundary_arn : null
  count              = var.enable_fargate_contrast_profile ? 1 : 0
  name               = "${local.name_prefix}-fargate-exec-role"
  assume_role_policy = data.aws_iam_policy_document.fargate_assume.json
}

resource "aws_iam_role_policy_attachment" "fargate_pod_execution" {
  count      = var.enable_fargate_contrast_profile ? 1 : 0
  role       = aws_iam_role.fargate_pod_execution[0].name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEKSFargatePodExecutionRolePolicy"
}

# ── 3. Amazon EKS Control Plane ──────────────────────────────────────────────
resource "aws_eks_cluster" "agent_sandbox" {
  name     = local.name_prefix
  version  = var.kubernetes_version
  role_arn = aws_iam_role.eks_cluster.arn

  vpc_config {
    subnet_ids              = aws_subnet.public[*].id
    endpoint_public_access  = true
    endpoint_private_access = false
  }

  depends_on = [aws_iam_role_policy_attachment.eks_cluster_policy]
}

# ── 4. Track D: Managed Amazon Linux 2023 Node Group (Linux 6.1+, BTF + BPF LSM) ─
# Supports Cilium CNI v1.20, Hubble, Tetragon v1.8.0 DaemonSet, and OBI v1.0.0 DaemonSet.
# Uses IMDSv2 hop limit = 1 so pods cannot query EC2 metadata even before CiliumNetworkPolicy loads!
resource "aws_launch_template" "al2023_ebpf" {
  name_prefix = "${local.name_prefix}-al2023-"

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  tag_specifications {
    resource_type = "instance"
    tags = {
      Name = "${local.name_prefix}-al2023-ebpf-node"
    }
  }
}

resource "aws_eks_node_group" "al2023_ebpf" {
  cluster_name    = aws_eks_cluster.agent_sandbox.name
  node_group_name = "al2023-ebpf-sandbox"
  node_role_arn   = aws_iam_role.eks_node.arn
  subnet_ids      = aws_subnet.public[*].id
  ami_type        = "AL2023_x86_64_STANDARD"
  instance_types  = [var.al2023_instance_type]

  launch_template {
    id      = aws_launch_template.al2023_ebpf.id
    version = "$Latest"
  }

  scaling_config {
    desired_size = 1
    min_size     = 0
    max_size     = 2
  }

  labels = {
    "workload-class" = "coding-agent-sandbox"
    "ebpf-capable"   = "true"
  }

  depends_on = [
    aws_iam_role_policy_attachment.eks_worker_node,
    aws_iam_role_policy_attachment.eks_cni,
    aws_iam_role_policy_attachment.ecr_readonly,
  ]
}

# ── 5. Contrast Plane: AWS Fargate Profile (HARD eBPF WALL) ──────────────────
# Pods scheduled to `agent-sandboxes-fargate` run inside AWS-owned Firecracker microVMs:
#   - NO DaemonSets (Tetragon & OBI DaemonSets silently never schedule here!)
#   - NO CAP_BPF, NO privileged containers, NO /sys/kernel/debug or /sys/fs/bpf mounts.
# Demonstrates why Fargate requires external egress brokers + in-process OTel SDKs instead of eBPF.
resource "aws_eks_fargate_profile" "no_ebpf_contrast" {
  count                  = var.enable_fargate_contrast_profile ? 1 : 0
  cluster_name           = aws_eks_cluster.agent_sandbox.name
  fargate_profile_name   = "fargate-no-ebpf-contrast"
  pod_execution_role_arn = aws_iam_role.fargate_pod_execution[0].arn
  # Note: Live Fargate pod scheduling requires private subnets with NAT/VPC endpoints;
  # kept here purely to contrast EKS AL2023 vs. Fargate isolation boundaries in offline IaC validation.
  subnet_ids = aws_subnet.public[*].id

  selector {
    namespace = "agent-sandboxes-fargate"
    labels = {
      "sandbox-tier" = "fargate-microvm-no-ebpf"
    }
  }

  depends_on = [aws_iam_role_policy_attachment.fargate_pod_execution]
}
