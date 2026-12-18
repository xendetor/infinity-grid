---
on:
  workflow_dispatch:
permissions:
  contents: read
  actions: read
  issues: read
  pull-requests: read
engine: copilot
tools:
  github:
    toolsets: [repos, issues, pull_requests, actions]
timeout-minutes: 10
---

# Read-only Dynamic Trailing CI diagnosis

Inspect the latest failed `Dynamic trailing regression tests` GitHub Actions run on branch `development/dynamic-trailing` in `xendetor/infinity-grid`.

If no failing run exists, report that no failure was found and stop. Otherwise identify the failing test, likely root cause, and the smallest safe fix. Use repository code and GitHub Actions evidence. Never invent test outcomes.

Do not modify files, open or merge pull requests, trigger workflows, write issues, access production secrets, or place Kraken orders. Do not inspect or modify `master` or the upstream repository. Keep existing strategies intact and Docker Compose as the only strategy configuration surface.

Report a concise diagnosis and suggested patch locations in the workflow run output only. This workflow is intentionally read-only and must be compiled with `gh aw compile trailing-ai-diagnosis` before it can execute. It must not be enabled for automatic execution until the Copilot Free entitlement and authentication have been validated in a controlled manual run.
