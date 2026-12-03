#!/usr/bin/env bash
set -euo pipefail

target="${1:?Missing target commit}"
checkout="${2:?Missing staging checkout}"

fail() {
  echo "Deployment stopped: $*" >&2
  exit 1
}

trap 'echo "Deployment failed; inspect the server before retrying. No database rollback was attempted." >&2' ERR

[[ "$target" =~ ^[0-9a-f]{40}$ ]] || fail "invalid target commit"
[[ "$checkout" = /* && -d "$checkout/.git" && -f "$checkout/.env" ]] ||
  fail "checkout or existing .env is missing"

cd "$checkout"
exec 9>.git/staging-deploy.lock
flock -n 9 || fail "another deployment is running"

[[ "$(git branch --show-current)" = main ]] || fail "checkout is not on main"
[[ -z "$(git status --porcelain --untracked-files=normal)" ]] ||
  fail "checkout contains local changes"
[[ "$(git rev-parse FETCH_HEAD)" = "$target" ]] || fail "fetched commit changed"
git merge-base --is-ancestor HEAD "$target" ||
  fail "checkout cannot be fast-forwarded to the target"

for container in db_GESIS elasticsearch_GESIS api_GESIS celery_GESIS_worker_1 flower_GESIS proxy_GESIS; do
  [[ "$(docker inspect --format '{{ index .Config.Labels "com.docker.compose.project" }}' "$container")" = gesis_surf_backend ]] ||
    fail "$container is not part of the staging Compose project"
done

db_volume="$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}' db_GESIS)"
es_volume="$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/usr/share/elasticsearch/data"}}{{.Name}}{{end}}{{end}}' elasticsearch_GESIS)"
[[ -n "$db_volume" && -n "$es_volume" ]] || fail "could not identify live database volumes"

echo "Deploying commit $target"
for container in api_GESIS celery_GESIS_worker_1 flower_GESIS; do
  echo "$container previous image: $(docker inspect --format '{{.Image}}' "$container")"
done

git merge --ff-only "$target"
compose=(docker compose --project-name gesis_surf_backend --env-file "$checkout/.env" -f "$checkout/docker-compose.deploy.yaml")

"${compose[@]}" config --format json | python3 -c '
import json, sys

config = json.load(sys.stdin)
expected_db, expected_es = sys.argv[1:]
volumes = config["volumes"]
checks = [
    ("db", "/var/lib/postgresql/data", expected_db),
    ("elasticsearch", "/usr/share/elasticsearch/data", expected_es),
]
for service, target, expected in checks:
    mounts = [
        mount for mount in config["services"][service].get("volumes", [])
        if mount.get("target") == target and mount.get("type") == "volume"
    ]
    if len(mounts) != 1 or volumes[mounts[0]["source"]]["name"] != expected:
        raise SystemExit(f"{service}: configured volume does not match the live volume")
if volumes["postgres-data"].get("external") is not True:
    raise SystemExit("PostgreSQL volume must be configured as external")
' "$db_volume" "$es_volume"

echo "Building staging images."
"${compose[@]}" build app celery_worker_1 flower

latest="$(git ls-remote origin refs/heads/main | awk '{print $1}')"
[[ "$latest" = "$target" ]] || fail "main changed during the build"

echo "Stopping application services for migrations; staging will be unavailable."
"${compose[@]}" stop app celery_worker_1 flower

wait_for_socket() {
  local container="$1"
  for _ in {1..120}; do
    if docker exec "$container" python -c \
      'import socket; socket.create_connection(("127.0.0.1", 9000), timeout=1).close()' \
      >/dev/null 2>&1; then
      return
    fi
    sleep 3
  done
  fail "$container did not become ready"
}

for entry in 'app:api_GESIS' 'celery_worker_1:celery_GESIS_worker_1' 'flower:flower_GESIS'; do
  service="${entry%%:*}"
  container="${entry#*:}"
  "${compose[@]}" up -d --no-deps "$service"
  wait_for_socket "$container"
  if [[ "$service" = app ]]; then
    "${compose[@]}" restart proxy
  fi
done

worker_ready=false
for _ in {1..20}; do
  if docker exec api_GESIS celery -A app inspect ping --timeout=5 >/dev/null 2>&1; then
    worker_ready=true
    break
  fi
  sleep 3
done
[[ "$worker_ready" = true ]] || fail "no Celery worker answered the readiness check"

for _ in {1..40}; do
  if python3 -c '
import json, urllib.error, urllib.request

try:
    urllib.request.urlopen("https://staging.surfcollect.gesis.org/api/user/me/", timeout=10)
except urllib.error.HTTPError as error:
    if error.code == 401 and error.headers.get_content_type() == "application/json":
        data = json.load(error)
        if data.get("detail") == "Authentication credentials were not provided.":
            raise SystemExit(0)
except urllib.error.URLError:
    pass
raise SystemExit(1)
'; then
    echo "Staging API responded as expected and a Celery worker answered."
    exit 0
  fi
  sleep 3
done
fail "public staging API did not return the expected unauthenticated response"
