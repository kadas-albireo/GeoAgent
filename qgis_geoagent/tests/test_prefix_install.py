"""Tests for the KADAS pip --prefix install path.

KADAS 3 on Windows crashed after an unpinned --upgrade install pulled an
untested dependency stack, mixed with a leftover venv from an older plugin.
These tests pin the three safeguards: the install is constrained, a new pinned
set gets a fresh prefix, and prefix mode never loads the venv.
"""

from __future__ import annotations

import os
import subprocess

from open_geoagent import deps_manager


def test_constraints_file_ships_with_pins():
    with open(deps_manager.PREFIX_CONSTRAINTS_FILE, encoding="utf-8") as f:
        pins = [line for line in f if line.strip() and not line.startswith("#")]
    assert pins
    assert all("==" in line for line in pins)
    names = {line.split("==")[0] for line in pins}
    assert {"openai", "strands-agents", "pydantic-core", "httpcore2"} <= names


def test_prefix_install_passes_constraints(tmp_path, monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(deps_manager, "_find_python_executable", lambda: "python")
    monkeypatch.setattr(deps_manager.subprocess, "run", fake_run)

    ok, _ = deps_manager.install_packages_to_prefix(str(tmp_path), ["openai"])

    assert ok
    install = calls[-1]
    i = install.index("--constraint")
    assert install[i + 1] == deps_manager.PREFIX_CONSTRAINTS_FILE
    assert install.index("--constraint") < install.index("openai")


def test_prefix_dir_changes_with_constraints(tmp_path, monkeypatch):
    constraints = tmp_path / "constraints.txt"
    constraints.write_text("openai==2.54.0\n")
    monkeypatch.setattr(deps_manager, "PREFIX_CONSTRAINTS_FILE", str(constraints))
    first = deps_manager.get_prefix_dir()

    constraints.write_text("openai==2.55.0\n")
    second = deps_manager.get_prefix_dir()

    assert first != second
    assert os.path.basename(first).startswith(f"prefix-{deps_manager.PYTHON_VERSION}-")


def test_prefix_mode_ignores_leftover_venv(tmp_path, monkeypatch):
    added = []
    monkeypatch.setattr(deps_manager, "venv_exists", lambda: True)
    monkeypatch.setattr(deps_manager, "get_venv_site_packages", lambda: "VENV")
    monkeypatch.setattr(deps_manager, "ensure_prefix_packages_available", lambda: False)
    monkeypatch.setattr(
        deps_manager, "_add_site_dir", lambda path: added.append(path) or True
    )

    monkeypatch.setenv("GEOAGENT_NO_VENV", "1")
    deps_manager.ensure_venv_packages_available()
    assert added == []

    monkeypatch.delenv("GEOAGENT_NO_VENV")
    deps_manager.ensure_venv_packages_available()
    assert added == ["VENV"]
