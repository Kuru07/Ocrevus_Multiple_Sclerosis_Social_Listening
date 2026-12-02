# socialpipe_ports

**Purpose:** Interface definitions (`typing.Protocol` or ABC) and shared data models.

| File | Should define |
|---|---|
| `models.py` | `Post`, `Result`, `RunContext` (the one internal record) |
| `source.py` | `SourceConnector` |
| `cleaning.py` | `CleanStep`, `DedupStrategy` |
| `tagging.py` | `RuleTagger` |
| `classify.py` | `Classifier`, `LLMClient`, `PromptProvider` |
| `routing.py` | `Router` |
| `validation.py` | `Rule` |
| `qa.py` | `ConfidencePolicy`, `ReviewQueue` |
| `sink.py` | `Sink` |
| `state.py` | `StateStore` (watermark, run ledger, classification cache) |
| `secrets.py` | `SecretsProvider` |
| `config.py` | `ConfigProvider` |
| `telemetry.py` | `Reporter` |

**Rule:** vendor column names never appear here; they live only in a pack's `fieldmap.yaml`.
