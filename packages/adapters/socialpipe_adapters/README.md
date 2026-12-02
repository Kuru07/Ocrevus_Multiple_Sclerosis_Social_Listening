# socialpipe_adapters

**Purpose:** Concrete implementations of ports, grouped by port type.

| Folder | Implements | Planned adapters |
|---|---|---|
| `sources/` | `SourceConnector` | Sprinklr, CSV |
| `llm/` | `LLMClient` | Gemini, Vertex |
| `sinks/` | `Sink` | Sheets, BigQuery, CSV |
| `state/` | `StateStore` | GCS, SQLite |
| `secrets/` | `SecretsProvider` | GCP Secret Manager, env |
| `config/` | `ConfigProvider` | GCS, Drive, local |

**Rule:** every adapter must pass the matching suite in `tests/contract/`, and is registered by name so a pack's `pipeline.yaml` can select it.
