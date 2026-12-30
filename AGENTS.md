# Customs AI Checker development guidance

- Authority: PROJECT_CONSTITUTION.md → MASTER_SPEC.md → ARCHITECTURE.md →
  docs/DATA_SCHEMA.md / accepted ADRs → applicable task → code. Read relevant
  sections and the current implementation; report contradictions explicitly.
- Current Owner authorization (2026-12-03): complete the V1 technical application;
  Gemini performs independent review afterward. Implementation may proceed across
  dependent task boundaries, but this does not assert approval, merge, or closure
  of any task. Never write a reviewer decision on Gemini's behalf.
- Keep task IDs and business source policy. Missing mandatory AN, unknown source
  scope/revision/unit, unresolved critical coverage or missing catalog evidence must
  block readiness. Preserve source values; no invented measurements or legal rules.
- Reuse existing canonical schema and Invoice/Packing wire formats. Put proposed
  workflow extensions in separate versioned models; document compatibility decisions.
- Inspect Git status before editing, including untracked files. Preserve existing
  work. Never reset, clean, force-push, or overwrite unrelated changes.
- Owner permits commit/push/PR/merge. Publish only concrete tested changes, preserve
  history, and report review status honestly. Never claim independent approval from
  developer self-review. No real customer documents, secrets or databases in Git.
- Prefer local deterministic Python and current dependencies. No production agent
  swarm, automatic declaration transmission, or automatic HS/legal determination.
- Verification: `python -m pytest <focused paths> -q`, then full `python -m pytest -q`,
  and `git diff --check`. Use a fresh explicit writable `--basetemp` on Windows.
  Tests isolate database/uploads. Do not change old tests merely to make them pass.
- Optional evidence wrapper: `python scripts/harness_pytest.py --output-dir <new
  absolute directory outside the repository> -- <pytest arguments>`. It records
  actual outcomes, warnings, runtime, JUnit and logs; passing tests are not approval.
- Record failures, skips, environment blocks and unexecuted checks explicitly.
  Never copy historical test counts into a new test result. Keep standard logs private.
