#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

if [[ -f .env ]]; then
    set -a
    # shellcheck disable=SC1091
    source .env
    set +a
fi

S3_BUCKET="${S3_BUCKET:-gesis-surf-greek-dumps}"
S3_PREFIX="${S3_PREFIX:-}"
AWS_REGION="${AWS_REGION:-eu-central-1}"
S3_PREFIX="${S3_PREFIX%/}"
if [[ -n "$S3_PREFIX" ]]; then
    S3_PREFIX="$S3_PREFIX/"
fi

for command in aws find flock mktemp pgrep sort stat; do
    if ! command -v "$command" >/dev/null 2>&1; then
        echo "Required command not found: $command" >&2
        exit 1
    fi
done

exec 9>"${MAINTENANCE_LOCK_FILE:-/tmp/gesis-surf-dump-maintenance.lock}"
if ! flock -n 9; then
    echo "Another dump maintenance run is active; leaving files untouched." >&2
    exit 1
fi

if pgrep -af 'pg_dump|export-data-dump[.]sh|export-full-backup[.]sh|sync-dumps-to-s3[.]sh|aws s3 sync'; then
    echo "An export or S3 sync is active; leaving files untouched." >&2
    exit 1
fi

for directory in backups data-dumps; do
    if [[ ! -d "$directory" ]]; then
        echo "Required directory not found: $directory" >&2
        exit 1
    fi
done

# Reconcile any earlier upload that started before its export finished.
./scripts/sync-dumps-to-s3.sh

verify_s3_copy() {
    local file="$1" key="$2" local_bytes remote_bytes
    [[ -s "$file" ]] || return 1
    local_bytes="$(stat -c %s -- "$file")" || return 1
    remote_bytes="$(aws s3api head-object --bucket "$S3_BUCKET" --key "$key" \
        --region "$AWS_REGION" --query ContentLength --output text)" || return 1
    [[ "$local_bytes" == "$remote_bytes" ]] || return 1
    [[ "$(stat -c %s -- "$file")" == "$local_bytes" ]]
}

prune_directory() {
    local directory="$1" pattern="$2" s3_directory="$3" name file names_file
    local -a names=()
    local failures=0

    names_file="$(mktemp)"
    if ! find "$directory" -maxdepth 1 -type f -name "$pattern" \
        -printf '%f\n' | LC_ALL=C sort -r > "$names_file"; then
        rm -f -- "$names_file"
        return 1
    fi
    mapfile -t names < "$names_file"
    rm -f -- "$names_file"

    for name in "${names[@]:0:2}"; do
        if ! verify_s3_copy "$directory/$name" "${S3_PREFIX}${s3_directory}/$name"; then
            echo "Newest dump lacks a matching S3 copy; keeping all local files in $directory: $name" >&2
            return 1
        fi
    done

    for name in "${names[@]:2}"; do
        file="$directory/$name"
        if ! verify_s3_copy "$file" "${S3_PREFIX}${s3_directory}/$name"; then
            echo "Keeping local dump without a matching S3 copy: $file" >&2
            failures=1
            continue
        fi
        if [[ "${PRUNE_DRY_RUN:-0}" == 1 ]]; then
            echo "Would remove verified local dump: $file"
        elif rm -- "$file"; then
            echo "Removed verified local dump: $file"
        else
            failures=1
        fi
    done

    return "$failures"
}

prune_directory data-dumps 'gesis_surf_tables_*.dump' data-dumps
prune_directory backups 'full_db_*.dump' backups
