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
  # Local gitignored .tfstate for zero-bootstrap ephemeral PoCs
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
  default     = "aws-lambda-1ms-vs-cloud-run-100ms-billing"
}

variable "container_image" {
  description = "Cloud Run container image for 100 ms billing floor benchmark"
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "container_concurrency" {
  description = "Max concurrent requests per instance (1 exposes raw 100 ms floor; 16 amortizes it)"
  type        = number
  default     = 1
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

resource "google_artifact_registry_repository" "hotpath" {
  location      = var.region
  repository_id = "${local.name_prefix}-repo"
  format        = "DOCKER"
  labels        = local.common_labels
}

resource "google_cloud_run_v2_service" "hotpath_100ms" {
  name                = "${local.name_prefix}-run"
  location            = var.region
  deletion_protection = false
  labels              = local.common_labels

  template {
    labels                           = local.common_labels
    max_instance_request_concurrency = var.container_concurrency
    scaling {
      min_instance_count = 0
      max_instance_count = 2
    }
    containers {
      image = var.container_image
      resources {
        cpu_idle = true
        limits   = { cpu = "1", memory = "512Mi" }
      }
    }
  }
}

output "service_url" { value = google_cloud_run_v2_service.hotpath_100ms.uri }
output "name_prefix" { value = local.name_prefix }
