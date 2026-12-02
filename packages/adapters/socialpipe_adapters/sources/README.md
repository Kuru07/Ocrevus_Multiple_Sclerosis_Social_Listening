# adapters/sources

**Purpose:** Implementations of the `SourceConnector` port.

**Should contain:** sprinklr.py (Sprinklr export, via the pack FieldMap), csv.py (for tests and local runs)

**Rules:** import only from `socialpipe_ports`. Credentials are fetched through `SecretsProvider` using a secret name from config, never hard-coded.
