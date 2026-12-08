# Dormitory Room API

Shared Living v2 starts in multi-group mode by default. See the [root README](../README.md) for the active startup and test commands. This page documents the legacy API, available only with `LEGACY_ROOM=true`.

Async FastAPI backend for one room with eight pre-provisioned accounts. No public registration.

## Local setup

Requires Python 3.11+ and Docker Compose v2. From the extracted project:

```sh
cd backend
cp .env.example .env
# Fill in service credentials and generate a signing key as described in .env.example.
docker compose up -d --wait
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m alembic upgrade head
LEGACY_ROOM=true python -m scripts.seed --demo
LEGACY_ROOM=true uvicorn app.main:app --host 127.0.0.1 --workers 1 --ws-max-size 4096 --no-access-log
```

Seed prints newly generated demo passwords once. Demo bank details are synthetic; do not send money to them. Open [Swagger UI](http://127.0.0.1:8000/docs). Log in with JSON at `POST /auth/login`; use the returned bearer token. Set a real random JWT key and unique service credentials for any shared environment.

## Database migrations

Run `alembic upgrade head` before deploying personal expense idempotency. Clients can send a UUID in the optional `Idempotency-Key` header on `POST /api/v1/personal-expenses`. For 24 hours, replaying the same request returns its original response, and reusing the key with different data returns 409.

Run migrations once per deployment, before starting the API or running seed/archive commands. From `backend/`, with the primary database configured in `.env`:

```sh
python -m alembic upgrade head
python -m alembic current
```

For an existing database created by a previous release, back it up and verify its tables, columns, indexes and constraints against revision `0001` before adopting Alembic. Review the baseline with `python -m alembic upgrade 0001 --sql`. If the live schema is compatible and complete, run:

```sh
python -m alembic stamp 0001
python -m alembic upgrade head
```

Stamping only records the revision. Reconcile missing columns, indexes or tables before stamping, and never stamp an empty database. Repeating `upgrade head` on a database already at head does no schema work. MySQL DDL can commit implicitly. If a fresh migration fails partway, restore the database or reconcile the partial schema before retrying.

For a container deployment, copy `.env` to `.env.container`. In the container copy, use `mysql:3306`, `mongo:27017`, `redis:6379` and `http://localstack:4566` for the internal service endpoints. Keep the browser-facing S3 URL reachable from clients. Then run:

```sh
docker compose -f docker-compose.yml -f docker-compose.app.yml up -d --build
```

The one-shot `migrate` service must succeed before Compose starts `app`. For a verified existing schema, build the migration image and stamp before the first combined startup:

```sh
docker compose -f docker-compose.yml -f docker-compose.app.yml build migrate
docker compose -f docker-compose.yml -f docker-compose.app.yml run --rm migrate python -m alembic stamp 0001
```

For deployments outside Compose, run `python -m alembic upgrade head` as a separate release step using the same image and database configuration, then start Uvicorn after it succeeds.

## Desktop integration

The updated backend also serves all REST endpoints under `/api/v1`, without removing the unprefixed routes. WebSocket clients still use `/ws`. Update `CORS_ORIGINS` in any existing `.env` using the new example before connecting a desktop development build.

| Operation | Endpoint / contract |
| --- | --- |
| Account and directory | `GET /auth/me`, `GET /auth/roommates`, `PUT /auth/me/vietqr` |
| Expense | `POST /finance/expenses`, caller is the payer; client generates a UUID `request_id` and reuses the exact body on retries |
| Debts | `GET /finance/debts` or `GET /finance/overdue`; advance `after` to the last returned ID |
| Payment | `GET /finance/debts/{id}/vietqr`; the URL goes to the external VietQR image service, not a bank verification API |
| Receipt | `POST /finance/debts/{id}/proof-upload`, PUT raw bytes using the signed headers, then `POST /finance/debts/{id}/proofs` with the returned `upload_id` |
| Batch receipt | `POST /finance/proof-batches/upload` with `debt_ids`, `content_type` and `size`; PUT raw bytes, then `POST /finance/proof-batches` with the same `debt_ids` and `upload_id`. Up to 25 open debts for one creditor; individual proof review remains unchanged. |
| Owner review | `GET /finance/proofs/pending`, `GET /finance/proofs/{id}`, `POST /finance/proofs/{id}/decision` with `{"approve": true}` or `false` |
| Reminders | `POST /finance/debts/{id}/reminder` by creditor or owner; online WebSocket notification, once per 24 hours per debt |
| Chat | `POST /chat/messages` with `{"text":"..."}`; `GET /chat/messages?before=...` with the returned cursor |
| Study | `POST /study/uploads`, PUT bytes, then `POST /study/materials`; list/search with `q`, fetch/download, update metadata, or delete |
| Shared notes | `GET /study/notes/{name}`, then PUT `text` and `expected_version`; a concurrent edit returns 409 |
| Realtime | `/ws` with subprotocols `["bearer", access_token]`. The server echoes only `bearer`. Keep query strings and handshake headers out of proxy logs. After reconnect or `resync`, re-fetch REST state. |

Amounts are integer VND. Splits allocate remainders by ascending participant ID; include the payer in the participant list if the payer shares the cost. Timestamps in finance requests require a timezone. Payment cards are append-only events visible to the debtor, creditor, and owner; use `event_id` to de-duplicate and prefer the highest event ID per proof. Receipt downloads are restricted to the uploader and owner.

To use a custom expense split, also send `custom_shares` as a JSON object mapping participant IDs to positive integer VND amounts. The keys must match the selected participants exactly and the shares must sum to the total. Both new finance features reuse the existing SQL tables.

The approval transaction locks the debt and proof rows and commits the proof decision, debt state, and outbox record together. MongoDB projection is retryable and keyed by outbox ID. WebSockets are best-effort notifications, not the source of truth. Rejected proofs reopen the debt and retain the review record; a new upload can then be submitted.

## Deployment checklist

- Set `ENVIRONMENT=production`, HTTPS/WSS, unique credentials, restricted MongoDB/MySQL network access and an allowlisted `CORS_ORIGINS`. Keep `OWNER_USERNAME` stable. Provision with `python -m scripts.seed` and `OWNER_PASSWORD` supplied through a secret; securely distribute the generated roommate passwords. Do not use `--demo`.
- Use one API worker/replica for the in-process WebSocket hub. For horizontal scaling, add a shared event bus and keep the MySQL outbox. Do not log WebSocket query strings, signed download URLs, or login bodies.
- Use Cloudflare R2's private S3 API endpoint as `S3_ENDPOINT`, set `S3_REGION=auto`, create the bucket and issue bucket-scoped credentials. For MinIO behind a proxy, `S3_PUBLIC_ENDPOINT` can differ from the internal endpoint. Do not rewrite the signed URL host.
- Configure ingress login/upload rate limits, secrets rotation, backup/restore drills, and monitoring for API readiness, outbox lag and repeated delivery errors. Run reviewed migrations before seeding or deploying the API.
- Login keeps its per-IP limits. With Redis available, failures for the same normalized username across IPs share a rolling 60-second budget set by `AUTH_REQUESTS_PER_MINUTE`. Attempts over budget wait 250 ms to 2 seconds. Valid credentials still work and clear the counter. Redis outages leave the existing per-IP fallback in place.
- Group fund deposits and adjustments must leave the balance between zero and 1 trillion VND. Settlement requests are capped at 1 trillion VND per payment. Larger simplified debts can be paid in installments. Existing ledger entries are preserved.
- Expire `staging/` objects with a bucket lifecycle rule. Material deletion removes its database record; use a grace-period reconciliation job for unreferenced finalized objects (including failed or concurrent submissions). Presigned downloads are bearer URLs valid for five minutes. File content is not malware-scanned; enable scanning before accepting untrusted files.

## Database indexes

The Alembic baseline creates the finance and outbox indexes on new MySQL tables. MongoDB creates its chat and advisor indexes at startup. Review MySQL `EXPLAIN ANALYZE` and MongoDB `explain("executionStats")` against representative data when evaluating query performance.

## Tests

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

The suite checks VND splitting, approval authorization, idempotent settlement and outbox writes, OpenAPI, and WebSocket event audience. The API transaction tests use SQLite and do not validate MySQL row locking, MongoDB delivery, or live object-storage signing; run the full receipt flow against Compose and your R2 bucket before deployment.

## Database operations

Install backend dependencies in the repository virtual environment first. Run these commands from the repository root unless stated otherwise.

### Normal startup

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\start.ps1 -WebOnly
```

To start the data services alone, run `docker compose up -d --wait` inside `backend`. The default profile starts MySQL, MongoDB, Redis and LocalStack. Redis is memory bounded and bound to loopback. Set `REDIS_URL=` to disable it. On a Redis error the API reads from MySQL and uses local request counters. WebSocket state and login cooldowns remain local to a process, so continue to use one API worker.

Use `DATABASE_URL` or the existing `MYSQL_URL` for the primary. Keep `DATABASE_READ_URL` unset in normal mode. MySQL queries and MongoDB operations have configurable time limits, and the request deadline is separate. Cache entries expire after a short TTL. Successful relevant writes rotate a shared cache generation.

### Optional MySQL replica

Run from `backend` after migrating the primary. Keep the API stopped and avoid running migrations during the initial replica snapshot:

```powershell
docker compose --profile ha up -d --wait
..\.venv\Scripts\python.exe -m scripts.setup_mysql_replica
docker compose --profile ha exec mysql-replica mysql -uroot -p -e 'SHOW REPLICA STATUS\G'
```

The seed command requires an empty replica database and leaves the primary data in place. Check `Replica_IO_Running` and `Replica_SQL_Running` before enabling the reader. Set `DATABASE_READ_URL` in `.env` to the replica URL on port 3307 and restart the API. The replica account needs `REPLICATION CLIENT` for the health and lag check. Analytics and monthly report reads can use it. Identity, membership and writes use the primary. If the reader is down or more than five seconds behind, the API falls back to primary and retries the reader with backoff. Writes require a working primary.

### Cold archive

Run from `backend`:

```powershell
..\.venv\Scripts\python.exe -m app.scripts.archive_old_data --batch-size 100 --max-batches 10
```

This moves personal records and eligible fully settled group expenses older than 12 calendar months, in batches. Historical lists, reports and expense retry IDs continue to work. Group expenses linked to fund transactions or chat drafts stay in the active tables to preserve their references. Add `--retention-days 365` only if you want to permanently delete chat and AI history older than 365 days. By default, document history is retained.

### Backups and restore

From `backend/`, the Compose backup service checks every five minutes and creates one complete archive per day after 02:00 Vietnam time. The archive contains MySQL, MongoDB when configured, and the receipt objects referenced by SQL. Each archived file has a size and SHA-256 in the manifest. A failed capture leaves a failed status record and stays eligible for retry. Pause writers during capture if you require a coordinated point-in-time snapshot across stores.

The `backup-archives` volume persists across container replacements. `BACKUP_KEEP_DAILY` and `BACKUP_KEEP_WEEKLY` default to 14 daily and four older weekly archives. Local archives awaiting off-site upload are protected from pruning. When configured, off-site uploads are retried independently of the daily schedule and request SSE-S3 (AES256). Use an off-site bucket that supports it and restrict upload permissions to the backup prefix.

The worker reads database URLs from `.env.container`. Set `BACKUP_MYSQL_URL` and `BACKUP_MONGO_URL` for dedicated credentials if needed. Give the backup accounts dump privileges and use separately provisioned restore credentials for recovery. Keep the env file private.

```sh
docker compose -f docker-compose.yml -f docker-compose.app.yml up -d --build backup
docker compose -f docker-compose.yml -f docker-compose.app.yml run --rm --no-deps backup --manual
```

Verify a trusted archive against disposable databases before relying on it. The restore CLI requires the new SHA-256 manifest. Older archives need the previous restore procedure and separate receipt recovery. For recovery, stop all application writers and leave the destination databases running. Restore replaces existing data and can partially succeed if a store fails.

```sh
docker compose -f docker-compose.yml -f docker-compose.app.yml stop app backup
docker compose -f docker-compose.yml -f docker-compose.app.yml run --rm --no-deps --entrypoint /opt/backup/bin/python backup -m scripts.restore_db /archives/shared_living_YYYYMMDD_HHMMSS.zip --confirm-replace
docker compose -f docker-compose.yml -f docker-compose.app.yml up -d app backup
```

The owner API can list archives. Run manual dumps through the CLI. For host-only deployments, install compatible MySQL client and MongoDB Database Tools and run `python -m scripts.backup_db --manual` from `backend/`.

For a restore drill, provision two empty MySQL databases and two empty MongoDB databases whose names begin with `backup_drill_`, plus two empty LocalStack buckets beginning with `backup-drill-`. Set `BACKUP_DRILL_CONFIG` to JSON containing `source` and `target` objects with `BACKUP_MYSQL_URL`, `BACKUP_MONGO_URL`, `MONGO_DATABASE`, `S3_BUCKET`, `S3_ENDPOINT`, and LocalStack credentials `S3_ACCESS_KEY`/`S3_SECRET_KEY`. Put the dump/restore tools on PATH and run `python -m pytest -q tests/test_backup_restore_drill.py`. The drill seeds both database types, restores to the target, and checks row counts and receipt contents. It leaves the scratch data available for inspection.

## Onboarding and production operations

- Email recovery needs Redis. Set the SMTP host, sender and STARTTLS credentials in `.env`. In local development without SMTP, read the OTP in the API log. The profile endpoint provides a test hint for direct loopback requests only. The forgot-password response is identical for known and unknown accounts. Leave SMTP unset locally and set `APP_ENV=production` on a public deployment.
- To send recovery codes through Gmail, use `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, and `SMTP_USE_TLS=true`. Set `SMTP_USER` and `SMTP_FROM` to the sender address, and store a Google App Password for the sender in `SMTP_PASSWORD` in `backend/.env`. Google requires 2-Step Verification to create an [App Password](https://support.google.com/accounts/answer/185833). Users receive codes at the email address they have already verified in Shared Living.
- Share the invite from the web address roommates will actually use. A loopback link opens only on the same device. Configure the web host to serve the SPA for `/join/*`. Group owners can rotate the invite and decide whether users with the link join immediately or wait for approval.
- Use `/health/live` for container liveness and restart decisions. It checks only the API process. Use `/health/ready` for readiness and alerts, with `/health` and `/api/v1/health` as compatibility aliases. Readiness returns HTTP 503 if MySQL, Redis, S3 bucket access, the Alembic revision, or configured MongoDB fails. Checks run concurrently with a two-second deadline each and return status only. Readiness failures should not restart the container.
- Set `BACKUP_S3_BUCKET` plus optional `BACKUP_S3_ENDPOINT`, credentials and prefix to upload backups from the same CLI, PowerShell and shell wrappers. Use a dedicated private bucket or prefix and grant the backup identity upload, list and delete access only to that location. Local archives are retained if the upload fails.
- Use `deploy/crontab.example` for VPS jobs. Configure a long random `REMINDER_CRON_SECRET` and provide it through the curl config file. Telegram delivery is optional and requires a bot token and an operator-set `users.telegram_chat_id`. Bind only IDs that recipients have agreed to use. The bot must be able to message the recipient.
- AI quota is per account, resets at midnight in Vietnam and defaults to 30 turns. Redis supplies the shared count. The in-process fallback works during Redis outages and does not survive a restart.

## Live integration checks

Run these commands from `backend`. SMTP and Telegram send a real test message, so use destinations you control. The R2 check only writes and removes its own random object under `_healthcheck/`.

```powershell
..\.venv\Scripts\python.exe -m scripts.verify_integrations --smtp me@example.com
..\.venv\Scripts\python.exe -m scripts.verify_integrations --telegram 123456789
..\.venv\Scripts\python.exe -m scripts.verify_integrations --r2
..\.venv\Scripts\python.exe -m scripts.verify_integrations --all --smtp me@example.com --telegram 123456789
```

Configure Gmail with an App Password and TLS on port 587 (STARTTLS) or 465 (implicit TLS). Send `/start` to your Telegram bot before testing. For R2, set `BACKUP_S3_BUCKET`, `BACKUP_S3_ENDPOINT`, the backup S3 credentials and `S3_REGION=auto`.

From the repository root, run `.\scripts\start_mobile_tunnel.ps1` once the backend and frontend are running. Add the exact generated HTTPS origin to the backend `CORS_ORIGINS` array and restart the backend for WebSocket access. Set `VITE_ALLOWED_HOSTS` to a comma-separated list of extra frontend hostnames if needed. To test PWA installation, serve the production build on port 1420 with `npx.cmd vite preview` from the frontend directory. For local receipt storage over a tunnel, use the dedicated `start-public.ps1` signed receipt proxy.
