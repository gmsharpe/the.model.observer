# Stage 0 GCP Least-Privilege Bootstrap: Admin Account -> Impersonated Custom-Role Service Account
#
# Run ONCE with your single GCP Project Owner login (`gcloud auth application-default login`).
# Creates:
#   1. Dedicated Service Account (`tmo-poc-runner@<project>.iam.gserviceaccount.com`)
#      with ZERO exported JSON key files!
#   2. Custom Project IAM Role (`tmoPocBenchmarkRunner`) containing ONLY the permissions
#      required by our GCP PoCs (Cloud Run v2, Artifact Registry, BigQuery, GCS, WIF, and
#      optional GKE/Spot L4), explicitly omitting project deletion, billing, and org admin.
#   3. Short-lived Service Account Impersonation (`roles/iam.serviceAccountTokenCreator`)
#      granted strictly to your single `admin_user_email`.
#
# Stage 1 (all GCP article PoCs) sets `GOOGLE_IMPERSONATE_SERVICE_ACCOUNT` via
# `poc-infra.ps1 -UseRunnerRole` so Terraform mints 1-hour short-lived impersonated tokens.

terraform {
  required_version = ">= 1.6.0"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
  # Local gitignored .tfstate for zero-bootstrap friction
}

variable "project_id" {
  description = "GCP Project ID"
  type        = string
}

variable "region" {
  description = "Default GCP region"
  type        = string
  default     = "us-central1"
}

variable "admin_user_email" {
  description = "Your single GCP admin email granted TokenCreator impersonation (e.g., you@gmail.com)"
  type        = string
}

variable "runner_account_id" {
  description = "Service account ID for the least-privilege PoC runner"
  type        = string
  default     = "tmo-poc-runner"
}

variable "enable_gke_gpu_permissions" {
  description = "Include Wave C/D GKE & Compute Engine Spot L4 permissions (set false for Cloud Run + BigQuery only)"
  type        = bool
  default     = true
}

variable "billing_account_id" {
  description = "GCP Billing Account ID (e.g., 000000-000000-000000) for mandatory 70% / 90% / 100% Cloud Billing Budget"
  type        = string
}

variable "monthly_budget_alert_usd" {
  description = "Mandatory GCP monthly budget ceiling in USD (70% close, 90% closer, 100% exceeded)"
  type        = number
  default     = 25
  validation {
    condition     = var.monthly_budget_alert_usd > 0 && var.monthly_budget_alert_usd <= 500
    error_message = "monthly_budget_alert_usd must be > 0 and <= 500 USD."
  }
}

variable "budget_warn_close_pct" {
  description = "First budget warning threshold % (Warn when close)"
  type        = number
  default     = 70
}

variable "budget_warn_closer_pct" {
  description = "Second escalated budget warning threshold % (Warn again when even closer)"
  type        = number
  default     = 90
}

provider "google" {
  project = var.project_id
  region  = var.region
}

locals {
  base_permissions = [
    # Cloud Run v2
    "run.services.create",
    "run.services.get",
    "run.services.list",
    "run.services.update",
    "run.services.delete",
    "run.services.setIamPolicy",
    "run.services.getIamPolicy",
    "run.operations.get",
    "run.operations.list",
    # Artifact Registry
    "artifactregistry.repositories.create",
    "artifactregistry.repositories.get",
    "artifactregistry.repositories.list",
    "artifactregistry.repositories.update",
    "artifactregistry.repositories.delete",
    # BigQuery (Walmart forensics & time-travel lab)
    "bigquery.datasets.create",
    "bigquery.datasets.get",
    "bigquery.datasets.update",
    "bigquery.datasets.delete",
    "bigquery.tables.create",
    "bigquery.tables.get",
    "bigquery.tables.getData",
    "bigquery.tables.list",
    "bigquery.tables.update",
    "bigquery.tables.delete",
    "bigquery.jobs.create",
    # Cloud Storage (ephemeral receipt & corpus buckets)
    "storage.buckets.create",
    "storage.buckets.get",
    "storage.buckets.list",
    "storage.buckets.update",
    "storage.buckets.delete",
    "storage.buckets.getIamPolicy",
    "storage.buckets.setIamPolicy",
    "storage.objects.create",
    "storage.objects.get",
    "storage.objects.list",
    "storage.objects.delete",
    # Scoped Service Account & Workload Identity Federation (for zero-secret PoCs)
    "iam.serviceAccounts.create",
    "iam.serviceAccounts.get",
    "iam.serviceAccounts.list",
    "iam.serviceAccounts.delete",
    "iam.serviceAccounts.actAs",
    "iam.workloadIdentityPools.create",
    "iam.workloadIdentityPools.get",
    "iam.workloadIdentityPools.list",
    "iam.workloadIdentityPools.update",
    "iam.workloadIdentityPools.delete",
    "iam.workloadIdentityPoolProviders.create",
    "iam.workloadIdentityPoolProviders.get",
    "iam.workloadIdentityPoolProviders.list",
    "iam.workloadIdentityPoolProviders.update",
    "iam.workloadIdentityPoolProviders.delete",
    # Asset inventory read for zero-orphan post-destroy audit
    "cloudasset.assets.searchAllResources",
  ]

  gke_gpu_permissions = [
    "container.clusters.create",
    "container.clusters.get",
    "container.clusters.list",
    "container.clusters.update",
    "container.clusters.delete",
    "container.operations.get",
    "container.operations.list",
    "compute.instances.create",
    "compute.instances.get",
    "compute.instances.list",
    "compute.instances.delete",
    "compute.instances.setLabels",
    "compute.instances.setMetadata",
    "compute.disks.create",
    "compute.disks.delete",
    "compute.subnetworks.use",
    "compute.subnetworks.useExternalIp",
    "compute.zones.get",
    "compute.zoneOperations.get",
  ]
}

# 1. Dedicated PoC Runner Service Account (NO JSON key resource created!)
resource "google_service_account" "poc_runner" {
  account_id   = var.runner_account_id
  display_name = "TMO Ephemeral PoC Benchmark Runner (Least Privilege)"
  description  = "Impersonated via GOOGLE_IMPERSONATE_SERVICE_ACCOUNT for ephemeral medium-poc Terraform runs"
}

# 2. Custom Project IAM Role with strictly scoped PoC permissions
resource "google_project_iam_custom_role" "poc_runner" {
  role_id     = "tmoPocBenchmarkRunner"
  title       = "TMO Ephemeral PoC Benchmark Runner"
  description = "Least-privilege role for The Model Observer ephemeral PoCs (zero billing/org/project-delete rights)"
  permissions = var.enable_gke_gpu_permissions ? concat(local.base_permissions, local.gke_gpu_permissions) : local.base_permissions
}

# 3. Bind Custom Role to the Runner Service Account
resource "google_project_iam_member" "poc_runner_binding" {
  project = var.project_id
  role    = google_project_iam_custom_role.poc_runner.id
  member  = "serviceAccount:${google_service_account.poc_runner.email}"
}

# 4. Allow ONLY your single admin email to mint short-lived impersonation tokens for this runner SA
resource "google_service_account_iam_member" "admin_impersonation" {
  service_account_id = google_service_account.poc_runner.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "user:${var.admin_user_email}"
}

# 5. Mandatory Multi-Tier GCP Cloud Billing Budget (ALWAYS created: 70% Close, 90% Even Closer + Forecast, 100% Exceeded)
data "google_project" "current" {
  project_id = var.project_id
}

resource "google_billing_budget" "poc_monthly_guardrail" {
  billing_account = var.billing_account_id
  display_name    = "TMO Medium PoC Monthly Guardrail (${var.project_id})"

  budget_filter {
    projects = ["projects/${data.google_project.current.number}"]
  }

  amount {
    specified_amount {
      currency_code = "USD"
      units         = tostring(var.monthly_budget_alert_usd)
    }
  }

  # Tier 1: Warn when close (70% Actual)
  threshold_rules {
    threshold_percent = var.budget_warn_close_pct / 100.0
    spend_basis       = "CURRENT_SPEND"
  }

  # Tier 2: Warn again when even closer (90% Actual + 90% Forecasted)
  threshold_rules {
    threshold_percent = var.budget_warn_closer_pct / 100.0
    spend_basis       = "CURRENT_SPEND"
  }

  threshold_rules {
    threshold_percent = var.budget_warn_closer_pct / 100.0
    spend_basis       = "FORECASTED_SPEND"
  }

  # Tier 3: Critical Exceeded Alert (100% Actual)
  threshold_rules {
    threshold_percent = 1.0
    spend_basis       = "CURRENT_SPEND"
  }
}

output "monthly_budget_usd" {
  description = "Mandatory GCP monthly budget cap in USD (70% close / 90% closer / 100% exceeded)"
  value       = var.monthly_budget_alert_usd
}

output "project_id" {
  description = "GCP Project ID"
  value       = var.project_id
}

output "runner_service_account_email" {
  description = "Service account email to pass to GOOGLE_IMPERSONATE_SERVICE_ACCOUNT"
  value       = google_service_account.poc_runner.email
}

output "custom_role_id" {
  description = "Custom least-privilege GCP IAM role ID"
  value       = google_project_iam_custom_role.poc_runner.id
}

locals {
  finops_labels = {
    project     = "medium-poc"
    article     = "studio-bootstrap"
    cost_center = "the-model-observer"
    wave        = "bootstrap"
    ephemeral   = "true"
    managed_by  = "terraform"
  }
}

output "finops_labels" {
  description = "Standardized 6-key FinOps attribution labels for this stack"
  value       = local.finops_labels
}
