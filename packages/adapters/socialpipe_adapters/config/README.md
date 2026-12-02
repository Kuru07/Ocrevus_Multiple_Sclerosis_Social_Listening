# adapters/config

**Purpose:** Implementations of the `ConfigProvider` port.

**Should contain:** gcs.py, drive.py, local.py (where published pack versions are loaded from)

**Rules:** import only from `socialpipe_ports`. Credentials are fetched through `SecretsProvider` using a secret name from config, never hard-coded.
