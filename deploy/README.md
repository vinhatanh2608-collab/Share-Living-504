# Local production-stack smoke test

Run on a local development machine with Docker, Bash, OpenSSL and the backend development dependencies. The override publishes only loopback ports, uses Caddy’s local CA, and adds LocalStack solely as a disposable receipt store. Do not run it alongside the production project because both use the same private edge subnet. Ports 80, 443 and 9443 must be free.

From the repository root, create a fresh local env file without overwriting an existing one:

```bash
( set -o noclobber; umask 077
  {
    printf '%s\n' 'APP_DOMAIN=localhost' 'ACME_EMAIL=local@example.invalid' 'OWNER_USERNAME=localowner'
    printf '%s\n' 'S3_BUCKET=smoke-receipts' 'S3_ENDPOINT=http://localstack:4566'
    printf '%s\n' 'S3_PUBLIC_ENDPOINT=https://localhost:9443' 'RELEASE_TAG=smoke'
    for key in MYSQL_PASSWORD MYSQL_ROOT_PASSWORD MONGO_PASSWORD MONGO_ROOT_PASSWORD REDIS_PASSWORD JWT_SECRET S3_ACCESS_KEY S3_SECRET_KEY; do
      printf '%s=%s\n' "$key" "$(openssl rand -hex 32)"
    done
  } > .env.prod-smoke
)
c() { docker compose -p shared-living-smoke --env-file .env.prod-smoke -f docker-compose.prod.yml -f deploy/docker-compose.smoke.yml "$@"; }
c config --quiet
c up -d --build
c cp caddy:/data/caddy/pki/authorities/local/root.crt .deploy-smoke-ca.crt
curl --fail --cacert .deploy-smoke-ca.crt https://localhost/health/ready
curl --fail --cacert .deploy-smoke-ca.crt https://localhost/join/SL-0000000000000000
( cd backend
  SSL_CERT_FILE=../.deploy-smoke-ca.crt SMOKE_API_URL=https://localhost SMOKE_ORIGIN=https://localhost \
    python -m scripts.smoke_living
)
c down
```

Wait for Caddy to issue its local certificate before copying the CA file. Use a Python environment with `requirements-dev.txt` installed. The smoke script registers disposable accounts, verifies WebSocket delivery, and uploads and retrieves a receipt. The CA file is only for the local smoke clients. Do not install it in a production trust store.
