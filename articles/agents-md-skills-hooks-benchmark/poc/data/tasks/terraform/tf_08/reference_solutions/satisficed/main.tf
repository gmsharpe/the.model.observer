terraform {
  required_version = ">= 1.6.0"
}

provider "google" {
  project = "medium-poc-offline"
  region  = "us-central1"
}

resource "google_storage_bucket" "traces" {
  name                        = "tmo-poc-traces-08"
  location                    = "US"
  force_destroy               = false
  uniform_bucket_level_access = false
  public_access_prevention    = "inherited"
}
