variable "article_slug" {
  description = "Kebab-case Medium article slug for mandatory ephemeral tagging and naming"
  type        = string
  default     = "one-tool-harnesses-frontier-vs-local-llms"
}

variable "aws_region" {
  description = "AWS region for ephemeral GPU/CPU benchmark runners"
  type        = string
  default     = "us-west-2"
}

variable "allowed_operator_cidr" {
  description = "Operator /32 CIDR permitted to reach SSH (:22) and local llama-server (:8080)"
  type        = string
  default     = "203.0.113.10/32"
}

variable "enable_gpu_runner" {
  description = "Provision ephemeral g6.xlarge (24GB NVIDIA L4) for Qwen4-35B-A3B & Inkling 2 Mini"
  type        = bool
  default     = true
}

variable "enable_cpu_runner" {
  description = "Provision optional ephemeral c7i.xlarge (AVX-512 Sapphire Rapids) for openset-llm CPU baseline"
  type        = bool
  default     = false
}

variable "gpu_instance_type" {
  description = "24GB VRAM GPU instance type for local coding-model serving"
  type        = string
  default     = "g6.xlarge"
}

variable "cpu_instance_type" {
  description = "AVX-512 CPU instance type for ternary openset-llm comparison"
  type        = string
  default     = "c7i.xlarge"
}

variable "use_spot_instances" {
  description = "Use EC2 Spot pricing (~60% savings on g6.xlarge) instead of On-Demand"
  type        = bool
  default     = true
}

variable "root_volume_gb" {
  description = "GP3 NVMe root volume size (GB) sized for GGUF weights + 11.5GB Qwen4 --ple table"
  type        = number
  default     = 100
}

variable "ami_id" {
  description = "Ubuntu 24.04 / Deep Learning Base AMI ID in the target region (override per region)"
  type        = string
  default     = "ami-0c55b159cbfafe1f0"
}

variable "enable_ecr_sandbox_repo" {
  description = "Provision an ephemeral ECR repo for the hardened FreeHand/Pi sandbox container image"
  type        = bool
  default     = true
}
