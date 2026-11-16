# Greek Production Recovery Runbook

This runbook covers the single-EC2 Docker Compose deployment. It contains no
secrets. Keep the production `.env`, credentials, and current AWS access rules
in a separate protected location. Record the exact deployed Git commit there.

## First Decision: Is The EBS Data Intact?

The PostgreSQL, Elasticsearch, and TLS certificate Docker volumes are stored on
the EC2 EBS filesystem. If that filesystem is intact after an instance or OS
failure, bring it back online and inspect the existing volumes and services.
Do **not** import an older S3 dump over an intact, newer database.

Check `docker compose -f docker-compose.deploy.yaml ps`, the database, Elasticsearch
indices, the HTTPS endpoint, and recent application/worker logs. Never use
`docker compose down -v` during recovery: it removes named data volumes.

## Backup Inventory

| Item | Current source or action | What it restores |
| --- | --- | --- |
| PostgreSQL | Daily `scripts/export-full-backup.sh` dump synced to `s3://gesis-surf-greek-dumps/backups/` | All PostgreSQL application tables, including users, hosts, selectors, study waves, domains, clicks, scrolls, and stored domain HTML |
| Analytics export | Twice-daily `scripts/export-data-dump.sh` in `s3://gesis-surf-greek-dumps/data-dumps/` | Selected study tables only; not a substitute for the full backup |
| Elasticsearch | Snapshot policy/repository **not yet documented or verified** | Historical social and LLM wavelet documents and any other indices selected for snapshots |
| PostgreSQL login roles | Record role creation/grants separately or take an encrypted globals backup | Analyst logins, `readonly` membership, connection limits, and grants; these are absent from the current `pg_dump --no-owner --no-privileges` |
| Production secrets | Protected off-server copy of `.env` and the AWS authentication method | Original `DJANGO_SECRET_KEY`, database credentials, domain, S3 settings, and access to S3 |
| EC2 configuration | Protected inventory of instance type, EBS volumes, Elastic IP, security group, UFW, IAM/SSH access, and cron jobs | Recreating the server around the application |
| TLS | Existing `certbot-certs` volume if intact; otherwise reissue and verify renewal | HTTPS certificate |

The `core_wave` PostgreSQL table holds study-wave metadata. Social and LLM
wavelet records are written directly to Elasticsearch, not to `core_wave`.
If the Elasticsearch data volume is lost, new records can be appended to fresh
indices, but historical records are lost unless an Elasticsearch snapshot or
another complete source is available. A PostgreSQL backup cannot recreate them.

## If The EBS Data Is Lost

1. Provision the replacement EC2/EBS environment, reattach the Elastic IP, and
   apply the recorded security group, UFW, IAM, SSH, and DNS settings.
2. Check out the Git commit compatible with the backup. Install Docker and
   restore the protected production `.env` with restrictive file permissions.
3. Start only the database, Redis, and Elasticsearch services. Keep `app` and
   Celery stopped while restoring. `scripts/run.sh` runs Django migrations on
   startup, so starting the app against a new empty database first can create
   tables that conflict with `pg_restore`.
4. Download the chosen `full_db_*.dump` from S3, inspect it with
   `pg_restore --list`, and restore it into the **empty** PostgreSQL database
   with `--exit-on-error --single-transaction --no-owner --no-privileges`.
   Restore as the application database owner or explicitly fix ownership and
   grants before starting the app. Record the backup timestamp and row counts.
5. If Elasticsearch snapshots exist, restore the appropriate snapshot before
   starting Django. Django migration hooks create monthly indices; an empty
   index with the same name can complicate snapshot restore. Check index names
   and snapshot compatibility first. If no snapshot exists, document the
   historical wavelet data gap before accepting new traffic.
6. Recreate PostgreSQL analyst roles and grants. Restore TLS certificates from
   an intact volume or reissue them. Start `app`, both Celery workers, Logstash,
   and proxy. Do not run `seed_selector_configs --force` over the restored
   Greek selector records without a deliberate comparison.
7. Verify HTTPS, authenticated API reads/writes, PostgreSQL table counts,
   Elasticsearch index counts, Celery queues, backup jobs, certificate renewal,
   and the exact analyst IP restrictions. Only then reopen normal access.

### Known Analyst Role Setup On A Fresh Database

The previously inspected production database had a `readonly` NOLOGIN role and
the analyst login `maximilian`, which was a member of `readonly`. The analyst
login had a five-connection limit, a 60-second statement timeout, a 5-second
lock timeout, and a 60-second idle-in-transaction timeout. Confirm the current
role inventory before an incident; additional users may have been added since
that inspection.

After restoring a full dump into a fresh database as `gesis_user`, connect to
PostgreSQL as an administrator and, only if these roles do not already exist,
run:

```sql
CREATE ROLE readonly NOLOGIN;
GRANT CONNECT ON DATABASE gesis_surf TO readonly;
GRANT USAGE ON SCHEMA public TO readonly;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO readonly;
ALTER DEFAULT PRIVILEGES FOR ROLE gesis_user IN SCHEMA public
  GRANT SELECT ON TABLES TO readonly;

CREATE ROLE maximilian LOGIN;
GRANT readonly TO maximilian;
ALTER ROLE maximilian CONNECTION LIMIT 5;
ALTER ROLE maximilian SET statement_timeout = '60s';
ALTER ROLE maximilian SET lock_timeout = '5s';
ALTER ROLE maximilian SET idle_in_transaction_session_timeout = '60s';
```

Then use psql's interactive `\password maximilian` command to set a new strong
password and deliver it through the approved secret channel. Do not put the
password in this file or in shell history. Check `\du` and the table grants
before allowing the analyst to reconnect.

The database-only local rehearsal is recorded in
`Temporary Items/local-backup-restore-rehearsal.md`; it restored a full dump
and a separate analytics dump. It did not test whole-application startup or
Elasticsearch snapshot restore.

## Automation To Add

- Keep the existing PostgreSQL export and S3 sync schedules; alert when a job
  fails or the newest S3 object becomes too old. Periodically test a restore.
- Configure Elasticsearch's supported snapshot/restore mechanism with a
  dedicated, private S3 repository and scheduled snapshots. Test a restore to
  a separate cluster. Do not copy the live Elasticsearch data directory or
  individually expire objects inside its snapshot repository.
- Consider scheduled EBS snapshots for faster whole-volume recovery. Treat
  them as an additional recovery path, not a replacement for the tested
  PostgreSQL dump and Elasticsearch snapshot procedures.
- Keep a recovery script outside the failed EC2 instance (for example, in
  Git). It should identify the target, show the selected backup and timestamp,
  refuse a nonempty target unless explicitly authorized, verify the archive,
  stop on errors, and run post-restore health checks. Do not automate an
  unconditional restore on every crash; an intact EBS volume may contain data
  newer than the latest backup.

## Protected Configuration Checklist

Keep the following outside Git and outside the EC2 root volume: the original
production `.env` (especially `DJANGO_SECRET_KEY`), the S3 access mechanism,
analyst role inventory and secret delivery procedure, current security group
and UFW source IPs for ports 22/15432/9200, Elastic IP and DNS records,
Ubuntu crontab (including Certbot renewal), and the exact deployed Git commit.
Do not put passwords, access keys, API tokens, or raw participant data in this
runbook.
