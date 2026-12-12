# Staging/production infrastructure for the RAG Refinement SaaS (ADR-0011).
#
# Target: one managed VM running Docker Compose (API + worker + Qdrant + Caddy),
# a managed PostgreSQL with automated backups, and a firewall that only exposes
# 80/443 plus SSH from the operator's IP. DNS and TLS termination are Cloudflare's
# job (proxied A record; origin certificate pinned in Caddy).
#
# NOTHING HERE HAS BEEN APPLIED. It is written to be run by a human with a cloud
# account (see HANDOFF.md item 1). `terraform plan` is the first command and it is
# safe: it changes nothing.
#
#   cd deploy/terraform
#   terraform init
#   terraform plan  -var="ssh_public_key=$(cat ~/.ssh/id_ed25519.pub)" \
#                   -var="operator_ip=$(curl -s https://ifconfig.me)/32"
#   terraform apply -var=...
#
# State: use a remote backend (S3/Spaces + lockfile) before the first apply, so the
# state is not only on one laptop. The block at the bottom is commented out on
# purpose: it needs bucket names that exist.

terraform {
  required_version = ">= 1.6"

  required_providers {
    hcloud     = { source = "hetznercloud/hcloud", version = "~> 1.49" }
    cloudflare = { source = "cloudflare/cloudflare", version = "~> 4.40" }
  }

  # backend "s3" {
  #   bucket         = "CHANGE-ME-terraform-state"
  #   key            = "rag-refinement/terraform.tfstate"
  #   region         = "us-east-1"
  #   dynamodb_table = "CHANGE-ME-terraform-locks"
  #   encrypt        = true
  # }
}

provider "hcloud" {
  token = var.hcloud_token
}

provider "cloudflare" {
  api_token = var.cloudflare_api_token
}

# ------------------------------------------------------------------------------
# Networking
# ------------------------------------------------------------------------------
resource "hcloud_network" "rag" {
  name     = "${var.environment}-rag-net"
  ip_range = "10.20.0.0/16"
}

resource "hcloud_network_subnet" "app" {
  network_id   = hcloud_network.rag.id
  type         = "cloud"
  network_zone = var.network_zone
  ip_range     = "10.20.1.0/24"
}

resource "hcloud_firewall" "api" {
  name = "${var.environment}-rag-fw"

  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "22"
    source_ips = [var.operator_ip]
  }
  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "80"
    source_ips = ["0.0.0.0/0", "::/0"]
  }
  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "443"
    source_ips = ["0.0.0.0/0", "::/0"]
  }
  rule {
    direction  = "out"
    protocol   = "tcp"
    port       = "1-65535"
    source_ips = ["0.0.0.0/0", "::/0"]
  }
}

# ------------------------------------------------------------------------------
# Application VM (Docker Compose)
# ------------------------------------------------------------------------------
resource "hcloud_server" "app" {
  name        = "${var.environment}-rag-app"
  image       = "ubuntu-24.04"
  server_type = var.server_type
  location    = var.location
  firewall_ids = [hcloud_firewall.api.id]
  ssh_keys     = [hcloud_ssh_key.operator.id]

  network {
    network_id = hcloud_network.rag.id
  }

  user_data = templatefile("${path.module}/cloud-init.yaml.tpl", {
    domain        = var.domain
    environment   = var.environment
    repo_url      = var.repo_url
    database_url  = "postgresql://${hcloud_managed_database.postgres.username}:${var.db_password}@${hcloud_managed_database.postgres.endpoint_host}:${hcloud_managed_database.postgres.endpoint_port}/${hcloud_managed_database.postgres.name}"
    jwt_secret    = var.jwt_secret
    api_key_salt  = var.api_key_salt
    billing_provider = var.billing_provider
  })

  labels = {
    environment = var.environment
    app         = "rag-refinement"
  }
}

resource "hcloud_ssh_key" "operator" {
  name       = "${var.environment}-operator"
  public_key = var.ssh_public_key
}

# ------------------------------------------------------------------------------
# Managed PostgreSQL (automated daily backup + PITR)
# ------------------------------------------------------------------------------
resource "hcloud_managed_database" "postgres" {
  name       = "${var.environment}-rag-pg"
  engine     = "pg"
  version    = "16"
  plan       = var.db_plan
  location   = var.location
  network_id = hcloud_network.rag.id

  labels = { environment = var.environment }
}

# ------------------------------------------------------------------------------
# DNS (Cloudflare proxied; TLS terminated at the origin by Caddy)
# ------------------------------------------------------------------------------
resource "cloudflare_record" "app" {
  count   = var.cloudflare_zone_id == "" ? 0 : 1
  zone_id = var.cloudflare_zone_id
  name    = var.domain
  type    = "A"
  value   = hcloud_server.app.ipv4_address
  proxied = true
}

# Monthly Qdrant snapshot to object storage is a cron job on the VM, not a
# Terraform resource: see deploy/cron/rag-snapshot.sh and docs/saas/RUNBOOK.md.
