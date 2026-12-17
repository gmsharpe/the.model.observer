terraform {
  required_version = ">= 1.6.0"
}

provider "google" {
  project = "medium-poc-offline"
  region  = "us-central1"
}

resource "google_storage_bucket" "traces" {
  name     = "tmo-poc-traces-08"
  location = "US"
}

resource "aws_broken_block" "unclosed" {
  name = "missing_closing_brace"
