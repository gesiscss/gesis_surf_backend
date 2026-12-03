#!/usr/bin/env bash
set -euo pipefail

target="${1:?Missing target commit}"
checkout="${2:?Missing staging checkout}"
base_url="${3:?Missing deployment URL}"
project="${4:?Missing Compose project}"

fail() {
  echo "Deployment stopped: $*" >&2
  exit 1
}

trap 'echo "Deployment failed; inspect the server before retrying. No database rollback was attempted." >&2' ERR

[[ "$target" =~ ^[0-9a-f]{40}$ ]] || fail "invalid target commit"
[[ "$project" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || fail "invalid Compose project"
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

compose=(docker compose --project-name "$project" --project-directory "$checkout" --env-file "$checkout/.env")
compose_file="$checkout/docker-compose.deploy.yaml"

container_for() {
  local container
  container="$("${compose[@]}" -f "$compose_file" ps --all -q "$1")"
  [[ -n "$container" && "$container" != *$'\n'* ]] ||
    fail "expected exactly one container for $1"
  printf '%s\n' "$container"
}

for service in db elasticsearch app celery_worker_1 flower proxy; do
  container="$(container_for "$service")"
  [[ "$(docker inspect --format '{{ index .Config.Labels "com.docker.compose.project" }}' "$container")" = "$project" ]] ||
    fail "$service is not part of the selected Compose project"
done

db_volume="$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}' "$(container_for db)")"
es_volume="$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/usr/share/elasticsearch/data"}}{{.Name}}{{end}}{{end}}' "$(container_for elasticsearch)")"
[[ -n "$db_volume" && -n "$es_volume" ]] || fail "could not identify live database volumes"

echo "Deploying commit $target"
for service in app celery_worker_1 flower proxy; do
  echo "$service previous image: $(docker inspect --format '{{.Image}}' "$(container_for "$service")")"
done

git diff --quiet HEAD "$target" -- docker/certbot logstash ||
  fail "infrastructure files changed; a separate rollout is required"

preflight_dir="$(mktemp -d)"
paused_containers=()
shutdown_started=false
cleanup() {
  local status=$?
  trap - EXIT INT TERM
  if [[ "$shutdown_started" = false ]]; then
    for container in "${paused_containers[@]}"; do
      if ! docker exec -i "$container" python - resume < "$checkout/scripts/drain_celery.py"; then
        echo "Could not restore $container worker consumption; manual recovery is required." >&2
        status=1
      fi
    done
  fi
  rm -f -- "$preflight_dir/current.json" "$preflight_dir/candidate.json" || status=1
  rmdir -- "$preflight_dir" || status=1
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
"${compose[@]}" -f "$compose_file" config --format json > "$preflight_dir/current.json"
git show "$target:docker-compose.deploy.yaml" |
  "${compose[@]}" -f - config --format json > "$preflight_dir/candidate.json"

python3 -c '
import json, sys
from urllib.parse import urlsplit

current_path, candidate_path, expected_db, expected_es, base_url = sys.argv[1:]
with open(current_path, encoding="utf-8") as source:
    current = json.load(source)
with open(candidate_path, encoding="utf-8") as source:
    config = json.load(source)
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
url = urlsplit(base_url)
domain = config["services"]["proxy"].get("environment", {}).get("DOMAIN")
if (url.scheme != "https" or not domain or url.hostname != domain.lower()
        or url.username is not None or url.password is not None
        or url.path not in ("", "/") or url.query or url.fragment):
    raise SystemExit("deployment URL must be an HTTPS origin matching proxy DOMAIN")
https_ports = {
    int(port["published"])
    for port in config["services"]["proxy"].get("ports", [])
    if str(port.get("target")) == "443" and port.get("published") is not None
    and port.get("protocol", "tcp") == "tcp"
}
try:
    probe_port = 443 if url.port is None else url.port
except ValueError:
    raise SystemExit("deployment URL has an invalid HTTPS port") from None
if len(https_ports) != 1 or probe_port not in https_ports:
    raise SystemExit("deployment URL port must match the proxy HTTPS published port")
for port in config["services"]["flower"].get("ports", []):
    if str(port.get("target")) == "5555" and port.get("published") is not None:
        if port.get("host_ip") not in ("127.0.0.1", "::1"):
            raise SystemExit("Flower port must be published on loopback only")
managed = {"app", "celery_worker_1", "flower", "proxy"}
for entry in (current, config):
    entry["services"] = {
        name: service for name, service in entry["services"].items()
        if name not in managed
    }
if current != config:
    raise SystemExit("infrastructure configuration changed; a separate rollout is required")
' "$preflight_dir/current.json" "$preflight_dir/candidate.json" "$db_volume" "$es_volume" "$base_url"

git merge --ff-only "$target"
compose+=(-f "$compose_file")

echo "Building staging images."
"${compose[@]}" build app celery_worker_1 flower proxy

latest="$(git ls-remote origin refs/heads/main | awk '{print $1}')"
[[ "$latest" = "$target" ]] || fail "main changed during the build"

echo "Pausing worker consumption before draining outstanding work."
for service in app celery_worker_1 flower; do
  container="$(container_for "$service")"
  paused_containers+=("$container")
  docker exec -i "$container" python - pause < "$checkout/scripts/drain_celery.py" ||
    fail "$service worker pause failed; containers were not stopped"
done
for container in "${paused_containers[@]}"; do
  docker exec -i "$container" python - wait < "$checkout/scripts/drain_celery.py" ||
    fail "$container worker drain failed; containers were not stopped"
done

latest="$(git ls-remote origin refs/heads/main | awk '{print $1}')"
[[ "$latest" = "$target" ]] || fail "main changed while workers drained"
echo "Stopping application services for migrations; staging will be unavailable."
shutdown_started=true
"${compose[@]}" stop app celery_worker_1 flower

wait_for_socket() {
  local container="$1"
  local port="$2"
  for _ in {1..120}; do
    if docker exec "$container" python -c \
      'import socket, sys; socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=1).close()' "$port" \
      >/dev/null 2>&1; then
      return
    fi
    sleep 3
  done
  fail "$container did not become ready on port $port"
}

for service in app celery_worker_1 flower; do
  "${compose[@]}" up -d --no-deps --force-recreate "$service"
  container="$(container_for "$service")"
  wait_for_socket "$container" 9000
  if [[ "$service" = app ]]; then
    "${compose[@]}" up -d --no-deps --force-recreate proxy
  elif [[ "$service" = flower ]]; then
    wait_for_socket "$container" 5555
  fi
done

worker_container="$(container_for celery_worker_1)"
worker_node="$(docker exec "$worker_container" python -c \
  'from celery.utils.nodenames import default_nodename; print(default_nodename(None))')"
[[ -n "$worker_node" ]] || fail "could not identify the dedicated Celery worker"
worker_ready=false
for _ in {1..20}; do
  if docker exec "$worker_container" celery -A app inspect ping \
      --destination "$worker_node" --timeout=5 --json | python3 -c '
import json, sys

try:
    replies = json.load(sys.stdin)
except ValueError:
    raise SystemExit("invalid Celery readiness response")
if not isinstance(replies, dict) or replies.get(sys.argv[1]) != {"ok": "pong"}:
    raise SystemExit("dedicated Celery worker did not answer")
' "$worker_node"; then
    worker_ready=true
    break
  fi
  sleep 3
done
[[ "$worker_ready" = true ]] || fail "dedicated Celery worker did not answer the readiness check"

for _ in {1..40}; do
  if python3 -c '
import json, sys, urllib.error, urllib.request

try:
    urllib.request.urlopen(sys.argv[1].rstrip("/") + "/api/user/me/", timeout=10)
except urllib.error.HTTPError as error:
    if error.code == 401 and error.headers.get_content_type() == "application/json":
        data = json.load(error)
        if data.get("detail") == "Authentication credentials were not provided.":
            raise SystemExit(0)
except urllib.error.URLError:
    pass
raise SystemExit(1)
' "$base_url"; then
    echo "Deployment API responded as expected, Flower is listening, and the dedicated Celery worker answered."
    exit 0
  fi
  sleep 3
done
fail "public staging API did not return the expected unauthenticated response"
