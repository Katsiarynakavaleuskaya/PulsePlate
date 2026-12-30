"""The operator CLI never accepts connection strings or emits exception details."""

from __future__ import annotations

import json
import random
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from core.food_sources.catalog_batch import candidate, controls, digest
from scripts import verify_food_catalog_postgres as cli


def test_closed_actions(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = MagicMock(side_effect=RuntimeError("private-input"))
    monkeypatch.setattr(cli, "_run", runner)
    for argv in ([], ["serve"], ["production"], ["install", "private-input"]):
        assert cli.main(argv) == 2
    runner.assert_not_called()
    assert cli.main(["install"]) == 1
    output = capsys.readouterr()
    assert "private-input" not in output.out + output.err
    assert "operation_failed" in output.out
    with pytest.raises(cli.pg.RehearsalError, match="deadline"):
        cli._expired(0, None)


def test_offline_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli.tls, "ROOT", tmp_path)
    tmp_path.chmod(0o700)
    store = MagicMock()
    saved = MagicMock(structure="control")
    probe = MagicMock()
    monkeypatch.setattr(cli.pg, "probe", probe)
    monkeypatch.setattr(cli.pg, "Store", MagicMock(return_value=store))
    monkeypatch.setattr(cli.pg, "prepare_tls", MagicMock(return_value=saved))
    monkeypatch.setattr(cli.tls, "receipt", MagicMock(return_value=saved))
    assert cli.main(["probe"]) == 0
    probe.assert_called_once()
    control = candidate(controls(cli._DATA), None)
    store.apply.return_value = store.read.return_value = control
    store.publication.return_value = nullcontext(lambda: control)
    for action in ("install", "restore", "verify"):
        assert cli.main([action]) == 0
    store.apply.assert_called_once()
    capsys.readouterr()
    monkeypatch.setattr(cli.tls, "receipt", lambda: pytest.fail("unexpected database access"))
    state = random.getstate()
    assert cli.main(["offline"]) == 0
    assert random.getstate() == state
    report = json.loads(capsys.readouterr().out)
    assert report["days"] == 7
    # Canonical JSON fingerprint of the independent seed-19 CSV result frozen before DB-02A.
    assert report["week"] == (
        "2a38687b0614b80abc9fe5707bb995a4ef0d38944964d5c5da76145c901bd751"  # pragma: allowlist secret
    )
    assert (tmp_path / "snapshots" / "current").read_text() == digest(control)
    monkeypatch.setattr(cli, "build_week", lambda *args: {"daily_menus": []})
    assert cli.main(["offline"]) == 1
    assert "week_mismatch" in capsys.readouterr().out
    changed = control.model_copy(update={"generation": 7})
    store.read.return_value = changed
    assert cli.main(["restore"]) == 1
    assert "control_mismatch" in capsys.readouterr().out


def test_elapsed_deadline_never_reports_verified(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A delayed signal from a blocking driver cannot turn a late result into success.
    clock = MagicMock()
    clock.monotonic.side_effect = [0.0, 120.0]
    monkeypatch.setattr(cli, "time", clock)
    monkeypatch.setattr(cli, "_run", lambda action: {"records": 16})
    assert cli.main(["install"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["reason"] == "deadline" and report["result"] == "hold"
    assert "records" not in report
