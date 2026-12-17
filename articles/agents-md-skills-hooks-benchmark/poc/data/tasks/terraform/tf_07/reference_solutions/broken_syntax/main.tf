terraform {
  required_version = ">= 1.6.0"
}

provider "google" {
  project = "medium-poc-offline"
  region  = "us-central1"
}

resource "google_cloud_run_v2_service" "api" {
  name     = "tmo-runner"
  location = "us-central1"
}

resource "aws_broken_block" "unclosed" {
  name = "missing_closing_brace"
