# socialpipe_core

**Purpose:** Orchestration and default behaviour of the pipeline.

| Item | Should contain |
|---|---|
| `orchestrator.py` | Stage runner, batching, retry (missing ids only), resume |
| `registry.py` | Name -> adapter lookup |
| `bootstrap.py` | Builds a full pipeline from a pack's config |
| `cli.py` | Commands: `run`, `dry-run`, `validate-config`, `eval` |
| `config/` | Config schema, loader, contract export |
| `stages/` | One module per pipeline stage |
| `builtin/` | Default implementations of ports that need no vendor |

**Rule:** business logic that varies per pipeline belongs in a pack, not here.
