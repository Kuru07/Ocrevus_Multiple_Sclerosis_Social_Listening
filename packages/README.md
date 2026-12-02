# packages

**Purpose:** All Python code, split into three packages so dependencies stay one-directional.

| Package | Role |
|---|---|
| `ports/` | Interfaces only, zero dependencies |
| `core/` | Orchestrator, stages and built-in default implementations |
| `adapters/` | Vendor integrations (Sprinklr, Gemini, Sheets, GCS, and so on) |

**Dependency rule (enforced by import-linter in CI):** `ports <- core` and `ports <- adapters`. `core` and `adapters` never import each other.
