output "app_ipv4" {
  description = "Public IPv4 of the application VM (point DNS here)."
  value       = hcloud_server.app.ipv4_address
}

output "database_host" {
  description = "Managed PostgreSQL endpoint host."
  value       = hcloud_managed_database.postgres.endpoint_host
  sensitive   = true
}

output "ssh_command" {
  description = "How the operator reaches the box."
  value       = "ssh root@${hcloud_server.app.ipv4_address}"
}

output "next_steps" {
  description = "What a human must do after apply."
  value       = <<-EOT
    1. Point DNS: ${var.domain} -> ${hcloud_server.app.ipv4_address} (or let the Cloudflare record do it).
    2. ssh in and run: cd /opt/rag && make up && make smoke
    3. Add provider + payment secrets to /opt/rag/.env (see HANDOFF.md).
    4. Register the webhook URL: https://${var.domain}/v1/billing/webhook/<provider>
  EOT
}
