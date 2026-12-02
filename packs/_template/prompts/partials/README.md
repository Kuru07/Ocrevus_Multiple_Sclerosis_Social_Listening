# prompts/partials

**Purpose:** Reusable prompt sections included by `classify.md` and `escalate.md` via `{% include %}`.

**Should contain:**
- `role.md`: who the model is; judge visible text only
- `rules.md`: MS vs non-MS, drug mentions, independence of tags
- `boundaries.md`: topic boundary rules
- `examples.md`: few-shot examples

**Rule:** a partial named as required in `prompts.contract.json` (`role`, `rules`) must exist.
