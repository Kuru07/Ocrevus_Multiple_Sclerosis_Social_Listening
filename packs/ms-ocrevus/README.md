# packs/ms-ocrevus

**Purpose:** All configuration for the MS and Ocrevus pipeline. Editable by business users without touching core code.

| File / folder | What it holds |
|---|---|
| `pipeline.yaml` | Wiring: adapter per port, schedule, batch size, model name and secret reference |
| `fieldmap.yaml` | Sprinklr columns <-> internal fields, and output columns |
| `taxonomy.yaml` | Topics (1 to 11), speaker voices, sentiments, boundary rules |
| `dictionary.yaml` | Drugs, aliases, slang hints, MS strong/weak terms, exclusions |
| `routing.yaml` | Entity Bucket rules |
| `qa.yaml` | Confidence threshold (0.6), audit sample %, gold-set path |
| `prompts/` | Markdown prompts and partials |
| `gold/` | Labelled gold set (300 to 400 posts) |

**Rules:** every run records `pack_version` (hash of these files). Secrets are referenced by name only.
