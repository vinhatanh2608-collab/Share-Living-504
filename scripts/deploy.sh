#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."

env_file=${ENV_FILE:-.env.production}
mode=${1:-deploy}
if [[ "$mode" != deploy && "$mode" != rollback ]] || (($# > 1)); then
  echo 'Usage: bash scripts/deploy.sh [deploy|rollback]' >&2
  exit 2
fi
[[ -r "$env_file" ]] || { echo 'Create the production environment file first.' >&2; exit 1; }
mkdir -p .deploy
exec 9>.deploy/lock
flock -n 9 || { echo 'Another deployment is running.' >&2; exit 1; }

compose=(docker compose --env-file "$env_file" -f docker-compose.prod.yml)
read_tag() {
  local tag
  tag=$(sed -n "$1p" .deploy/releases 2>/dev/null || true)
  [[ -z "$tag" || "$tag" =~ ^[0-9a-f]{40}$ ]] || return 1
  printf '%s' "$tag"
}
current=$(read_tag 1)
previous=$(read_tag 2)
domain=$("${compose[@]}" config --environment | sed -n 's/^APP_DOMAIN=//p')
[[ "$domain" =~ ^[a-z0-9-]+(\.[a-z0-9-]+)+$ ]] || { echo 'Invalid APP_DOMAIN.' >&2; exit 1; }

save_tags() {
  printf '%s\n%s\n' "$1" "$2" > .deploy/releases.tmp
  mv .deploy/releases.tmp .deploy/releases
}

activate() {
  RELEASE_TAG=$1 "${compose[@]}" up -d --no-build --no-deps --pull never api caddy backup
}

ready() {
  local attempt status
  for ((attempt=0; attempt<30; attempt++)); do
    if status=$(curl -fsS --noproxy '*' --max-time 4 --resolve "$domain:443:127.0.0.1" \
        -o /dev/null -w '%{http_code}' "https://$domain/health/ready" 2>/dev/null) && [[ "$status" == 200 ]]; then
      return 0
    fi
    sleep 2
  done
  return 1
}

if [[ "$mode" == rollback ]]; then
  [[ -n "$previous" ]] || { echo 'No previous release recorded.' >&2; exit 1; }
  if activate "$previous" && ready; then
    save_tags "$previous" "$current"
    echo "Rolled back to $previous"
    exit 0
  fi
  activate "$current" || true
  echo 'Previous release failed readiness. Check schema compatibility.' >&2
  exit 1
fi

[[ -z "$(git status --porcelain)" ]] || { echo 'Deploy from a clean Git checkout.' >&2; exit 1; }
git pull --ff-only
export RELEASE_TAG
RELEASE_TAG=$(git rev-parse HEAD)
[[ "$RELEASE_TAG" =~ ^[0-9a-f]{40}$ ]] || exit 1
if [[ "$RELEASE_TAG" == "$current" ]]; then
  ready || { echo 'The current release failed readiness.' >&2; exit 1; }
  echo "Already running $current"
  exit 0
fi

"${compose[@]}" config --quiet
"${compose[@]}" pull mysql mongo redis
"${compose[@]}" build --pull migrate caddy backup
"${compose[@]}" run --rm --no-deps migrate python -c 'from app.core.config import settings; settings()'
"${compose[@]}" up -d --wait --wait-timeout 180 mysql mongo redis

if "${compose[@]}" up --no-deps --no-build --pull never --force-recreate --exit-code-from migrate migrate \
    && activate "$RELEASE_TAG" && ready; then
  save_tags "$RELEASE_TAG" "$current"
  echo "Deployed $RELEASE_TAG"
  exit 0
fi

echo "Release $RELEASE_TAG failed." >&2
if [[ -n "$current" ]]; then
  if activate "$current" && ready; then
    echo "Restored image release $current" >&2
  else
    echo 'Previous images could not pass readiness. Inspect Alembic state and follow the recovery runbook.' >&2
  fi
else
  "${compose[@]}" stop api caddy backup || true
  echo 'No previous release to restore. Database volumes are preserved.' >&2
fi
exit 1
