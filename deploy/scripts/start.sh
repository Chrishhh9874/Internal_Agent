#!/bin/bash
# ApplicationStart: make sure the database and the daily ingest timer are in place,
# then replace the running app container with one from the new image.
# ApplicationStop is not used, so this script removes the old container itself.
set -euo pipefail

source /opt/internal-agent/deploy/image.env

ENV_FILE=/opt/internal-agent/app.env       # created by hand on the host (docs/aws-setup.md §12), mode 600
NETWORK=internal-agent-net
PGVECTOR_IMAGE=pgvector/pgvector:pg16      # keep in sync with pull.sh

if [ ! -f "$ENV_FILE" ]; then
  echo "$ENV_FILE is missing: create it before deploying (docs/aws-setup.md §12)" >&2
  exit 1
fi

# One user-defined network, so the app and the ingest job reach the database by the name "pgvector".
docker network inspect "$NETWORK" > /dev/null 2>&1 || docker network create "$NETWORK"

# The database outlives deploys: create it once, start it if it is stopped, otherwise leave it alone.
# No -p: only containers on the network can reach it. Its data lives in the pgdata volume.
if ! docker container inspect pgvector > /dev/null 2>&1; then
  docker run -d \
    --name pgvector \
    --restart unless-stopped \
    --network "$NETWORK" \
    --env-file "$ENV_FILE" \
    -v pgdata:/var/lib/postgresql/data \
    "$PGVECTOR_IMAGE"
elif [ "$(docker container inspect -f '{{.State.Running}}' pgvector)" != "true" ]; then
  docker start pgvector
fi

# Install or refresh the daily ingest timer from this bundle, so the host's units match the repo.
cp /opt/internal-agent/deploy/systemd/internal-agent-ingest.service \
   /opt/internal-agent/deploy/systemd/internal-agent-ingest.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now internal-agent-ingest.timer

docker rm -f internal-agent || true                  # no old container on the first deploy
docker run -d \
  --name internal-agent \
  --restart unless-stopped \
  --network "$NETWORK" \
  --env-file "$ENV_FILE" \
  -p 80:8000 \
  "$IMAGE"
# Host port 80 is open to My IP in the security group; uvicorn listens on 8000 inside.
