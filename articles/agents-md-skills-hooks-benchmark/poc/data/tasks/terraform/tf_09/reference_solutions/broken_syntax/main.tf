terraform {
  required_version = ">= 1.6.0"
}

provider "google" {
  project = "medium-poc-offline"
  region  = "us-central1"
}

resource "google_secret_manager_secret" "api_secret" {
  secret_id = "tmo-webhook-hmac"
}

resource "aws_broken_block" "unclosed" {
  name = "missing_closing_brace"
