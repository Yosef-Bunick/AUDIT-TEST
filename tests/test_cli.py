"""CLI-level tests — exit codes, report-flag wiring, target resolution.

These encode the checks run by hand after every change: `audit-code --min
--path <broken>` must exit 1, a clean project must exit 0, `--report-only`
must force 0, and report files must land where the flag/config says.
"""

import argparse
import json
import sys

import pytest

from audit_code.adapters.python import quality
from audit_code.cli import args as cli_args
from audit_code.cli import audit as cli_audit
from audit_code.cli import dispatch as cli_dispatch
from audit_code.cli.commands import gate as cmd_gate
from audit_code.cli.commands import graph as cmd_graph
from audit_code.core.models import EXIT_FAIL, EXIT_PASS
from audit_code.core.project import find_target_root


def _args(**overrides) -> argparse.Namespace:
    """A full audit-parser namespace with defaults, like argparse produces."""
    base = {
        "path": None,
        "min": True,
        "full": False,
        "strict": True,
        "report_only": False,
        "fix": False,
        "json": "",
        "sarif": "",
        "junit": "",
        "profile": "",
        "config": "",
        "high": True,
        "medium": False,
        "info": False,
        "all": False,
        "verbose": False,
        "syntax": False,
        "wiring": False,
        "phd": False,
        "runtime": False,
        "suite": False,
        "quality": False,
        "tests": False,
        "python": False,
        "lint": False,
        "black": False,
        "semgrep": False,
        "eslint": False,
        "prettier": False,
        "checkstyle": False,
        "pmd": False,
        "go-vet": False,
        "golangci-lint": False,
        "clippy": False,
        "rustfmt": False,
        "dotnet-format": False,
        "clang-tidy": False,
        "cppcheck": False,
        "htmlhint": False,
        "stylelint": False,
        "bandit": False,
        "fast": False,
        "skip": "",
        "deps": False,
        "req": False,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


def _no_external_tools(monkeypatch):
    monkeypatch.setattr(quality, "_tool", lambda name, root: None)


# ── exit codes ──


def test_run_audit_broken_project_exits_fail(tmp_path, monkeypatch, capsys):
    _no_external_tools(monkeypatch)
    (tmp_path / "broken.py").write_text("def f(:\n", encoding="utf-8")
    assert cli_audit.run_audit(_args(path=str(tmp_path))) == EXIT_FAIL


def test_run_audit_clean_project_exits_pass(tmp_path, capsys):
    (tmp_path / "index.html").write_text("<p>hi</p>", encoding="utf-8")
    assert cli_audit.run_audit(_args(path=str(tmp_path))) == EXIT_PASS


def test_report_only_forces_exit_zero_on_failure(tmp_path, monkeypatch, capsys):
    _no_external_tools(monkeypatch)
    (tmp_path / "broken.py").write_text("def f(:\n", encoding="utf-8")
    assert cli_audit.run_audit(_args(path=str(tmp_path), report_only=True)) == EXIT_PASS


# ── report writing ──


def test_json_flag_writes_report(tmp_path, capsys):
    (tmp_path / "index.html").write_text("<p>hi</p>", encoding="utf-8")
    out = tmp_path / "out" / "report.json"
    out.parent.mkdir()
    cli_audit.run_audit(_args(path=str(tmp_path), json=str(out)))
    data = json.loads(out.read_text(encoding="utf-8"))
    assert {a["id"] for a in data["audits"]} >= {"html-syntax"}


def test_reporting_config_default_used_when_flag_absent(tmp_path, capsys):
    (tmp_path / "index.html").write_text("<p>hi</p>", encoding="utf-8")
    cfg_target = tmp_path / "from-config.json"
    (tmp_path / "audit-code.toml").write_text(
        f'[reporting]\njson = "{str(cfg_target).replace(chr(92), "/")}"\n',
        encoding="utf-8",
    )
    cli_audit.run_audit(_args(path=str(tmp_path)))
    assert cfg_target.exists()


def test_json_flag_wins_over_reporting_config(tmp_path, capsys):
    (tmp_path / "index.html").write_text("<p>hi</p>", encoding="utf-8")
    cfg_target = tmp_path / "from-config.json"
    flag_target = tmp_path / "from-flag.json"
    (tmp_path / "audit-code.toml").write_text(
        f'[reporting]\njson = "{str(cfg_target).replace(chr(92), "/")}"\n',
        encoding="utf-8",
    )
    cli_audit.run_audit(_args(path=str(tmp_path), json=str(flag_target)))
    assert flag_target.exists()
    assert not cfg_target.exists()


def test_all_three_report_formats_written(tmp_path, capsys):
    (tmp_path / "index.html").write_text("<p>hi</p>", encoding="utf-8")
    j, s, x = tmp_path / "r.json", tmp_path / "r.sarif", tmp_path / "r.xml"
    cli_audit.run_audit(
        _args(path=str(tmp_path), json=str(j), sarif=str(s), junit=str(x))
    )
    assert j.exists() and s.exists() and x.exists()


# ── gate-mode argv detection ──


@pytest.mark.parametrize(
    "argv,expected",
    [
        (["audit-code", "gate"], True),
        (["audit-code", "gate", "--fast"], True),
        (["audit-code", "--min", "gate"], True),  # first positional is 'gate'
        (["audit-code"], False),
        (["audit-code", "--min"], False),
        (["audit-code", "--path", "gate"], False),  # a folder named gate
        (["audit-code", "-p", "gate", "gate"], True),
        (["audit-code", "-p", ".", "gate"], True),
    ],
)
def test_is_gate_mode(monkeypatch, argv, expected):
    monkeypatch.setattr(sys, "argv", argv)
    assert cli_dispatch._is_gate_mode() is expected


def test_value_flags_match_the_parser():
    from audit_code.cli.args import VALUE_FLAGS

    parser = cli_audit.build_audit_parser()
    takes_value = {
        option
        for action in parser._actions
        if action.nargs != 0
        for option in action.option_strings
    }
    assert takes_value == VALUE_FLAGS


@pytest.mark.parametrize("name", ["graph", "focus", "ignore", "surgeon", "bottle"])
def test_a_folder_named_like_a_command_is_a_folder(monkeypatch, name):
    from audit_code.cli.args import command_index, command_words

    monkeypatch.setattr(sys, "argv", ["audit-code", "--path", name, "--min"])
    assert command_words() == []
    monkeypatch.setattr(sys, "argv", ["audit-code", "--path", name, name, "x"])
    assert command_index(name) == 3


# ── graph honours --path (it used to always walk the cwd) ──


def _graph_project(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "a.py").write_text(
        "import b\n\ndef main():\n    helper()\n\n" "def helper():\n    pass\n",
        encoding="utf-8",
    )
    (proj / "b.py").write_text("X = 1\n", encoding="utf-8")
    (proj / "pyproject.toml").write_text("", encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "a.py").write_text("import decoy\n", encoding="utf-8")
    (elsewhere / "decoy.py").write_text("", encoding="utf-8")
    (elsewhere / "pyproject.toml").write_text("", encoding="utf-8")
    return proj, elsewhere


def _run_graph(monkeypatch, capsys, cwd, argv):
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(sys, "argv", ["audit-code", "graph", *argv])
    with pytest.raises(SystemExit) as exc:
        cmd_graph._handle_graph()
    return exc.value.code, capsys.readouterr().out


@pytest.mark.parametrize("flag", ["--path", "-p"])
def test_graph_uses_path_not_cwd(tmp_path, monkeypatch, capsys, flag):
    proj, elsewhere = _graph_project(tmp_path)
    code, out = _run_graph(
        monkeypatch, capsys, elsewhere, ["a.py", "+1", flag, str(proj), "--json"]
    )
    assert code == EXIT_PASS
    assert "b.py" in out and "decoy" not in out


def test_graph_def_uses_path(tmp_path, monkeypatch, capsys):
    proj, elsewhere = _graph_project(tmp_path)
    code, out = _run_graph(
        monkeypatch, capsys, elsewhere, ["--path", str(proj), "a.py", "--def", "main"]
    )
    assert code == EXIT_PASS and "helper" in out


def test_graph_without_path_still_uses_cwd(tmp_path, monkeypatch, capsys):
    proj, elsewhere = _graph_project(tmp_path)
    code, out = _run_graph(monkeypatch, capsys, elsewhere, ["a.py", "+1", "--json"])
    assert code == EXIT_PASS and "decoy" in out


def test_pop_path_arg_keeps_step_flags():
    rest, root = cli_args._pop_path_arg(["a.py", "-3", "-p", "X", "+2", "--json"])
    assert root == "X" and rest == ["a.py", "-3", "+2", "--json"]


# ── target resolution (project.py) ──


def test_find_target_root_missing_path_exits_2(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        find_target_root(str(tmp_path / "does-not-exist"))
    assert exc.value.code == 2


def test_find_target_root_file_not_dir_exits_2(tmp_path, capsys):
    f = tmp_path / "a-file.txt"
    f.write_text("x", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        find_target_root(str(f))
    assert exc.value.code == 2


def test_find_target_root_resolves_valid_dir(tmp_path):
    assert find_target_root(str(tmp_path)) == tmp_path.resolve()


# ── gate: bare words + severity reach the gate (both were silently dropped) ──


def test_gate_bare_words_map_to_flags():
    assert cmd_gate._gate_argv(["fast", "medium", "-p", "fast"]) == [
        "--fast",
        "--medium",
        "-p",
        "fast",  # a path value is never rewritten
    ]


@pytest.mark.parametrize(
    "flags, expected", [([], "HIGH"), (["--medium"], "MEDIUM"), (["--info"], None)]
)
def test_gate_severity_is_passed_through(monkeypatch, tmp_path, flags, expected):
    seen = {}
    monkeypatch.setattr(cmd_gate, "gate_main", lambda root, **kw: seen.update(kw) or 0)
    args = cmd_gate.build_gate_parser().parse_args(["-p", str(tmp_path), *flags])
    assert cmd_gate.run_gate_cmd(args) == 0
    assert seen["severity"] == expected


def test_skip_never_enables_opt_in_modules():
    args = cli_audit.build_audit_parser().parse_args(["--skip", "quality"])
    mods = cli_audit._resolve_modules(args)
    assert "megalinter" not in mods
    assert "wiring" in mods
    assert cli_audit._resolve_modules(
        cli_audit.build_audit_parser().parse_args(["--megalinter"])
    ) == {"megalinter"}
