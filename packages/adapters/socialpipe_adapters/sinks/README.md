# adapters/sinks

**Purpose:** Implementations of the `Sink` port.

**Should contain:** sheets.py, bigquery.py, csv.py

**Rules:** import only from `socialpipe_ports`. Credentials are fetched through `SecretsProvider` using a secret name from config, never hard-coded.
