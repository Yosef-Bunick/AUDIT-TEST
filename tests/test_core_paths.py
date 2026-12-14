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


def test_own_audit_scripts_are_recognised_wherever_they_live():
    pkg = script_path("audit_wiring").parent.parent.parent
    for rel in paths._OWN_AUDIT_FILES:
        assert (pkg / rel).is_file(), rel
        assert paths.is_own_audit_script(pkg / rel, pkg)
    # ordinary package modules are audited
    assert not paths.is_own_audit_script(pkg / "engines" / "graph.py", pkg)
    assert not paths.is_own_audit_script(pkg / "core" / "paths.py", pkg)


def test_root_level_audit_scripts_of_any_project_stay_skipped(tmp_path):
    """The pre-move rule still holds for other projects' own audit scripts."""
    assert paths.is_own_audit_script(tmp_path / "audit_x.py", tmp_path)
    assert paths.is_own_audit_script(tmp_path / "run_all_audits.py", tmp_path)
    assert not paths.is_own_audit_script(tmp_path / "pkg" / "audit_x.py", tmp_path)
    assert not paths.is_own_audit_script(tmp_path / "app.py", tmp_path)


def test_repo_script_points_inside_a_checkout():
    rel = paths.repo_script("audit_phd")
    assert rel.parts[:2] == ("src", "audit_code")
    assert (project_root() / rel).is_file()
