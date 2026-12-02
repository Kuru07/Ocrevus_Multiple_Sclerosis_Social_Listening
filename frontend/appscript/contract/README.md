# appscript/contract

**Purpose:** Contract layer, which defines "what is valid".

**Should contain:**
- `contract.json` (generated): fields, types, enums, required values, cross-references
- `prompts.contract.json` (generated): allowed placeholders and partials, required partials, token limit, who may edit
- `validator.gs`: checks config against the contract and lints `.md` prompts
- `formBuilder.gs`: builds forms and sheet tabs from the schema

**Rule:** never hand-edit the generated JSON. Run `tools/export_contract.py`; CI fails if the committed copy is stale.
