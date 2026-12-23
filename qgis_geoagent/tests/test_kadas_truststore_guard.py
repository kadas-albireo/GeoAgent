"""Tests for the KADAS guard against two stacked truststore copies."""

from __future__ import annotations

import importlib.util
import ssl
import sys
import types
from pathlib import Path

_GUARD = (
    Path(__file__).resolve().parents[2]
    / "kadas_geoagent"
    / "kadas_geoagent"
    / "_truststore_guard.py"
)


def _load_guard():
    # By path: importing the kadas_geoagent package needs KADAS.
    spec = importlib.util.spec_from_file_location("_truststore_guard", _GUARD)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_shares_the_injected_copy(monkeypatch):
    vendored = types.ModuleType("pip._vendor.truststore")
    context = type("SSLContext", (), {"__module__": "pip._vendor.truststore._api"})
    monkeypatch.setitem(sys.modules, "pip._vendor.truststore", vendored)
    monkeypatch.setitem(sys.modules, "truststore", types.ModuleType("truststore"))
    monkeypatch.setattr(ssl, "SSLContext", context)

    assert _load_guard().share_injected_truststore() is True
    assert sys.modules["truststore"] is vendored


def test_leaves_unpatched_ssl_alone(monkeypatch):
    standalone = types.ModuleType("truststore")
    monkeypatch.setitem(sys.modules, "truststore", standalone)
    monkeypatch.setattr(
        ssl, "SSLContext", type("SSLContext", (), {"__module__": "ssl"})
    )

    assert _load_guard().share_injected_truststore() is False
    assert sys.modules["truststore"] is standalone
