# PRD-22489 · Code review

Status: frozen @ 436fdf5

## Round 1 · 2026-11-26 · reviewed cd42e20 (base 34eb533)

Verdict: approved

### Findings
1. [suggestion] src/datto_rmm_mcp/tools/jobs.py:166 — if Datto returns a non-list body for `/stdout` or `/stderr`, the output is silently empty (no error). Acceptable for the documented shape; consider logging or an explicit `*_unavailable` flag once the sandbox shows the real response.
2. [suggestion] src/datto_rmm_mcp/tools/jobs.py:35 — `_outcome` treats only a `failure` string as failed; once the sandbox confirms how Datto reports a non-zero exit, check the exact status values (the raw `job_status` and component `status` are returned next to `outcome` for this).

### Checks
- Scope matches the technical design: quick-job body fixed to the OpenAPI shape, additive `job_name`, new read-only `dattormm_get_job_result`, docstrings/instructions/README updated. No other tool behaviour changed.
- Credentials only from headers; the isolation test for the new tool (TC-DATTO-113) is present; no credentials in output.
- Unknown status is never reported as success; failure wins; stdout/stderr fetched only for finished jobs, tail-truncated at 8,000 chars.
- Tests follow the changes (tools/list snapshot, 12 new job tests); re-ran on the branch: pytest 67 passed, ruff clean.
- README `## MSPbots Connector` section not touched by this ticket; no Chinese text in the repo.
- Manual INT cases TC-DATTO-114..117 stay untested (need sandbox, lab agent, owl probe config): environment asks of this ticket, not a code defect.

## Round 2 · 2026-12-03 · reviewed 49c70c5 (base 08638f1)

Verdict: approved

### Findings
No new findings. Round 1 suggestions stay open as suggestions.

### Checks
- Range cd42e20...49c70c5 contains no code change: `git diff cd42e20 49c70c5 -- . ':!docs'` is empty; the only change since the last approved commit is one added note line in `docs/tickets/PRD-22489.md` (redo after INT test block).
- Code on the branch is identical to main @ 08638f1 (already merged); round 1 checks still hold.
- TC-DATTO-114..117 stay not run: environment asks of this ticket, not a code defect.

## Round 3 · 2026-12-03 · reviewed d13d430 (base 3e69c5a)

Verdict: approved

### Findings
No new findings. Round 1 suggestions stay open as suggestions.

### Checks
- Range 49c70c5...d13d430 contains no code change: the only change is one added note line in `docs/tickets/PRD-22489.md` (second redo after PM sign-off return).
- Code on the branch is identical to main @ 3e69c5a (already merged); round 1 checks still hold (pytest 67 passed, re-run by the dev leg on this commit).
- TC-DATTO-114..117 stay not run: environment asks of this ticket (Datto RMM sandbox, lab agent, test OU, owl probe settings), not a code defect.

## Round 4 · 2026-12-08 · reviewed 436fdf5 (base ff8bcda)

Verdict: approved

### Findings
1. [suggestion] README.md `## MSPbots Connector` — differs from `vendor-mcp-development/reference/readme-connector-section.md` only by the free/pricing lines the maintainer removed in `34eb533` (2026-11-23, before this ticket's first dev round; `halopsa-mcp` and `autotask-mcp` on `main` match it). Not introduced by this ticket and not touched here; update the skill template instead (dev handoff item 5).
Round 1 suggestions stay open as suggestions.

### Checks
- Range ff8bcda...436fdf5 (merge-base with `main` = ff8bcda) contains no code change: `git diff origin/main HEAD --stat -- . ':!docs'` is empty. Commits: `2e142a1` (design 3rd pass: frozen doc note, story points, TC-DATTO-114..117 test-data text) and `436fdf5` (dev re-run evidence and handoff).
- In the dev commit `436fdf5` the ledger changed only `evidence` fields (per-case comparison of `2e142a1` vs `436fdf5`); no case statement, step or result was altered by the dev leg. `PRD-22489.ac.json` parses as valid JSON.
- Code on the branch is identical to `main` @ ff8bcda (already merged and published to INT); round 1 checks still hold. Dev re-ran the gates on this code: pytest 67 passed, ruff check/format clean, live smoke `tools/list` 7 tools incl. `dattormm_get_job_result`, 401 without headers.
- No Chinese text in the repo (scan of the worktree, excluding `.git`); no credential values in the ticket docs (MB-13007 credentials are referenced only by where they are held).
- TC-DATTO-114..117 stay not run: they need the MB-13007 Datto RMM test account connected as `datto-rmm` on SOP 314's INT tenant, owl probe settings, and the lab OU / service account. Environment asks, not a code defect.
