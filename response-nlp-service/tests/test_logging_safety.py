"""Structured-logging safety.

`logging.Logger.makeRecord` raises KeyError when `extra` carries a key that
already exists on a LogRecord — it does not warn or drop. So a stray
`extra={"name": ...}` turns a log line into a crash at runtime, in exactly the
code path you were trying to observe. These tests make that a build failure
instead of a production one.
"""

from __future__ import annotations

import ast
import logging
import pathlib

import pytest

from app.core.logging import get_logger, safe_extra

APP = pathlib.Path(__file__).resolve().parent.parent / "app"

RESERVED = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {
    "message",
    "asctime",
    "taskName",
}


def _collisions() -> list[str]:
    found = []
    for path in APP.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.Call):
                continue
            for kw in node.keywords:
                if kw.arg == "extra" and isinstance(kw.value, ast.Dict):
                    for key in kw.value.keys:
                        if isinstance(key, ast.Constant) and key.value in RESERVED:
                            rel = path.relative_to(APP.parent)
                            found.append(f"{rel}:{node.lineno} extra key {key.value!r}")
    return found


def test_no_log_call_uses_a_reserved_key():
    """Scans every literal `extra={...}` in app/ for reserved names."""
    collisions = _collisions()
    assert not collisions, "reserved LogRecord keys in extra=: " + "; ".join(collisions)


@pytest.mark.parametrize("reserved", ["name", "created", "module", "message", "args"])
def test_reserved_key_would_actually_raise(reserved, caplog):
    """Proves the hazard is real, not theoretical."""
    with pytest.raises(KeyError):
        get_logger("test").info("x", extra={reserved: "boom"})


def test_safe_extra_prefixes_collisions_instead_of_dropping():
    out = safe_extra(name="concept", created=3, concept_id="abc")
    assert out == {"ctx_name": "concept", "ctx_created": 3, "concept_id": "abc"}


def test_safe_extra_output_is_loggable():
    get_logger("test").info("x", extra=safe_extra(name="n", created=1, custom="ok"))
