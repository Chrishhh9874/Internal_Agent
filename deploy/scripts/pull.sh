#!/bin/bash
# AfterInstall: log in to ECR with the instance role, pull the image named in image.env,
# make sure the database image is present, and remove app images no longer needed.
set -euo pipefail

source /opt/internal-agent/deploy/image.env          # sets IMAGE=<registry>/<repo>:<sha>
REGISTRY=$(echo "$IMAGE" | cut -d/ -f1)              # registry host, the part before the first "/"
REPO=${IMAGE%:*}                                     # <registry>/<repo>, without the tag
PGVECTOR_IMAGE=pgvector/pgvector:pg16                # keep in sync with start.sh

aws ecr get-login-password --region us-east-2 \
  | docker login --username AWS --password-stdin "$REGISTRY"
docker pull "$IMAGE"

# Pulled here rather than in start.sh, whose hook has a shorter timeout. Only when missing,
# so a deploy never upgrades the database by surprise.
docker image inspect "$PGVECTOR_IMAGE" > /dev/null 2>&1 || docker pull "$PGVECTOR_IMAGE"

# Keep the new image and the one the app runs now (start.sh swaps them next); remove the
# other app images so the disk does not fill up one deploy at a time.
RUNNING=$(docker container inspect -f '{{.Config.Image}}' internal-agent 2> /dev/null || true)
docker images "$REPO" --format '{{.Repository}}:{{.Tag}}' | while read -r old; do
  if [ "$old" != "$IMAGE" ] && [ "$old" != "$RUNNING" ]; then
    docker rmi "$old" || true                        # an image still in use is kept; that is fine
  fi
done
docker image prune -f > /dev/null                    # untagged layers left behind
