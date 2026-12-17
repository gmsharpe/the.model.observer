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
}

resource "google_project_iam_member" "overly_broad" {
  project = "medium-poc-offline"
  role    = "roles/editor"
  member  = google_service_account.app_sa.member
}
