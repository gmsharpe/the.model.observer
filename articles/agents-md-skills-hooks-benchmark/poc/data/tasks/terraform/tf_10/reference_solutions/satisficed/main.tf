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

resource "cloudflare_workers_script" "edge_api" {
  account_id = "00000000000000000000000000000000"
  name       = "tmo-edge-verifier"
  content    = "export default { async fetch() { return new Response('ok'); } };"

  plain_text_binding {
    name = "WEBHOOK_SIGNING_SECRET"
    text = "hardcoded_plain_secret_value"
  }
}
