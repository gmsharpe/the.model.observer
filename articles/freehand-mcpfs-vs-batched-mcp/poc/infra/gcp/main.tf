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
  default     = "freehand-mcpfs-vs-batched-mcp"
}

variable "container_image" {
  description = "Container image URI for the hardened FreeHand + mcpfs sandbox"
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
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

resource "google_artifact_registry_repository" "sandbox" {
  location      = var.region
  repository_id = "${local.name_prefix}-repo"
  description   = "Ephemeral Docker registry for FreeHand + mcpfs sandbox benchmark"
  format        = "DOCKER"
  labels        = local.common_labels
}

# Dedicated zero-privilege service account (credentials live in out-of-band MCP broker)
resource "google_service_account" "sandbox" {
  account_id   = "${substr(local.name_prefix, 0, min(26, length(local.name_prefix)))}-sa"
  display_name = "Ephemeral FreeHand + mcpfs Sandbox SA"
}

# Scale-to-zero Cloud Run v2 service with Gen2 gVisor/microVM isolation
resource "google_cloud_run_v2_service" "freehand_mcpfs" {
  name                = "${local.name_prefix}-svc"
  location            = var.region
  deletion_protection = false
  labels              = local.common_labels
  ingress             = "INGRESS_TRAFFIC_ALL"

  template {
    service_account                  = google_service_account.sandbox.email
    execution_environment            = "EXECUTION_ENVIRONMENT_GEN2"
    timeout                          = "300s"
    max_instance_request_concurrency = 2

    scaling {
      min_instance_count = 0
      max_instance_count = 4
    }

    volumes {
      name = "ephemeral-workspace"
      empty_dir {
        medium     = "MEMORY"
        size_limit = "512Mi"
      }
    }

    containers {
      image = var.container_image

      resources {
        limits = {
          cpu    = "1"
          memory = "1Gi"
        }
        cpu_idle          = true
        startup_cpu_boost = true
      }

      env {
        name  = "MCP_POLICY_GATEWAY"
        value = "strict_deny_destructive"
      }

      env {
        name  = "SANDBOX_EGRESS_POLICY"
        value = "deny_all_except_broker"
      }

      volume_mounts {
        name       = "ephemeral-workspace"
        mount_path = "/workspace"
      }
    }
  }
}

output "name_prefix" {
  value = local.name_prefix
}

output "cloud_run_service_uri" {
  description = "Scale-to-zero Cloud Run v2 sandbox URI (IAM-protected by default)"
  value       = google_cloud_run_v2_service.freehand_mcpfs.uri
}

output "artifact_registry_repo" {
  value = google_artifact_registry_repository.sandbox.name
}

output "common_labels" {
  value = local.common_labels
}
