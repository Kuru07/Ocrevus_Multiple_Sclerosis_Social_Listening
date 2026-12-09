# tests/unit

**Purpose:** Fast, isolated tests with no network or real vendors.

**Should contain:** tests for stages, built-in steps (regex cleaning, dictionary tagger, YAML router, prompt rendering), config loading and validation, and adapter/exporter contracts.

**Layout tip:** mirror the package structure of `packages/core`.

## Current Test Segmentation
- **Phase 1 ETL (ingestion, cleaning, pre-tagging, dedup & checkpoint):**
  - `test_stage2_ingestion.py`
  - `test_stage3_clean_and_relevance.py`
  - `test_stage4_5_dedup_and_checkpoint.py`
- **Phase 2 Core Stages (LLM batching, validation, entity routing, QA):**
  - `test_classify.py`
  - `test_validate.py`
  - `test_entity_bucket.py`
  - `test_qa.py`
- **Phase 2 Adapters & Orchestration (Gemini client, SQLite cache, exporters, Phase2Orchestrator, SOV bridge):**
  - `test_gemini_client.py`
  - `test_exporters.py`
  - `test_phase2_cache_and_orchestrator.py`
