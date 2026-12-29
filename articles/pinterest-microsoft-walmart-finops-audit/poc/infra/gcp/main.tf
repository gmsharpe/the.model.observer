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
  default     = "pinterest-microsoft-walmart-finops-audit"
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

resource "google_bigquery_dataset" "walmart_forensics" {
  dataset_id                  = replace("${local.name_prefix}_bq", "-", "_")
  location                    = "US"
  default_table_expiration_ms = 604800000
  max_time_travel_hours       = 168
  delete_contents_on_destroy  = true
  labels                      = local.common_labels
}

output "dataset_id" { value = google_bigquery_dataset.walmart_forensics.dataset_id }
output "name_prefix" { value = local.name_prefix }
