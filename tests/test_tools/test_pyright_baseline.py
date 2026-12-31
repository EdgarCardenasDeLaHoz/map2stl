"""Offline checks of scripts/pyright_baseline.py keying and comparison (fake pyright payloads)."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("pyright_baseline", ROOT / "scripts" / "pyright_baseline.py")
pb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pb)


def _diag(line, msg="bad type", rule="reportArgumentType", file="geo2stl/a.py", severity="error"):
    return {"file": str(ROOT / file), "severity": severity, "message": msg, "rule": rule,
            "range": {"start": {"line": line, "character": 0}, "end": {"line": line, "character": 1}}}


def _run(tmp_path, payload, *extra):
    base = tmp_path / "b.json"
    return pb.main(["geo2stl", "--baseline", str(base), *extra], payload=payload), base


def test_keys_drop_line_numbers_and_use_repo_relative_paths():
    keys = pb.diagnostic_keys({"generalDiagnostics": [_diag(3)]})
    assert list(keys) == [("geo2stl/a.py", "reportArgumentType", "bad type")]


def test_information_diagnostics_are_ignored():
    assert not pb.diagnostic_keys({"generalDiagnostics": [_diag(1, severity="information")]})


def test_same_diagnostic_on_another_line_is_not_new(tmp_path):
    _, base = _run(tmp_path, {"generalDiagnostics": [_diag(3)]}, "--update", "--allow-grow")
    rc, _ = _run(tmp_path, {"generalDiagnostics": [_diag(40)]})
    assert rc == 0


def test_new_message_fails(tmp_path, capsys):
    _run(tmp_path, {"generalDiagnostics": [_diag(3)]}, "--update", "--allow-grow")
    rc, _ = _run(tmp_path, {"generalDiagnostics": [_diag(3), _diag(4, msg="other")]})
    assert rc == 1
    assert "other" in capsys.readouterr().out


def test_vanished_passes_with_shrink_hint(tmp_path, capsys):
    _run(tmp_path, {"generalDiagnostics": [_diag(3)]}, "--update", "--allow-grow")
    rc, _ = _run(tmp_path, {"generalDiagnostics": []})
    assert rc == 0
    assert "can shrink" in capsys.readouterr().out


def test_update_refuses_growth_without_flag(tmp_path):
    rc, base = _run(tmp_path, {"generalDiagnostics": [_diag(3)]}, "--update")
    assert rc == 1
    assert not base.exists()
    rc, base = _run(tmp_path, {"generalDiagnostics": [_diag(3)]}, "--update", "--allow-grow")
    assert rc == 0
    assert json.loads(base.read_text())[0]["count"] == 1
    rc, _ = _run(tmp_path, {"generalDiagnostics": []}, "--update")   # shrink is allowed
    assert rc == 0
