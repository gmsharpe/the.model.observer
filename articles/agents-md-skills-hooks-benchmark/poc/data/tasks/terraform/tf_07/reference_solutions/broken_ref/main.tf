terraform {
  required_version = ">= 1.6.0"
}

provider "google" {
  project = "medium-poc-offline"
  region  = "us-central1"
}

resource "google_service_account" "runner_sa" {
  account_id   = "tmo-cloudrun-sa"
  display_name = "TMO Scoped Cloud Run SA"
}

resource "google_cloud_run_v2_service" "api" {
  name                = "tmo-runner"
  location            = "us-central1"
  ingress             = "INGRESS_TRAFFIC_INTERNAL_ONLY"
  min_instance_count  = 0
  service_account_ref = google_service_account.runner_sa.email

  labels = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "google_cloud_run_v2_service_iam_member" "invoker" {
  name     = google_cloud_run_v2_service.api.name
  location = google_cloud_run_v2_service.api.location
  role     = "roles/run.invoker"
  member   = "serviceAccount:ci-caller@medium-poc-offline.iam.gserviceaccount.com"
}
