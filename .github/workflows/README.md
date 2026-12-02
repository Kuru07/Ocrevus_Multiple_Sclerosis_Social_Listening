# .github/workflows

**Purpose:** GitHub Actions workflows that schedule and guard the pipeline.

| File | Trigger | Purpose |
|---|---|---|
| `run-pipeline.yml` | schedule + `workflow_dispatch` (pipeline_id, version, mode) | Regular and on-demand runs |
| `backfill.yml` | manual | Date-range loads via the provider Batch API |
| `gold-eval.yml` | PR touching a pack | Score against the gold set, fail below targets |
| `monthly-audit.yml` | monthly | Re-tag 50 random posts, audit 5% of auto-noise, queue confidence < 0.6 |
| `ci.yml` | every PR | Lint, tests, import-linter, contract-sync check |

**Notes:** schedules live in each pack's `pipeline.yaml`; a generated matrix reads all packs. Secrets come from GitHub secrets or the secrets provider, never from files.
