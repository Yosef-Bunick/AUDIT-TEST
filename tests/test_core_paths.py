"""Tests for core.paths — package-relative lookups that survive file moves.

T1 anchor: "paths"
"""

import subprocess
import sys

import pytest

from audit_code.core import paths
from audit_code.core.paths import project_root, script_path


def test_project_root_contains_package():
    root = project_root()
    assert (root / "src" / "audit_code" / "__init__.py").is_file()


@pytest.mark.parametrize("name", sorted(paths._SCRIPTS))
def test_every_registered_script_exists(name):
    assert script_path(name).is_file()


def test_unknown_script_raises():
    with pytest.raises(KeyError):
        script_path("no_such_audit")


def test_run_by_path_scripts_default_root_to_repo():
    """Scripts run as ``python <file>`` must still find the repo root."""
    code = (
        "import runpy, sys; sys.argv = ['x']; "
        f"ns = runpy.run_path({str(script_path('audit_runtime'))!r}, run_name='probe'); "
        "print(ns['ROOT'])"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    assert out.stdout.strip().splitlines()[-1] == str(project_root())
