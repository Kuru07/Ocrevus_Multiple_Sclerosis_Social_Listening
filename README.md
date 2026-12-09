# socialpipe

Automated, config-driven pipeline that classifies US X/Twitter posts about Multiple Sclerosis and Ocrevus (Sprinklr in, tagged output out).

Full design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Top-level layout

| Folder / file | What it is |
|---|---|
| `packages/` | All Python code: `ports` (interfaces), `core` (engine), `adapters` (vendor integrations) |
| `packs/` | Business-facing configuration, one pack per pipeline (no code) |
| `frontend/appscript/` | Google Apps Script editor UI (contract, guard, publisher) |
| `.github/workflows/` | GitHub Actions: scheduled runs, backfill, evaluation, audits, CI |
| `tests/` | Contract, unit and end-to-end tests |
| `tools/` | Developer scripts (contract export, pack scaffolding) |
| `docs/` | Documentation |
| `pyproject.toml` | Workspace root and tooling config |

## Dependency rules
- `core` never imports `adapters`; `adapters` import only `ports`.
- `packs` are read by core at runtime, never imported.
- Apps Script talks to the backend only through `contract.json` and workflow dispatch.

---

## How the Pipeline Works

1. **Phase 1 ETL (`Phase1Orchestrator`)**
   - Streams `.csv` / `.xlsx` exports, validates & maps columns (`fieldmap.yaml`), cleans text (`clean.py`), runs deterministic rule tagging & routing (`dictionary.yaml`, `routing.yaml`), deduplicates across batches (`dedup.py` + `SqliteStateStore`), and exports a 4-sheet workbook (`Raw Main`, `Duplicate Posts`, `Unique Posts`, `Noise Posts`).
2. **Phase 2 Classification, QA & Export (`Phase2Orchestrator`)**
   - Reads Phase 1's `Unique Posts` sheet (or raw `.csv`/`.xlsx` inputs), preserves Phase 1 rule flags (`Rule_Send_To_LLM`, `Rule_Noise_Reason`, `Pre_Drugs`) for analysis, and sends all unique posts (`classify_all_posts: true`) to `GeminiLLMClient` (`gemini-3.5-flash-lite`, `ThinkingLevel.LOW`, per-key `15` RPM sliding window, `503` exponential backoff).
   - Commits valid results in checkpoint waves to SQLite (`classification_cache`, keyed by `sha256(dedup_key | model | sha256(classify.md))`) so interrupted runs resume without re-calling Gemini.
   - Validates taxonomy & entity sentiments (`validate.py`), computes final `Entity Bucket` and formats numbered topics `<id>. <name>` (`postprocess.py`), flags `< 0.6` confidence posts (`qa.py`), and exports `Unique Posts` + `QA Review` via `ClassifiedXlsxSink` or `CsvClassifiedSink`.
3. **Stage 2 Theme Consolidation (`SovModellingConsolidator`)**
   - Reads the Stage 1 classified `Unique Posts` sheet, skips non-relevant/noise topics, and clusters each parent topic (`1`..`11`) via:
     - `Qwen3-Embedding-4B` embeddings (holding out `< 5`-word posts)
     - Recursive `PCA -> 5D Cosine UMAP -> HDBSCAN` density/stability sweep + `c-TF-IDF` keywords
     - `Gemma 4 E4B` cluster naming (`3–8` words) and neighbor duplicate merging (`>= 2/3` agreement)
     - 5th-percentile cosine floor assignment for short/unclustered posts (`Other` below floor)
   - Hydrates `Consolidated Theme` and `Theme Description` back onto `Unique Posts` (keeping Stage 1 `theme` separate) and appends the `Theme Summary` sheet.

---

## How to Run End-to-End Without Mocks

### 1. Environment & Prerequisites
- **Python & `socialpipe` packages** (`>= 3.11`, PowerShell example):
  ```powershell
  $env:PYTHONPATH = "E:\Ocrevus-Full\packages\ports;E:\Ocrevus-Full\packages\core;E:\Ocrevus-Full\packages\adapters"
  ```
- **Gemini API key(s) in `.env`:**
  Supports any number of unique keys (`GEMINI_API_KEYS=k1,k2,...`, `GEMINI_API_KEY=...`, or `GEMINI_API_KEY_1`..`GEMINI_API_KEY_N`). Each key gets its own `15` RPM sliding window (`N × 15` RPM total across `N` workers) with `401`/`429` failover and `503` exponential backoff:
  ```env
  GEMINI_API_KEY_1=your_api_key_here
  # GEMINI_API_KEY_2=optional_second_project_key
  ```
  *(Note: Google scopes interactive RPM/TPM/RPD per Cloud project, so keys should belong to **separate Google Cloud projects** to scale quota.)*
- **Real `sov-modelling` runtime (GPU host for Stage 2):**
  1. Extract `sov-modelling` to a local folder (e.g. `C:\sov-modelling`) and install its dependencies into its own venv (`pandas`, `numpy`, `scikit-learn`, `umap-learn`, `hdbscan`, `requests`, `rich`, `huggingface_hub`).
  2. Install `llama.cpp`'s `llama-server` with GPU support (CUDA on Windows/Linux with 4+ GB VRAM, or Metal on Apple Silicon) and set `LLAMA_SERVER` (e.g. `C:\llama\llama-server.exe`). On Apple Silicon set `SOV_LLM_CPU_FFN_LAYERS=0`.
  3. Ensure ~8 GB free disk space for first-run GGUF downloads (`Qwen3-Embedding-4B-Q5_K_M.gguf` and `gemma-4-E4B-it-Q4_K_M.gguf` into `sov-modelling/model/`).
  4. Point `socialpipe` to `sov-modelling`:
     ```powershell
     $env:SOV_MODELLING_DIR = "C:\sov-modelling"
     $env:SOV_PYTHON = "C:\sov-modelling\.venv\Scripts\python.exe"
     $env:LLAMA_SERVER = "C:\llama\llama-server.exe"
     ```

### 2. Run Phase 1 ETL
```powershell
.\.venv\Scripts\python.exe -m socialpipe_core.cli phase1 `
  --pack packs/ms-ocrevus `
  --input Data/Consolidated_Master_Data.xlsx `
  --output Data/output/Phase1_Output.xlsx
```

### 3. Run Phase 2 + Real `sov-modelling` (Stage 2)
```powershell
.\.venv\Scripts\python.exe -m socialpipe_core.cli phase2 `
  --pack packs/ms-ocrevus `
  --input Data/output/Phase1_Output.xlsx `
  --output Data/output/Phase2_Final.xlsx `
  --state-db Data/output/Phase2_Final.state.db `
  --env-file .env `
  --batch-size 20 `
  --wave-batches 2 `
  --consolidate-themes `
  --sov-dir C:\sov-modelling
```
- All outputs and SQLite `.state.db` checkpoints stay inside `Data/output/` (ignored by Git via `.gitignore`).
- **How `--wave-batches` works:** Controls checkpoint wave size (`wave_size = batch_size × wave_batches`). Each wave runs `classify → validate → postprocess → qa` and commits valid results to `classification_cache` in SQLite before moving on:
  - Default (`batch_size=20`, `wave_batches=2`) checkpoints every `40` posts.
  - Because `run_classify` parallelizes up to `min(num_keys, wave_batches)` batches per wave, set `--wave-batches >= <number of API keys>` (e.g., `--wave-batches 5` for 5 keys) to keep all keys busy concurrently.
- **Resume after interruption:** Re-run the exact same `phase2` command with the same `--state-db`; completed waves hydrate from `classification_cache` without re-calling Gemini.
- **Standalone / direct input:** You can also pass `--input Data/Consolidated_Master_Data.xlsx` directly to `phase2` (runs cleaning, rule-tagging, and dedup on load), though running `phase1` first is recommended for large datasets so duplicates are collapsed globally beforehand.
- **Useful options:**
  - `--max-posts 100` to test a small slice first
  - `--topics 4 8 10` to consolidate specific parent topics only
  - `--skip-rule-noise` to skip deterministic Phase 1 noise instead of sending all unique posts to Gemini
  - Omit `--consolidate-themes` to run Stage 1 Gemini classification + export only (no GPU/`llama-server` needed).

---

## Running Tests

- **Offline unit + E2E suite (no API or GPU calls):**
  ```powershell
  .\.venv\Scripts\python.exe -m pytest tests -v
  ```
- **Live Gemini pipeline experiment (uses real `Data/Consolidated_Master_Data.xlsx`, real `.env` API key, real Phase 1 + Phase 2 resume, mock SOV):**
  ```powershell
  $env:RUN_LIVE_GEMINI_TESTS = "1"
  .\.venv\Scripts\python.exe -m pytest tests/e2e/test_live_pipeline_with_mock_sov.py -v
  ```
