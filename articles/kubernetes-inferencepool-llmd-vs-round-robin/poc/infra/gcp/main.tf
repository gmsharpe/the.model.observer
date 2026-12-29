# Ephemeral GCP GKE Standard + 2-Node Spot NVIDIA L4 GPU Pool for GAIE InferencePool v1 + llm-d
# Hygiene:
# - Local gitignored .tfstate (zero remote-state bootstrap friction)
# - Standard Gateway API enabled (`CHANNEL_STANDARD` == `--gateway-api=standard`)
# - Scale-to-zero / Spot L4 (`g2-standard-4`, ~$0.423/hr per node; <$1.50 for 90-min validation)
# - Mandatory ephemeral labels (`project = "medium-poc"`, `article = "kubernetes-inferencepool-llmd-vs-round-robin"`, `ephemeral = "true"`)
# - Zero Cloud NAT Gateway (eliminates idle NAT hourly floor)

terraform {
  required_version = ">= 1.6.0"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

variable "project_id" {
  description = "GCP Project ID (authenticate via `gcloud auth application-default login`)"
  type        = string
}

variable "region" {
  description = "GCP region for ephemeral PoC cluster"
  type        = string
  default     = "us-central1"
}

variable "zone" {
  description = "Single GCP zone to avoid regional multi-zone GPU duplication and cross-zone KV egress"
  type        = string
  default     = "us-central1-a"
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for labels and naming"
  type        = string
  default     = "kubernetes-inferencepool-llmd-vs-round-robin"
}

variable "gpu_node_count" {
  description = "Number of Spot g2-standard-4 (1x NVIDIA L4 24GB) nodes (default 2 -> ~$0.85/hr)"
  type        = number
  default     = 2
}

variable "use_spot_gpus" {
  description = "Use Spot VMs ($0.423/hr vs $0.7068/hr on-demand) for ephemeral benchmark validation"
  type        = bool
  default     = true
}

provider "google" {
  project = var.project_id
  region  = var.region
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-${substr(var.article_slug, 0, min(18, length(var.article_slug)))}-${random_id.suffix.hex}"
  common_labels = {
    project     = "medium-poc"
    article     = substr(replace(var.article_slug, "_", "-"), 0, min(63, length(var.article_slug)))
    cost_center = "the-model-observer"
    wave        = "wave-a"
    ephemeral   = "true"
    managed_by  = "terraform"
  }
}

# Zonal GKE Standard cluster with Gateway API Standard channel required for GAIE InferencePool v1
resource "google_container_cluster" "inference_poc" {
  name                     = "${local.name_prefix}-gke"
  location                 = var.zone
  remove_default_node_pool = true
  initial_node_count       = 1
  deletion_protection      = false

  # Enables GKE Gateway API CRDs (--gateway-api=standard) needed by InferencePool v1 + HTTPRoute
  gateway_api_config {
    channel = "CHANNEL_STANDARD"
  }

  # Dataplane V2 (Cilium eBPF) provides clean L4/L7 observability without legacy kube-proxy overhead
  datapath_provider = "ADVANCED_DATAPATH"

  release_channel {
    channel = "REGULAR"
  }

  resource_labels = local.common_labels
}

# Lightweight Spot CPU pool hosting Gateway controllers, llm-d EPP, and Prometheus scrapers
resource "google_container_node_pool" "control_cpu_pool" {
  name       = "epp-control-pool"
  location   = var.zone
  cluster    = google_container_cluster.inference_poc.name
  node_count = 1

  node_config {
    machine_type = "e2-standard-4"
    spot         = true
    disk_size_gb = 40
    disk_type    = "pd-standard"
    labels       = merge(local.common_labels, { role = "inference-control" })
    oauth_scopes = ["https://www.googleapis.com/auth/cloud-platform"]
  }
}

# Ephemeral 2-node NVIDIA L4 Spot GPU pool hosting vLLM (--enable-prefix-caching --block-size=16)
resource "google_container_node_pool" "l4_spot_gpu_pool" {
  name       = "vllm-l4-spot-pool"
  location   = var.zone
  cluster    = google_container_cluster.inference_poc.name
  node_count = var.gpu_node_count

  autoscaling {
    min_node_count = 0
    max_node_count = 4
  }

  node_config {
    machine_type = "g2-standard-4"
    spot         = var.use_spot_gpus
    disk_size_gb = 100
    disk_type    = "pd-balanced"

    guest_accelerator {
      type  = "nvidia-l4"
      count = 1
      gpu_driver_installation_config {
        gpu_driver_version = "DEFAULT"
      }
    }

    taint {
      key    = "nvidia.com/gpu"
      value  = "present"
      effect = "NO_SCHEDULE"
    }

    labels = merge(local.common_labels, {
      role = "vllm-gpu-worker"
    })

    oauth_scopes = ["https://www.googleapis.com/auth/cloud-platform"]
  }
}

output "name_prefix" {
  description = "Unique ephemeral naming prefix"
  value       = local.name_prefix
}

output "cluster_name" {
  description = "Provisioned GKE cluster name"
  value       = google_container_cluster.inference_poc.name
}

output "cluster_zone" {
  description = "Single GCP zone hosting the ephemeral cluster"
  value       = google_container_cluster.inference_poc.location
}

output "kubectl_connect_cmd" {
  description = "Command to configure kubectl credentials after apply"
  value       = "gcloud container clusters get-credentials ${google_container_cluster.inference_poc.name} --zone ${var.zone} --project ${var.project_id}"
}

output "common_labels" {
  description = "Mandatory ephemeral FinOps labels for zero-orphan post-destroy verification"
  value       = local.common_labels
}
