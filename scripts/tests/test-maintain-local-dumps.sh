#!/usr/bin/env bash
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
test_root="$(mktemp -d "$repo/.maintenance-test.XXXXXX")"
case "$(realpath "$test_root")" in
    "$repo"/.maintenance-test.*) ;;
    *) echo "Unexpected test directory: $test_root" >&2; exit 1 ;;
esac
trap 'rm -rf -- "$test_root"' EXIT

mkdir -p "$test_root/bin" "$test_root/scripts" "$test_root/backups" "$test_root/data-dumps"
cp "$repo"/scripts/tests/fixtures/* "$test_root/bin/"
cp "$repo/scripts/maintain-local-dumps.sh" "$repo/scripts/sync-dumps-to-s3.sh" "$test_root/scripts/"
chmod +x "$test_root/bin"/* "$test_root/scripts"/*
export PATH="$test_root/bin:$PATH" FAKE_S3="$test_root/s3"
export S3_BUCKET=test-bucket S3_PREFIX= AWS_REGION=eu-central-1
export MAINTENANCE_LOCK_FILE="$test_root/maintenance.lock"
cd "$test_root"

for day in 01 02 03 04; do
    printf 'backup %s\n' "$day" > "backups/full_db_202612${day}_023001.dump"
    printf 'analytics %s\n' "$day" > "data-dumps/gesis_surf_tables_202612${day}_000001.dump"
done

TEST_BUSY=1 ./scripts/maintain-local-dumps.sh >/dev/null 2>&1 && exit 1
[[ ! -d "$FAKE_S3" ]]

TEST_SYNC_FAIL=1 ./scripts/maintain-local-dumps.sh >/dev/null 2>&1 && exit 1
[[ "$(find backups -name '*.dump' | wc -l)" -eq 4 ]]

TEST_MISMATCH_KEY=data-dumps/gesis_surf_tables_20261204_000001.dump \
    ./scripts/maintain-local-dumps.sh >/dev/null 2>&1 && exit 1
[[ "$(find backups -name '*.dump' | wc -l)" -eq 4 ]]
[[ "$(find data-dumps -name '*.dump' | wc -l)" -eq 4 ]]

PRUNE_DRY_RUN=1 ./scripts/maintain-local-dumps.sh >/dev/null
[[ "$(find backups -name '*.dump' | wc -l)" -eq 4 ]]
[[ "$(find data-dumps -name '*.dump' | wc -l)" -eq 4 ]]

./scripts/maintain-local-dumps.sh >/dev/null
[[ "$(find backups -name '*.dump' | wc -l)" -eq 2 ]]
[[ "$(find data-dumps -name '*.dump' | wc -l)" -eq 2 ]]
[[ -f backups/full_db_20261204_023001.dump ]]
[[ -f data-dumps/gesis_surf_tables_20261204_000001.dump ]]
[[ ! -f backups/full_db_20261201_023001.dump ]]

echo 'Maintenance script tests passed.'
