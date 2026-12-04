---
applyTo: ".github/workflows/**, scripts/**, docker-compose*.yaml, Dockerfile, docker/**"
---

# Deployment review

When deployment-related files change, examine the changed code and relevant
callers for concrete risks, including:

- Untrusted pull request code reaching a self-hosted runner, changes to runner
  selection, workflow permissions, secrets, or protected environment approval.
- Deployment of an unreviewed, stale, or different commit from the one tested
  and approved, including race conditions and failure handling.
- Changes that select, replace, expose, or remove PostgreSQL or Elasticsearch
  data, or that make backup, migration, or recovery assumptions unsafe.
- Service startup order, concurrent migrations, collection interruptions, and
  readiness checks that can report success when the API or worker is unhealthy.
- Reversible worker-consumption pauses, recovery on abort before shutdown, and
  missing broker replies being mistaken for idle workers.
- Deployment regression tests running in hosted CI and being required for the
  exact approved commit before the self-hosted deployment job can start.

Report actionable findings with the affected lines and explain the impact.
Do not treat an absence of findings as proof that a deployment is safe.
