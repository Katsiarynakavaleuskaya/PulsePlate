"""Offline controls for the single, previously attested manual staging release."""

from __future__ import annotations

import base64
import hashlib
import io
import json
from pathlib import Path
import re
from types import SimpleNamespace
from typing import Any
import zipfile

import pytest

from scripts.ops import staging_runtime_diagnostics as pins
from scripts.ops import verify_staging_dispatch as verify

CONTROLLER = "e" * 40
REPO = "Katsiarynakavaleuskaya/PulsePlate"
SOURCE = "1bdcd7fc0fb91cb7b2726f923169fc00760b697a"  # pragma: allowlist secret - public PR 2507 SHA
RUN = "actions/runs/50776573645"
JOB = "actions/jobs/156727697305"
ARTIFACT = "actions/artifacts/17433281613"
BRANCH = "branches/main"
STEPS = """Bind backend checkout to its revision
Build & Push backend image (staging)
Verify immutable backend revision
Build & Push Caddy image (staging)
Validate immutable staging image references
Attest staged backend image provenance
Generate staged backend image SBOM
Attest staged backend image SBOM
Verify staged backend image attestations
Attest staged Caddy image provenance
Generate staged Caddy image SBOM
Attest staged Caddy image SBOM
Verify staged Caddy image attestations
Upload staging attestation verification artifact
Scan staged backend image
Scan staged Caddy image""".splitlines()


def _report(ref: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "artifact_uri": "oci://" + ref,
        "repo": REPO,
        "signer_workflow": f"{REPO}/.github/workflows/cd.yml",
        "source_ref": "refs/heads/main",
        "passed": True,
        "bundle_source": "oci-registry",
    }
    for name, kind in [
        ("provenance", "https://slsa.dev/provenance/v1"),
        ("sbom", "https://spdx.dev/Document/v2.3"),
    ]:
        statement = {"predicateType": kind, "redacted_statement_summary_sha256": "a" * 64}
        result[name] = {
            "name": name,
            "predicate_type": kind,
            "attestation_count": 1,
            "verification_result": [{"verificationResult": {"statement": statement}}],
        }
    return result


def _bind_zip(
    patch: pytest.MonkeyPatch, api: dict[str, Any], backend: dict[str, Any], extra: bool = False
) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, report in [("backend", backend), ("caddy", _report(pins.CADDY_REF))]:
            archive.writestr(f"{name}-provenance-attestation-check.json", json.dumps(report))
            archive.writestr(f"{name}-provenance-attestation-check.md", "synthetic")
        if extra:
            archive.writestr("other.md", "unexpected")
    data = buffer.getvalue()
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    patch.setattr(verify, "ARCHIVE_DIGEST", digest)
    patch.setattr(verify, "ARCHIVE_SIZE", len(data))
    api[ARTIFACT].update(digest=digest, size_in_bytes=len(data))
    api[ARTIFACT + "/zip"] = data


@pytest.fixture
def dispatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    output = tmp_path / "output"
    output.touch()
    for key, value in {
        "GITHUB_REPOSITORY": REPO,
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_SHA": CONTROLLER,
        "GITHUB_OUTPUT": str(output),
        "GH_TOKEN": "synthetic",
        "GITHUB_TOKEN": "synthetic",
    }.items():
        monkeypatch.setenv(key, value)
    success = {"status": "completed", "conclusion": "success"}
    repo = {"id": 1043311030, "full_name": REPO}
    api: dict[str, Any] = {
        RUN: {
            **success,
            "id": 50776573645,
            "name": "CD",
            "event": "push",
            "path": ".github/workflows/cd.yml",
            "head_branch": "main",
            "head_sha": SOURCE,
            "run_attempt": 1,
            "repository": repo,
            "head_repository": repo.copy(),
        },
        JOB: {
            **success,
            "id": 156727697305,
            "name": "build",
            "run_id": 50776573645,
            "head_sha": SOURCE,
            "steps": [dict(success, name=name) for name in STEPS],
        },
        ARTIFACT: {
            "id": 17433281613,
            "name": "docker-provenance-attestation-check-cd-staging",
            "expired": False,
            "workflow_run": {
                "head_sha": SOURCE,
                "head_branch": "main",
                "id": 50776573645,
                "repository_id": 1043311030,
                "head_repository_id": 1043311030,
            },
        },
        BRANCH: {"name": "main", "protected": True, "commit": {"sha": CONTROLLER}},
    }
    _bind_zip(monkeypatch, api, _report(pins.BACKEND_REF))
    cd = (verify.ROOT / ".github/workflows/cd.yml").read_text()
    contract = cd.split("id: staging-contract\n", 1)[1].split("} >>", 1)[0]
    files = re.findall(r"sha256sum ([^ ]+) ", contract)
    assert len(files) == len(set(files)) == 25
    reviewed = {
        "scripts/deploy.sh": ("100755", b"reviewed wrapper"),
        "scripts/ci/fetch_docker_source_artifacts.py": ("100644", b"reviewed helper"),
    }
    monkeypatch.setattr(
        verify,
        "CONTROLLER_FILES",
        {key: (mode, hashlib.sha256(data).hexdigest()) for key, (mode, data) in reviewed.items()},
    )
    for source in files:
        path = tmp_path / source
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(reviewed[source][1] if source in reviewed else source.encode())
    monkeypatch.setattr(verify, "ROOT", tmp_path)
    state = SimpleNamespace(api=api, output=output, calls=[], fail="", files=files)
    state.args = [
        "--controller-sha",
        CONTROLLER,
        "--source-run",
        "50776573645",
        "--github-output",
        str(output),
    ]

    def run(argv: list[str], **kwargs: Any) -> None:
        assert kwargs["check"] is True and kwargs["timeout"] == 30
        assert kwargs["cwd"] == tmp_path
        env = kwargs["env"]
        if argv[0] == "/usr/bin/gh":
            assert env["GH_TOKEN"] == env["GITHUB_TOKEN"] == "synthetic"
            assert argv[1:4] == ["api", "--hostname", "github.com"]
            assert len(argv) == 5 and argv[4].startswith(f"repos/{REPO}/")
            key = argv[4].removeprefix(f"repos/{REPO}/")
            state.calls.append(key)
            value = api[key]
            response = value if isinstance(value, bytes) else json.dumps(value).encode()
            kwargs["stdout"].write(response)
            return
        assert argv[0] == "/usr/bin/git"
        assert "GH_TOKEN" not in env and "GITHUB_TOKEN" not in env
        assert env["GIT_NO_REPLACE_OBJECTS"] == "1"
        if argv[1] == state.fail:
            raise OSError("synthetic private output")
        if argv[1] == "rev-parse":
            assert argv[2:] == ["HEAD"]
            kwargs["stdout"].write(f"{CONTROLLER}\n".encode())
        elif argv[1] == "merge-base":
            assert argv[2:] == ["--is-ancestor", SOURCE, CONTROLLER]
        elif argv[1] == "diff":
            stable = [source for source in files if source not in reviewed]
            assert argv[2:] == ["--quiet", "--no-ext-diff", SOURCE, CONTROLLER, "--", *stable]
        elif argv[1] == "ls-tree":
            assert argv[2:-1] == ["-z", CONTROLLER, "--"]
            name = argv[-1]
            mode = "120000" if state.fail == "mode" else reviewed[name][0]
            kwargs["stdout"].write(f"{mode} blob {'1' * 40}\t{name}\0".encode())
        elif argv[3].startswith(CONTROLLER + ":"):
            assert argv[1:3] == ["cat-file", "blob"]
            data = reviewed[argv[3].split(":")[1]][1]
            kwargs["stdout"].write(b"unreviewed" if state.fail == "changed" else data)
        else:
            assert argv[1:3] == ["cat-file", "blob"] and argv[3].startswith(SOURCE + ":")
            kwargs["stdout"].write(argv[3].split(":")[1].encode())

    tools = SimpleNamespace(which=lambda tool, path: "/usr/bin/" + tool)
    monkeypatch.setattr(verify, "shutil", tools)
    monkeypatch.setattr(
        verify,
        "subprocess",
        SimpleNamespace(run=run, DEVNULL=-3, SubprocessError=RuntimeError),
    )
    return state


def test_dispatch_exports_exact_installed_files(dispatch: SimpleNamespace) -> None:
    assert verify.main(dispatch.args) == 0
    assert dispatch.calls == [RUN, JOB, ARTIFACT, ARTIFACT + "/zip", BRANCH]
    backend, caddy, bundle = dispatch.output.read_text().splitlines()
    assert backend == f"backend_ref={pins.BACKEND_REF}"
    assert caddy == f"caddy_ref={pins.CADDY_REF}"
    assert bundle.startswith("bundle_sha256=")
    received = base64.b64decode(bundle.split("=", 1)[1], validate=True)
    expected = {}
    for path in dispatch.files:
        name = path.removeprefix("deploy/").replace("scripts/deploy.sh", "deploy.sh")
        name = name.replace("pulseplate-staging-postgres-backup", "pulseplate-postgres-backup")
        expected[name] = hashlib.sha256(path.encode()).hexdigest()
    assert received == "".join(f"{expected[k]}  {k}\n" for k in sorted(expected)).encode()


@pytest.mark.parametrize(
    ("source", "installed"),
    [
        ("scripts/deploy.sh", "deploy.sh"),
        (
            "scripts/ci/fetch_docker_source_artifacts.py",
            "scripts/ci/fetch_docker_source_artifacts.py",
        ),
    ],
)
def test_host_bundle_keeps_source_digest_for_controller_only_changes(
    dispatch: SimpleNamespace, source: str, installed: str
) -> None:
    """The staged checkout can differ from the release installed on the host."""
    assert verify.main(dispatch.args) == 0
    encoded = dispatch.output.read_text().split("bundle_sha256=", 1)[1].strip()
    rows = base64.b64decode(encoded, validate=True).decode("ascii").splitlines()
    # The fixture serves the literal source path as each original release blob.
    release_digest = hashlib.sha256(source.encode()).hexdigest()
    controller_digest = hashlib.sha256((verify.ROOT / source).read_bytes()).hexdigest()
    assert controller_digest == verify.CONTROLLER_FILES[source][1]
    assert release_digest != controller_digest
    assert [row for row in rows if row.endswith(f"  {installed}")] == [
        f"{release_digest}  {installed}"
    ]


@pytest.mark.parametrize(
    "endpoint,key,value,reason",
    [
        (RUN, "head_sha", CONTROLLER, "source CD run"),
        (RUN, "event", "workflow_dispatch", "source CD run"),
        (RUN, "path", ".github/workflows/other.yml", "source CD run"),
        (RUN, "run_attempt", True, "source CD run"),
        (RUN, "head_repository", {"id": 1}, "source repository"),
        (JOB, "conclusion", "failure", "source build"),
        (JOB, "run_id", 1, "source build"),
        (ARTIFACT, "expired", True, "artifact metadata"),
        (ARTIFACT, "digest", "sha256:" + "a" * 64, "artifact metadata"),
        (ARTIFACT, "workflow_run", {"id": 1}, "artifact run"),
        (BRANCH, "protected", False, "protected branch"),
        (BRANCH, "commit", {"sha": SOURCE}, "current main"),
    ],
)
def test_mismatched_api_evidence_has_no_outputs(
    dispatch: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
    endpoint: str,
    key: str,
    value: object,
    reason: str,
) -> None:
    dispatch.api[endpoint][key] = value
    assert verify.main(dispatch.args) == 1
    assert capsys.readouterr().err == f"Staging verification failed: {reason}\n"
    assert not dispatch.output.read_bytes()


@pytest.mark.parametrize(
    "case,reason",
    [
        ("rerun", "dispatch context"),
        ("credentials", "GitHub credentials"),
        ("source", "source selection"),
        ("occupied", "output"),
        ("drift", "bundle drift"),
        ("mode", "controller mode"),
        ("changed", "controller drift"),
        ("controller-worktree", "controller drift"),
        ("symlink", "bundle path"),
        ("merge-base", "evidence unavailable or malformed"),
        ("diff", "evidence unavailable or malformed"),
        ("step", "unsuccessful build step"),
        ("duplicate", "ambiguous build step"),
        ("zip", "archive digest"),
        ("extra", "archive members"),
        ("swap", "attestation subject"),
        ("sbom", "predicate results"),
        ("provenance", "predicate"),
    ],
)
def test_dispatch_refuses_unverified_release(
    dispatch: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: str,
    reason: str,
) -> None:
    steps = dispatch.api[JOB]["steps"]
    path = verify.ROOT / "deploy/Caddyfile"
    if case == "rerun":
        monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
    elif case == "credentials":
        monkeypatch.delenv("GH_TOKEN")
    elif case == "source":
        dispatch.args[3] = "50776573646"
    elif case == "occupied":
        dispatch.output.write_bytes(b"prior")
    elif case == "drift":
        path.write_bytes(b"changed")
    elif case == "symlink":
        path.unlink()
        path.symlink_to(dispatch.output)
    elif case == "controller-worktree":
        (verify.ROOT / "scripts/deploy.sh").write_bytes(b"changed")
    elif case in {"merge-base", "diff", "mode", "changed"}:
        dispatch.fail = case
    elif case == "step":
        steps[STEPS.index("Attest staged Caddy image SBOM")]["conclusion"] = "skipped"
    elif case == "duplicate":
        steps.append(steps[0])
    elif case == "zip":
        data = dispatch.api[ARTIFACT + "/zip"]
        dispatch.api[ARTIFACT + "/zip"] = b"!" + data[1:]
    else:
        report = _report(pins.CADDY_REF if case == "swap" else pins.BACKEND_REF)
        if case == "sbom":
            report["sbom"]["verification_result"] = []
        elif case == "provenance":
            report["provenance"]["attestation_count"] = 0
        _bind_zip(monkeypatch, dispatch.api, report, extra=case == "extra")
    assert verify.main(dispatch.args) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == f"Staging verification failed: {reason}\n"
    assert dispatch.output.read_bytes() == (b"prior" if case == "occupied" else b"")


def test_manual_controller_pins_real_helper_and_wrapper() -> None:
    helper = "scripts/ci/fetch_docker_source_artifacts.py"
    wrapper = "scripts/deploy.sh"
    assert set(verify.CONTROLLER_FILES) == {helper, wrapper}
    for path, mode in ((helper, "100644"), (wrapper, "100755")):
        expected = hashlib.sha256((verify.ROOT / path).read_bytes()).hexdigest()
        assert verify.CONTROLLER_FILES[path] == (mode, expected)
    pin = f'ALERTMANAGER_CONTRACT_HELPER_SHA256="{verify.CONTROLLER_FILES[helper][1]}"'
    assert (verify.ROOT / wrapper).read_text().count(pin) == 1
