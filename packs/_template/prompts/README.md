# prompts

**Purpose:** Prompts as Markdown, with a small front-matter block (`id`, `version`, `inputs`) and `{{ }}` placeholders.

**Should contain:**
- `classify.md`: main prompt, composed from partials
- `escalate.md`: optional low-confidence rerun on a larger model
- `partials/`: reusable sections

**Rules:** analysts edit the wording; placeholders must be on the allowed list in `prompts.contract.json`. Topic, speaker and sentiment lists and the output schema are generated from `taxonomy.yaml`, not typed here. Entity Bucket is computed in code, never by the prompt.
