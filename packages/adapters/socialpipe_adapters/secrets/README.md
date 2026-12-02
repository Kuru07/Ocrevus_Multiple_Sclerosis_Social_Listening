# adapters/secrets

**Purpose:** Implementations of the `SecretsProvider` port.

**Should contain:** gcp.py (Secret Manager), env.py (environment variables)

**Rules:** import only from `socialpipe_ports`. Credentials are fetched through `SecretsProvider` using a secret name from config, never hard-coded.
