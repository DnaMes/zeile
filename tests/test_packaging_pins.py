# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""Packaging pin files must agree (network check is scripts/verify_packaging_pins.py)."""

from __future__ import annotations

import importlib.util
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
VERIFY = REPO / "scripts" / "verify_packaging_pins.py"


def _load_verify():
    spec = importlib.util.spec_from_file_location("verify_packaging_pins", VERIFY)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_submission_templates_exist() -> None:
    assert (REPO / "packaging" / ".SRCINFO").is_file()
    assert (REPO / "packaging" / "flatpak" / "com.erdlabs.zeile.flathub.yml").is_file()


def test_aur_and_flathub_pins_match_each_other() -> None:
    mod = _load_verify()
    # The published version, which trails pyproject.toml between a release commit
    # and the pins commit after its tag.
    version = re.search(
        r"^pkgver=(\S+)$", mod.PKGBUILD.read_text(encoding="utf-8"), re.MULTILINE
    ).group(1)
    pkg_sum, pkg_url = mod._pkgbuild_pin()
    src_sum = mod._srcinfo_pin()
    flat_sum, flat_url = mod._flathub_pin()
    expected = mod.TAG_ARCHIVE_URL.format(version=version)

    assert pkg_sum == src_sum == flat_sum
    assert pkg_url == expected
    assert f"::{expected}" in mod.SRCINFO.read_text(encoding="utf-8")
    assert flat_url == expected
    assert re.fullmatch(r"[a-f0-9]{64}", pkg_sum)


@pytest.mark.parametrize(
    "path",
    [
        REPO / "scripts" / "verify_packaging_pins.py",
        REPO / "scripts" / "stage-linux-submissions.sh",
    ],
)
def test_scripts_are_executable(path: Path) -> None:
    assert path.stat().st_mode & 0o111


def test_verify_script_help() -> None:
    subprocess.run(["python3", str(VERIFY), "--help"], check=True, capture_output=True)


def _install_line(manifest: Path) -> str:
    return next(
        line.strip()
        for line in manifest.read_text(encoding="utf-8").splitlines()
        if line.strip().startswith("- install -m 644 zeile.py")
    )


def test_flathub_installs_the_same_modules_as_the_local_manifest() -> None:
    flatpak = REPO / "packaging" / "flatpak"
    local = _install_line(flatpak / "com.erdlabs.zeile.yml")
    assert _install_line(flatpak / "com.erdlabs.zeile.flathub.yml") == local
    # Every shipped GTK-shell module must be installed (the desktop shell is not Linux).
    shipped = set(local.split()[4:-1])
    modules = {p.name for p in REPO.glob("*.py")} - {"zeile_desktop.py"}
    assert shipped == modules
