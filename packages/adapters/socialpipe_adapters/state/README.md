# adapters/state

**Purpose:** Implementations of the `StateStore` port.

**Should contain:** gcs.py, sqlite.py (watermark, run ledger, classification cache)

**Rules:** import only from `socialpipe_ports`. Credentials are fetched through `SecretsProvider` using a secret name from config, never hard-coded.
