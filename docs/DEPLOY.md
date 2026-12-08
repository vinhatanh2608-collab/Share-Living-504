# Deploy on one Linux VPS

**Pre-launch checklist.** Install Git, curl, Docker Engine and Compose v2.24.4+ on a VPS with at least 4 GB RAM, SSD space for backups, and a private checkout. Point the domain’s A/AAAA records at the VPS and open TCP 80/443 (UDP 443 for HTTP/3). Restrict SSH to administrators and keep datastore ports private. Check that the Docker subnet `172.30.219.0/24` is unused. Start on fresh volumes or restore a verified backup. Never remove the production volumes to fix a deployment.

**Secrets and storage.** From the repository root, copy `.env.production.example` to `.env.production`, run `chmod 600 .env.production`, and fill every required field. Use a distinct `openssl rand -hex 32` value for each database, Redis and JWT secret. Provision a private HTTPS S3 bucket with scoped credentials, CORS for the app origin and an expiration policy for `staging/`. Enable a separate private SSE-S3 backup destination. Register the configured owner account during a restricted launch. The app uses in-memory bearer tokens over HTTPS/WSS and does not issue auth cookies.

**First deploy and updates.** Run `bash scripts/deploy.sh` from a clean checkout with an upstream branch. It pulls fast-forward, builds SHA-tagged images, runs Alembic, starts the services and checks `/health/ready` through HTTPS. Before schema-changing releases, take a verified backup and plan an outage. Use `/health/ready` for dependency alerts and `/health/live` for liveness.

**Rollback.** On failure, the script reinstates the prior API, web and backup images. Run `bash scripts/deploy.sh rollback` to switch to the previous successful tag. Keep both tags and `.deploy/releases`. The script never downgrades database schema or restores data automatically. If the previous image expects a different Alembic revision, review a safe downgrade or restore the pre-update backup during the outage.

**Backups and restore.** The scheduled worker archives MySQL, MongoDB and referenced receipts. Export the active tag before using Compose directly:

```bash
export RELEASE_TAG="$(head -n 1 .deploy/releases)"
c() { docker compose --env-file .env.production -f docker-compose.prod.yml "$@"; }
c run --rm --no-deps backup --manual
# Restore only after verifying the archive in scratch and stopping all writers:
c stop api caddy backup
c run --rm --no-deps backup --restore /archives/shared_living_YYYYMMDD_HHMMSS.zip --confirm-replace
c up --no-build --no-deps --force-recreate --exit-code-from migrate migrate
c up -d --no-deps api caddy backup
```

Run the [restore drill](../backend/README.md#backups-and-restore) against disposable databases and storage before launch. Verify login, WebSocket connection and a receipt upload after deployment. See [local Compose smoke test](../deploy/README.md) for the isolated rehearsal.
