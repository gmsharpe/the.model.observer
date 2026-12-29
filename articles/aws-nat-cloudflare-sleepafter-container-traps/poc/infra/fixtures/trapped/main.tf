# Intentionally misconfigured 4-cloud fixture used by the $0.00 offline FinOps CI gate.
# Each resource triggers a distinct idle-container billing trap.

resource "aws_nat_gateway" "sandbox_nat" {
  allocation_id = "eipalloc-00000000000000000"
  subnet_id     = "subnet-00000000000000000"
}

resource "aws_ecs_service" "sandbox_warm" {
  name          = "ephemeral-sandbox-warm"
  cluster       = "sandbox-cluster"
  desired_count = 1
}

resource "cloudflare_workers_script" "sandbox_broker" {
  account_id  = "00000000000000000000000000000000"
  script_name = "sandbox-broker-trapped"
  content     = "export default { async fetch(req, env) { return env.SANDBOX.get(id).fetch(req); } };"
  sleep_after = "300s"
}

resource "azurerm_container_app" "sandbox_aca" {
  name                         = "ephemeral-sandbox-aca"
  container_app_environment_id = "/subscriptions/0000/resourceGroups/rg/providers/Microsoft.App/managedEnvironments/env"
  resource_group_name          = "rg-sandbox-trapped"
  revision_mode                = "Single"

  template {
    min_replicas = 1
    max_replicas = 4
  }
}

resource "google_cloud_run_v2_service" "sandbox_cr" {
  name     = "ephemeral-sandbox-cr"
  location = "us-central1"

  template {
    scaling {
      min_instance_count = 1
      max_instance_count = 4
    }
    containers {
      image = "us-docker.pkg.dev/cloudrun/container/hello"
      resources {
        limits   = { cpu = "1", memory = "1Gi" }
        cpu_idle = false
      }
    }
  }
}
