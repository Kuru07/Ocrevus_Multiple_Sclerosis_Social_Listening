# adapters/llm

**Purpose:** Implementations of the `LLMClient` port.

**Should contain:** gemini.py (first pass and escalation), vertex.py (later option)

**Rules:** import only from `socialpipe_ports`. Credentials are fetched through `SecretsProvider` using a secret name from config, never hard-coded.
