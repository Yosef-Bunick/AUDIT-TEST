"""Tests for the integration adapters (_tool_runner, bandit, semgrep, and the
13 language-linter wrappers).

T1 anchors: "_tool_runner", "clang_tidy", "dotnet_format", "go_vet", "golangci_lint"
_run_tool is driven with the real Python interpreter at controlled exit codes,
so the exit-code → status mapping, the linter/formatter severity split, and the
UTF-8 decoding are all exercised for real. semgrep is mocked at the subprocess
boundary (its --config auto path needs the network); bandit runs for real
against a fixture since it is fast and local.
"""

import json
import subprocess
import sys
from pathlib import Path

from audit_code.integrations import (
    _tool_runner,
    bandit,
    checkstyle,
    clang_tidy,
    clippy,
    cppcheck,
    dotnet_format,
    eslint,
    go_vet,
    golangci_lint,
    htmlhint,
    ocaml_coverage,
    ocaml_mutation,
    ocamlformat,
    opam_deps,
    opam_osv,
    pmd,
    prettier,
    rustfmt,
    semgrep,
    stylelint,
)
from audit_code.models import AuditStatus, Severity

PY = sys.executable


def _run(code, tmp_path, **kw):
    """Drive _run_tool with a real python process exiting deterministically."""
    return _tool_runner._run_tool(PY, [PY, "-c", code], "probe", tmp_path, **kw)


# ── _run_tool: exit-code → status mapping ──


def test_run_tool_pass_on_zero_exit(tmp_path):
    r = _run("pass", tmp_path)
    assert r.status == AuditStatus.PASS
    assert r.high == 0 and r.medium == 0


def test_run_tool_fail_high_for_linter_violation(tmp_path):
    r = _run("import sys; sys.exit(1)", tmp_path, violation_codes={1})
    assert r.status == AuditStatus.FAIL
    assert r.high == 1
    assert r.findings and r.findings[0].severity == Severity.HIGH


def test_run_tool_warn_medium_for_formatter_drift(tmp_path):
    r = _run(
        "import sys; sys.exit(1)",
        tmp_path,
        severity=Severity.MEDIUM,
        violation_codes={1},
    )
    assert r.status == AuditStatus.WARN
    assert r.medium == 1 and r.high == 0


def test_run_tool_crash_on_non_violation_exit_code(tmp_path):
    # exit 3 is not in {1}, so it is a bad invocation, not a lint finding.
    r = _run("import sys; sys.exit(3)", tmp_path, violation_codes={1})
    assert r.status == AuditStatus.CRASH
    assert r.high == 0


def test_run_tool_none_violation_codes_treats_any_nonzero_as_fail(tmp_path):
    r = _run("import sys; sys.exit(7)", tmp_path, violation_codes=None)
    assert r.status == AuditStatus.FAIL
    assert r.high == 1


def test_run_tool_skip_when_executable_missing(tmp_path):
    r = _tool_runner._run_tool(
        "definitely_not_a_real_tool_xyz",
        ["definitely_not_a_real_tool_xyz", "."],
        "probe",
        tmp_path,
    )
    assert r.status == AuditStatus.SKIP
    assert r.tool_missing is True


def test_run_tool_decodes_utf8_output_without_crashing(tmp_path):
    # Child writes raw UTF-8 bytes; a cp1252 decode in _run_tool would raise.
    r = _run("import sys; sys.stdout.buffer.write('\\u2713'.encode('utf-8'))", tmp_path)
    assert r.status == AuditStatus.PASS
    assert "✓" in r.stdout


# ── bandit: real run against a fixture ──


def test_bandit_flags_eval(tmp_path):
    # eval is B307 (MEDIUM) — a literal shell=True string is only LOW and would
    # be filtered by --severity-level medium.
    (tmp_path / "vuln.py").write_text(
        "def f(x):\n    return eval(x)\n", encoding="utf-8"
    )
    r = bandit.run(tmp_path)
    if r.tool_missing:  # environment without bandit — do not fail the suite
        return
    assert r.status in (AuditStatus.FAIL, AuditStatus.WARN)
    assert r.high + r.medium >= 1
    assert any(f.source == "bandit" and f.rule_id == "B307" for f in r.findings)


def test_bandit_skips_when_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(bandit.shutil, "which", lambda _n: None)
    r = bandit.run(tmp_path)
    assert r.status == AuditStatus.SKIP
    assert r.tool_missing is True


# ── semgrep: mocked at the subprocess boundary (no network) ──


def test_semgrep_parses_findings(tmp_path, monkeypatch):
    monkeypatch.setattr(semgrep.shutil, "which", lambda _n: "semgrep")
    payload = {
        "results": [
            {
                "check_id": "python.lang.security.dangerous-eval",
                "path": "app.py",
                "start": {"line": 3},
                "extra": {"severity": "ERROR", "message": "eval is dangerous"},
            }
        ]
    }

    def fake_run(*_a, **_k):
        return subprocess.CompletedProcess(
            args=[], returncode=1, stdout=__import__("json").dumps(payload), stderr=""
        )

    monkeypatch.setattr(semgrep.subprocess, "run", fake_run)
    r = semgrep.run(tmp_path)
    assert r.status == AuditStatus.FAIL
    assert r.high == 1
    assert r.findings[0].source == "semgrep"
    assert r.findings[0].line == 3


def test_semgrep_skips_when_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(semgrep.shutil, "which", lambda _n: None)
    r = semgrep.run(tmp_path)
    assert r.status == AuditStatus.SKIP
    assert r.tool_missing is True


# ── language wrappers: SKIP cleanly when their toolchain is absent ──


def test_language_wrappers_skip_when_tool_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(_tool_runner.shutil, "which", lambda _n: None)
    wrappers = [
        eslint,
        prettier,
        checkstyle,
        pmd,
        go_vet,
        golangci_lint,
        clippy,
        rustfmt,
        dotnet_format,
        cppcheck,
        htmlhint,
        stylelint,
    ]
    for mod in wrappers:
        r = mod.run(tmp_path)
        assert r.status == AuditStatus.SKIP, f"{mod.__name__} should SKIP"
        assert r.tool_missing is True


def test_ocamlformat_skips_without_opt_in(tmp_path):
    # No .ocamlformat → the project has not opted in; SKIP, never a pass.
    r = ocamlformat.run(tmp_path)
    assert r.status == AuditStatus.SKIP and ".ocamlformat" in r.stdout
    assert r.tool_missing is False


def test_ocamlformat_skips_when_binary_missing(tmp_path, monkeypatch):
    # dune would exit 1 for a missing ocamlformat — must not read as drift.
    (tmp_path / ".ocamlformat").write_text("profile = default\n", encoding="utf-8")
    monkeypatch.setattr(ocamlformat.shutil, "which", lambda _n: None)
    r = ocamlformat.run(tmp_path)
    assert r.status == AuditStatus.SKIP and r.tool_missing is True


def test_ocamlformat_drift_is_medium_warn(tmp_path, monkeypatch):
    (tmp_path / ".ocamlformat").write_text("profile = default\n", encoding="utf-8")
    monkeypatch.setattr(ocamlformat.shutil, "which", lambda n: PY)
    seen = {}

    def fake(exe, cmd, audit_id, root, timeout, **kw):
        seen.update(cmd=cmd, **kw)
        return _run("import sys; sys.exit(1)", tmp_path, **kw)

    monkeypatch.setattr(ocamlformat, "_run_tool", fake)
    r = ocamlformat.run(tmp_path)
    assert seen["cmd"][:3] == ["dune", "build", "@fmt"]
    assert r.status == AuditStatus.WARN
    assert r.findings[0].severity == Severity.MEDIUM


_LOCK = """opam-version: "2.0"
depends: [
  "dune" {= "3.17.0"}
  "ocaml" {= "5.4.0"}
  "yojson" {= "2.2.2" & with-test}
  "base" {>= "v0.16"}
]
"""


def test_opam_osv_reads_both_lockfile_kinds(tmp_path):
    (tmp_path / "app.opam.locked").write_text(_LOCK, encoding="utf-8")
    (tmp_path / "dune.lock").mkdir()
    (tmp_path / "dune.lock" / "fmt.pkg").write_text(
        "(version 0.9.0)\n", encoding="utf-8"
    )
    pins = opam_osv.locked_packages(tmp_path)
    assert ("ocaml", "5.4.0") in pins and ("dune", "3.17.0") in pins
    assert pins[("fmt", "0.9.0")] == "dune.lock/fmt.pkg"
    assert ("yojson", "2.2.2") in pins  # exact pin with a filter still counts
    assert not any(n == "base" for n, _ in pins)  # a range is not a pin


def test_opam_osv_skips_without_lockfile(tmp_path):
    (tmp_path / "app.opam").write_text(
        'depends: ["ocaml" {>= "4.14"}]', encoding="utf-8"
    )
    r = opam_osv.run(tmp_path)
    assert r.status == AuditStatus.SKIP and "lockfile" in r.stdout


def test_opam_osv_vulnerable_dep_is_high(tmp_path, monkeypatch):
    (tmp_path / "app.opam.locked").write_text(_LOCK, encoding="utf-8")
    monkeypatch.delenv("AUDIT_NO_NETWORK", raising=False)
    monkeypatch.setattr(
        opam_osv,
        "query_osv",
        lambda pins, timeout: [
            ["OSEC-2026-01"] if n == "ocaml" else [] for n, _ in pins
        ],
    )
    r = opam_osv.run(tmp_path)
    assert r.status == AuditStatus.FAIL and len(r.findings) == 1
    f = r.findings[0]
    assert f.severity == Severity.HIGH and "OSEC-2026-01" in f.message
    assert f.file == "app.opam.locked"


def test_opam_osv_offline_is_skip_not_pass(tmp_path, monkeypatch):
    (tmp_path / "app.opam.locked").write_text(_LOCK, encoding="utf-8")
    monkeypatch.delenv("AUDIT_NO_NETWORK", raising=False)

    def down(pins, timeout):
        raise OSError("no route")

    monkeypatch.setattr(opam_osv, "query_osv", down)
    assert opam_osv.run(tmp_path).status == AuditStatus.SKIP
    monkeypatch.setenv("AUDIT_NO_NETWORK", "1")
    assert "AUDIT_NO_NETWORK" in opam_osv.run(tmp_path).stdout


def test_clang_tidy_skips_without_compile_commands(tmp_path):
    # No compile_commands.json → honest SKIP, not a crash.
    (tmp_path / "a.cpp").write_text("int main(){return 0;}\n", encoding="utf-8")
    r = clang_tidy.run(tmp_path)
    assert r.status == AuditStatus.SKIP
    assert "compile_commands" in r.stdout


def test_opam_osv_chunks_large_lockfiles(tmp_path, monkeypatch):
    deps = "\n".join(f'  "p{i}" {{= "1.0"}}' for i in range(2500))
    (tmp_path / "big.opam.locked").write_text(
        f"depends: [\n{deps}\n]\n", encoding="utf-8"
    )
    monkeypatch.delenv("AUDIT_NO_NETWORK", raising=False)
    sizes = []

    def fake(pins, timeout):
        sizes.append(len(pins))
        return [[] for _ in pins]

    monkeypatch.setattr(opam_osv, "query_osv", fake)
    assert opam_osv.run(tmp_path).status == AuditStatus.PASS
    assert sizes == [1000, 1000, 500]


# ── ocaml-coverage (bisect_ppx) — OCaml's Q5 ──


def test_ocaml_coverage_skips_without_toolchain(tmp_path, monkeypatch):
    from audit_code.adapters.ocaml import coverage

    monkeypatch.setattr(coverage.shutil, "which", lambda _n: None)
    r = ocaml_coverage.run(tmp_path)
    assert r.status == AuditStatus.SKIP and r.tool_missing


def test_ocaml_coverage_needs_opt_in(tmp_path, monkeypatch):
    from audit_code.adapters.ocaml import coverage

    monkeypatch.setattr(coverage.shutil, "which", lambda n: n)
    (tmp_path / "dune").write_text(
        "; (instrumentation (backend bisect_ppx))\n(library (name l))\n",
        encoding="utf-8",
    )
    assert coverage.instrumented(tmp_path) is False  # commented out
    r = ocaml_coverage.run(tmp_path)
    assert r.status == AuditStatus.SKIP and "opts in" in r.stdout


def test_ocaml_coverage_flags_never_run_functions(tmp_path, monkeypatch):
    from audit_code.adapters.ocaml import coverage

    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "dune").write_text(
        "(library (name l)\n (instrumentation (backend bisect_ppx)))\n",
        encoding="utf-8",
    )
    (tmp_path / "lib" / "l.ml").write_text(
        "let used x =\n  x + 1\nlet dead y =\n  y - 1\n", encoding="utf-8"
    )
    monkeypatch.setattr(coverage.shutil, "which", lambda n: n)
    calls = []

    def fake_run(cmd, cwd, timeout, env):
        calls.append(cmd)
        if cmd[1] == "cobertura":  # bisect-ppx-report writes the XML
            Path(cmd[-1]).write_text(
                '<class filename="lib/l.ml"><line number="2" hits="3"/>'
                '<line hits="0" number="4"/></class>',
                encoding="utf-8",
            )
        else:
            assert "BISECT_FILE" in env
        return 0, ""

    monkeypatch.setattr(ocaml_coverage, "_run", fake_run)
    r = ocaml_coverage.run(tmp_path)
    assert calls[0][1:2] == ["runtest"] and "--instrument-with" in calls[0]
    assert r.status == AuditStatus.WARN
    assert [(f.file, f.line, f.severity) for f in r.findings] == [
        ("lib/l.ml", 3, Severity.MEDIUM)
    ]


# ── opam-deps — dune libraries missing from *.opam depends ──


def test_opam_deps_flags_undeclared_shipped_library(tmp_path):
    (tmp_path / "proj.opam").write_text(
        'opam-version: "2.0"\ndepends: [\n  "dune" {>= "3.0"}\n  "lwt"\n  "alcotest" {with-test}\n]\n',
        encoding="utf-8",
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "dune").write_text(
        "; (libraries commented_out)\n"
        "(library\n (name proj)\n (public_name proj)\n"
        " (libraries lwt.unix unix yojson (select x.ml from (re -> a.ml) (-> b.ml)))\n"
        " (preprocess (pps ppx_deriving.show)))\n"
        "(library (name helper) (libraries proj))\n",
        encoding="utf-8",
    )
    (tmp_path / "test").mkdir()
    (tmp_path / "test" / "dune").write_text(
        "(test (name t) (libraries proj helper alcotest))\n", encoding="utf-8"
    )
    (tmp_path / "bench").mkdir()
    (tmp_path / "bench" / "dune").write_text(
        "(executable (name b) (libraries proj core_bench))\n", encoding="utf-8"
    )
    r = opam_deps.run(tmp_path)
    got = {(f.message.split("`")[1], f.severity) for f in r.findings}
    assert got == {
        ("yojson", Severity.MEDIUM),
        ("re", Severity.MEDIUM),
        ("ppx_deriving", Severity.MEDIUM),
        ("core_bench", Severity.INFO),  # dev-only stanza
    }
    assert r.status == AuditStatus.WARN


def test_opam_deps_dev_only_gaps_do_not_fail_and_no_opam_skips(tmp_path):
    (tmp_path / "dune").write_text(
        "(executable (name ex) (libraries optint))\n", encoding="utf-8"
    )
    assert opam_deps.run(tmp_path).status == AuditStatus.SKIP
    (tmp_path / "p.opam").write_text('depends: [ "dune" ]\n', encoding="utf-8")
    r = opam_deps.run(tmp_path)
    assert r.status == AuditStatus.PASS
    assert [f.severity for f in r.findings] == [Severity.INFO]


def _mutaml_project(tmp_path):
    (tmp_path / "dune-project").write_text("(lang dune 3.0)\n", encoding="utf-8")
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "dune").write_text(
        "(library (name l)\n (instrumentation\n  (backend mutaml)))\n", encoding="utf-8"
    )
    (tmp_path / "test").mkdir()
    (tmp_path / "test" / "dune").write_text(
        "(tests (names t1 t2) (libraries l))\n", encoding="utf-8"
    )


def test_ocaml_mutation_runs_mutaml_and_reports_survivors(tmp_path, monkeypatch):
    from audit_code.adapters.ocaml import mutaml

    _mutaml_project(tmp_path)
    monkeypatch.setattr(mutaml, "_UNIX", True)
    monkeypatch.setattr(mutaml.shutil, "which", lambda n: n)
    calls = []

    def fake_run(cmd, cwd):
        calls.append(cmd)
        if cmd[0] == "mutaml-runner":
            loc = {"loc_start": {"pos_fname": "lib\\l.ml", "pos_lnum": 3}}
            (tmp_path / "mutaml-report.json").write_text(
                json.dumps(
                    [
                        {
                            "status": 0,
                            "mutant": {"number": 0, "repl": "x >= 0", "loc": loc},
                        },
                        {
                            "status": 1,
                            "mutant": {"number": 1, "repl": None, "loc": loc},
                        },
                        {
                            "status": 124,
                            "mutant": {"number": 2, "repl": "1", "loc": loc},
                        },
                    ]
                ),
                encoding="utf-8",
            )
        return 0, ""

    monkeypatch.setattr(ocaml_mutation, "_run", fake_run)
    r = ocaml_mutation.run(tmp_path)
    assert calls == [
        ["dune", "build", "--root", ".", "--instrument-with", "mutaml", "test"],
        ["mutaml-runner", "_build/default/test/t1.exe && _build/default/test/t2.exe"],
    ]
    assert r.status == AuditStatus.PASS
    assert r.stdout == "Mutaml   killed: 2   survived: 1"
    assert [(f.file, f.line, f.severity) for f in r.findings] == [
        ("lib/l.ml", 3, Severity.INFO)
    ]
    assert "x >= 0" in r.findings[0].message


def test_ocaml_mutation_skips_without_mutaml(tmp_path, monkeypatch):
    from audit_code.adapters.ocaml import mutaml

    _mutaml_project(tmp_path)
    monkeypatch.setattr(mutaml, "_UNIX", False)  # native Windows
    r = ocaml_mutation.run(tmp_path)
    assert r.status == AuditStatus.SKIP and "Unix shell" in r.stdout
    monkeypatch.setattr(mutaml, "_UNIX", True)
    monkeypatch.setattr(
        mutaml.shutil, "which", lambda n: None if n == "mutaml-runner" else n
    )
    r = ocaml_mutation.run(tmp_path)
    assert r.status == AuditStatus.SKIP and r.tool_missing and "Mutaml" in r.stdout
    monkeypatch.setattr(mutaml.shutil, "which", lambda n: n)
    (tmp_path / "lib" / "dune").write_text("(library (name l))\n", encoding="utf-8")
    r = ocaml_mutation.run(tmp_path)
    assert r.status == AuditStatus.SKIP and "backend mutaml" in r.stdout
    monkeypatch.setattr(ocaml_mutation, "_run", lambda cmd, cwd: (2, ""))
    (tmp_path / "lib" / "dune").write_text(
        "(library (name l) (instrumentation (backend mutaml)))\n", encoding="utf-8"
    )
    r = ocaml_mutation.run(tmp_path)
    assert r.status == AuditStatus.SKIP and "build failed" in r.stdout
