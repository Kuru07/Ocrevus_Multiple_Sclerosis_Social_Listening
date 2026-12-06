# Phase 1 – ETL Architecture Plan for SocialPipe

> **Status:** Architecture Plan (Documentation Only)  
> **Scope:** Phase 1 ETL (Ingestion, Column Mapping, Empty Message Removal, Ocrevus/MS Relevance Filtering, Global Group-Based Deduplication, and 3-Sheet Output)  
> **Boundary:** Phase 1 ends before any LLM classification. No Gemini or LLM calls are performed, and no Phase 2 classification fields are populated.

---

## 1. Phase 1 Objective and Scope

### Objective
Prepare raw Sprinklr social listening datasets (~72,000–79,000 posts; e.g., `Data/Consolidated_Master_Data.xlsx` contains 78,979 data rows) for downstream LLM classification by executing a memory-bounded, resumable, batch-based ETL pipeline that:
1. Ingests raw CSV or XLSX exports using configurable column mapping.
2. Preserves the untouched dataset in `Raw Main`.
3. Removes records with null, empty, or whitespace-only post text.
4. Filters out certain non-Ocrevus/MS noise using deterministic rules from *Ocrevus & MS Social Listening* while protecting valid conversations.
5. Performs **global group-based deduplication** across all batches, assigning a sequential `Group_ID` (`1, 2, 3, ...`) to each unique message group.
6. Outputs a 3-sheet Excel workbook in the exact sheet order **`Raw Main`**, **`Duplicate Posts`**, **`Unique Posts`**, where `Unique Posts` conforms to the 24-column target schema.

### Alignment with Existing Architecture
As documented in [docs/ARCHITECTURE.md](ARCHITECTURE.md), SocialPipe follows a **Ports & Adapters** architecture (`socialpipe_ports` <- `socialpipe_core` / `socialpipe_adapters`) driven by runtime configuration in `packs/ms-ocrevus/`.

**Current Repository State:**  
The repository is currently a **scaffold**: all `.py` files under `packages/` and `.yaml` files under `packs/ms-ocrevus/` are 0-byte placeholders, while the `README.md` files and `docs/ARCHITECTURE.md` define the intended contracts and module layout. Phase 1 will implement the Phase 1 subset of these existing scaffolded modules in place—without altering `docs/ARCHITECTURE.md` or introducing a parallel architecture.

### Strict Phase 1 / Phase 2 Boundary
- **In Scope (Phase 1):** Source ingestion (CSV/XLSX), configurable `FieldMap` resolution, empty-message removal, deterministic text cleaning, Ocrevus/MS relevance filtering (`RuleTagger`), persistent global group-based deduplication (`DedupStrategy` + `StateStore`), checkpointing/recovery, and 3-sheet Excel output (`Sink`).
- **Out of Scope (Phase 2):** Gemini/Vertex `LLMClient` calls, prompt rendering, topic/speaker/sentiment classification, `Entity Bucket` LLM post-processing, confidence escalation, and gold-set LLM evaluation. Phase 2 columns in `Unique Posts` remain **blank (`NULL`)** in Phase 1.

---

## 2. Input Dataset Structure

### Supported Formats
- **CSV** (`.csv`): UTF-8 / UTF-8-SIG delimited exports, streamed in row chunks.
- **Excel** (`.xlsx`): Streamed in read-only mode (`openpyxl` `read_only=True, data_only=True`).

### Observed Sprinklr Export Schema
Inspection of `Data/Consolidated_Master_Data.xlsx` (sheet `'Master Data'`, 78,979 data rows, 78 columns) shows the raw Sprinklr export structure. Key columns include:

| Category | Raw Sprinklr Columns |
|---|---|
| **Identifiers & Links** | `Post ID`, `UniversalMessageId`, `Permalink`, `ConversationId`, `ParentUniversalMessageId`, `Post Id` *(note: separate column from `Post ID`)* |
| **Network & Message Type** | `SocialNetwork`, `MessageType`, `Message Type`, `Domain`, `MediaTypeList`, `Retweets`, `Favorites` |
| **Author / Sender Metadata** | `SenderUserId`, `SenderScreenName`, `SenderListedName`, `SenderProfileLink`, `SenderProfileImgUrl`, `Sender Followers Count`, `SenderInfluencerScore`, `SenderAge`, `SenderGender`, `OriginalAuthor`, `OriginalAuthorProfileLink` |
| **Content & Text** | `Title`, `Message`, `Syndicated text`, `Custom Tags` |
| **Timestamps & Locale** | `CreatedTime`, `Action Time`, `Language`, `LanguageCode`, `CountryCode`, `Location`, `Country`, `State`, `City` |
| **Sprinklr Native Fields** | `Sentiment` *(Sprinklr's pre-existing sentiment, e.g., `POSITIVE`)*, `Spam`, `Status`, `Priority`, `Experience Score - Message level` |

> **Important Schema Note:** Raw Sprinklr exports already contain a column named `Sentiment` (and both `Post ID` and `Post Id`). Phase 1 must **not** copy Sprinklr's raw `Sentiment` into the target Phase 2 `Sentiment` classification column in `Unique Posts`.

---

## 3. Source Column Mapping

All vendor column names are isolated inside `packs/ms-ocrevus/fieldmap.yaml` so `socialpipe_ports` and `socialpipe_core` operate strictly on internal `Post` fields.

### Configurable Text Resolution (Do Not Assume `Message` Only)
In multi-channel social exports (or posts with headlines/quoted/syndicated content), `Message` alone may be empty, truncated, or missing context that lives in `Title` or `Syndicated text`. `fieldmap.yaml` will support a **configurable text resolution policy**:

1. **Ordered Fallback / Coalesce:** Specify an ordered list of candidate text columns (e.g., `["Message", "Title", "Syndicated text"]`). The first non-empty, non-whitespace value is selected if `Message` is blank.
2. **Configurable Composite Mode (Optional per pack):** Allow combining `Title` + `Message` (e.g., `"{Title}\n{Message}"` when `Title` is non-empty and not already a prefix of `Message`) so headline-bearing posts retain full context for relevance filtering and deduplication.
3. **Preservation of Raw Text:** The resolved text populates `Post.raw_text` (and maps to `Message` in `Unique Posts`), while all original columns remain intact in `Raw Main`.

### Required Metadata Mapping
`fieldmap.yaml` maps exact raw column names to internal `Post` attributes and derives `Year-Month` from `CreatedTime` (`YYYY-MM`). **Do not assume `Post ID` and `Post Id` (or `MessageType` and `Message Type`) are interchangeable.** Column selection is strictly case-sensitive and configurable in `fieldmap.yaml`, and the mapping is validated against the actual input header before any batch is processed (failing fast if required mapped columns are missing):

| Internal `Post` Field | Primary Sprinklr Column(s) | Required For |
|---|---|---|
| `post_id` | `Post ID` (exact configured column; no silent fallback to `Post Id`) | Unique identification across sheets |
| `universal_message_id` | `UniversalMessageId` | Traceability |
| `raw_text` | Configurable resolver (`Message`, `Title`, `Syndicated text`) | Empty check & `Raw Main` preservation |
| `clean_text` | Derived from `raw_text` via `CleanStep` | Relevance filter, dedup, `Unique Posts.Message` |
| `created_at` | `CreatedTime` | `Unique Posts.CreatedTime` & `Year-Month` derivation |
| `country_code` | `CountryCode` | `Unique Posts.CountryCode` |
| `language_code` | `LanguageCode` / `Language` | Diagnostics / downstream filtering |
| `social_network` | `SocialNetwork` | Diagnostics / source context |
| `permalink` | `Permalink` | Traceability |
| `author_id` | `SenderUserId` | `Unique Posts.SenderUserId` |
| `author_handle` | `SenderScreenName` | `Unique Posts.SenderScreenName` |
| `author_profile_link` | `SenderProfileLink` | `Unique Posts.SenderProfileLink` |
| `author_followers` | `Sender Followers Count` | `Unique Posts.Sender Followers Count` |
| `author_influencer_score` | `SenderInfluencerScore` | `Unique Posts.SenderInfluencerScore` |
| `author_age` | `SenderAge` | `Unique Posts.SenderAge` |
| `author_gender` | `SenderGender` | `Unique Posts.SenderGender` |

---

## 4. Batch-Based ETL Workflow

To process ~72,000–79,000+ posts without exhausting memory or risking mid-run crashes, Phase 1 streams data in fixed-size batches (configurable in `pipeline.yaml`, recommended **1,000–2,000 rows per batch**).

```mermaid
flowchart TD
    A["Input File (CSV / XLSX)"] -->|"Stream batch N (e.g. 1,500 rows)"| B["Raw Main Staging / Writer"]
    A -->|"Apply fieldmap.yaml"| C["Empty Message Filter"]
    C -->|"NULL / empty / whitespace"| C1["Drop & Increment filtered_empty_count"]
    C -->|"Non-empty text"| D["Text Cleaning (RT prefix, URLs, @handles, spaces)"]
    D --> E["Ocrevus/MS Relevance Filter (dictionary.yaml)"]
    E -->|"No drug, no MS term, no context hint"| E1["Auto-Noise: Drop & Increment filtered_noise_count"]
    E -->|"Drug OR MS term OR context hint"| F["Compute SHA-256 Dedup Key (lowercased clean text)"]
    F --> G{"Global SQLite StateStore Lookup"}
    G -->|"First occurrence"| H["Assign next sequential Group_ID (1, 2, 3...) -> Stage Unique Post"]
    G -->|"Already exists"| I["Reuse existing Group_ID & increment Repeated_Count -> Stage Duplicate Post"]
    H --> J["Commit Batch Checkpoint in SQLite"]
    I --> J
    J -->|"More batches?"| A
    J -->|"All batches complete"| K["Stream 3-Sheet Workbook (.xlsx): Raw Main | Duplicate Posts | Unique Posts"]
```

### Memory Management Strategy
- **Streaming Read:** `openpyxl` `read_only=True` yields one row tuple at a time; CSV `DictReader` yields one dict at a time. Only the current batch (`<= 2,000` `Post` objects) resides in RAM.
- **Disk-Backed State & Staging:** Global deduplication hashes, `Unique Posts` representatives, and `Duplicate Posts` records are staged in SQLite (`socialpipe_adapters/state/sqlite.py`) rather than Python dictionaries/lists in memory.
- **Streaming Write:** Final Excel generation uses `openpyxl.Workbook(write_only=True)`, writing rows sequentially to disk without holding the workbook DOM in memory.

---

## 5. Empty Message Removal

### Rules
After resolving the post text via `fieldmap.yaml`:
- Remove any record where `raw_text` is:
  - `None` / `NULL`
  - Empty string `""`
  - Whitespace-only (e.g., `"   "`, `"\t\n"`)

### Protection Against Accidental Removal & Audit Logging
1. **Fallback Resolution First:** Empty check runs *after* checking configured fallback columns (`Message` -> `Title` -> `Syndicated text`), preventing false removal when text is stored in `Title` or another mapped column.
2. **Preserve Hashtags, Emojis, and Short Posts:** Posts containing only hashtags (e.g., `#MultipleSclerosis`), emojis, or brief reactions are **not** empty and are retained.
3. **Raw Preservation & Audit Log:** Removed records still appear in Sheet 1 (`Raw Main`). Every removed empty record is recorded in a persistent audit log (`filter_audit` table / JSONL/CSV audit report) with its `source_row_number`, `post_id`, and exclusion reason (e.g., `empty_null_or_whitespace`), and `filtered_empty_count` is tracked in the run ledger.

---

## 6. Ocrevus/MS Relevance Filtering

Relevance filtering implements the deterministic rules from **Ocrevus & MS Social Listening** (Step 1 cleaning + Step 2 rule-based entity/MS/noise filtering), driven by `packs/ms-ocrevus/dictionary.yaml`.

### 6.1 Pre-Match Text Cleaning (`CleanStep`)
Executed in order on a working copy (`clean_text`) used for matching and deduplication (original `Message` is preserved for output):
1. Remove leading `"RT @user:"` prefix.
2. Remove URLs (`t.co`, `x.com`, `pic.x.com`, `http(s)://...`).
3. Remove `@usernames` (prevents false matches on handles like `@MS_Gaming` or `@OcrevusNews`).
4. Collapse extra whitespace. **Keep hashtags and emojis** (`#MultipleSclerosis`, `#MSWarrior` are valuable signals).

### 6.2 Configurable Dictionary Rules (`dictionary.yaml`)

| Rule Category | Specification |
|---|---|
| **Canonical Drug Tags (7)** | **Ocrevus** (`Ocrevus`, `ocrelizumab`, `Zunovo`, `Ocrevis`, `Ocrevous`)<br>**Kesimpta** (`Kesimpta`, `ofatumumab`, `Kesimpa`)<br>**Briumvi** (`Briumvi`, `ublituximab`)<br>**Tysabri** (`Tysabri`, `natalizumab`, `Tyruko`)<br>**Mavenclad** (`Mavenclad`, `cladribine`)<br>**Rituximab** (`Rituxan`, `rituximab`, `Truxima`, `Ruxience`)<br>**Other_DMT** (`Tecfidera`, `Gilenya`, `Zeposia`, `Mayzent`, `Aubagio`, `Lemtrada`, `Copaxone`, `Rebif`, `Avonex`, `Plegridy`, `Vumerity`, `fingolimod`, `siponimod`, `dimethyl fumarate`, `fenebrutinib`, `tolebrutinib`, `frexalimab`) |
| **Strong MS Terms** | `multiple sclerosis`, `RRMS`, `PPMS`, `SPMS`, `relapsing remitting`, `#MS...` hashtags (case-insensitive) |
| **Standalone Uppercase `"MS"`** | Case-sensitive word-boundary match (`\bMS\b`) on case-preserved `clean_text` (matches `"MS,"`, `"(MS)"`; rejects `"Ms. Smith"`, `"ms"`, `"MSFT"`) |
| **Exclusion Phrases** | `MS Teams`, `MS Paint`, `MS Office`, `MS Word`, `MS Excel`, `MS-DOS`, `MSNBC`, `Master of Science` (stripped/ignored when evaluating standalone `"MS"`) |
| **Weak Contextual Terms** | `CIS`, `lesions`, `DMT` — confirm MS **only** when paired with at least one drug match or strong MS term |
| **Slang / Context Hints** | `"6-month infusion"`, `"monthly shot"`, `"1-hour infusion"`, `"JCV"` — do **not** assign a drug tag, but flag as potentially relevant so the post is retained for Phase 2 LLM judgement |

### 6.3 Certain-Noise Filtering & False-Removal Protection
- **Certain-Noise Rule:** A post is filtered out as certain noise (`send_to_llm = False`) **only if** after cleaning it has:
  - **No** canonical drug match, **AND**
  - **No** confirmed MS match (strong term, non-excluded standalone `"MS"`, or weak term paired with drug/strong term), **AND**
  - **No** slang/context hint.
- **Protection of Valid Posts:**
  - **Exclusion Isolation:** Exclusion phrases (`"MS Teams"`, etc.) only suppress the false `"MS"` token inside that phrase—if the same post also mentions `"Ocrevus"` or `"multiple sclerosis"`, it is **still retained**.
  - **Context Hints Retained:** Ambiguous slang (`"6-month infusion"`, `"JCV"`) is never dropped in Phase 1; it passes to Phase 2 for LLM context resolution.
  - **Configurability:** All terms, aliases, exclusions, and hints live in `packs/ms-ocrevus/dictionary.yaml` and can be updated without code changes.

---

## 7. Group-Based Deduplication

Deduplication groups identical normalized messages globally and assigns a deterministic, sequential `Group_ID` based on **first occurrence**.

### Normalization & Key Generation
1. Take `clean_text` (after RT prefix, URL, `@username`, and extra-space removal).
2. Lowercase the cleaned text (`normalized_text = clean_text.lower().strip()`).
3. Compute `dedup_key = sha256(normalized_text.encode("utf-8")).hexdigest()`.

### Group Assignment Rules
- **First Occurrence:** Assigned the next sequential integer `Group_ID` (`1, 2, 3, ...`). This record becomes the single representative in `Unique Posts`.
- **Subsequent Occurrences:** Any later record with the same `dedup_key` (in the same batch or any later batch) receives the **exact same `Group_ID`** as its representative and is written to `Duplicate Posts`.
- **Invariants:**
  - `Group_ID` is **unique and sequential** (`1..N`) in `Unique Posts`.
  - `Group_ID` **can repeat** in `Duplicate Posts` (once per duplicate occurrence).
  - A new `Group_ID` is **never** generated for an already existing `dedup_key`.
  - `Repeated_Count` in `Unique Posts` means **total occurrences in the group, including the representative post** (e.g., a single occurrence has `Repeated_Count = 1`; 1 representative + 2 duplicates has `Repeated_Count = 3`).

---

## 8. Three-Sheet Output Structure

Phase 1 produces a single `.xlsx` workbook containing three sheets in the exact order:
1. **`Raw Main`**
2. **`Duplicate Posts`**
3. **`Unique Posts`**

### Sheet 1: `Raw Main`
- Contains the **entire original imported dataset** before empty-message filtering, relevance filtering, and deduplication.
- Preserves all original imported column values and exact row order.

### Sheet 2: `Duplicate Posts`
- Contains all remaining duplicate occurrences (rows filtered into existing `Group_ID`s).
- Preserves `Group_ID` (matching `Unique Posts`) plus identifying metadata: `Group_ID`, `Post ID`, `UniversalMessageId`, `SenderUserId`, `SenderScreenName`, `Message`, `CreatedTime`, `CountryCode`, `Year-Month`.

### Sheet 3: `Unique Posts`
- Contains **one representative record per unique `Group_ID`** (`1, 2, 3, ...`), preserving the exact **24-column structure**:

| # | Column Name | Phase 1 Population |
|---|---|---|
| 1 | `Group_ID` | Sequential integer (`1, 2, 3, ...`) |
| 2 | `Repeated_Count` | Total occurrences in this `Group_ID` across all batches (1 for a single occurrence) |
| 3 | `Post ID` | Mapped from `Post ID` |
| 4 | `SenderUserId` | Mapped from `SenderUserId` |
| 5 | `SenderScreenName` | Mapped from `SenderScreenName` |
| 6 | `SenderProfileLink` | Mapped from `SenderProfileLink` |
| 7 | `Sender Followers Count` | Mapped from `Sender Followers Count` |
| 8 | `SenderInfluencerScore` | Mapped from `SenderInfluencerScore` |
| 9 | `SenderAge` | Mapped from `SenderAge` |
| 10 | `SenderGender` | Mapped from `SenderGender` |
| 11 | `Message` | Resolved **and cleaned** post text (`clean_text`, preserving hashtags and emojis) |
| 12 | `CreatedTime` | Mapped from `CreatedTime` |
| 13 | `CountryCode` | Mapped from `CountryCode` |
| 14 | `Sentiment` | **Blank (`NULL`)** — reserved for Phase 2 LLM |
| 15 | `Entity Bucket` | **Blank (`NULL`)** — reserved for Phase 2 |
| 16 | `Drug Mentions` | **Blank (`NULL`)** — reserved for Phase 2 |
| 17 | `Year-Month` | Derived from `CreatedTime` (`YYYY-MM`) |
| 18 | `Speaker_Voice` | **Blank (`NULL`)** — reserved for Phase 2 LLM |
| 19 | `Ocrevus_Sentiment` | **Blank (`NULL`)** — reserved for Phase 2 LLM |
| 20 | `Competitor_Sentiment` | **Blank (`NULL`)** — reserved for Phase 2 LLM |
| 21 | `MS_Sentiment` | **Blank (`NULL`)** — reserved for Phase 2 LLM |
| 22 | `topics` | **Blank (`NULL`)** — reserved for Phase 2 LLM |
| 23 | `theme` | **Blank (`NULL`)** — reserved for Phase 2 LLM |
| 24 | `justification` | **Blank (`NULL`)** — reserved for Phase 2 LLM |

### Excel Cell-Length Limit Handling
Excel enforces a hard limit of **32,767 characters per cell**. Phase 1 **never silently truncates** post text:
- Before writing any cell to `Raw Main`, `Duplicate Posts`, or `Unique Posts`, the XLSX sink checks `len(value) > 32767`.
- If a cell exceeds 32,767 characters, the sink raises an explicit `CellLengthExceededError` (logging `sheet`, `row_number`, `column_name`, `post_id`, and actual length) rather than silently truncating data. Operators can then inspect or handle oversized records explicitly.

---

## 9. Global Duplicate Detection Across Batches

Keeping 72,000–79,000 full message strings in a Python `dict` risks high memory overhead and loses state on crash. Instead, Phase 1 uses **SQLite** (via `StateStore` in `socialpipe_adapters/state/sqlite.py`) as a persistent, disk-backed global index:

### SQLite Schema for Global Deduplication
- **`dedup_groups`**:
  - `dedup_key TEXT PRIMARY KEY` (SHA-256 hex of normalized text)
  - `group_id INTEGER UNIQUE NOT NULL` (assigned sequentially via `AUTOINCREMENT` or atomic sequence table)
  - `representative_post_id TEXT NOT NULL`
  - `repeated_count INTEGER NOT NULL DEFAULT 1`
- **`unique_posts_stage`**:
  - `group_id INTEGER PRIMARY KEY`
  - `payload_json TEXT NOT NULL` (the 14 Phase 1 metadata fields for the representative post)
- **`duplicate_posts_stage`**:
  - `id INTEGER PRIMARY KEY AUTOINCREMENT`
  - `group_id INTEGER NOT NULL`
  - `payload_json TEXT NOT NULL`

### Cross-Batch Flow
1. For each surviving post in Batch *k*, compute `dedup_key`.
2. Query/upsert `dedup_groups` inside Batch *k*'s SQLite transaction:
   - If `dedup_key` is **not found**: assign `next_group_id`, insert into `dedup_groups` (`repeated_count = 1`), and insert representative into `unique_posts_stage`.
   - If `dedup_key` **is found** (from the current batch or any earlier batch): increment `repeated_count = repeated_count + 1` on `dedup_groups`, retrieve its existing `group_id`, and insert the record into `duplicate_posts_stage` with that `group_id`.
3. At the end of all batches, stream `unique_posts_stage` **joined with `dedup_groups.repeated_count`** ordered by `group_id ASC` directly into Sheet 2 (`Unique Posts`). This guarantees `Repeated_Count` reflects the exact global count across all batches without holding posts in RAM.

---

## 10. Checkpointing and Recovery

### Run Ledger & Batch Checkpoints
`StateStore` (`sqlite.py`) maintains an `etl_runs` table and a `filter_audit` table:
- **`etl_runs`**: `run_id TEXT PRIMARY KEY`, `input_file_hash TEXT NOT NULL`, `input_file_name TEXT NOT NULL`, `config_hash TEXT NOT NULL` (SHA-256 over `fieldmap.yaml`, `dictionary.yaml`, and `pipeline.yaml`), `status TEXT NOT NULL` (`RUNNING`, `COMPLETED`, `FAILED`), `last_completed_batch INTEGER NOT NULL DEFAULT 0`, `next_group_id INTEGER NOT NULL DEFAULT 1`, `counts_json TEXT`.
- **`filter_audit`**: `id INTEGER PRIMARY KEY AUTOINCREMENT`, `run_id TEXT`, `source_row INTEGER NOT NULL`, `post_id TEXT`, `filter_stage TEXT NOT NULL` (`empty_message` | `irrelevant_noise`), `reason TEXT NOT NULL`. (Also exportable as a JSONL/CSV audit log.)

### Atomic Recovery Guarantees
1. **Strict Resume Validation:** Before resuming, `StateStore` validates **both** `input_file_hash` and `config_hash` (`fieldmap.yaml` + `dictionary.yaml` + `pipeline.yaml`). If either differs from the stored run, resume is **rejected** with a clear error—never reusing incompatible processing state.
2. **Transactional Batches:** Every batch of *N* rows is committed in a **single SQLite transaction** (`dedup_groups` updates + `unique_posts_stage` / `duplicate_posts_stage` / `filter_audit` inserts + `last_completed_batch` update). A mid-batch crash rolls back cleanly to the previous batch boundary.
3. **Idempotent Resume:** Re-running with `--resume <run_id>` (after validation passes) reads `last_completed_batch`, fast-forwards the input stream past already-committed batches, and resumes at `last_completed_batch + 1` with the exact `next_group_id` and `dedup_groups` state intact.
4. **Atomic Workbook Write:** The final 3-sheet `.xlsx` export writes to `<output>.tmp.xlsx` and atomically renames to `<output>.xlsx` only after all three sheets complete.

---

## 11. Proposed Folder and File Modifications

No new parallel architecture is needed. Phase 1 populates the existing scaffolded structure defined in [docs/ARCHITECTURE.md](ARCHITECTURE.md):

| Area | Files to Populate (Currently 0-Byte Placeholders) |
|---|---|
| **Root** | `pyproject.toml` (dependencies: `openpyxl`, `pyyaml`, `pydantic`, workspace packages) |
| **Ports** | `packages/ports/socialpipe_ports/models.py`, `source.py`, `cleaning.py`, `tagging.py`, `sink.py`, `state.py`, `config.py`, `telemetry.py` |
| **Core** | `packages/core/socialpipe_core/orchestrator.py`, `bootstrap.py`, `registry.py`, `cli.py`, `config/schema.py`, `config/loader.py` |
| **Stages & Builtins** | `packages/core/socialpipe_core/stages/clean.py`, `dedup.py`, `pretag.py`, `builtin/clean_steps.py`, `builtin/dictionary_tagger.py` |
| **Adapters** | `packages/adapters/socialpipe_adapters/sources/csv.py`, `state/sqlite.py`, `config/local.py` |
| **Pack (`ms-ocrevus`)** | `packs/ms-ocrevus/pipeline.yaml`, `fieldmap.yaml`, `dictionary.yaml` |

*(Note: `docs/ARCHITECTURE.md`, `prompts/`, `taxonomy.yaml`, `routing.yaml`, `qa.yaml`, `frontend/`, `.github/workflows/`, and `packs/opioids/` remain untouched in Phase 1.)*

---

## 12. Existing Modules That Can Be Reused

Because the repository is currently a scaffold, "reuse" means implementing and wiring the **existing designated modules** rather than creating ad-hoc scripts:
- `socialpipe_ports` (`models.py`, `source.py`, `cleaning.py`, `tagging.py`, `state.py`, `sink.py`, `config.py`): Defines the exact `Post`, `SourceConnector`, `CleanStep`, `DedupStrategy`, `RuleTagger`, `StateStore`, and `Sink` contracts.
- `socialpipe_core/builtin/clean_steps.py`: Houses the ordered regex cleaning steps (RT prefix, URLs, `@usernames`, whitespace collapse).
- `socialpipe_core/builtin/dictionary_tagger.py`: Houses the `RuleTagger` implementation driven by `packs/ms-ocrevus/dictionary.yaml` (drug dictionary, strong/weak MS terms, standalone `"MS"`, exclusions, context hints, and `send_to_llm` noise flag).
- `socialpipe_core/stages/clean.py`, `dedup.py`, `pretag.py`: Orchestrate batch-level cleaning, dedup, and relevance filtering.
- `socialpipe_adapters/state/sqlite.py`: Provides the persistent `StateStore` for global deduplication, staging, and batch checkpoints.
- `socialpipe_adapters/sources/csv.py` & `config/local.py`: Provide CSV streaming ingestion and local YAML pack loading.

---

## 13. New Files That May Be Necessary

The existing scaffold includes CSV sources/sinks, but does not yet have dedicated files for streaming `.xlsx` input and 3-sheet `.xlsx` output:

1. `packages/adapters/socialpipe_adapters/sources/xlsx.py`  
   - Streaming `SourceConnector` using `openpyxl` (`read_only=True, data_only=True`) to yield batches of raw rows from large `.xlsx` files without loading the workbook into memory.
2. `packages/adapters/socialpipe_adapters/sinks/xlsx_workbook.py`  
   - Streaming 3-sheet `Sink` using `openpyxl` (`write_only=True`) to write `Raw Main`, `Unique Posts` (24 columns), and `Duplicate Posts` atomically.
3. `packages/core/socialpipe_core/stages/filter_empty.py` *(optional; can alternatively live in `clean.py`)*  
   - Dedicated stage for null/empty/whitespace-only removal after `FieldMap` text resolution, emitting `filtered_empty_count` telemetry.
4. `tests/unit/test_phase1_etl.py` & `tests/e2e/test_phase1_pipeline.py`  
   - Unit tests for text resolution, empty removal, Ocrevus/MS relevance rules (including exclusions and standalone `"MS"`), and cross-batch SQLite deduplication/resume.

---

## 14. Sprinklr API Integration Investigation

### Current State
- `packages/adapters/socialpipe_adapters/sources/sprinklr.py` is currently a 0-byte placeholder.
- `packages/ports/socialpipe_ports/source.py` is designed for `SourceConnector.fetch(since, cursor)`, which naturally supports cursor-based API pagination.

### Sprinklr API Capabilities & Findings
1. **API Endpoints:**
   - **Reporting API v2:** Designed primarily for aggregated widget metrics/dimensions mirroring Sprinklr Reporting dashboards (payloads can be exported from the UI via *"Generate API v2 Payload"*). Not ideal by itself for raw 72k+ message-level verbatim exports unless configured with message-level reporting widgets.
   - **Social Listening / Message Export APIs:** Designed for querying raw listening messages, text, and author metadata, **but requires explicit Listening API enablement** tied to the enterprise License Order Form.
   - **Scheduled Cloud Exports (S3 / SFTP):** For bulk historical datasets (~72k+ posts), Sprinklr natively supports automated scheduled exports to S3 or CSV/XLSX.
2. **Authentication Requirements:**
   - **OAuth 2.0 Authorization Code Grant (3-legged)** against `https://api3.sprinklr.com/{env}/oauth/authorize` and `/oauth/token`.
   - Requires a dedicated service account, `client_id` (API key), `client_secret`, and token refresh handling (note: generating a new token against the same API key invalidates the previous token). Credentials must be stored in `SecretsProvider`, never in config.
3. **Access & Permissions:**
   - Requires an active Sprinklr Enterprise license, Developer Portal app registration, Governance Console permissions (e.g., *Generate Widget API Payload*, Listening API roles), and enablement by Sprinklr Support/CSM.
   - **Assumption Check:** Do **not** assume API credentials, Listening API entitlement, or OAuth redirect infrastructure are currently provisioned.
4. **Pagination, Rate Limits, & Constraints:**
   - Baseline rate limits are typically ~100 requests/second (contract-dependent), returning HTTP `429 Too Many Requests` (requiring exponential backoff).
   - Sprinklr can return HTTP `200 OK` with an internal `errors` payload block, requiring envelope-level error inspection.
   - Historical backfills are subject to channel-dependent retention limits (e.g., up to 2 years).

### Phase 1 Recommendation
- **Primary Phase 1 Ingestion:** Implement **CSV and XLSX file adapters** first (`csv.py`, `xlsx.py`). **Sprinklr API integration (`sprinklr.py`) is explicitly kept outside the initial Phase 1 implementation** until credentials, permissions, and endpoint access are confirmed by stakeholders.

---

## 15. Phase 1 Completion Criteria

Phase 1 is complete when all of the following are verified:
1. **Batch Streaming & Memory:** Processes ~72,000–79,000 rows from CSV and XLSX in configurable batches without loading the full dataset into memory.
2. **Configurable Mapping:** `fieldmap.yaml` resolves post text across configured fallback/composite columns (not assuming `Message` alone) and preserves all required metadata.
3. **Empty Filtering:** Null, empty, and whitespace-only posts are removed without dropping valid short/hashtag/emoji posts.
4. **Ocrevus/MS Relevance Filtering:** Deterministic rules from `dictionary.yaml` (drugs, strong/weak MS terms, standalone uppercase `"MS"`, exclusions, slang hints) remove certain noise while retaining all valid and ambiguous Ocrevus/MS posts.
5. **Global Cross-Batch Deduplication:** `dedup_groups` in SQLite assigns sequential `Group_ID`s (`1, 2, 3, ...`) on first occurrence, maps all duplicates across all batches to the original `Group_ID`, and computes accurate global `Repeated_Count`.
6. **Three-Sheet Workbook Output:** Generates a valid `.xlsx` with `Raw Main`, `Unique Posts` (exact 24-column structure), and `Duplicate Posts` (with matching `Group_ID`s).
7. **LLM Boundary Respected:** Zero LLM calls made; all Phase 2 classification columns in `Unique Posts` remain blank (`NULL`).
8. **Checkpointing & Recovery:** Interrupting a run mid-way and resuming from the SQLite checkpoint produces the exact same `Group_ID`s, `Repeated_Count`s, and 3-sheet output as an uninterrupted run.
