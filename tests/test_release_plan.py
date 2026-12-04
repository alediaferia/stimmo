"""scripts/release_plan.py decides between an automatic patch release, the weekly train, or none."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "release_plan.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("release_plan", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["release_plan"] = module  # dataclasses resolve annotations through sys.modules
    spec.loader.exec_module(module)
    return module


rp = _load_script()
C = rp.Commit


def _decide(*commits):
    return rp.plan("v1.0.0", list(commits)).decision


def test_runtime_dependabot_bump_alone_is_a_patch():
    assert (
        _decide(
            C(
                "a" * 40,
                "chore(deps): bump fastapi from 1.0.0 to 1.1.0 (#1)",
                ("pyproject.toml", "uv.lock"),
            )
        )
        == "patch"
    )


def test_docker_image_bump_is_a_patch():
    assert (
        _decide(
            C("a" * 40, "chore(deps): bump python from 3.13.1-slim to 3.13.2-slim", ("Dockerfile",))
        )
        == "patch"
    )


def test_dev_dependency_bump_does_not_release():
    assert (
        _decide(
            C(
                "a" * 40,
                "chore(deps-dev): bump ruff from 0.1.0 to 0.1.1",
                ("pyproject.toml", "uv.lock"),
            )
        )
        == "none"
    )


def test_actions_bump_does_not_release():
    # Dependabot also says chore(deps) for GitHub Actions; the files decide.
    assert (
        _decide(
            C(
                "a" * 40,
                "chore(deps): bump actions/checkout from 6 to 7",
                (".github/workflows/ci.yml",),
            )
        )
        == "none"
    )


def test_docs_and_ci_only_does_not_release():
    assert (
        _decide(
            C("a" * 40, "docs: update README", ("README.md",)),
            C("b" * 40, "ci: tweak workflow", (".github/workflows/ci.yml",)),
            C("c" * 40, "test: add a case", ("tests/test_x.py",)),
        )
        == "none"
    )


@pytest.mark.parametrize(
    "subject, files",
    [
        ("feat(web): new page", ("src/stimmo/web/app.py",)),
        ("chore: tidy", ("src/stimmo/models.py",)),
        # A human-written dependency change is reviewed in the weekly train, not auto-released.
        ("fix(deps): pin pandas below 4", ("pyproject.toml", "uv.lock")),
        # A Dependabot-titled commit that also touches code is not a plain bump.
        ("chore(deps): bump mcp from 1.0.0 to 2.0.0", ("uv.lock", "src/stimmo/mcp/tools.py")),
    ],
)
def test_any_code_change_goes_to_the_train(subject, files):
    runtime = C("a" * 40, "chore(deps): bump fastapi from 1.0.0 to 1.1.0", ("uv.lock",))
    assert _decide(runtime, C("b" * 40, subject, files)) == "train"


def test_previous_bump_commit_is_ignored():
    assert (
        _decide(
            C(
                "a" * 40,
                "bump: version 1.0.0 → 1.0.1",
                ("pyproject.toml", "uv.lock", "CHANGELOG.md"),
            )
        )
        == "none"
    )


def test_end_to_end_on_a_real_repository(tmp_path, monkeypatch):
    # Run from a git hook, GIT_DIR / GIT_INDEX_FILE / GIT_WORK_TREE point at the
    # real repository and would win over cwd: clear them so nothing below can
    # touch it.
    for var in [v for v in os.environ if v.startswith("GIT_")]:
        monkeypatch.delenv(var)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (tmp_path / "uv.lock").write_text("a\n")
    git("add", ".")
    git("commit", "-qm", "init")
    git("tag", "v1.0.0")
    (tmp_path / "uv.lock").write_text("b\n")
    git("commit", "-qam", "chore(deps): bump httpx2 from 2.0.0 to 2.0.1 (#5)")

    monkeypatch.chdir(tmp_path)
    plan = rp.plan(rp._git("describe", "--tags", "--abbrev=0").strip(), rp.commits_since("v1.0.0"))
    assert plan.decision == "patch"
    assert plan.last_tag == "v1.0.0"
    assert len(plan.runtime_deps) == 1
