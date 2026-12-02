# packs

**Purpose:** Pipeline packs: all business-facing configuration, one folder per pipeline. Packs contain data, not code.

| Folder | Role |
|---|---|
| `_template/` | Starting point copied by `tools/new_pack.py` |
| `ms-ocrevus/` | MS and Ocrevus social listening pack |
| `opioids/` | Reserved for a later pack; adding it needs no core change |

**Rules:** packs are versioned and hashed (`pack_version`), read by core at runtime and never imported. Config holds secret names, never keys. The pack loader should hash only the config files, prompts and gold set, and ignore these README files.
