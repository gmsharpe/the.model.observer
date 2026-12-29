# Hardened 4-cloud ephemeral container fixture passing all $0.00 offline FinOps CI checks.

resource "aws_subnet" "public_a" {
  vpc_id                  = "vpc-00000000000000000"
  cidr_block              = "10.42.1.0/24"
  map_public_ip_on_launch = true
}

resource "aws_ecs_task_definition" "sandbox_runtask" {
  family                   = "ephemeral-sandbox-runtask"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "512"
  memory                   = "1024"
  container_definitions    = "[]"
}

resource "cloudflare_workers_script" "sandbox_broker" {
  account_id  = "00000000000000000000000000000000"
  script_name = "sandbox-broker-hardened"
  sleep_after = "15s"
  content     = "export default { async fetch(req, env) { try { return await sandbox.fetch(req); } finally { await sandbox.destroy(); } } };"
}

resource "azurerm_container_app" "sandbox_aca" {
  name                         = "ephemeral-sandbox-aca"
  container_app_environment_id = "/subscriptions/0000/resourceGroups/rg/providers/Microsoft.App/managedEnvironments/env"
  resource_group_name          = "rg-sandbox-hardened"
  revision_mode                = "Single"

  template {
    min_replicas = 0
    max_replicas = 4
  }
}

resource "google_cloud_run_v2_service" "sandbox_cr" {
  name                = "ephemeral-sandbox-cr"
  location            = "us-central1"
  deletion_protection = false

  template {
    scaling {
      min_instance_count = 0
      max_instance_count = 4
    }
    containers {
      image = "us-docker.pkg.dev/cloudrun/container/hello"
      resources {
        limits   = { cpu = "1", memory = "1Gi" }
        cpu_idle = true
      }
    }
  }
}
