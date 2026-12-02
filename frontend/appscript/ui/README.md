# appscript/ui

**Purpose:** What the user sees.

**Should contain:** sidebar, menus, sheet tabs (`sidebar.gs`, `menus.gs`, `sheetTabs.gs`) and `promptEditor.gs` (loads the current `.md` prompt, lets the user edit it, sends it through contract and guard).

**Rule:** UI is generated from the contract where possible, so schema changes carry through.
