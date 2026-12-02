# frontend/appscript

**Purpose:** Apps Script (clasp) project where business users edit pack config and prompts.

**Flow:** UI -> contract layer ("is it valid?") -> guard layer ("is it safe?") -> publisher (writes versioned config and dispatches the run).

| Folder | Role |
|---|---|
| `contract/` | Generated schema contracts, validation, form generation |
| `guard/` | Permissions, diff, dry-run, approvals, locks, audit |
| `publisher/` | Writes versioned config, triggers GitHub Actions |
| `ui/` | Sidebar, menus, sheet tabs, prompt editor |
| `shared/` | Helpers used by several layers |

**Rule:** the Sheet or sidebar is only an editor; the versioned file in git or GCS is the source of truth.
