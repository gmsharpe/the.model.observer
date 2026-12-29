# Ephemeral Google Cloud Run v2 PoC Service: Request-Based vs. Instance-Based SSE Billing.
#
# Guardrails:
# - Scale-to-zero `min_instance_count = 0` by default ($0 idle floor)
# - Mandatory labels: `project = "medium-poc"`, `article = "streaming-ai-double-idle-tax-serverless"`, `ephemeral = "true"`
# - Toggle `request_based_billing = true` (`cpu_idle = true`) vs `false` to compare billing crossover.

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
  description = "GCP region for ephemeral Cloud Run service"
  type        = string
  default     = "us-central1"
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for labels and naming"
  type        = string
  default     = "streaming-ai-double-idle-tax-serverless"
}

variable "container_image" {
  description = "Container image URI for the TanStack Start / Hono 5 SSE agent benchmark server"
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "request_based_billing" {
  description = "true = request-based billing (cpu_idle=true); false = instance-based billing"
  type        = bool
  default     = true
}

variable "max_concurrency" {
  description = "Maximum concurrent SSE streams multiplexed per Cloud Run container instance"
  type        = number
  default     = 16
}

provider "google" {
  project = var.project_id
  region  = var.region
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-dit-${random_id.suffix.hex}"
  common_labels = {
    project     = "medium-poc"
    article     = substr(replace(var.article_slug, "_", "-"), 0, min(63, length(var.article_slug)))
    cost_center = "the-model-observer"
    wave        = "wave-a"
    ephemeral   = "true"
    managed_by  = "terraform"
  }
}

resource "google_cloud_run_v2_service" "sse_agent" {
  name                = "${local.name_prefix}-sse"
  location            = var.region
  deletion_protection = false
  labels              = local.common_labels

  template {
    labels                           = local.common_labels
    max_instance_request_concurrency = var.max_concurrency
    timeout                          = "120s"

    scaling {
      min_instance_count = 0
      max_instance_count = 4
    }

    containers {
      image = var.container_image

      resources {
        cpu_idle = var.request_based_billing
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
      }

      env {
        name  = "NODE_ENV"
        value = "production"
      }

      env {
        name  = "POC_ARTICLE_SLUG"
        value = var.article_slug
      }
    }
  }
}

output "name_prefix" {
  description = "Unique resource prefix for this ephemeral Cloud Run service"
  value       = local.name_prefix
}

output "cloud_run_uri" {
  description = "HTTPS endpoint URL of the ephemeral Cloud Run SSE benchmark service"
  value       = google_cloud_run_v2_service.sse_agent.uri
}

output "common_labels" {
  description = "Mandatory ephemeral labels applied to GCP resources"
  value       = local.common_labels
}
