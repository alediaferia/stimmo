---
description: Triage every open Dependabot PR in stimmo — rebase, review, fix or escalate, never leave one silent
---

# Dependabot triage

Loop 5 (product improvement) of the software factory, run twice a week by a scheduled task
(Monday afternoon, after Dependabot's Monday batch has had its CI, and Thursday). The tiers are in
`CONTRIBUTING.md`, "How work flows". This run does not replace them: it makes sure that **every
open Dependabot PR leaves the run in a known state**, so the owner's queue holds only PRs that
are ready for a decision.

Patch updates to Python packages and Docker images are T0 and merge themselves
(`.github/workflows/dependabot-automerge.yml`). This run handles everything else, and the T0 PRs
that did not merge.

## Rules

- Use `gh api` (REST) only. Work on `alediaferia/stimmo`; this repository is public, so nothing
  from `stimmo-growth` or `stimmo-content` goes into a comment, PR or commit here.
- **Never merge a T1 or T2 PR, never push to `main`, never push to a `dependabot/*` branch.**
  A push to Dependabot's branch stops Dependabot from rebasing it; a fix goes on its own branch.
- Never skip, disable or loosen a test, a check, `pip-audit` or a pinned SHA to get green.
- **One comment per PR, kept up to date.** The triage comment starts with
  `<!-- factory:dependabot-triage -->`. If one exists, edit it
  (`PATCH repos/alediaferia/stimmo/issues/comments/{id}`); do not add a second one. End it with
  the footer from the session's GitHub rules.
- Labels: every Dependabot PR leaves the run with exactly one `tier:*` label.

## 1. Inventory

List open PRs by `dependabot[bot]`. For each, record: title, files changed, head SHA, age,
mergeable state, and the conclusion of every check run at the head SHA
(`repos/alediaferia/stimmo/commits/{sha}/check-runs`). If none are open, say
"No Dependabot PRs open." and stop.

## 2. Tier

| Update | Tier |
|---|---|
| Patch of a Python package or Docker image tag (same major.minor, same suffix) | T0 |
| Minor of a Python package (for a 0.x package, a change of the second number: read its release notes as you would a major's) | T1 |
| Any GitHub Actions update, any version | T1 |
| Major of a Python package; any Python runtime change in the `Dockerfile` (`3.13-slim` → `3.14-slim` is a runtime upgrade, not a patch); a change to the `requires-python` floor | T2 |

Set the `tier:*` label to match, removing a wrong one.

## 3. Unblock

- **Conflicted or behind with failing checks caused by `main` moving:** comment
  `@dependabot rebase` (a separate, plain comment: Dependabot only reads its own commands), then
  move on. The next run picks it up.
- **Superseded** (a newer Dependabot PR bumps the same dependency): leave it; Dependabot closes it.
- **T0 still open with green checks at the head SHA:** the auto-merge did not fire. Read that
  workflow's run for the head SHA and report why in the triage comment. Do not merge by hand.
- **Checks never ran** at the head SHA (e.g. runner outage): one `@dependabot recreate` at most,
  then report.

## 4. Review (green PRs)

Read what actually changed between the two versions, from the project's own release notes or
changelog (GitHub releases, the changelog in the repo, PyPI). Then check it against stimmo:

- **Python package:** search stimmo for every import and call of the package
  (`grep -rn "<module>" src tests scripts`) and compare with the breaking changes, deprecations and
  behaviour changes listed. Check the lockfile diff for new transitive dependencies and for any
  dependency removed.
- **GitHub Action:** confirm the new pinned SHA is the commit of the tag in the version comment
  (`git ls-remote --tags https://github.com/<owner>/<action>`), check the release notes for a new
  runtime (`node24` etc.), renamed or removed inputs and outputs, and changed defaults, and compare
  with how each workflow uses the action. A workflow change is never T0.
- **Docker image:** check the image's release notes for the runtime; for a Python runtime change,
  run `uv run pytest` under that Python (`uv run --python 3.X pytest`) and list any wheel that does
  not exist for it.

Write the triage comment:

```
<!-- factory:dependabot-triage -->
**Factory triage — <date>** · tier:<t0|t1|t2>

**Verdict:** ready to merge | needs a fix (#N) | decision needed | waiting on rebase
**What changed that matters to stimmo:** 1–4 bullets, each naming the stimmo file it touches, or
"nothing in the release notes touches stimmo's usage" with the list of call sites checked.
**Checked:** release notes link(s); call sites; CI at <short sha>.
```

"Ready to merge" means: green CI at the head SHA, release notes read, no breaking change that
touches stimmo. Say so only when all three hold.

## 5. Fix (red PRs)

Read the failed job logs and find the cause. Then:

- **Cause in stimmo and the fix is small and confident** (a renamed API, a changed default, a
  type error, a test that relied on old behaviour): branch `claude/deps-<package>-<version>` from
  the Dependabot branch, add the fix with a regression test where it makes sense, run
  `uv run ruff check`, `uv run ruff format --check` and `uv run pytest`, and open a PR that
  carries both the bump and the fix: Conventional Commit title
  (`fix(deps): …` or `chore(deps): …`), labels `dependencies`, `loop:product` (or
  `loop:security` for Actions) and the same tier, assigned to `alediaferia`, body saying
  "Supersedes #N". Then close the Dependabot PR with a comment linking the new one (closing it
  also tells Dependabot not to reopen this version).
- **The fix needs a design change or the upgrade is T2:** do not write code. Set verdict
  "decision needed" and, in the comment, give the upgrade path in three lines: what breaks, what
  the change would be, and the recommendation (upgrade now, pin below with a reason, or wait for
  a named upstream release). If the owner should pin, say which constraint, in `pyproject.toml`.
- **The cause is upstream** (a broken release, a yanked wheel): say so with the upstream issue
  link; recommend waiting, and say what would unblock it.

If a fix PR from an earlier run is open, check its CI and update it; never open a second one.

## 6. Age

A PR whose verdict has been "ready to merge" for 14 days or more, or "decision needed" for 7, goes
at the top of the summary: the Monday heartbeat lists it in the owner queue.

## Output

End the run with one line per PR, oldest first:

`#N <dependency> <from> → <to> · tier · verdict · link to fix PR if any`

then one line with the counts: ready, needs a fix (with the fix PR), decision needed, waiting.
