#!/bin/bash
# Upload the sample dataset to the raw-documents bucket.
#   scripts/upload_dataset.sh <bucket>
# Needs AWS credentials on this machine (aws login) and, for the GitLab
# pages, a prior run of scripts/fetch_gitlab_pages.py.
set -euo pipefail

BUCKET="${1:?usage: scripts/upload_dataset.sh <bucket>}"
REGION="${AWS_REGION:-us-east-2}"
cd "$(dirname "$0")/.."

# One manifest at the bucket root covers both sources.
MERGED=$(mktemp)
trap 'rm -f "$MERGED"' EXIT
python3 - "$MERGED" <<'PY'
import json, sys
from pathlib import Path
merged = json.loads(Path("data/sample/manifest.json").read_text())
gitlab = Path("data/gitlab/manifest.json")
if gitlab.exists():
    merged.update(json.loads(gitlab.read_text()))
else:
    print("note: data/gitlab/manifest.json not found, uploading the company documents only")
Path(sys.argv[1]).write_text(json.dumps(merged, indent=2) + "\n")
print(f"manifest entries: {len(merged)}")
PY

aws s3 sync data/sample/ "s3://$BUCKET/" --exclude manifest.json --region "$REGION"
if [ -d data/gitlab ]; then
  aws s3 sync data/gitlab/ "s3://$BUCKET/gitlab-handbook/" --exclude manifest.json --region "$REGION"
fi
aws s3 cp "$MERGED" "s3://$BUCKET/manifest.json" --region "$REGION"
echo "uploaded to s3://$BUCKET"
