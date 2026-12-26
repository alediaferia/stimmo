---
description: Triage every open Dependabot PR in stimmo — rebase, review, fix or escalate, never leave one silent
---

# Dependabot triage

Loop 5 (product improvement) of the software factory, run twice a week by a scheduled task
(Monday afternoon, after Dependabot's Monday batch has had its CI, and Thursday). The tiers are in
`CONTRIBUTING.md`, "How work flows". This run makes sure that **every open Dependabot PR
leaves the run in a known state**. It assesses each PR's risk itself and merges the low-risk ones
without asking (step 5). It verifies the medium- and high-risk ones by running the site locally
(step 6), merges the medium-risk ones that verification finds identical to `main`, and so the
owner hears only about PRs that already carry a full assessment and need a yes or no.

Patch updates to Python packages and Docker images are T0 and merge themselves
(`.github/workflows/dependabot-automerge.yml`). This run handles everything else, and the T0 PRs
that did not merge.

## Rules

- Use `gh api` (REST) only. Work on `alediaferia/stimmo`; this repository is public, so nothing
  from `stimmo-growth` or `stimmo-content` goes into a comment, PR or commit here.
- **Merge only what step 5 rates low risk, and only through its gates, plus the medium-risk PRs
  that step 6 verified clean (step 6, "Merging a verified medium-risk PR").** Never merge a
  high-risk PR, a T2 PR, a PR whose verification found a difference, or the Python runtime PR
  from step 9. Never push to `main`, never push
  to a `dependabot/*` branch: a push there stops Dependabot from rebasing it, and a fix goes on
  its own branch.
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
"No Dependabot PRs open." and stop, unless step 9 is due this run: then do step 9 alone.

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

**Risk:** low | medium | high, with the one-line reason
**Verdict:** merged by the factory | verified locally, ready for your decision | needs a fix (#N) | decision needed | waiting on rebase
**What changed that matters to stimmo:** 1–4 bullets, each naming the stimmo file it touches, or
"nothing in the release notes touches stimmo's usage" with the list of call sites checked.
**Checked:** release notes link(s); call sites; CI at <short sha>; for medium/high, the local
verification of step 6 (suite, pip-audit, page diff, browser flows).
```

The release notes and call sites must be read, with no breaking change that touches stimmo,
before a PR can be rated anything but high.

## 5. Risk, and merging the low-risk ones

Rate every green PR. A PR that fits two rows takes the higher one.

| Risk | What fits |
|---|---|
| **Low** | A dev or test-only Python package (`[dependency-groups] dev`, not in `uv export --no-dev`). A GitHub Action whose new version ran green in PR CI (`ci.yml`, `security.yml`), and whose uses in workflows PR CI never runs (`release.yml`, `rates-freshness.yml`) pass only inputs that PR CI also exercised: setup-uv with no inputs or `enable-cache` qualifies; a `checkout` with `repository`, `token` and `path` in `release.yml` does not, because no PR job runs that combination. Lockfile changes only to dev packages. |
| **Medium** | A minor of a runtime Python package, or a change to any runtime transitive dependency (check the lockfile diff, as #105 moved Starlette 1.3 → 1.10). A GitHub Action used only in `release.yml` or another workflow that PR CI never runs, or used there with inputs PR CI does not exercise, since its first real run is a release. Step 6's site checks do not cover it: say so, recommend merging just before a release, and watch that release. |
| **High** | Every T2 (runtime major, Python runtime, `requires-python`). Anything whose release notes list a breaking change that touches a stimmo call site. A security-relevant runtime package (auth, crypto, parsing of user input) with a behaviour change. |

**Merge a low-risk PR yourself, without notifying the owner,** only when all of these hold:

1. Every check run at the head SHA succeeded. If the `Security` workflow (`deps-audit`) did not
   run there, because the PR predates it, run the same audit locally on the merge result:
   `uv export --frozen --all-extras --all-groups --no-emit-project --format requirements-txt`, then
   `uvx pip-audit==2.10.1 --strict --disable-pip --require-hashes -r <file>`,
   plus the `--ignore-vuln` flags `security.yml` carries on `main`, and no others.
2. `mergeable_state` is `clean`. If the PR changes `uv.lock` and its base is behind `main`, merge
   `origin/main` and the PR branch in a local worktree. Then run `uv sync --frozen --all-extras
   --dev`, `uv run ruff check`, `uv run ruff format --check` and `uv run pytest` there: the PR's
   CI tested the old base.
3. The review in step 4 found no breaking change that touches stimmo.

Merge with `PUT repos/alediaferia/stimmo/pulls/{n}/merge`, `merge_method=squash` and
`sha=<head sha>`, so a push after the check makes the merge fail instead of landing untested
code. Set the triage comment's verdict to "merged by the factory". If the merge leaves another
Dependabot PR conflicted, that is expected: Dependabot rebases it, and the next run picks it up.

## 6. Verify the medium- and high-risk ones locally

Verify them. A high-risk PR is never merged by this run: the owner decides from the comment
alone. A medium-risk PR that passes verification is merged by this run (see the end of this step).

1. In a worktree of `origin/main` merged with the PR branch, run the checks in step 5, point 2,
   and the `pip-audit` in point 1.
2. Run the site twice, side by side: `main` and the merge result, each with
   `STIMMO_CONTENT_DIR` pointing at a checkout of the private content repo's `content/`
   directory (read-only, never copied into this repository or a comment), on separate
   `STIMMO_PORT`s.
3. Fetch every `<loc>` in `main`'s `/sitemap.xml`, plus `/it/`, `/en/`, every guide, a 404 path
   and `POST /{lang}/import` with a small and an over-limit body, from both servers. Compare the
   status codes and the bodies, after replacing the host and port in absolute URLs. Any
   difference is named in the comment.
4. In a browser (Playwright's Chromium in a cloud run; the owner's browser when the run has their
   computer), on both servers: load the home page, a zone page, a neighbourhood page, a guide and
   the cost calculator with a query string, then submit the estimate form for a Milan address.
   Collect console errors and every 4xx/5xx from the app. In a cloud run, Nominatim is usually not
   reachable: fill the hidden `lat`/`lon` fields so the estimate skips geocoding. Compare the
   zone, the euro figures and the verdict between the two servers, and take a screenshot of the
   result page.
5. `POST /mcp` an `initialize` request to both servers and compare.
6. **Screenshots, linked from the PR as confirmation.** Every PR left for the owner's decision
   gets screenshots of its merge-result build from the `dependabot-screenshots.yml` workflow,
   which runs on every Dependabot PR that touches `uv.lock`, `pyproject.toml` or the
   `Dockerfile`. For any other PR, or to refresh after a rebase, dispatch it with
   `gh api -X POST repos/alediaferia/stimmo/actions/workflows/dependabot-screenshots.yml/dispatches
   -f ref=main -f inputs[pr]=<N>`. It runs the app with only the synthetic guide in
   `scripts/screenshots/`, never the private content, takes home, the estimate result, a zone
   page with its map, a neighbourhood page, the cost calculator (IT and EN) and the guide at
   1280×900 with `deviceScaleFactor: 2`, and fails on any non-200 page or app error. Its artifact
   `screenshots-pr-<N>-<sha>` (with `report.json`) is kept 30 days. Download it and look at each
   image, then link the run and the artifact from the triage comment, with the head SHA it was
   taken at. **Never commit screenshots to any branch.** A red screenshot run is a finding: name
   it in the comment. A PR with no browser-visible change, such as an Action used only in
   `release.yml`, says "no screenshots: the change is not visible in the site" instead.

Set the verdict to "verified locally, ready for your decision" when nothing differs. Otherwise set
it to "decision needed", with what differs. Put the recommendation (merge, wait, or pin with a
reason) in the comment.

**Merging a verified medium-risk PR** (owner's standing instruction, 2026-12-17). Merge it in the
same run, without asking, when all of these hold:

1. Step 5 rates it medium, not high, and it is not T2.
2. Points 1–6 above found nothing that differs from `main`, the screenshot run is green, and the
   recommendation is "merge". A GitHub Action used only in a workflow PR CI never runs is not
   covered by these checks, so it is not merged here: it stays with the owner, to merge just
   before a release.
3. Every gate of step 5 passes at the head SHA.
4. The verification was done at the current head SHA against the current `main`. A verification
   from an earlier run still counts if neither has moved since; otherwise verify again.

Merge it exactly as step 5 says (squash, `sha=<head sha>`) and set the verdict to "merged by the
factory (medium risk, verified in step 6)". List in the run's summary only the PRs this run did
not merge: those are the only PRs the owner hears about.

## 7. Fix (red PRs)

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

## 8. Age

A PR whose verdict has been "verified locally, ready for your decision" for 14 days or more, or
"decision needed" for 7, goes at the top of the summary: the Monday heartbeat lists it in the owner
queue.

## 9. Python runtime readiness (first run of each month)

Moving the Python runtime is the factory's job, not the owner's. Dependabot is told to ignore
`python` minor and major tags (`.github/dependabot.yml`), because its PR moves only the
`runtime` stage of the `Dockerfile`. The `builder` stage then still builds a virtualenv for the
old Python, and the image does not start (#98). Run this step on the first run of each calendar
month, whether or not any Dependabot PR is open.

**Target.** The current runtime is the Python in the `builder` image tag
(`ghcr.io/astral-sh/uv:python3.X-trixie-slim`). The target is the next minor, 3.(X+1). Go one
minor at a time, never skipping one. Stop at "not yet" unless all of these hold:

1. 3.(X+1) has a final release (not alpha, beta or rc) on python.org, and both images exist:
   `python:3.(X+1)-slim` and `ghcr.io/astral-sh/uv:python3.(X+1)-trixie-slim`. The builder
   uses the same Debian release as `python:3.(X+1)-slim` (trixie since 3.15: astral publishes
   no bookworm image for 3.15, and the owner chose trixie on 2026-12-18). If the runtime image
   ever moves to a newer Debian, move the builder with it in the same PR.
2. Every runtime dependency in `uv.lock` (`uv export --frozen --no-dev`) has a cp3(X+1) wheel
   for `manylinux` x86_64, or is pure Python or abi3, **either at its locked version or at a
   newer release** that `uv lock --upgrade-package <name>` can reach within the constraints in
   `pyproject.toml`. List any package that has neither by name and version. The geo stack
   (numpy, shapely, pyproj, pyogrio, pandas, geopandas) is usually last.
3. On a branch, with only the upgrades that point 2 needs, `uv sync --python 3.(X+1)
   --all-extras --dev` installs without building anything from source, and
   `uv run --python 3.(X+1) pytest`, `uv run ruff check` and `uv run ruff format --check` pass.

**Not yet.** Keep one open issue titled `Python 3.(X+1) runtime readiness`, labelled
`loop:product` and `tier:t2`. Create it the first time, then edit it each month; never open a
second one. It lists the date checked, what is blocking (the failed point, and the packages from
point 2 by name and version), and the upstream release that would unblock each package where one
is named. Nothing else happens. Close it when the upgrade PR merges.

**Ready.** Open one PR from `claude/python-3.(X+1)-runtime`. It is T2 and is never merged by the
factory. It holds, in one PR:

- `Dockerfile`: the `builder` and `runtime` stages moved to 3.(X+1) **together**.
- `uv.lock`: only the upgrades that point 2 needed, each listed in the body with its reason.
- `pyproject.toml`: add the `Programming Language :: Python :: 3.(X+1)` classifier. Leave the
  `requires-python` floor and `.python-version` (the Python CI tests on) as they are. Raising
  either is a separate T2 decision. Say so in the body.
- The body: the readiness evidence from points 1–3, and the test result under 3.(X+1). Say
  whether the image was built. If this environment has a Docker daemon, run `docker build .` and
  `docker run --rm <image> python -c "import stimmo.web.app"`. If it does not, say so: the first
  real build is then the next release, so recommend tagging soon after the merge and watching it.

Title `build(docker): move the Python runtime to 3.(X+1)`, labels `dependencies`,
`loop:product`, `tier:t2`. Assign it to `alediaferia` and request their review. Link it from the
readiness issue. If the PR is already open, check its CI and keep it current. Never open a
second one.

## Output

End the run with one line per PR, oldest first:

`#N <dependency> <from> → <to> · tier · verdict · link to fix PR if any`

then one line with the counts: merged by the factory, verified and waiting for the owner, needs a
fix (with the fix PR), decision needed, waiting on rebase. The owner reads only the PRs that are not
merged; a run that merged everything and has nothing for the owner says so in one line.

In a run that did step 9, add one more line:
`Python runtime 3.X → 3.(X+1) · not yet (<what blocks>) | upgrade PR #N` with a link to the
issue or the PR.
