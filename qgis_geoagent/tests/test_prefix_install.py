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


def _faked_install(tmp_path, monkeypatch, probe_output):
    """Run an install with subprocess faked; return pip's (command, env)."""
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, dict(kwargs["env"])))
        return subprocess.CompletedProcess(
            cmd, 0, probe_output if "-c" in cmd else "", ""
        )

    monkeypatch.setattr(deps_manager, "CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(deps_manager, "_find_python_executable", lambda: "python")
    monkeypatch.setattr(deps_manager.subprocess, "run", fake_run)
    ok, _ = deps_manager.install_packages_to_prefix(str(tmp_path / "p"), ["openai"])
    assert ok
    return calls[-1]


def test_prefix_install_leaves_host_packages_alone(tmp_path, monkeypatch):
    cmd, _ = _faked_install(tmp_path, monkeypatch, "\n")
    assert "--ignore-installed" in cmd


def test_missing_host_certifi_falls_back_to_pips_copy(tmp_path, monkeypatch):
    vendored = tmp_path / "pip" / "_vendor" / "certifi"
    vendored.mkdir(parents=True)
    (vendored / "__init__.py").write_text("")

    _, env = _faked_install(tmp_path, monkeypatch, f"{tmp_path / 'pip'}\n")

    assert os.path.isfile(os.path.join(env["PYTHONPATH"], "certifi", "__init__.py"))


def test_healthy_host_gets_no_pythonpath(tmp_path, monkeypatch):
    _, env = _faked_install(tmp_path, monkeypatch, "\n")
    assert "PYTHONPATH" not in env
