# tools

**Purpose:** Developer scripts that support the repo but are not part of the running pipeline.

**Should contain:**
- `export_contract.py`: generates `frontend/appscript/contract/` files from the core config schema (never hand-edit the output)
- `new_pack.py`: scaffolds a new pack under `packs/` from `packs/_template/`

**Rules:** scripts here may import `core`, but nothing in `packages/` imports from `tools/`.
