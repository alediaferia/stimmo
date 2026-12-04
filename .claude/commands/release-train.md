---
description: Open the weekly stimmo release PR when unreleased code is waiting — the owner's merge is the deploy
---

# Weekly release train

The slow path of the release loop (`CONTRIBUTING.md`, "Releases"), run by a scheduled task on
Tuesday mornings. Dependency-only releases do not wait for this: `release-auto.yml` ships them
hourly. This run handles every release that carries a code change, and the owner's merge of its
PR is the approval to deploy.

## Rules

- `gh api` (REST) only. This repository is public: nothing from `stimmo-growth` or
  `stimmo-content` goes into the PR, a commit or a comment.
- Never push a tag, never push to `main`, never dispatch `release.yml`. The PR is the whole
  output; `release-tag.yml` does the rest after the owner merges.
- One release PR at a time. If one is open (title starts with `bump: version`), update it to the
  current main as below and say so; do not open a second.

## 1. Decide

From a fresh clone of `main`, with tags:

```sh
uv run python scripts/release_plan.py
```

- `none` or `patch`: say "No release PR: <decision>." with the plan's output, and stop. (A
  `patch` that has not shipped means `release-auto.yml` is gated: name the gate it reported in its
  last run's summary, or the open `ci-failure` / `release:hold` issue.)
- `train`: go on.

## 2. Gates

Stop and report, without opening the PR, if any of these holds:

- an open issue labelled `ci-failure` or `release:hold`;
- the latest `CI` or `Security` run on `main` is not green;
- an open PR labelled `tier:t2` whose subject is already merged in part (a half-landed decision);
  name it.

Riskier T1 dependency PRs that the triage marked "ready to merge" (an Actions major, a minor of a
package stimmo calls directly) should be merged before the train so they ship in a watched
release. List them in the PR body under "Merge first?"; do not merge them yourself.

## 3. Open the release PR

```sh
git switch -c release/next
uv run cz bump --yes          # bump commit + CHANGELOG; the increment follows the commits
git tag -d "$(git describe --tags --exact-match HEAD)"   # the tag is made after the merge, not here
git push -u origin release/next --force-with-lease
```

`--force-with-lease` is allowed only on `release/next`, which only this run writes.

Open (or update) the PR from `release/next` to `main`:

- **Title**: exactly the bump commit's subject, `bump: version A → B`. The squash-merge keeps it,
  and `release-tag.yml` only acts on a commit whose message starts with `bump: version `.
- **Labels** `loop:product`, `tier:t1`; assigned to `alediaferia`.
- **Body**, in plain words for the owner:
  - **What users will notice**: one line per `feat`/`fix`/`perf` commit, as a visitor of
    stimmo.it would describe it, with its PR link. "Nothing visible" is a valid answer.
  - **Also in this release**: dependency updates and internal changes, one line each.
  - **Merge first?**: the ready T1 dependency PRs from step 2, or "none".
  - **After you merge**: "`release-tag.yml` tags vB and runs the release; the live check in your Chrome checks
    stimmo.it serves vB. A failure opens a `ci-failure` issue."

## Output

One line: the PR link and the version, or why there is no PR.
