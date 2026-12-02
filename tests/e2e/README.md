# tests/e2e

**Purpose:** End-to-end tests of the whole pipeline.

**Should contain:** small fixture CSVs (input and expected output) and tests that run CSV source -> clean -> rule tag -> classify (fake LLM) -> validate -> CSV sink.

**Rule:** no real Sprinklr, Gemini or Sheets calls here.
