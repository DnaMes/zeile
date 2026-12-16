# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""Tests for the atomic release publishing in .github/workflows/release.yml."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

yaml = pytest.importorskip("yaml")

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def _load_workflow() -> dict[str, Any]:
    with open(WORKFLOWS / "release.yml", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def test_creation_step_marks_release_as_draft() -> None:
    workflow = _load_workflow()
    create_step = next(
        step
        for step in workflow["jobs"]["validate-and-package"]["steps"]
        if step.get("name") == "Publish GitHub release"
    )
    assert "--draft" in create_step["run"]


def test_draft_false_appears_only_as_last_step_of_attach_packages() -> None:
    workflow = _load_workflow()
    occurrences: list[tuple[str, str]] = []
    for job_name, job in workflow["jobs"].items():
        steps = job.get("steps") or []
        for index, step in enumerate(steps, start=1):
            text = str(step.get("run", ""))
            if "--draft=false" in text:
                occurrences.append((job_name, str(step.get("name", f"step {index}"))))
                if job_name == "attach-packages":
                    assert index == len(steps), "publishing must be the last step"
    assert occurrences == [("attach-packages", "Publish the release")]


def test_needs_chain_keeps_strict_dependencies() -> None:
    workflow = _load_workflow()
    needs = set(workflow["jobs"]["attach-packages"]["needs"])
    assert needs == {"packages", "desktop", "appimage"}
    assert workflow["jobs"]["desktop"]["needs"] == "validate-and-package"
    assert workflow["jobs"]["appimage"]["needs"] == "validate-and-package"
    assert workflow["jobs"]["packages"]["needs"] == "validate-and-package"


def test_no_job_runs_on_always() -> None:
    workflow = _load_workflow()
    for job_name, job in workflow["jobs"].items():
        assert "if" not in job, f"{job_name} must not use if: always()"
        for step in job.get("steps") or []:
            condition = str(step.get("if", ""))
            assert "always()" not in condition, f"{job_name} step must not be always()"


# GitHub-hosted runner labels, spelled out: a prefix match would let a custom label
# such as "ubuntu-homelab" through. Extend this list when GitHub adds an image.
_HOSTED_LABELS = frozenset(
    {
        "ubuntu-latest",
        "ubuntu-24.04",
        "ubuntu-22.04",
        "windows-latest",
        "windows-2025",
        "windows-2022",
        "macos-latest",
        "macos-15",
        "macos-15-intel",
        "macos-14",
        "macos-13",
    }
)
_MATRIX_REF = re.compile(r"\$\{\{\s*matrix\.(\w+)\s*\}\}")


def _runner_labels(job: dict[str, Any]) -> list[str]:
    """Every runner label a job can end up on; raises ValueError if it cannot tell."""
    runs_on = job.get("runs-on")
    if not isinstance(runs_on, str):
        raise ValueError(f"runs-on must be one plain label, got {runs_on!r}")
    ref = _MATRIX_REF.fullmatch(runs_on.strip())
    if ref is None:
        return [runs_on]
    matrix = (job.get("strategy") or {}).get("matrix") or {}
    values = list(matrix.get(ref.group(1)) or [])
    values += [i[ref.group(1)] for i in matrix.get("include") or [] if ref.group(1) in i]
    if not values:
        raise ValueError(f"cannot resolve {runs_on!r} from the job's matrix")
    return values


def _unhosted(job: dict[str, Any]) -> list[str]:
    try:
        labels = _runner_labels(job)
    except ValueError as exc:
        return [str(exc)]
    return [label for label in labels if str(label) not in _HOSTED_LABELS]


@pytest.mark.parametrize(
    "job",
    [
        {"runs-on": "self-hosted"},
        {"runs-on": "ubuntu-homelab"},
        {"runs-on": "macos-self-built"},
        {"runs-on": ["self-hosted", "linux"]},
        {"runs-on": {"group": "homelab"}},
        {
            "runs-on": "${{ matrix.os }}",
            "strategy": {"matrix": {"os": ["ubuntu-24.04", "x"]}},
        },
        {"runs-on": "${{ matrix.os }}"},
        {"runs-on": "${{ vars.RUNNER }}"},
        {},
    ],
)
def test_the_runner_check_rejects_anything_but_github_hosted_labels(job: dict) -> None:
    assert _unhosted(job)


def test_the_runner_check_accepts_hosted_labels_and_matrices() -> None:
    assert not _unhosted({"runs-on": "ubuntu-latest"})
    matrix = {"matrix": {"os": ["ubuntu-24.04", "windows-2025", "macos-15"]}}
    assert not _unhosted({"runs-on": "${{ matrix.os }}", "strategy": matrix})


def test_no_workflow_can_reach_a_self_hosted_runner() -> None:
    # Public repo: a self-hosted runner would run fork-PR code on the owner's own machine.
    files = sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")])
    assert files, f"no workflow files found under {WORKFLOWS}"
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert "self-hosted" not in text, path
        assert "CI_RUNNER_LABELS" not in text, path
        jobs = yaml.safe_load(text).get("jobs") or {}
        assert jobs, f"{path} defines no jobs"
        for name, job in jobs.items():
            if "uses" in job:  # a reusable workflow: its own file is checked here too
                assert str(job["uses"]).startswith("./.github/workflows/"), name
                continue
            assert not _unhosted(job), f"{path.name}: job {name!r} -> {_unhosted(job)}"


def test_desktop_packages_ride_the_release_with_checksums() -> None:
    release = _load_workflow()
    assert release["jobs"]["desktop"]["uses"] == "./.github/workflows/build-desktop.yml"
    attach = release["jobs"]["attach-packages"]["steps"]
    upload = next(
        step for step in attach if "gh release upload" in str(step.get("run", ""))
    )
    for suffix in ("zip", "exe", "dmg"):
        assert f"*.{suffix}" in upload["run"], suffix

    with open(WORKFLOWS / "build-desktop.yml", encoding="utf-8") as fh:
        build = yaml.safe_load(fh)
    triggers = build.get(True) or build["on"]  # PyYAML reads the key `on` as True
    assert {"push", "pull_request", "workflow_call"} <= set(triggers)
    assert build["jobs"]["windows"]["runs-on"] == "windows-latest"
    assert build["jobs"]["macos"]["runs-on"] == "${{ matrix.runner }}"
    runners = {m["runner"] for m in build["jobs"]["macos"]["strategy"]["matrix"]["include"]}
    assert all(r.startswith("macos-") for r in runners)
    for job in build["jobs"].values():
        steps = " ".join(str(step.get("run", "")) for step in job["steps"])
        assert "--self-test" in steps, "every package job smoke-tests the built binary"


def test_appimage_rides_the_release_with_checksums() -> None:
    release = _load_workflow()
    assert release["jobs"]["appimage"]["uses"] == "./.github/workflows/build-appimage.yml"
    attach = release["jobs"]["attach-packages"]["steps"]
    sums = next(s for s in attach if "sha256sum" in str(s.get("run", "")))
    assert "sha256sum *.deb *.rpm" in sums["run"] and "*.AppImage" in sums["run"]
    assert "AppImage" in sums["run"].split("sha256sum")[0], "a re-run must drop old lines"
    upload = next(s for s in attach if "gh release upload" in str(s.get("run", "")))
    assert "pkgs/*.AppImage" in upload["run"]


def test_appimage_is_built_in_debian_and_started_elsewhere_with_the_sandbox_on() -> None:
    with open(WORKFLOWS / "build-appimage.yml", encoding="utf-8") as fh:
        build = yaml.safe_load(fh)
    triggers = build.get(True) or build["on"]  # PyYAML reads the key `on` as True
    assert {"push", "pull_request", "workflow_call"} <= set(triggers)
    assert re.fullmatch(r"debian:13@sha256:[0-9a-f]{64}", build["env"]["BASE_IMAGE"])
    assert "container" not in build["jobs"]["build"], (
        "the build runs in a docker run of BASE_IMAGE"
    )
    assert "$BASE_IMAGE" in str(build["jobs"]["build"]["steps"])
    script = (
        WORKFLOWS.parent.parent / "packaging" / "appimage" / "build-appimage.sh"
    ).read_text(encoding="utf-8")
    assert re.search(r"^readonly DEBIAN_SNAPSHOT=\d{8}T\d{6}Z$", script, re.M)
    assert "snapshot.debian.org/archive/debian/$DEBIAN_SNAPSHOT/" in script
    assert "share/doc/$pkg/copyright" in script
    assert build["jobs"]["smoke"]["needs"] == "build"
    images = set(build["jobs"]["smoke"]["strategy"]["matrix"]["image"])
    assert {"fedora:43", "ubuntu:24.04"} <= images, "the smoke must leave the build distro"
    # The sandbox is the point: no script of the AppImage may switch it off. The smoke test
    # only `unset`s the variable, and it fails unless a bwrap process was seen.
    root = WORKFLOWS.parent.parent / "packaging" / "appimage"
    for script in sorted(root.glob("*.sh")):
        for line in script.read_text(encoding="utf-8").splitlines():
            code = line.split("#", 1)[0]
            if "WEBKIT_DISABLE_SANDBOX" in code:
                assert code.strip().startswith("unset "), f"{script.name}: {line}"
    smoke = (root / "smoke-appimage.sh").read_text(encoding="utf-8")
    assert "sandbox-seen" in smoke
    assert "Seccomp:[[:space:]]*2" in smoke, "the smoke must require the seccomp filter"
    assert "for name in smoke.md python3 bwrap sh; do" in smoke, "files named like programs"


def test_appimage_entry_runs_zeile_only_and_the_wrapper_keeps_the_filter() -> None:
    root = WORKFLOWS.parent.parent / "packaging" / "appimage"
    apprun = (root / "AppRun.sh").read_text(encoding="utf-8")
    assert 'exec "$APPDIR/bin/zeile" -- "$@"' in apprun
    assert "ARG0" not in apprun and "$1" not in apprun, "no dispatch on the arguments"
    wrapper = (root / "bwrap-wrapper.sh").read_text(encoding="utf-8")
    code = "\n".join(line.split("#", 1)[0] for line in wrapper.splitlines())
    assert "seccomp" not in code, "the wrapper must leave WebKit's filter alone"
    assert 'exec "$APPDIR/bin/bwrap-real" --args "$fd"' in wrapper
