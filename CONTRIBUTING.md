# Contributing

## Setup

```sh
uv sync
uv run pytest        # run tests
uv run stimmo-web    # start the app on http://127.0.0.1:8000
```

Install pre-commit hooks (one-time):

```sh
uv tool install pre-commit
pre-commit install
pre-commit install --hook-type commit-msg
```

Two hooks are active: `gitleaks` (secret scanning, runs on `pre-commit`) and `commitizen` (message format, runs on `commit-msg`). CI runs the same checks on every push and PR.

## Key invariants

- **All coefficients live in `src/stimmo/valuation/adjustments.py`.** Do not scatter multipliers into the engine, models, or renderers.
- **The OMI band is the spine.** There is no comparable-listings logic — the absence is by design.
- **User-facing docs track the engine.** Any change under `src/stimmo/valuation/` that adds, removes, or renames a coefficient — or otherwise alters something quoted in the methodology copy — must be paired with the corresponding update to `src/stimmo/web/templates/about.html` (notably the pipeline step 05 description and the "no machine learning" principle block, which both enumerate the coefficient set). Pure magnitude tweaks that don't change the enumeration do not need a docs change.

## How work flows

stimmo is run as a small software factory: recurring loops (rules and costs, market data,
valuation calibration, content and search, product improvement, security) each open issues or
pull requests, and every change is assigned a review tier up front.

| Tier | Covers | What happens |
|---|---|---|
| T0 | Dependabot patch updates to Python packages and Docker base images | Lowest-risk tier: reviewed in bulk, may merge without a line-by-line read once CI is green |
| T1 | Minor dependency and GitHub Actions updates, data refreshes, cited benchmark updates, bug fixes, small features, security fixes | Pull request, reviewed by the maintainer |
| T2 | Statutory rate changes, any coefficient change in `valuation/adjustments.py`, new public routes, anything that relaxes an invariant, major upgrades | A short decision brief first; then built as T1 |

Issues and PRs carry a `loop:*` label (`rules`, `market`, `calibration`, `content`, `product`,
`security`) and a `tier:*` label (`t0`, `t1`, `t2`). Nothing reaches production except a merged
PR and a release tag, which the VPS pulls; no automation deploys directly.

Twice a week (Monday afternoon and Thursday) a scheduled run triages every open Dependabot PR
by following `.claude/commands/dependabot-triage.md`: it labels the tier, asks Dependabot to
rebase stale ones, reviews the release notes against stimmo's own usage and leaves one verdict
comment, and opens a fix PR when an update breaks the build. It also rates each PR's risk.
Low-risk ones (dev-only packages, Actions whose every use ran green in PR CI) it merges itself
after its gates. Medium- and high-risk ones it verifies by running `main` and the update side by
side; it merges a medium-risk one when nothing differs and every gate passes, and leaves the rest
for the maintainer with that evidence. It never merges a high-risk or T2 PR.

## Commit messages

Commits must follow [Conventional Commits](https://www.conventionalcommits.org/):

```text
feat: add construction era to breakdown table
fix: correct floor multiplier for ground-floor units
docs: update OMI semester reference
```

Common types: `feat`, `fix`, `docs`, `refactor`, `test`, `chore`. The `commit-msg` hook rejects non-conforming messages.

## Releases

Nothing reaches stimmo.it except a release tag: `release.yml` tests, builds and pushes
`:latest`, the VPS pulls it within ~5 minutes (rolling back by itself if the container is
unhealthy), and it files a `release:verify` issue. A scheduled Claude session with Claude in Chrome on
the owner's machine then checks that stimmo.it serves the new version and that the main page
families answer (CI runners cannot: Cloudflare blocks them). `scripts/release_plan.py` sorts what is unreleased since the last
tag, and that decides which path a release takes:

| Unreleased since the last tag | Path | Who approves |
|---|---|---|
| Only Dependabot bumps of runtime dependencies, plus anything that does not reach the image (docs, CI, tests, dev tools) | `release-auto.yml`: after every change to main (hourly as a backstop), once main has been quiet for 30 min, cuts a **patch** release and follows it live | Nobody: the gates are the approval (no open `ci-failure` or `release:hold` issue; lint, tests and `pip-audit` pass on the exact commit) |
| Any other change to `src/`, `Dockerfile`, `pyproject.toml` or `uv.lock` | **Weekly release PR**, Tuesday morning, opened by a scheduled run following `.claude/commands/release-train.md` | The owner, by merging it; `release-tag.yml` then tags and releases |
| Nothing that reaches the image | No release | |

Editorial content (`stimmo-content`) is baked in at build time, so it ships with whichever release
comes next. An urgent fix, security or a broken page, gets its release PR the same day, outside
the Tuesday train. To pause automatic releases, open an issue labelled `release:hold`; closing
it resumes them.

### Cutting a release by hand

```sh
uv run cz bump          # bumps version, updates CHANGELOG.md, creates git tag
git push origin main    # push the bump commit
git push origin vX.Y.Z  # push the tag — triggers the release workflow (test → build/push image → GitHub Release; the VPS pulls `:latest` itself, see `deploy/README.md`)
```

`cz bump` infers the semver increment from commits since the last tag (`feat` → minor, `fix` → patch, `BREAKING CHANGE` → major).

**Push the tag by name — `git push --follow-tags` will not do it.** `cz bump` creates a
*lightweight* tag (`annotated_tag` is not enabled in `[tool.commitizen]`), and `--follow-tags`
pushes annotated tags only. It silently pushes the commit and skips the tag, so the release
workflow — which triggers on `v[0-9]+.[0-9]+.[0-9]+` tag pushes — never fires, and the failure
looks like nothing happening at all. This bit v0.19.0.

Verify the tag actually landed before assuming a release is running:

```sh
git ls-remote --tags origin | grep vX.Y.Z
```

## Before pushing

```sh
uv run ruff check --fix
uv run ruff format
uv run pytest
```

## Reporting issues

Open a GitHub issue for data-quality bugs (wrong zone match, stale OMI data, coefficient disagreements, etc.). Please include the address, inputs, and the output you received.
