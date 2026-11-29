#!/usr/bin/env bash
# Runs ON the EC2 server (GitHub Actions calls it over SSH).
# Deploys a build zip that was just downloaded from S3:
#   1. unzips it into /opt/snapresize/releases/<version>
#   2. points /opt/snapresize/current at it
#   3. rebuilds and restarts the containers (the database and images are kept)
#   4. waits until the new version answers on /health
set -euo pipefail

ZIP="${1:?usage: deploy.sh <build.zip>}"
BASE=/opt/snapresize

VERSION="$(unzip -p "$ZIP" app/VERSION | tr -d '[:space:]')"
if [[ ! "$VERSION" =~ ^v[0-9]+(\.[0-9]+)*$ ]]; then
  echo "ERROR: unexpected version '$VERSION' in the build" >&2
  exit 1
fi
RELEASE="$BASE/releases/$VERSION"
echo "==> Deploying $VERSION"

sudo mkdir -p "$BASE/releases"
sudo chown -R "$(id -u):$(id -g)" "$BASE"
rm -rf "$RELEASE"
mkdir -p "$RELEASE"
unzip -q -o "$ZIP" -d "$RELEASE"

# Database password: generated once on the first deploy, then reused (never stored in GitHub)
if [ ! -f "$BASE/.env" ]; then
  echo "DB_PASSWORD=$(openssl rand -hex 16)" > "$BASE/.env"
  chmod 600 "$BASE/.env"
  echo "==> Created a database password in $BASE/.env"
fi

ln -sfn "$RELEASE" "$BASE/current"
cd "$BASE/current"

COMPOSE=(sudo docker compose --env-file "$BASE/.env" -f docker-compose.prod.yml)
"${COMPOSE[@]}" up -d --build --remove-orphans

echo "==> Waiting for $VERSION to answer on http://localhost/health"
for _ in $(seq 1 40); do
  if curl -fsS http://localhost/health 2>/dev/null | grep -q "\"$VERSION\""; then
    echo "==> $VERSION is live"
    # Housekeeping: keep the 5 newest releases and remove unused Docker images
    ls -1dt "$BASE"/releases/*/ | tail -n +6 | xargs -r rm -rf
    sudo docker image prune -f >/dev/null
    exit 0
  fi
  sleep 3
done

echo "ERROR: $VERSION did not become healthy. Recent logs:" >&2
"${COMPOSE[@]}" ps
"${COMPOSE[@]}" logs --tail 40
exit 1
