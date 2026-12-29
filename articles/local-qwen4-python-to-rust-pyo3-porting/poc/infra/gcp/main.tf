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

variable "article_slug" {
  description = "Kebab-case Medium article slug for labels and naming"
  type        = string
  default     = "local-qwen4-python-to-rust-pyo3-porting"
}

variable "container_image" {
  description = "Container image URI (note: google_cloud_run_v2_service infers amd64/arm64 from image manifest)"
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "container_concurrency" {
  description = "Max concurrent requests per instance (1 demonstrates raw 100 ms billing floor; 10+ amortizes it)"
  type        = number
  default     = 1
}

variable "fast_anything_disable" {
  description = "Set to '1' for instant rollback from Rust/PyO3 hot-path to pure Python"
  type        = string
  default     = "0"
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

# Ephemeral Artifact Registry repo for PyO3 Linux container images
resource "google_artifact_registry_repository" "hotpath_repo" {
  location      = var.region
  repository_id = "${local.name_prefix}-repo"
  description   = "Ephemeral Docker repo for local-qwen4-python-to-rust-pyo3-porting PoC"
  format        = "DOCKER"
  labels        = local.common_labels
}

# Cloud Run v2 scale-to-zero service (min_instance_count = 0, request-based 100 ms billing floor)
# Note: Unlike aws_lambda_function, google_cloud_run_v2_service omits an `architectures` attribute;
# architecture (amd64 vs arm64) is inferred from the Artifact Registry manifest.
resource "google_cloud_run_v2_service" "hotpath_service" {
  name                = "${local.name_prefix}-run"
  location            = var.region
  deletion_protection = false
  labels              = local.common_labels

  template {
    labels                           = local.common_labels
    max_instance_request_concurrency = var.container_concurrency
    timeout                          = "15s"

    scaling {
      min_instance_count = 0
      max_instance_count = 2
    }

    containers {
      image = var.container_image

      resources {
        cpu_idle = true
        limits = {
          cpu    = "1"
          memory = "1024Mi"
        }
      }

      env {
        name  = "FAST_ANYTHING_DISABLE"
        value = var.fast_anything_disable
      }

      env {
        name  = "BILLING_GRANULARITY"
        value = "100ms"
      }
    }
  }
}

output "name_prefix" {
  value = local.name_prefix
}

output "common_labels" {
  value = local.common_labels
}

output "cloud_run_service_name" {
  description = "Ephemeral Cloud Run v2 service name (100 ms request billing floor)"
  value       = google_cloud_run_v2_service.hotpath_service.name
}

output "cloud_run_uri" {
  description = "HTTPS endpoint for the ephemeral Cloud Run v2 service"
  value       = google_cloud_run_v2_service.hotpath_service.uri
}
