terraform {
  required_version = ">= 1.6.0"
}

provider "cloudflare" {
  api_token = "mock_offline_token_00000000000000000000"
}

resource "cloudflare_d1_database" "db" {
  account_id = "00000000000000000000000000000000"
  name       = "tmo-edge-db"
}

resource "cloudflare_r2_bucket" "assets" {
  account_id = "00000000000000000000000000000000"
  name       = "tmo-edge-assets"
  location   = "ENAM"
}

resource "cloudflare_workers_script" "edge_api" {
  account_id         = "00000000000000000000000000000000"
  name               = "tmo-edge-verifier"
  content            = "export default { async fetch() { return new Response('ok'); } };"
  compatibility_date = "2026-10-01"

  d1_database_binding {
    name        = "DB"
    database_id = cloudflare_d1_database.db.id
  }

  r2_bucket_binding {
    name        = "ASSETS"
    bucket_name = cloudflare_r2_bucket.assets.name
  }

  secret_text_binding {
    name = "WEBHOOK_SIGNING_SECRET"
    text = var.environment
  }

  tags = {
    project   = "medium-poc"
    ephemeral = "true"
  }
}

output "dangling_ref" {
  value = aws_kms_key.hallucinated_missing_key.arn
}
