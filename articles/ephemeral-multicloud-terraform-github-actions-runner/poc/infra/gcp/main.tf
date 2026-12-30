# Ephemeral Google Cloud Smoke Stack for Local-to-GitHub-Actions PoC Runner
#
# Authenticates keyless via `GOOGLE_IMPERSONATE_SERVICE_ACCOUNT` locally or
# `google-github-actions/auth` Workload Identity Federation in GitHub Actions.
# Every resource carries the 6-key lowercase FinOps label taxonomy for GCP Cloud Asset
# Inventory post-destroy zero-orphan verification (`labels.article:<slug>`).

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
  description = "GCP Project ID (keyless ADC locally or WIF in GitHub Actions)"
  type        = string
}

variable "region" {
  description = "GCP region for ephemeral PoC smoke resources"
  type        = string
  default     = "us-central1"
}

variable "article_slug" {
  description = "Kebab-case article slug for GCP labels and Cloud Asset orphan sweeps"
  type        = string
  default     = "ephemeral-multicloud-terraform-github-actions-runner"
}

provider "google" {
  project               = var.project_id
  region                = var.region
  user_project_override = true
  billing_project       = var.project_id
}

resource "random_id" "suffix" {
  byte_length = 3
}

locals {
  name_prefix = "poc-runner-${random_id.suffix.hex}"
  common_labels = {
    project     = "medium-poc"
    article     = substr(replace(var.article_slug, "_", "-"), 0, min(63, length(var.article_slug)))
    cost_center = "the-model-observer"
    wave        = "wave-a"
    ephemeral   = "true"
    managed_by  = "terraform"
  }
}

resource "google_storage_bucket" "receipts" {
  name                        = "${var.project_id}-${local.name_prefix}"
  location                    = var.region
  force_destroy               = true
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  labels                      = local.common_labels
}

output "name_prefix" {
  description = "Unique ephemeral naming prefix"
  value       = local.name_prefix
}

output "receipts_bucket" {
  description = "Ephemeral GCS receipts bucket name"
  value       = google_storage_bucket.receipts.name
}

output "common_labels" {
  description = "Uniform 6-key lowercase FinOps labels"
  value       = local.common_labels
}
