# Social Listening Pipeline: Architecture

Automated, config-driven pipeline that classifies US X/Twitter posts about Multiple Sclerosis and Ocrevus.

- **Backend:** Python
- **Data:** Sprinklr
- **Frontend:** Google Apps Script
- **Scheduling:** GitHub Actions
- **Classifier:** Gemini (rules first, LLM only where judgement is needed)

---

## 1. Goals

1. Fully automated runs (scheduled and on demand) from Sprinklr export to tagged output.
2. Everything a business user may want to change (topics, prompts, drug dictionary, columns, links, model, thresholds) is **configuration**, editable without touching core code.
3. Every component sits behind an **interface (port)**, and interfaces live **outside** the core code.
4. The same platform serves similar pipelines (for example opioids) by adding a new config pack, with no core change.
5. Every output row is traceable to the exact config, prompt and model that produced it.

---

## 2. Architecture principles

| Principle | Meaning |
|---|---|
| Ports and adapters | Core depends only on interfaces. Vendors (Sprinklr, Gemini, Sheets) are adapters. |
| Interfaces live apart from core | `ports` is its own package. Core and adapters both depend on it, never on each other. |
| Config is data, not code | A "pipeline pack" holds all business-facing settings. Packs are versioned and hashed. |
| Define once, generate the rest | Taxonomy is defined once. The LLM schema, validators, prompt tables and Apps Script forms are generated from it. |
| Rules for certainty, LLM for judgement | Drug names, MS terms and obvious noise are tagged by code. The LLM handles speaker, topic, sentiment. |
| Code computes what must be deterministic | Entity Bucket is computed in code from confirmed drugs, never by the LLM. |
| Secrets by reference | Config holds a secret name, never a key. |

---

## 3. System overview

```
┌──────────────────────── APPS SCRIPT (frontend) ─────────────────────────┐
│  UI  ──►  CONTRACT layer  ──►  GUARD layer  ──►  PUBLISHER               │
│  forms     "is it valid?"      "is it safe?"      writes versioned       │
│  from      schema, enums,      permissions, diff, config, triggers run   │
│  schema    references          dry-run, locks                            │
└─────────────────────────────────────────────────────┬───────────────────┘
                                                      │ pipeline_id + config_version
                      GitHub Actions (cron + dispatch)│
                                                      ▼
┌──────────────────────── PYTHON CORE (backend) ──────────────────────────┐
│  ConfigProvider ─► Orchestrator                                          │
│    Source ─► Clean + Dedup ─► Rule tag ─► LLM classify ─►                │
│    Route + Validate ─► QA / Escalate ─► Sink                             │
│  Cross-cutting ports: State · Secrets · Telemetry                        │
└───────────▲──────────────────────────────▲──────────────────────────────┘
            │ implements ports             │ reads at runtime
      ADAPTERS (separate pkg)        PIPELINE PACK (config, separate folder)
      sprinklr, gemini, sheets,      pipeline, fieldmap, taxonomy,
      gcs, secrets                   dictionary, routing, qa, prompts, gold
```

---

## 4. Domain background (from the implementation guide)

Every post receives four independent tags, combined later in pivots:

| Dimension | Values | Assigned by |
|---|---|---|
| Entity Bucket | Ocrevus Only, Ocrevus vs. Competitor, Competitor Only, General MS (No Drug), Noise | Code (from confirmed drugs + MS relevance) |
| Speaker Voice | Patient, Caregiver / Family, HCP / Clinical, Advocate / Org, Unknown | LLM |
| Primary Topic | 10 topics + 11 (Non-MS / Noise) | LLM (Noise can also come from rules) |
| Sentiment | Positive, Negative, Neutral, Mixed | LLM |

Operational fields: `is_ms_related`, `drugs_mentioned`, `confidence` (0 to 1), `reason`.

Pipeline steps: clean text, rule-based entity tagging (no LLM), LLM classification (batches of 20 to 25), post-processing in code, quality assurance. Only the LLM step sees posts that need judgement. Certain noise never reaches it.

All of the above (values, rules, thresholds) is held in the pack, not hard-coded.

---

## 5. Core components and interfaces

Each interface is a `typing.Protocol` (or ABC) in the `ports` package.

| Component | Port | Default adapter / builtin | User-configurable (via pack) |
|---|---|---|---|
| Config | `ConfigProvider.load(pipeline_id, version)` | GCS / Drive / local | Where config lives |
| Source | `SourceConnector.fetch(since, cursor)` returns `RawPost` | Sprinklr; CSV for tests | Report/link, filters, `FieldMap` |
| Cleaning | `CleanStep.apply(post)` (ordered list) | regex steps | Which steps, patterns, order |
| Dedup | `DedupStrategy.key(post)` | lowercase text hash | Key rule |
| Pre-tagger | `RuleTagger.tag(post)` | dictionary engine | Drugs, aliases, slang hints, MS terms, exclusions |
| Classifier | `Classifier.classify(batch)` | Gemini | Batch size, temperature, taxonomy |
| LLM client | `LLMClient.generate(prompt, schema)` | Gemini; Vertex later | Model name, secret reference |
| Prompt | `PromptProvider.render(taxonomy, batch)` | Jinja (sandboxed) | Prompt `.md` files |
| Post-process | `Router.apply(post)` | YAML rule table | Entity bucket logic |
| Validator | `Rule.check(result)` (list) | built-ins | Allowed values, "Topic 11 iff not MS" |
| QA | `ConfidencePolicy`, `ReviewQueue` | threshold + review tab | Threshold (0.6), escalation model, audit sample % |
| Sink | `Sink.write(rows)` | Sheets / BigQuery / CSV | Destination, output columns |
| State | `StateStore` (watermark, run ledger, classification cache) | GCS / SQLite | Backend |
| Secrets | `SecretsProvider.get(ref)` | GCP Secret Manager / env | Secret names |
| Telemetry | `Reporter.emit(event)` | logs + "Runs" tab | Alert targets |

### Design points

- **One internal record.** A `Post` model is enriched stage by stage (`clean_text`, `pre_drugs`, `send_to_llm`, `drugs`, `speaker`, `topic`, `sentiment`, `confidence`, `bucket`). Vendor column names appear only in `FieldMap`.
- **Taxonomy is data.** The JSON Schema enums, validators, topic number to name mapping and prompt tables are generated from `taxonomy.yaml`.
- **Classification cache.** Key: `hash(clean_text + prompt_version + taxonomy_version + model)`. Changing a prompt re-tags only what is affected, and reruns stay consistent.
- **Escape hatch.** Any slot can point to a custom class (for example `router: my_pkg.OpioidRouter`) for logic YAML cannot express.
- **Resume and retry.** The orchestrator checks that every input id returns exactly once and retries only missing ids.

---

## 6. Pipeline packs (the user-editable layer)

```
packs/ms-ocrevus/
├── pipeline.yaml      # wiring: adapter per port, schedule, batch size, model + secret ref
├── fieldmap.yaml      # Sprinklr columns <-> internal fields; output columns
├── taxonomy.yaml      # topics, speaker voices, sentiments, boundary rules
├── dictionary.yaml    # drugs, aliases, slang hints, MS strong/weak terms, exclusions
├── routing.yaml       # entity bucket rules
├── qa.yaml            # thresholds, audit sample %, gold-set path
├── prompts/           # see section 7
└── gold/              # labelled gold set (300 to 400 posts)
```

Every run records `pack_version` (hash of these files), so any output row traces to the exact configuration that produced it.

---

## 7. Prompts as Markdown

Prompts are `.md` files with a small front-matter block and `{{ }}` placeholders. They diff cleanly in git, are readable by analysts, and edit as plain text in Apps Script.

```
prompts/
├── classify.md          # main prompt, composed from partials
├── escalate.md          # optional: low-confidence reruns on a larger model
└── partials/
    ├── role.md          # who the model is; judge visible text only
    ├── rules.md         # MS vs non-MS, drug mentions, independence
    ├── boundaries.md    # topic boundary rules
    └── examples.md      # few-shot examples
```

```markdown
---
id: classify
version: 3
inputs: [taxonomy, posts]
---

{% include "partials/role.md" %}

## Topics
{{ taxonomy.topics_table }}

{% include "partials/rules.md" %}
{% include "partials/boundaries.md" %}
{% include "partials/examples.md" %}

## POSTS
{{ posts_json }}
```

| In the `.md` (analysts edit) | Generated from config |
|---|---|
| Role and tone | Topic, speaker, sentiment lists (from `taxonomy.yaml`) |
| Rules and boundary logic | JSON Schema with enums |
| Few-shot examples | Output format enforcement (schema passed to the API) |
| Escalation wording | Entity bucket (computed in code) |

The versioned file (git or GCS) is the source of truth. The Sheet or sidebar is only an editor that publishes new versions.

---

## 8. Apps Script: two layers plus UI

### Contract layer ("what is valid")
- Core publishes `contract.json`, generated from its config schema: fields, types, enums, required values, cross-references.
- Checks include:
  - every topic id in `routing.yaml` exists in `taxonomy.yaml`
  - every `FieldMap` target is a real internal field
  - every prompt placeholder is on that prompt's allowed list
- Generates forms and sheet tabs from the schema, so UI changes follow schema changes.
- A pack can extend the base contract, which lets one Apps Script serve many pipelines.

### Prompt contract
The prompt `.md` files live in each pack (`packs/<pack>/prompts/`). The rules for what a valid prompt looks like live in Apps Script as `contract/prompts.contract.json`, generated from core:

```json
{
  "prompts": {
    "classify": {
      "required_inputs": ["taxonomy", "posts_json"],
      "allowed_placeholders": ["taxonomy.topics_table", "taxonomy.speakers_table", "posts_json"],
      "allowed_partials": ["role", "rules", "boundaries", "examples"],
      "required_partials": ["role", "rules"],
      "max_tokens": 6000,
      "editable_by": ["analyst", "admin"]
    }
  }
}
```

Flow: the prompt editor sidebar loads the current `.md` from the config store, the user edits it, the contract layer lints it (unknown placeholders, missing partials, broken includes), the guard layer checks diff, token limit, secrets, dry-run and role, and the publisher writes the new version into the pack's `prompts/` folder.

### Guard layer ("is it safe to apply")
Runs after the contract passes:
- role-based permissions (who may edit prompts vs connections)
- diff against the live version
- dry-run on a small sample from `gold/`
- approval step for risky changes
- run locking (no double triggers) and rate limiting
- secret scan (rejects anything that looks like a raw key)
- audit log

### Publisher
Writes the versioned config to GCS, Drive or git, then calls `workflow_dispatch` with `pipeline_id` and `config_version`. The UI has no direct line into the backend.

---

## 9. Scheduling and automation (GitHub Actions)

| Workflow | Trigger | Purpose |
|---|---|---|
| `run-pipeline.yml` | schedule + `workflow_dispatch` (pipeline_id, version, mode) | Regular and on-demand runs |
| `backfill.yml` | manual | Date-range loads via provider Batch API |
| `gold-eval.yml` | PR touching a pack | Score against gold set, fail below targets |
| `monthly-audit.yml` | monthly | Re-tag 50 random posts, audit 5% of auto-noise, queue confidence < 0.6 |
| `ci.yml` | every PR | Lint, tests, import-linter, contract-sync check |

Schedules live in each `pipeline.yaml`. A generated matrix reads all packs, so a new pack gets its cron automatically.

---

## 10. Repository layout

```
socialpipe/
├── packages/
│   ├── ports/                      # interfaces only, zero dependencies
│   │   └── socialpipe_ports/
│   │       ├── models.py           # Post, Result, RunContext
│   │       ├── source.py           # SourceConnector
│   │       ├── cleaning.py         # CleanStep, DedupStrategy
│   │       ├── tagging.py          # RuleTagger
│   │       ├── classify.py         # Classifier, LLMClient, PromptProvider
│   │       ├── routing.py          # Router
│   │       ├── validation.py       # Rule
│   │       ├── qa.py               # ConfidencePolicy, ReviewQueue
│   │       ├── sink.py             # Sink
│   │       ├── state.py            # StateStore
│   │       ├── secrets.py          # SecretsProvider
│   │       ├── config.py           # ConfigProvider
│   │       └── telemetry.py        # Reporter
│   │
│   ├── core/
│   │   └── socialpipe_core/
│   │       ├── orchestrator.py     # stage runner, batching, retry, resume
│   │       ├── registry.py         # name -> adapter lookup
│   │       ├── bootstrap.py        # builds a pipeline from config
│   │       ├── config/             # schema.py, loader.py, contract_export.py
│   │       ├── stages/             # clean, dedup, pretag, classify,
│   │       │                       # postprocess, validate, qa
│   │       ├── builtin/            # default regex steps, YAML router,
│   │       │                       # dictionary tagger, Jinja prompt provider
│   │       └── cli.py              # run, dry-run, validate-config, eval
│   │
│   └── adapters/
│       └── socialpipe_adapters/
│           ├── sources/   (sprinklr.py, csv.py)
│           ├── llm/       (gemini.py, vertex.py)
│           ├── sinks/     (sheets.py, bigquery.py, csv.py)
│           ├── state/     (gcs.py, sqlite.py)
│           ├── secrets/   (gcp.py, env.py)
│           └── config/    (gcs.py, drive.py, local.py)
│
├── packs/
│   ├── _template/
│   ├── ms-ocrevus/
│   │   ├── pipeline.yaml
│   │   ├── fieldmap.yaml
│   │   ├── taxonomy.yaml
│   │   ├── dictionary.yaml
│   │   ├── routing.yaml
│   │   ├── qa.yaml
│   │   ├── prompts/                # classify.md, escalate.md
│   │   │   └── partials/           # role.md, rules.md, boundaries.md, examples.md
│   │   └── gold/
│   └── opioids/                    # added later, no code change
│
├── frontend/appscript/             # clasp project
│   ├── contract/                   # contract.json + prompts.contract.json (both generated),
│   │                               # validator.gs (also lints .md prompts), formBuilder.gs
│   ├── guard/                      # permissions, diff, dryRun, approvals, locks, audit,
│   │                               # promptGuard.gs (token limit, secret scan, role check)
│   ├── publisher/                  # configStore.gs, dispatch.gs
│   ├── ui/                         # sidebar, menus, sheet tabs, promptEditor.gs
│   └── shared/
│
├── .github/workflows/              # run-pipeline, backfill, gold-eval, monthly-audit, ci
├── tests/
│   ├── contract/                   # one suite per port; every adapter must pass
│   ├── unit/
│   └── e2e/                        # CSV in, CSV out, fake LLM
├── tools/
│   ├── export_contract.py          # core schema -> frontend/appscript/contract/
│   └── new_pack.py                 # scaffold from _template
├── docs/
├── pyproject.toml                  # workspace root
└── README.md
```

### Dependency rules (enforced in CI with import-linter)

```
ports  <----  core
  ^
  '---------  adapters
packs      -> read by core at runtime, never imported
appscript  -> talks to core only via contract.json + workflow dispatch
```

- `core` must not import `adapters`. A `bootstrap` step resolves adapters by name from the registry.
- `adapters` import only `ports`.
- `contract.json` is generated, never hand-edited. CI fails if the committed copy is stale.

### When to split into repos

| Split out | When |
|---|---|
| `packs/` | Analysts need a separate access and review flow |
| `adapters/` | Another team or project wants to reuse them |
| `frontend/appscript/` | You want independent deploys through `clasp` |

---

## 11. Quality and safety

- **Gold set:** 300 to 400 posts, at least 20 per topic and per Entity Bucket, tagged independently by two people. Report Cohen's kappa per dimension (below 0.7 means the definition needs clarifying).
- **Proposed targets (to agree with stakeholders):**

| Dimension | Target |
|---|---|
| is_ms_related | Noise recall >= 90%, MS precision >= 97% |
| drugs_mentioned | Precision >= 98%, recall >= 95% |
| Entity Bucket | Accuracy >= 95% |
| Primary Topic | Accuracy >= 85%, macro-F1 >= 0.75 |
| Speaker Voice | Accuracy >= 80% |
| Sentiment | Accuracy >= 80% |
| Consistency on rerun | >= 98% |

- **Validity checks (reject and retry):** every id returned once; values within allowed lists; `is_ms_related = false` if and only if `primary_topic = 11`; all drugs canonical.
- **Settings:** temperature 0; pin the model version per pack; re-run the gold set before changing it.
- **Escalation:** confidence below 0.6 goes to a larger model or human review.
- **Secrets:** config stores references (`gemini_key_ref`), never keys. The guard layer rejects raw keys.
- **Drift protection:** `gold-eval` runs automatically on any change to prompt, taxonomy or model.

---

## 12. Suggested build order

1. `ports`, core models, orchestrator, CSV source and sink: end-to-end locally.
2. Config schema, pack loader, `contract.json` export.
3. Rule tagger, taxonomy-driven prompt and schema, Gemini adapter, validation and retries.
4. Sprinklr and Sheets adapters, state store, classification cache.
5. Apps Script: contract layer, then guard, then publisher and trigger.
6. GitHub Actions: scheduled runs, gold-eval, monthly audit.
7. Second pack (opioids) as the real test that the interfaces hold.

---

## 13. Open questions

1. **Opioids:** no taxonomy, dictionary or prompt exists in the current files. Confirm with the manager whether and when it is coming.
2. **Model access:** the guide assumes Gemini (Flash Lite for the first pass). Confirm available models, quotas and caching limits.
3. **Accuracy targets:** the numbers above are proposals. Agree them before reporting.
4. **Config storage:** choose git, GCS or Drive as the source of truth for published config versions.
5. **Sprinklr access:** confirm export method (API vs scheduled report) and the available fields (post id, text, created_at, retweet id, language, author bio).
