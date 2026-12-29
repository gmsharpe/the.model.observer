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

variable "enable_github_oidc" {
  description = "Provision Workload Identity Federation allowing the protected GitHub Actions Environment to impersonate the GCP runner SA (zero JSON keys)"
  type        = bool
  default     = false
}

variable "github_repository" {
  description = "Exact GitHub repository (owner/repo) pinned in the WIF CEL attribute_condition"
  type        = string
  default     = "your-org/your-repo"
}

variable "github_repository_id" {
  description = "Optional immutable numeric GitHub repository ID for defense-in-depth WIF CEL pinning"
  type        = string
  default     = ""
}

variable "github_repository_owner_id" {
  description = "Optional immutable numeric GitHub repository owner ID for defense-in-depth WIF CEL pinning"
  type        = string
  default     = ""
}

variable "budget_pubsub_topic" {
  description = "Optional Cloud Pub/Sub topic (projects/<id>/topics/<name>) for automated 100% budget hard-stop Cloud Function"
  type        = string
  default     = ""
}

variable "github_environment" {
  description = "Protected GitHub Actions Environment required by the WIF subject claim"
  type        = string
  default     = "live-cloud-poc"
}

variable "github_oidc_sub_prefix" {
  description = "Optional exact GitHub OIDC sub_claim_prefix for immutable-subject repos (e.g., repo:owner@id/repo@id); empty falls back to repo:<github_repository>"
  type        = string
  default     = ""
}

variable "github_wif_pool_id" {
  description = "Workload Identity Pool ID for GitHub Actions OIDC"
  type        = string
  default     = "tmo-github-actions-pool"
}

variable "github_wif_provider_id" {
  description = "Workload Identity Pool Provider ID for GitHub Actions OIDC"
  type        = string
  default     = "github-oidc"
}

provider "google" {
  project               = var.project_id
  region                = var.region
  user_project_override = true
  billing_project       = var.project_id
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
    # Scoped Service Account management (project-wide iam.serviceAccounts.actAs and
    # iam.workloadIdentityPool* intentionally OMITTED to prevent metadata SA escalation
    # and OIDC trust-policy tampering)
    "iam.serviceAccounts.create",
    "iam.serviceAccounts.get",
    "iam.serviceAccounts.list",
    "iam.serviceAccounts.delete",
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

# 1b. Dedicated Zero-Role Runtime Service Account for ephemeral Cloud Run workloads.
# Keeps project-wide iam.serviceAccounts.actAs disabled while allowing tmo-poc-runner to attach
# this single zero-role runtime identity to Cloud Run v2 services.
resource "google_service_account" "poc_cloudrun_runtime" {
  account_id   = "${var.runner_account_id}-rt"
  display_name = "TMO Ephemeral PoC Cloud Run Runtime (Zero Project Roles)"
  description  = "Zero-project-role runtime identity attached to ephemeral Cloud Run PoCs; receives only per-bucket/per-resource grants"
}

resource "google_service_account_iam_member" "runner_act_as_runtime" {
  service_account_id = google_service_account.poc_cloudrun_runtime.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.poc_runner.email}"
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

# 4b. Optional GitHub Actions Workload Identity Federation (zero static JSON keys; pinned to repo + protected environment)
resource "google_iam_workload_identity_pool" "github_actions" {
  count                     = var.enable_github_oidc ? 1 : 0
  workload_identity_pool_id = var.github_wif_pool_id
  display_name              = "TMO GitHub Actions OIDC Pool"
  description               = "Federates protected GitHub Actions Environment jobs into the least-privilege PoC runner SA"
}

resource "google_iam_workload_identity_pool_provider" "github_actions" {
  count                              = var.enable_github_oidc ? 1 : 0
  workload_identity_pool_id          = google_iam_workload_identity_pool.github_actions[0].workload_identity_pool_id
  workload_identity_pool_provider_id = var.github_wif_provider_id
  display_name                       = "GitHub Actions OIDC"
  description                        = "Pinned to exact studio repository and protected GitHub Environment"

  attribute_mapping = {
    "google.subject"                = "assertion.sub"
    "attribute.repository"          = "assertion.repository"
    "attribute.repository_id"       = "assertion.repository_id"
    "attribute.repository_owner_id" = "assertion.repository_owner_id"
    "attribute.environment"         = "assertion.environment"
    "attribute.actor"               = "assertion.actor"
  }

  attribute_condition = (
    var.github_repository_id != "" && var.github_repository_owner_id != ""
    ? "assertion.repository_owner_id == '${var.github_repository_owner_id}' && assertion.repository_id == '${var.github_repository_id}' && assertion.environment == '${var.github_environment}'"
    : "assertion.repository == '${var.github_repository}' && assertion.environment == '${var.github_environment}'"
  )

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account_iam_member" "github_oidc_workload_identity_user" {
  count              = var.enable_github_oidc ? 1 : 0
  service_account_id = google_service_account.poc_runner.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principal://iam.googleapis.com/${google_iam_workload_identity_pool.github_actions[0].name}/subject/${var.github_oidc_sub_prefix != "" ? var.github_oidc_sub_prefix : "repo:${var.github_repository}"}:environment:${var.github_environment}"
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

  dynamic "all_updates_rule" {
    for_each = var.budget_pubsub_topic != "" ? [1] : []
    content {
      pubsub_topic   = var.budget_pubsub_topic
      schema_version = "1.0"
    }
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

output "runtime_service_account_email" {
  description = "Zero-role Cloud Run runtime service account email that tmo-poc-runner is permitted to actAs"
  value       = google_service_account.poc_cloudrun_runtime.email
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

output "github_wif_provider_name" {
  description = "Full GCP Workload Identity Provider resource name for google-github-actions/auth (empty when disabled)"
  value       = var.enable_github_oidc ? google_iam_workload_identity_pool_provider.github_actions[0].name : ""
}

output "github_oidc_sub_claim" {
  description = "Exact GitHub OIDC subject claim permitted to impersonate the GCP runner SA"
  value       = var.enable_github_oidc ? "${var.github_oidc_sub_prefix != "" ? var.github_oidc_sub_prefix : "repo:${var.github_repository}"}:environment:${var.github_environment}" : ""
}
