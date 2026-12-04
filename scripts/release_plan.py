"""Decide what the next release of stimmo should be, from the commits since the last tag.

The software factory's release loop (CONTRIBUTING.md, "Releases") has two paths:

- ``patch``: every unreleased commit is either a Dependabot bump or leaves the image untouched,
  and at least one Dependabot bump changes what runs in production. The hourly
  ``release-auto.yml`` workflow cuts a patch release by itself.
- ``train``: at least one unreleased commit is a human (or agent) change to what runs in
  production. It waits for the weekly release PR, which the owner merges.
- ``none``: nothing unreleased reaches the image (docs, CI, tests, dev tooling).

A commit "reaches the image" when it touches one of ``IMAGE_PATHS``: the Dockerfile copies
``src/``, ``pyproject.toml`` and ``uv.lock`` into the build. ``deps-dev`` bumps change
``uv.lock`` too, but only for packages the image never installs, so they do not count.

Usage::

    uv run python scripts/release_plan.py            # human-readable
    uv run python scripts/release_plan.py --format github-output >> "$GITHUB_OUTPUT"

Pure git, no network. The last tag is ``git describe --tags --abbrev=0 --match 'v*'``.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass

IMAGE_PATHS = ("src/", "Dockerfile", "pyproject.toml", "uv.lock")
DEPENDABOT_RUNTIME = re.compile(r"^chore\(deps\): (bump|update) ")
DEPENDABOT_ANY = re.compile(r"^chore\(deps(-dev)?\): (bump|update) ")
DEPENDABOT_FILES = {"pyproject.toml", "uv.lock", "Dockerfile"}
BUMP_COMMIT = re.compile(r"^bump: version ")


@dataclass(frozen=True)
class Commit:
    sha: str
    subject: str
    files: tuple[str, ...]

    @property
    def reaches_image(self) -> bool:
        return any(f == p or f.startswith(p) for f in self.files for p in IMAGE_PATHS)


@dataclass(frozen=True)
class Plan:
    last_tag: str
    decision: str  # "patch" | "train" | "none"
    runtime_deps: list[str]
    code_changes: list[str]
    inert: list[str]


def classify(commit: Commit) -> str:
    """One of ``runtime_dep``, ``code``, ``inert``."""
    if not commit.reaches_image:
        return "inert"
    if DEPENDABOT_ANY.match(commit.subject) and set(commit.files) <= DEPENDABOT_FILES:
        return "runtime_dep" if DEPENDABOT_RUNTIME.match(commit.subject) else "inert"
    return "code"


def plan(last_tag: str, commits: list[Commit]) -> Plan:
    buckets: dict[str, list[str]] = {"runtime_dep": [], "code": [], "inert": []}
    for c in commits:
        if BUMP_COMMIT.match(c.subject):
            continue
        buckets[classify(c)].append(f"{c.sha[:7]} {c.subject}")
    if buckets["code"]:
        decision = "train"
    elif buckets["runtime_dep"]:
        decision = "patch"
    else:
        decision = "none"
    return Plan(last_tag, decision, buckets["runtime_dep"], buckets["code"], buckets["inert"])


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def commits_since(ref: str) -> list[Commit]:
    out = _git("log", "--no-merges", "--format=%x00%H%x1f%s", "--name-only", f"{ref}..HEAD")
    commits = []
    for block in out.split("\x00")[1:]:
        head, _, rest = block.partition("\n")
        sha, _, subject = head.partition("\x1f")
        files = tuple(line for line in rest.splitlines() if line.strip())
        commits.append(Commit(sha, subject, files))
    return commits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--format", choices=["text", "json", "github-output"], default="text")
    args = parser.parse_args(argv)

    last_tag = _git("describe", "--tags", "--abbrev=0", "--match", "v*").strip()
    result = plan(last_tag, commits_since(last_tag))

    if args.format == "json":
        print(json.dumps(asdict(result), indent=2))
    elif args.format == "github-output":
        print(f"decision={result.decision}")
        print(f"last_tag={result.last_tag}")
    else:
        print(f"Since {result.last_tag}: {result.decision}")
        for title, items in (
            ("Code changes (weekly release PR)", result.code_changes),
            ("Runtime dependency updates", result.runtime_deps),
            ("Not in the image", result.inert),
        ):
            if items:
                print(f"\n{title}:")
                print("\n".join(f"  {i}" for i in items))
    return 0


if __name__ == "__main__":
    sys.exit(main())
