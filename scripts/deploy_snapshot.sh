#!/usr/bin/env bash
# Roll out the exact commit at HEAD. Refuse to eclipse another application release.
set -euo pipefail
cd "$(dirname "$0")/.."
prod="$(realpath "${1:?Provide the production Compose directory}")"
previous="${2:?Provide the expected live 12-character version}"
version=$(git rev-parse --short=12 HEAD)
[[ "$previous" =~ ^[0-9a-f]{12}$ && "$version" != "$previous" ]]
exec 9>"$prod/.git/refresh.lock"
flock -n 9
compose=(docker compose -f "$prod/docker-compose.prod.yml")
image=transparency-report-api-web
envfile="$prod/.env"
origin=http://127.0.0.1:18080
live_version() {
  curl --max-time 5 -fsS "$origin/version" | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])'
}
[[ "$(live_version)" == "$previous" ]] && grep -qxF "APP_VERSION=$previous" "$envfile" || {
  echo "Live release differs from expected $previous. Rebase the scheduled checkout first." >&2
  exit 1
}
old_image=$(docker inspect -f '{{.Image}}' "$("${compose[@]}" ps -q web)")
git archive --format=tar HEAD | docker build -t "$image:candidate" -
# Check the isolated image without production credentials or access to Redis.
docker run --rm --network none -e APP_VERSION="$version" "$image:candidate" python -c '
import os, sqlite3
from main import app
assert app
with sqlite3.connect("file:" + os.environ["DB_PATH"] + "?mode=ro", uri=True) as db:
    assert db.execute("pragma quick_check").fetchall() == [("ok",)]
    assert db.execute("select count(*) from brazil_eca_reports").fetchone()[0] >= 19
    assert db.execute("select count(*) from dsa_tdb_metrics").fetchone()[0] >= 61065'
[[ "$(live_version)" == "$previous" ]] && grep -qxF "APP_VERSION=$previous" "$envfile" || exit 1
docker tag "$old_image" "$image:previous"
recreate() {
  "${compose[@]}" up -d --no-deps --no-build --force-recreate web
}
rollback() {
  trap - EXIT
  echo "Rolling web back to $previous" >&2
  docker tag "$old_image" "$image:latest"
  sed -i "s/^APP_VERSION=$version$/APP_VERSION=$previous/" "$envfile"
  recreate
  exit 1
}
trap rollback EXIT
docker tag "$image:candidate" "$image:latest"
sed -i "s/^APP_VERSION=$previous$/APP_VERSION=$version/" "$envfile"
recreate
for attempt in {1..45}; do
  if curl -fsS --max-time 3 "$origin/readyz" >/dev/null 2>&1 &&
      [[ "$(live_version)" == "$version" ]] &&
      curl -fsS --max-time 5 "$origin/api/explore" -H 'Content-Type: application/json' \
        -d '{"table":"brazil_eca_reports","max_count":1}' | python3 -c 'import sys,json; assert json.load(sys.stdin)["rows"]'; then
    trap - EXIT
    echo "Ready: $version (previous $previous)"
    exit 0
  fi
  sleep 1
done
exit 1
