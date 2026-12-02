# socialpipe_core/config

**Purpose:** Defines what a valid pack looks like and loads it.

**Should contain:**
- `schema.py`: typed schema for every pack file (pipeline, fieldmap, taxonomy, dictionary, routing, qa, prompts)
- `loader.py`: reads a pack, validates it and computes `pack_version` (hash of the pack files)
- `contract_export.py`: turns the schema into `contract.json` and `prompts.contract.json` for Apps Script

**Rule:** the schema is the single source of truth; the Apps Script contract is generated from it.
