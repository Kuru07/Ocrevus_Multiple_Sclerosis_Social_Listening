# appscript/guard

**Purpose:** Guard layer, which decides "is it safe to apply". Runs after the contract passes.

**Should contain:**
- `permissions.gs`: role-based rules (who may edit prompts vs connections)
- `diff.gs`: diff against the live version
- `dryRun.gs`: dry-run on a small sample from `gold/`
- `approvals.gs`: approval step for risky changes
- `locks.gs`: run locking and rate limiting
- `audit.gs`: audit log
- `promptGuard.gs`: token limit, secret scan, role check for prompts
