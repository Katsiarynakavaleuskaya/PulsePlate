"""Offline preparation against real, isolated Git object stores."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.ci import prepare_prometheus_control as control
from scripts.orchestration.creative_code_patch_workspace import run_git


def _git(root: Path, *args: str) -> str:
    return run_git(list(args), cwd=root).stdout.strip()


def _repository(root: Path, content: str) -> str:
    root.mkdir()
    _git(root, "init", "--quiet", "--initial-branch=main")
    path = root / control.CONTROL
    path.parent.mkdir(parents=True)
    path.write_text(content, encoding="utf-8")
    _git(root, "add", ".")
    _git(
        root,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "source",
    )
    return _git(root, "rev-parse", "HEAD")


def _workflows(root: Path, ci: str, cd: str) -> None:
    path = root / ".github/workflows"
    path.mkdir(parents=True, exist_ok=True)
    for filename, job, revision in (("ci", "lint", ci), ("cd", "prometheus-image-security-pr", cd)):
        step = {
            "name": "Checkout fixed trusted Prometheus control",
            "id": "prometheus-control-checkout",
            "uses": "actions/checkout@" + "f" * 40,
            "with": {
                "ref": revision,
                "path": "artifacts/orchestration/prometheus-control",
                "persist-credentials": False,
                "sparse-checkout": control.CONTROL,
                "sparse-checkout-cone-mode": False,
            },
        }
        workflow = {"jobs": {job: {"steps": [step]}}}
        (path / f"{filename}.yml").write_text(yaml.safe_dump(workflow), encoding="utf-8")


def _state(root: Path) -> tuple[str, str, dict[Path, bytes]]:
    files = {
        path.relative_to(root): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and "objects" not in path.parts
    }
    return _git(root, "rev-parse", "HEAD"), _git(root, "show-ref"), files


@pytest.fixture
def receiver(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "receiver"
    revision = _repository(root, "material")
    _workflows(root, revision, revision)
    monkeypatch.setattr(control, "_fetch", lambda *_: pytest.fail("unexpected network"))
    return root


def test_real_workflows_nominate_the_same_control() -> None:
    path = Path(__file__).resolve().parents[1] / ".github/workflows"
    assert control._pin(path / "ci.yml", "lint") == control._pin(
        path / "cd.yml", "prometheus-image-security-pr"
    )


def test_missing_then_warm_isolated_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    donor = tmp_path / "donor"
    revision = _repository(donor, "historical")
    receiver = tmp_path / "material"
    _repository(receiver, "current")
    root = tmp_path / "linked"
    _git(receiver, "worktree", "add", "--detach", str(root), "HEAD")
    _git(root, "config", "url.file:///foreign/.insteadOf", "https://github.com/")
    _git(root, "config", "http.extraHeader", "X-Fixture: excluded")
    _workflows(root, revision, revision)
    (root / control.CONTROL).write_text("staged", encoding="utf-8")
    _git(root, "add", control.CONTROL)
    (root / control.CONTROL).write_text("unstaged", encoding="utf-8")
    (receiver / ".git/worktrees/linked/FETCH_HEAD").write_bytes(b"preserve\n")
    before = _state(receiver), _state(root), _state(donor)
    assert not _git(root, "rev-parse", "--disambiguate=" + revision)

    original = subprocess.run
    fetches = []

    def offline(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        if "fetch" in argv:
            fetches.append(argv)
            assert argv[-2:] == [
                "https://github.com/Katsiarynakavaleuskaya/PulsePlate.git",
                revision,
            ]
            assert {"--no-tags", "--no-write-fetch-head", "--no-recurse-submodules"} <= set(argv)
            assert {"credential.helper=", "http.extraHeader=", "http.followRedirects=false"} <= set(
                argv
            )
            assert all("depth" not in arg for arg in argv)
            env = kwargs["env"]
            assert env["GIT_CONFIG_GLOBAL"] == "/dev/null" and env["GIT_CONFIG_NOSYSTEM"] == "1"
            assert env["GIT_TERMINAL_PROMPT"] == "0" and env["GIT_ALLOW_PROTOCOL"] == "https"
            assert env["GIT_NO_REPLACE_OBJECTS"] == env["GIT_NO_LAZY_FETCH"] == "1"
            assert not {"GIT_DIR", "GIT_ASKPASS", "GIT_CONFIG_COUNT", "GH_TOKEN"} & env.keys()
            assert Path(env["HOME"]) == kwargs["cwd"]
            assert b"X-Fixture" not in (kwargs["cwd"] / "config").read_bytes()
            kwargs["env"] = {**env, "GIT_ALLOW_PROTOCOL": "file"}
            argv = [*argv[:-2], str(donor), revision]
        return original(argv, **kwargs)

    monkeypatch.setenv("GIT_DIR", str(donor / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(donor / ".git/index"))
    monkeypatch.setenv("GIT_ASKPASS", "forbidden")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "http.extraHeader")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "X-Fixture: excluded")
    monkeypatch.chdir(root)
    monkeypatch.setattr(subprocess, "run", offline)
    assert control.main() == 0
    assert capsys.readouterr().out == f"Verified Prometheus controller {revision}\n"
    assert control.prepare(root) == revision
    assert len(fetches) == 1
    assert control.pinned_prometheus_control_bytes(root, revision) == b"historical"
    assert before == (_state(receiver), _state(root), _state(donor))


@pytest.mark.parametrize("fault", ["short", "crossed", "duplicate", "foreign", "wrong-type"])
def test_rejects_invalid_identity_offline(receiver: Path, fault: str) -> None:
    revision = control.prepare(receiver)
    ci = receiver / ".github/workflows/ci.yml"
    if fault == "short":
        _workflows(receiver, revision[:12], revision[:12])
    elif fault == "crossed":
        _workflows(receiver, revision, "f" * 40)
    elif fault == "duplicate":
        ci.write_text(ci.read_text() + "jobs: {}\n")
        with pytest.raises(yaml.YAMLError, match="duplicate key"):
            control.prepare(receiver)
        return
    elif fault == "foreign":
        workflow = yaml.safe_load(ci.read_bytes())
        workflow["jobs"]["lint"]["steps"][0]["with"]["repository"] = "other/repo"
        ci.write_text(yaml.safe_dump(workflow))
    else:
        blob = _git(receiver, "rev-parse", "HEAD:" + control.CONTROL)
        _workflows(receiver, blob, blob)
    with pytest.raises(ValueError, match="Invalid Prometheus|Crossed CI/CD|non-commit"):
        control.prepare(receiver)


@pytest.mark.parametrize(
    "fault", ["replacement", "partial", "corrupt", "broken-ref", "missing-blob"]
)
def test_present_but_unusable_never_fetches(receiver: Path, fault: str) -> None:
    revision = control.prepare(receiver)
    if fault in {"replacement", "partial"}:
        if fault == "replacement":
            _git(receiver, "update-ref", "refs/replace/" + "a" * 40, revision)
        else:
            _git(receiver, "config", "remote.origin.promisor", "true")
        with pytest.raises(ValueError, match="independent Git"):
            control.prepare(receiver)
    elif fault in {"corrupt", "broken-ref"}:
        obj = receiver / ".git/objects" / revision[:2] / revision[2:]
        if fault == "broken-ref":
            obj.unlink()
        else:
            obj.chmod(0o600)
            obj.write_bytes(b"broken")
        with pytest.raises(ValueError, match="failed or warned"):
            control.prepare(receiver)
    else:
        blob = _git(receiver, "rev-parse", "HEAD:" + control.CONTROL)
        (receiver / ".git/objects" / blob[:2] / blob[2:]).unlink()
        with pytest.raises(AssertionError, match="Git evidence unavailable"):
            control.prepare(receiver)


@pytest.mark.parametrize("fault", ["warning", "ambiguous", "unavailable"])
def test_uncertain_absence_stops_before_fetch(
    receiver: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    revision = "a" * 40
    _workflows(receiver, revision, revision)
    original = subprocess.run

    def uncertain(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        result = original(argv, **kwargs)
        if "--disambiguate=" + revision in argv:
            if fault == "warning":
                result.stderr = b"synthetic warning"
            elif fault == "ambiguous":
                result.stdout = b"unexpected\n"
            else:
                result.returncode = 1
        return result

    monkeypatch.setattr(subprocess, "run", uncertain)
    with pytest.raises(ValueError, match="failed or warned|Ambiguous"):
        control.prepare(receiver)


def test_unavailable_public_object_is_terminal(
    receiver: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    revision = "a" * 40
    _workflows(receiver, revision, revision)
    before = _state(receiver)
    attempts = []

    def unavailable(objects: Path, pin: str) -> None:
        attempts.append((objects, pin))
        raise subprocess.TimeoutExpired("git", 120)

    monkeypatch.setattr(control, "_fetch", unavailable)
    monkeypatch.chdir(receiver)
    assert control.main() == 1
    assert "TimeoutExpired" in capsys.readouterr().err
    assert attempts == [(receiver / ".git/objects", revision)]
    assert before == _state(receiver)
