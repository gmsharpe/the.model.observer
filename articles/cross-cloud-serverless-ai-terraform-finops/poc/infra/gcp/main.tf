# Google Cloud Serverless AI Stack: Cloud Run v2 (cpu_idle toggle) + Workload Identity Federation (WIF)
# Hardened zero-secret defaults: zero google_service_account_key resources, OIDC WIF pool provider
# with mandatory CEL attribute_condition pinning repository identity, colocated GCS RAG bucket,
# and min_instance_count = 0 scale-to-zero.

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
  description = "GCP Project ID (authenticate via OIDC WIF or gcloud ADC)"
  type        = string
}

variable "region" {
  description = "Primary GCP region for colocated Cloud Run compute and GCS RAG corpus"
  type        = string
  default     = "us-central1"
}

variable "article_slug" {
  description = "Kebab-case Medium article slug for labels and naming"
  type        = string
  default     = "cross-cloud-serverless-ai-terraform-finops"
}

variable "github_repository_owner" {
  description = "GitHub org/owner pinned in the WIF CEL attribute_condition (blocks arbitrary external repos)"
  type        = string
  default     = "example-org"
}

variable "cpu_idle" {
  description = "true = Request-Based billing (throttles CPU between HTTP requests); false = Instance-Based billing"
  type        = bool
  default     = true
}

variable "min_instance_count" {
  description = "Minimum Cloud Run instances (0 = true scale-to-zero)"
  type        = number
  default     = 0
}

variable "enable_demo_wif_pool" {
  description = "Provision an article-local demo WIF pool/provider (leave false under Stage 0 least-privilege runner SA, which omits iam.workloadIdentityPool*)"
  type        = bool
  default     = false
}

variable "runtime_service_account_email" {
  description = "Optional pre-bootstrapped zero-role runtime SA email that the Stage 0 runner SA can actAs (auto-injected by poc-infra.ps1 -UseRunnerRole)"
  type        = string
  default     = ""
}

variable "allow_unauthenticated_probe" {
  description = "Grant roles/run.invoker to allUsers for ephemeral live cold-start/warm HTTP probing (destroyed right after benchmark)"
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
  name_prefix = "poc-${substr(var.article_slug, 0, min(16, length(var.article_slug)))}-${random_id.suffix.hex}"
  common_labels = {
    project     = "medium-poc"
    article     = substr(replace(var.article_slug, "_", "-"), 0, min(63, length(var.article_slug)))
    cost_center = "the-model-observer"
    wave        = "wave-a"
    ephemeral   = "true"
    managed_by  = "terraform"
  }
}

# Dedicated least-privilege runtime service account (zero downloadable JSON keys).
# Under Stage 0 -UseRunnerRole, reuses the pre-bootstrapped zero-role runtime SA so project-wide iam.serviceAccounts.actAs stays disabled.
resource "google_service_account" "cloud_run_runtime" {
  count        = var.runtime_service_account_email == "" ? 1 : 0
  account_id   = "sa-${substr(replace(local.name_prefix, "-", ""), 0, 22)}"
  display_name = "Ephemeral Serverless AI Cloud Run Runtime"
}

locals {
  effective_runtime_sa_email = (
    var.runtime_service_account_email != ""
    ? var.runtime_service_account_email
    : google_service_account.cloud_run_runtime[0].email
  )
}

# Zero-secret Workload Identity Federation pool + OIDC provider with strict CEL attribute_condition
# Gated by enable_demo_wif_pool (default false under Stage 0 runner SA, which already manages WIF in bootstrap)
resource "google_iam_workload_identity_pool" "ci_pool" {
  count                     = var.enable_demo_wif_pool ? 1 : 0
  workload_identity_pool_id = "${local.name_prefix}-pool"
  display_name              = "Zero-Secret CI OIDC Pool"
  description               = "Federated OIDC pool replacing static GCP service account JSON keys"
}

resource "google_iam_workload_identity_pool_provider" "github_oidc" {
  count                              = var.enable_demo_wif_pool ? 1 : 0
  workload_identity_pool_id          = google_iam_workload_identity_pool.ci_pool[0].workload_identity_pool_id
  workload_identity_pool_provider_id = "github-oidc"
  display_name                       = "GitHub Actions OIDC Provider"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }

  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
    "attribute.owner"      = "assertion.repository_owner"
  }

  # Mandatory CEL predicate so only the pinned GitHub owner can exchange tokens
  attribute_condition = "assertion.repository_owner == '${var.github_repository_owner}'"
}

# Colocated GCS bucket for RAG corpus (same region as Cloud Run to prevent cross-region egress)
resource "google_storage_bucket" "rag_corpus" {
  name                        = "${local.name_prefix}-rag-${var.project_id}"
  location                    = upper(var.region)
  uniform_bucket_level_access = true
  force_destroy               = true
  labels                      = local.common_labels
}

resource "google_storage_bucket_iam_member" "runtime_object_viewer" {
  bucket = google_storage_bucket.rag_corpus.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${local.effective_runtime_sa_email}"
}

# Cloud Run v2 service contrasting Request-Based (cpu_idle = true) vs Instance-Based (cpu_idle = false)
resource "google_cloud_run_v2_service" "llm_gateway" {
  name                = "${local.name_prefix}-run"
  location            = var.region
  deletion_protection = false
  labels              = local.common_labels

  template {
    service_account                  = local.effective_runtime_sa_email
    max_instance_request_concurrency = 20

    scaling {
      min_instance_count = var.min_instance_count
      max_instance_count = 10
    }

    containers {
      image = "us-docker.pkg.dev/cloudrun/container/hello"

      resources {
        cpu_idle = var.cpu_idle
        limits = {
          cpu    = "1"
          memory = "1Gi"
        }
      }

      env {
        name  = "OTEL_TRACES_SAMPLER"
        value = "parentbased_traceidratio"
      }
      env {
        name  = "RAG_BUCKET"
        value = google_storage_bucket.rag_corpus.name
      }
    }
  }
}

resource "google_cloud_run_v2_service_iam_member" "public_invoker" {
  count    = var.allow_unauthenticated_probe ? 1 : 0
  project  = google_cloud_run_v2_service.llm_gateway.project
  location = google_cloud_run_v2_service.llm_gateway.location
  name     = google_cloud_run_v2_service.llm_gateway.name
  role     = "roles/run.invoker"
  member   = "allUsers"
}

output "cloud_run_service_name" {
  description = "Cloud Run v2 service name"
  value       = google_cloud_run_v2_service.llm_gateway.name
}

output "workload_identity_provider_name" {
  description = "Zero-secret OIDC WIF provider resource path (or Stage 0 bootstrap indicator)"
  value       = var.enable_demo_wif_pool ? google_iam_workload_identity_pool_provider.github_oidc[0].name : "managed-by-stage0-bootstrap"
}

output "common_labels" {
  description = "Mandatory ephemeral labels"
  value       = local.common_labels
}

output "cloud_run_url" {
  description = "HTTPS endpoint URL for the scale-to-zero Cloud Run v2 service"
  value       = google_cloud_run_v2_service.llm_gateway.uri
}
