"""Runs the family website Worker's own tests (tests/worker.test.mjs) with Node."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js isn't installed")
def test_worker():
    r = subprocess.run(["node", "--test", str(HERE / "worker.test.mjs")], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
