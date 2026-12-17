terraform {
  required_version = ">= 1.6.0"
}

provider "google" {
  project = "medium-poc-offline"
  region  = "us-central1"
}

resource "google_service_account" "app_sa" {
  account_id   = "tmo-secret-reader"
  display_name = "TMO Scoped Secret Reader"
}

resource "google_secret_manager_secret" "api_secret" {
  secret_id = "tmo-webhook-hmac"

  replication {
    auto {}
  }

  labels = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "google_secret_manager_secret_iam_member" "accessor" {
  secret_id = google_secret_manager_secret.api_secret.id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.app_sa.member
}
