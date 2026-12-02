# appscript/publisher

**Purpose:** Publishes validated, approved config.

**Should contain:**
- `configStore.gs`: writes the versioned config to GCS, Drive or git
- `dispatch.gs`: calls GitHub `workflow_dispatch` with `pipeline_id` and `config_version`
