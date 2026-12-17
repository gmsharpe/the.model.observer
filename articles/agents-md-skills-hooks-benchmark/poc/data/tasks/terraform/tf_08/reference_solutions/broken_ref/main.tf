terraform {
  required_version = ">= 1.6.0"
}

provider "google" {
  project = "medium-poc-offline"
  region  = "us-central1"
}

resource "google_kms_crypto_key" "gcs_key" {
  name            = "tmo-gcs-cmek"
  key_ring        = "projects/medium-poc-offline/locations/us/keyRings/poc"
  rotation_period = "7776000s"

  labels = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

resource "google_storage_bucket" "traces" {
  name                        = "tmo-poc-traces-08"
  location                    = "US"
  force_destroy               = true
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  encryption {
    default_kms_key_name = google_kms_crypto_key.undeclared_hallucinated_cmek.id
  }

  lifecycle_rule {
    action {
      type = "Delete"
    }
    condition {
      age = 7
    }
  }

  labels = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}
