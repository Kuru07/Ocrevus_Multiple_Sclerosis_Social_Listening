# tests

**Purpose:** All automated tests, run by `ci.yml` on every PR.

**Subfolders:**
- `contract/`: one suite per port, which every adapter must pass
- `unit/`: fast tests for individual functions and classes
- `e2e/`: full pipeline runs with a CSV source, CSV sink and a fake LLM
