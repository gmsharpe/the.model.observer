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
  # Local state by default for zero-bootstrap ephemeral PoCs (.gitignore protects *.tfstate)
}

variable "project_id" {
  description = "GCP Project ID (authenticate via `gcloud auth application-default login`)"
  type        = string
}

variable "region" {
  description = "GCP region for ephemeral PoC resources"
  type        = string
  default     = "us-central1"
}

variable "zone" {
  description = "GCP zone supporting L4 GPUs (g2-standard-4)"
  type        = string
  default     = "us-central1-a"
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for labels and naming"
  type        = string
  default     = "agent-memory-vs-compaction-vs-rlms"
}

variable "runner_image" {
  description = "Container image URI for the scale-to-zero Cloud Run benchmark harness"
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "enable_gpu_vllm" {
  description = "Gate optional timed g2-standard-4 (L4) vLLM GPU host; false by default for $0 idle hygiene"
  type        = bool
  default     = false
}

variable "use_spot_gpu" {
  description = "Use Spot/Preemptible pricing (~$0.28/hr vs $0.708/hr on-demand) for timed vLLM runs"
  type        = bool
  default     = true
}

variable "vllm_model_id" {
  description = "Open-weights RLM checkpoint served via vLLM OpenAI-compatible API"
  type        = string
  default     = "mit-oasys/rlm-qwen3-8b-v0.1"
}

provider "google" {
  project = var.project_id
  region  = var.region
  zone    = var.zone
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

# Ephemeral GCS bucket for benchmark corpus and output JSON receipts
resource "google_storage_bucket" "receipts" {
  name                        = "${local.name_prefix}-receipts"
  location                    = var.region
  force_destroy               = true
  uniform_bucket_level_access = true
  labels                      = local.common_labels
}

# Scale-to-zero Cloud Run v2 benchmark runner (min_instance_count = 0 -> $0 idle cost!)
resource "google_cloud_run_v2_service" "benchmark_runner" {
  name                = "${local.name_prefix}-runner"
  location            = var.region
  deletion_protection = false
  labels              = local.common_labels

  template {
    labels = local.common_labels
    scaling {
      min_instance_count = 0
      max_instance_count = 2
    }
    containers {
      image = var.runner_image
      resources {
        cpu_idle = true
        limits = {
          cpu    = "1"
          memory = "2Gi"
        }
      }
      env {
        name  = "BENCHMARK_MODE"
        value = "replay"
      }
    }
  }
}

# Optional timed single-GPU vLLM host (g2-standard-4 with 1x NVIDIA L4 24GB)
resource "google_compute_instance" "vllm_gpu" {
  count        = var.enable_gpu_vllm ? 1 : 0
  name         = "${local.name_prefix}-vllm-l4"
  machine_type = "g2-standard-4"
  zone         = var.zone
  labels       = local.common_labels

  boot_disk {
    auto_delete = true
    initialize_params {
      image = "projects/deeplearning-platform-release/global/images/family/common-cu123-debian-11"
      size  = 100
      type  = "pd-balanced"
    }
  }

  guest_accelerator {
    type  = "nvidia-l4"
    count = 1
  }

  scheduling {
    on_host_maintenance = "TERMINATE"
    automatic_restart   = false
    preemptible         = var.use_spot_gpu
    provisioning_model  = var.use_spot_gpu ? "SPOT" : "STANDARD"
  }

  network_interface {
    network = "default"
    access_config {}
  }

  metadata = {
    install-nvidia-driver = "True"
    startup-script        = <<-EOF
      #!/usr/bin/env bash
      set -euo pipefail
      pip install --quiet "vllm>=0.8.5"
      nohup vllm serve ${var.vllm_model_id} \
        --host 0.0.0.0 \
        --port 8000 \
        --enable-prefix-caching \
        --gpu-memory-utilization 0.88 \
        > /var/log/vllm_rlm.log 2>&1 &
    EOF
  }
}

output "name_prefix" {
  value = local.name_prefix
}

output "common_labels" {
  value = local.common_labels
}

output "receipts_bucket" {
  value = google_storage_bucket.receipts.name
}

output "cloud_run_url" {
  value = google_cloud_run_v2_service.benchmark_runner.uri
}

output "vllm_gpu_instance" {
  value = var.enable_gpu_vllm ? google_compute_instance.vllm_gpu[0].name : null
}
