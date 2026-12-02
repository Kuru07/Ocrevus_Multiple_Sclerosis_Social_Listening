# socialpipe

Automated, config-driven pipeline that classifies US X/Twitter posts about Multiple Sclerosis and Ocrevus (Sprinklr in, tagged output out).

Full design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Top-level layout

| Folder / file | What it is |
|---|---|
| `packages/` | All Python code: `ports` (interfaces), `core` (engine), `adapters` (vendor integrations) |
| `packs/` | Business-facing configuration, one pack per pipeline (no code) |
| `frontend/appscript/` | Google Apps Script editor UI (contract, guard, publisher) |
| `.github/workflows/` | GitHub Actions: scheduled runs, backfill, evaluation, audits, CI |
| `tests/` | Contract, unit and end-to-end tests |
| `tools/` | Developer scripts (contract export, pack scaffolding) |
| `docs/` | Documentation |
| `pyproject.toml` | Workspace root and tooling config |

## Dependency rules
- `core` never imports `adapters`; `adapters` import only `ports`.
- `packs` are read by core at runtime, never imported.
- Apps Script talks to the backend only through `contract.json` and workflow dispatch.
