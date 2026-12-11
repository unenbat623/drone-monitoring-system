#!/bin/sh
set -eu
image=${1:-observation-host:0.7.0-rc.1}
docker run --rm --network none --read-only --cap-drop all --security-opt no-new-privileges \
  --tmpfs /tmp:rw,noexec,nosuid,size=64m --entrypoint python "$image" \
  -m observation.production.acceptance --ui /app/dashboard/out
