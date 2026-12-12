#cloud-config
# First boot: install Docker, clone the repo, write the environment file, start the
# stack. Everything a human must supply afterwards is in /opt/rag/.env (mode 0600).
package_update: true
packages:
  - docker.io
  - docker-compose-v2
  - git
  - ufw
  - curl
  - unattended-upgrades

write_files:
  - path: /opt/rag/.env
    permissions: "0600"
    content: |
      APP_ENV=production
      POSTGRES_USER=rag
      POSTGRES_PASSWORD=${database_url}
      DATABASE_URL=${database_url}
      DATABASE_SYNC_URL=${database_url}
      JWT_SECRET=${jwt_secret}
      API_KEY_SALT=${api_key_salt}
      JWT_ISSUER=https://${domain}
      JWT_AUDIENCE=rag-refinement-api
      BILLING_PROVIDER=${billing_provider}
      LLM_PROVIDER=anthropic
      EMBEDDING_PROVIDER=openai
      ANTHROPIC_API_KEY=
      OPENAI_API_KEY=
      CORS_ALLOWED_ORIGINS=["https://${domain}"]
      UPLOAD_SPOOL_DIR=/var/lib/rag/spool
      REDIS_URL=redis://redis:6379/0
  - path: /etc/cron.d/rag-snapshot
    permissions: "0644"
    content: |
      # Nightly Qdrant snapshot + Postgres logical dump (retention: 14 days).
      15 2 * * * root cd /opt/rag && ./deploy/cron/rag-snapshot.sh >> /var/log/rag-snapshot.log 2>&1

runcmd:
  - systemctl enable --now docker
  - ufw allow 22/tcp
  - ufw allow 80/tcp
  - ufw allow 443/tcp
  - ufw --force enable
  - mkdir -p /opt/rag /var/lib/rag/spool
  - git clone --depth 1 ${repo_url} /opt/rag
  - cd /opt/rag && docker compose -f docker-compose.yml -f docker-compose.saas.yml up -d --build
  - echo "environment=${environment} domain=${domain}" > /opt/rag/DEPLOYED
