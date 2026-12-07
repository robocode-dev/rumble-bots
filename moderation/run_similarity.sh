#!/usr/bin/env bash
set -euo pipefail

jar="$RUNNER_TEMP/jplag.jar"
curl --fail --silent --show-error --location --max-time 60 \
  https://github.com/jplag/JPlag/releases/download/v6.3.0/jplag-6.3.0-jar-with-dependencies.jar \
  --output "$jar"
echo "5f2c21e8b88ed77134effcb3a5a3ab13d188f6a3e16d401387f7479e92db9aa2  $jar" | sha256sum --check
python moderation/report_similarity.py --base "$1" --head "$2" --jar "$jar"
