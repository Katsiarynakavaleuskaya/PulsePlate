"""Exact AM12 producer admission, with independent #2494 history and no live actions."""

from __future__ import annotations

import base64
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, cast

import pytest

from scripts.ci import fetch_docker_source_artifacts as am
from scripts.ci.prometheus_source_image import GitHubRead

_C = "c" * 40
_H = "e" * 40
_FETCHER = "scripts/ci/fetch_docker_source_artifacts.py"
_REPO = "Katsiarynakavaleuskaya/PulsePlate"
_OWNER = {"id": 169792616, "login": "Katsiarynakavaleuskaya", "type": "User"}
_JOB = "alertmanager-candidate-build"
_ARCHIVE = b"authenticated synthetic candidate"


def _file_hashes() -> dict[str, str]:
    return {
        name: sha256((am.REPO_ROOT / name).read_bytes()).hexdigest()
        for name in am._ALERT_Q_SOURCE_FILES
    }


@pytest.fixture(autouse=True)
def _historical_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replay admissions at #2508 or preselection. New #2507 cases supply their own C."""
    monkeypatch.setattr(am, "_ALERT_ACCEPTED_CANDIDATE", am._ALERT_HISTORICAL_2508)
    monkeypatch.setattr(am, "_ALERT_OTEL_SOURCE", "")
    monkeypatch.setattr(am, "_ALERT_OTEL_C_SHA256", "")
    monkeypatch.setattr(am, "_ALERT_OTEL_INPUTS", {})


def _select_synthetic_otel(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Isolated selectors exercise admission. They never denote service observations."""
    from copy import deepcopy
    from scripts.ci.prometheus_source_image import canonical_data

    selected = deepcopy(am._ALERT_HISTORICAL_2508)
    selected.update(
        source=_C,
        run=121,
        job=123,
        artifact=122,
        zip_sha256="f" * 64,
        OCI_archive_sha256="d" * 64,
    )
    selected["source_files"][_FETCHER] = "a" * 64
    selected["source_files"][".github/workflows/cd.yml"] = "b" * 64
    selected["graph"]["manifest"]["digest"] = "sha256:" + "1" * 64
    selected["graph"]["config"]["digest"] = "sha256:" + "2" * 64
    selected["graph"]["files"]["usr/bin/alertmanager"] = "3" * 64
    selected["graph"]["files"]["usr/bin/amtool"] = "4" * 64
    monkeypatch.setattr(am, "_ALERT_OTEL_SOURCE", _C)
    monkeypatch.setattr(am, "_ALERT_OTEL_C_SHA256", sha256(canonical_data(selected)).hexdigest())
    monkeypatch.setattr(
        am,
        "_ALERT_OTEL_INPUTS",
        {"qualification": (101, 102, 103, "5" * 64), "support": (111, 112, 113, "6" * 64)},
    )
    monkeypatch.setattr(am, "_ALERT_ACCEPTED_CANDIDATE", selected)
    return selected


@pytest.fixture
def selected(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    test_path = "tests/test_notify_premium_alias_checkpoint_failure.py"
    files = _file_hashes()
    files[test_path] = sha256((am.REPO_ROOT / test_path).read_bytes()).hexdigest()
    candidate = {
        "run": 101,
        "artifact": 102,
        "job": 103,
        "source": _C,
        "attempt": 1,
        "source_files": files,
        "zip_sha256": sha256(_ARCHIVE).hexdigest(),
        "OCI_archive_sha256": "a" * 64,
        "graph": {"manifest": {"digest": "sha256:" + "b" * 64}},
    }
    monkeypatch.setattr(am, "_ALERT_ACCEPTED_CANDIDATE", candidate)
    monkeypatch.setattr(am, "_ALERT_COMPRESS_PRODUCER_SHA256", files[_FETCHER])
    return candidate


def test_am12_generation_and_reviewed_snapshot(
    selected: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    q = {"source": _C, "source_files": _file_hashes()}
    assert am._alertmanager_compress_source(selected)
    assert am._alertmanager_compress_source(q)
    assert not am._alertmanager_compress_source({"source": _C})
    assert not am._alertmanager_compress_source(am._ALERT_HISTORICAL_AM11)
    assert not am._alertmanager_compress_source(dict(q, source=am._ALERT_XNET062_SOURCE))
    assert not am._alertmanager_compress_source(dict(q, source=_H))
    drift = dict(q, source_files={**_file_hashes(), ".github/workflows/cd.yml": "b" * 64})
    assert not am._alertmanager_compress_source(drift)
    monkeypatch.setattr(am, "_ALERT_COMPRESS_PRODUCER_SHA256", "a" * 64)
    assert not am._alertmanager_compress_source(q)
    monkeypatch.setenv("GITHUB_SHA", _H)
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    assert am._alertmanager_compress_source(dict(q, source=_H))
    assert not am._alertmanager_compress_source(dict(drift, source=_H))
    monkeypatch.setenv("GITHUB_REF", "refs/heads/" + am._ALERT_Q_BRANCH)
    assert not am._alertmanager_compress_source(dict(q, source=_H))


def test_am12_spent_starts_are_exact(selected: dict[str, Any]) -> None:
    # SHA-256 of compact JSON for all non-skipped starts in the authenticated 62-run census.
    starts = am._alertmanager_compress_starts()
    assert len(starts) == 20
    assert sha256(json.dumps(sorted(starts), separators=(",", ":")).encode()).hexdigest() == (
        "87289154ee520e615c7642f09fe459be2da20f5c6d76cde7cca80fb83f4543d1"  # pragma: allowlist secret - public run inventory digest
    )
    assert am._alertmanager_compress_starts(selected) == starts | {
        (101, 103, _C, "success", am._ALERT_COMPRESS_BRANCH)
    }
    with pytest.raises(RuntimeError, match="AM_compress_expected_C_identity"):
        am._alertmanager_compress_starts(dict(selected, run=555))


@pytest.mark.parametrize("branch", [am._ALERT_COMPRESS_BRANCH, "main"])
def test_am12_explicit_predecessors(branch: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALERTMANAGER_PRODUCER_PR", "2513")
    binding = {"run": 1, "artifact": 2, "source": _C}
    assert am._alertmanager_producer_selectors((1, 2, _C), binding, branch)
    for supplied in ((None,) * 3, (1, None, _C), (True, 2, _C), (1, 3, _C), (1, 2, _H)):
        assert not am._alertmanager_producer_selectors(supplied, binding, branch)


def _run(run_id: int, sha: str, branch: str, conclusion: str | None) -> dict[str, Any]:
    return {
        "id": run_id,
        "head_sha": sha,
        "head_branch": branch,
        "event": "workflow_dispatch",
        "workflow_id": 7,
        "run_attempt": 1,
        "actor": _OWNER,
        "triggering_actor": _OWNER,
        "status": "in_progress" if conclusion is None else "completed",
        "conclusion": conclusion,
        "repository": {"id": 1043311030},
        "head_repository": {"id": 1043311030},
    }


class _API:
    """Model live source jobs and immutable historical starts, never starting a build."""

    def __init__(self, directory: Path, main: bool, fault: str) -> None:
        self.private = directory / "private"
        self.main = main
        self.fault = fault
        self.source = _H if main else _C
        self.branch = "main" if main else am._ALERT_COMPRESS_BRANCH
        self.starts = {row[0]: row for row in am._alertmanager_compress_starts()}
        if main and fault != "missing-C":
            self.starts[101] = (101, 103, _C, "success", am._ALERT_COMPRESS_BRANCH)
        if fault == "unexpected":
            self.starts[105] = (105, 106, _C, "failure", am._ALERT_COMPRESS_BRANCH)
        if fault == "omission":
            del self.starts[44885005008]

    def json(self, endpoint: str) -> dict[str, Any]:
        if endpoint.endswith("/actions/workflows/cd.yml"):
            return {"id": 7, "path": ".github/workflows/cd.yml"}
        if endpoint.endswith("/actions/runs/200"):
            run = _run(200, self.source, self.branch, None)
            if self.fault == "actor":
                run["triggering_actor"] = dict(_OWNER, id=42)
            return run
        if endpoint.endswith("/pulls/2513"):
            return {
                "number": 2513,
                "state": "closed" if self.main else "open",
                "merged": self.main,
                "merge_commit_sha": _C if self.fault == "merge" else _H,
                "commits": 2,
                "head": {
                    "ref": am._ALERT_COMPRESS_BRANCH,
                    "sha": _H if self.fault == "head" else _C,
                    "repo": {"id": 1043311030},
                },
                "base": {
                    "ref": "main",
                    "sha": _H if self.fault == "base" else am._ALERT_COMPRESS_BASE,
                    "repo": {"id": 1043311030},
                },
            }
        if endpoint.endswith("/git/commits/" + _H):
            return {
                "sha": _H,
                "parents": [{"sha": _C if self.fault == "parent" else am._ALERT_COMPRESS_BASE}],
            }
        if endpoint.endswith("/git/ref/heads/" + self.branch):
            return {
                "ref": "refs/heads/" + self.branch,
                "object": {"type": "commit", "sha": _C if self.fault == "old" else self.source},
            }
        if "/jobs?" in endpoint:
            return {"total_count": 1}
        if "/runs?event=" in endpoint:
            return {"total_count": len(self.starts) + 1}
        if endpoint.endswith("/repos/" + _REPO):
            return {"id": 1043311030, "full_name": _REPO}
        if endpoint.endswith("/actions/runs/101"):
            run = _run(101, _C, am._ALERT_COMPRESS_BRANCH, "success")
            if self.fault == "producer":
                run["actor"] = dict(_OWNER, login="wrong")
            return run
        if "/contents/" in endpoint:
            path = endpoint.split("/contents/")[1].split("?")[0]
            raw = (am.REPO_ROOT / path).read_bytes()
            return {
                "type": "file",
                "encoding": "base64",
                "path": path,
                "size": len(raw),
                "content": base64.b64encode(raw).decode(),
            }
        if endpoint.endswith("/actions/artifacts/102"):
            return {
                "id": 102,
                "expired": False,
                "name": "alertmanager-candidate-101-1",
                "size_in_bytes": len(_ARCHIVE),
                "digest": "sha256:" + sha256(_ARCHIVE).hexdigest(),
                "expires_at": "2099-01-01T00:00:00Z",
                "workflow_run": {
                    "id": 101,
                    "head_sha": _C,
                    "repository_id": 1043311030,
                    "head_repository_id": 1043311030,
                },
            }
        raise AssertionError(endpoint)

    def raw(self, endpoint: str, *, maximum: int) -> bytes:
        assert endpoint.endswith("/actions/artifacts/102/zip") and len(_ARCHIVE) < maximum
        return _ARCHIVE

    def pages(self, endpoint: str, key: str | None, count: int) -> list[dict[str, Any]]:
        if endpoint.endswith("/pulls/2513/commits"):
            return [{"sha": _H if self.fault == "graph" else _C}, {"sha": "d" * 40}]
        if endpoint.endswith("/runs/200/attempts/1/jobs"):
            return [
                {
                    "name": _JOB,
                    "id": 201,
                    "run_id": 200,
                    "head_sha": self.source,
                    "status": "in_progress",
                    "steps": [
                        {"name": name, "status": "completed", "conclusion": "success"}
                        for name in (
                            "Install isolated AM host tools through the locked owner",
                            "Verify isolated AM host import capability before effects",
                        )
                    ],
                }
            ]
        if "/runs?event=" in endpoint:
            return [
                _run(200, self.source, self.branch, None),
                *[_run(row[0], row[2], row[4], row[3]) for row in self.starts.values()],
            ]
        identifier = int(endpoint.split("/actions/runs/")[1].split("/")[0])
        run, job, sha, conclusion, _ = self.starts.get(identifier, (101, 103, _C, "success", ""))
        return [
            {
                "id": job,
                "name": _JOB,
                "run_id": run,
                "head_sha": sha,
                "status": "completed",
                "conclusion": conclusion,
            }
        ]


@pytest.mark.parametrize(
    "main,fault,diagnostic",
    [
        (False, "", ""),
        (False, "base", "AM_compress_actual_PR2513_branch"),
        (False, "head", "AM_actual_open_PR2513_C"),
        (False, "actor", "AM_compress_dispatch_owner"),
        (False, "unexpected", "AM_compress_exact_spent_history"),
        (False, "omission", "AM_compress_exact_spent_history"),
        (True, "", ""),
        (True, "parent", "AM_compress_actual_PR2513_squash"),
        (True, "merge", "AM_compress_actual_PR2513_squash"),
        (True, "old", "AM_actual_current_main_H"),
        (True, "graph", "AM_expected_C_in_actual_PR_graph"),
        (True, "producer", "AM_compress_dispatch_owner"),
        (True, "missing-C", "AM_compress_exact_spent_history"),
    ],
)
def test_am12_owner_and_source_admission(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    selected: dict[str, Any],
    main: bool,
    fault: str,
    diagnostic: str,
) -> None:
    api = _API(tmp_path, main, fault)
    ref = "refs/heads/" + api.branch
    for key, value in {
        "ALERTMANAGER_PRODUCER_PR": "2513",
        "GITHUB_ACTOR": _OWNER["login"],
        "GITHUB_ACTOR_ID": str(_OWNER["id"]),
        "GITHUB_TRIGGERING_ACTOR": _OWNER["login"],
        "GITHUB_REPOSITORY": _REPO,
        "GITHUB_REPOSITORY_ID": "1043311030",
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_RUN_ID": "200",
        "GITHUB_SHA": api.source,
        "GITHUB_REF": ref,
        "GITHUB_WORKFLOW_SHA": api.source,
        "GITHUB_WORKFLOW_REF": _REPO + "/.github/workflows/cd.yml@" + ref,
    }.items():
        monkeypatch.setenv(key, str(value))
    edges: list[tuple[str, str]] = []
    monkeypatch.setattr(
        am, "_alertmanager_native_ancestor", lambda _, root, a, b: edges.append((a, b))
    )
    if diagnostic:
        with pytest.raises(RuntimeError, match="^" + diagnostic + "$"):
            am._alertmanager_new_source_admission(
                cast(GitHubRead, api), api.source, support_only=False
            )
        return
    result = am._alertmanager_new_source_admission(
        cast(GitHubRead, api), api.source, support_only=False
    )
    assert edges == ([(_H, _H)] if main else [(am._ALERT_COMPRESS_PREDECESSOR, _C)])
    assert result["mode"] == ("H" if main else "C")
    assert result["expected_C"] == (selected if main else None)
    assert len(result["prior_builds"]) == (21 if main else 20)


_OTEL_BRANCH = "codex/obs2a-rolling-staging-30d"
_OTEL_BASE = "8573a3f022db1b3599721a2cf26e9d6002ec76e3"  # pragma: allowlist secret - reviewed main


def _otel_environment(monkeypatch: pytest.MonkeyPatch, sha: str, job: str) -> None:
    ref = "refs/heads/" + _OTEL_BRANCH
    for key, value in {
        "ALERTMANAGER_PRODUCER_PR": "2507",
        "GITHUB_ACTOR": _OWNER["login"],
        "GITHUB_ACTOR_ID": str(_OWNER["id"]),
        "GITHUB_TRIGGERING_ACTOR": _OWNER["login"],
        "GITHUB_REPOSITORY": _REPO,
        "GITHUB_REPOSITORY_ID": "1043311030",
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_RUN_ID": "200",
        "GITHUB_SHA": sha,
        "GITHUB_REF": ref,
        "GITHUB_JOB": job,
        "GITHUB_WORKFLOW_SHA": sha,
        "GITHUB_WORKFLOW_REF": _REPO + "/.github/workflows/cd.yml@" + ref,
    }.items():
        monkeypatch.setenv(key, str(value))


@pytest.mark.parametrize("kind", ["qualification", "support"])
@pytest.mark.parametrize("lane", ["2513", "main", "2508", "2507"])
def test_am12_live_inputs_before_and_after_selection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    request: pytest.FixtureRequest,
    kind: str,
    lane: str,
) -> None:
    """Exercise complete Q/S discovery with actual source hashes on each production route."""
    on_main = lane == "main"
    if lane != "2507":
        request.getfixturevalue("selected")
    if lane == "2513":
        monkeypatch.setattr(am, "_ALERT_COMPRESS_PRODUCER_SHA256", None)
        monkeypatch.setattr(am, "_ALERT_ACCEPTED_CANDIDATE", None)
    source = _C if lane == "2513" else _H
    branch = {
        "main": "main",
        "2513": am._ALERT_COMPRESS_BRANCH,
        "2508": am._ALERT_XNET064_BRANCH,
        "2507": _OTEL_BRANCH,
    }[lane]
    monkeypatch.setenv("GITHUB_SHA", source)
    monkeypatch.setenv("GITHUB_REF", "refs/heads/" + branch)
    monkeypatch.setenv("GITHUB_RUN_ID", "200")
    monkeypatch.setenv("ALERTMANAGER_PRODUCER_PR", "2508" if lane == "2508" else "2513")
    if lane == "2507":
        _otel_environment(monkeypatch, source, _JOB)
    name = (
        "alertmanager-module-qualification"
        if kind == "qualification"
        else "alertmanager-input-inspection"
    )

    class Inputs(_API):
        def json(self, endpoint: str) -> dict[str, Any]:
            if endpoint.endswith("/actions/runs/101"):
                return _run(101, source, branch, "success")
            if endpoint.endswith("/actions/artifacts/102"):
                artifact = super().json(endpoint)
                artifact["workflow_run"]["head_sha"] = source
                artifact["name"] = name + "-101-1"
                return artifact
            if "/artifacts?" in endpoint or "/runs?event=" in endpoint:
                return {"total_count": 1}
            return super().json(endpoint)

        def pages(self, endpoint: str, key: str | None, count: int) -> list[dict[str, Any]]:
            if key == "workflow_runs":
                return [_run(101, source, branch, "success")]
            if key == "artifacts":
                return [self.json("/actions/artifacts/102")]
            assert key == "jobs"
            return [dict(super().pages(endpoint, key, count)[0], name=name, head_sha=source)]

    binding = am._alertmanager_current_inputs(
        cast(GitHubRead, Inputs(tmp_path, on_main, "")),
        source,
        tmp_path / "authenticated.zip",
        kind=kind,
        source_files=_file_hashes(),
        upstream_version="0.34.2",
        source_branch=branch,
    )
    assert (binding["run"], binding["artifact"], binding["source"]) == (101, 102, source)
    assert am._alertmanager_compress_source(binding) == (lane in ("2513", "main"))
    assert am._alertmanager_otel_source(binding) == (lane == "2507")
    if lane == "2507":
        assert am._alertmanager_repair_owner(binding) == (2507, _OTEL_BRANCH)
        assert am._alertmanager_repair_base(binding) == _OTEL_BASE
        assert am._alertmanager_repair_plan_matches(
            binding, {"derivation_epoch": am._ALERT_OTEL_EPOCH}
        )
        assert not am._alertmanager_repair_plan_matches(
            binding, {"derivation_epoch": am._ALERT_XNET064_EPOCH}
        )
        assert am._alertmanager_producer_selectors((101, 102, source), binding, branch)
        for supplied in ((None,) * 3, (101, None, source), (101, 102, _C), (101, 103, source)):
            assert not am._alertmanager_producer_selectors(supplied, binding, branch)
        drift = dict(binding, source_files={**_file_hashes(), _FETCHER: "a" * 64})
        assert not am._alertmanager_otel_source(drift)
        assert not am._alertmanager_otel_source(dict(binding, source=_C))
        assert not am._alertmanager_otel_source(am._alertmanager_accepted_producer())
    assert am._alertmanager_xnet064_source(binding) == (lane == "2508")
    if lane == "2508":
        assert not am._alertmanager_producer_selectors((None,) * 3, binding, branch)
        assert not am._alertmanager_xnet064_source(dict(binding, source=_C))
        drift = dict(binding, source_files={**_file_hashes(), _FETCHER: "a" * 64})
        assert not am._alertmanager_xnet064_source(drift)
        monkeypatch.setenv("ALERTMANAGER_PRODUCER_PR", "2513")
        assert not am._alertmanager_xnet064_source(binding)


@pytest.mark.parametrize(
    "fault,diagnostic",
    [
        ("", ""),
        ("actor", "AM_compress_dispatch_owner"),
        ("base", "AM_xnet064_actual_PR2508_branch"),
        ("head", "AM_actual_open_PR2508_C"),
        ("old", "AM_xnet064_actual_PR2508_branch"),
        ("2513", "AM_xnet064_designated_producer"),
        ("main", "AM_xnet064_designated_producer"),
        ("omission", "AM_compress_exact_spent_history"),
        ("missing-H", "AM_compress_exact_spent_history"),
        ("unexpected", "AM_compress_exact_spent_history"),
    ],
)
def test_xnet064_admission_requires_actual_branch_and_all_spent_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str, diagnostic: str
) -> None:
    class NewSource(_API):
        def json(self, endpoint: str) -> dict[str, Any]:
            if endpoint.endswith("/pulls/2508"):
                pull = super().json("/pulls/2513")
                pull["number"] = 2508
                pull["head"]["ref"] = self.branch
                if fault != "base":
                    pull["base"][
                        "sha"
                    ] = "81500b693bc4e7b7186829182e49712a0dc6a33a"  # pragma: allowlist secret - public main SHA
                return pull
            if endpoint.endswith("/git/ref/heads/" + self.branch) and fault == "old":
                return {"ref": "refs/heads/" + self.branch, "object": {"type": "commit", "sha": _H}}
            return super().json(endpoint)

    # At the branch producer, #2513 was still the accepted candidate.
    monkeypatch.setattr(am, "_ALERT_ACCEPTED_CANDIDATE", am._ALERT_HISTORICAL_2513)
    api = NewSource(tmp_path, False, fault)
    api.branch = "codex/caddy-retained-ordinary-consumer"
    api.starts[49204495209] = (
        49204495209,
        151369496592,
        "c701b42a223f118b2eede3ba38e18189bf492dab",  # pragma: allowlist secret - public PR SHA
        "success",
        "codex/stabilize-main-docker-proxy-20261204",
    )
    if fault != "missing-H":
        api.starts[49484527243] = (
            49484527243,
            152335890534,
            "a1e7300d1236fd1f8c775a9b84672bde8ec6e983",  # pragma: allowlist secret - public main SHA
            "success",
            "main",
        )
    ref = "refs/heads/" + ("main" if fault == "main" else api.branch)
    for key, value in {
        "ALERTMANAGER_PRODUCER_PR": "2513" if fault == "2513" else "2508",
        "GITHUB_ACTOR": _OWNER["login"],
        "GITHUB_ACTOR_ID": str(_OWNER["id"]),
        "GITHUB_TRIGGERING_ACTOR": _OWNER["login"],
        "GITHUB_REPOSITORY": _REPO,
        "GITHUB_REPOSITORY_ID": "1043311030",
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_RUN_ID": "200",
        "GITHUB_SHA": api.source,
        "GITHUB_REF": ref,
        "GITHUB_WORKFLOW_SHA": api.source,
        "GITHUB_WORKFLOW_REF": _REPO + "/.github/workflows/cd.yml@" + ref,
    }.items():
        monkeypatch.setenv(key, str(value))
    edges: list[tuple[str, str]] = []
    monkeypatch.setattr(
        am, "_alertmanager_native_ancestor", lambda _, root, a, b: edges.append((a, b))
    )

    def admit() -> dict[str, Any]:
        return am._alertmanager_new_source_admission(
            cast(GitHubRead, api), api.source, support_only=False
        )

    if diagnostic:
        with pytest.raises(RuntimeError, match="^" + diagnostic + "$"):
            admit()
    else:
        result = admit()
        prior = (
            "a9a3dd4418e34feb18c961ac96cb50d5c64bc0cb"  # pragma: allowlist secret - public PR SHA
        )
        assert edges == [(prior, _C)]
        assert result["mode"] == "C"
        assert result["expected_C"] is None
        assert len(result["prior_builds"]) == 22


@pytest.mark.parametrize(
    "fault,diagnostic",
    [
        ("", ""),
        ("wrong-pr", "AM_xnet064_designated_producer"),
        ("unprotected", "AM_xnet064_designated_producer"),
        ("wrong-parent", "AM_xnet064_actual_PR2508_squash"),
        ("missing-C", "AM_compress_exact_spent_history"),
        ("prior-H", "AM_compress_exact_spent_history"),
        ("cross-branch", "AM_compress_exact_spent_history"),
    ],
)
def test_xnet064_first_main_requires_its_own_c_and_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str, diagnostic: str
) -> None:
    selected = am._alertmanager_accepted_producer()

    class Squash(_API):
        def json(self, endpoint: str) -> dict[str, Any]:
            if endpoint.endswith("/pulls/2508"):
                pull = super().json("/pulls/2513")
                pull["number"] = 2508
                pull["head"].update(ref=am._ALERT_XNET064_BRANCH, sha=selected["source"])
                pull["base"]["sha"] = am._ALERT_XNET064_BASE
                return pull
            if endpoint.endswith("/git/commits/" + _H) and fault != "wrong-parent":
                return {"sha": _H, "parents": [{"sha": am._ALERT_XNET064_BASE}]}
            return super().json(endpoint)

        def pages(self, endpoint: str, key: str | None, count: int) -> list[dict[str, Any]]:
            if endpoint.endswith("/pulls/2508/commits"):
                return [{"sha": selected["source"]}, {"sha": _C}]
            return super().pages(endpoint, key, count)

    api = Squash(tmp_path, True, "missing-C")
    for row in am._ALERT_PR2513_BUILD_STARTS:
        if not (fault == "prior-H" and row[4] == "main"):
            api.starts[row[0]] = row
    if fault != "missing-C":
        api.starts[50038304182] = (
            50038304182,
            154253578466,
            selected["source"],
            "success",
            am._ALERT_COMPRESS_BRANCH if fault == "cross-branch" else am._ALERT_XNET064_BRANCH,
        )
    ref = "refs/heads/main"
    for key, value in {
        "ALERTMANAGER_PRODUCER_PR": "2513" if fault == "wrong-pr" else "2508",
        "GITHUB_ACTOR": _OWNER["login"],
        "GITHUB_ACTOR_ID": str(_OWNER["id"]),
        "GITHUB_TRIGGERING_ACTOR": _OWNER["login"],
        "GITHUB_REPOSITORY": _REPO,
        "GITHUB_REPOSITORY_ID": "1043311030",
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_RUN_ID": "200",
        "GITHUB_SHA": _H,
        "GITHUB_REF": ref,
        "GITHUB_REF_PROTECTED": "false" if fault == "unprotected" else "true",
        "GITHUB_WORKFLOW_SHA": _H,
        "GITHUB_WORKFLOW_REF": _REPO + "/.github/workflows/cd.yml@" + ref,
    }.items():
        monkeypatch.setenv(key, str(value))
    monkeypatch.setattr(am, "_alertmanager_native_ancestor", lambda *args: None)

    def retained(
        reader: GitHubRead, run: int, artifact: int, source: str, path: Path, **kwargs: Any
    ) -> dict[str, Any]:
        assert (run, artifact, source) == (50038304182, 17110447930, selected["source"])
        assert kwargs["kind"] == "candidate"
        assert kwargs["source_branch"] == "codex/caddy-retained-ordinary-consumer"
        return selected

    monkeypatch.setattr(am, "_alertmanager_authenticated_inputs", retained)

    def admit() -> dict[str, Any]:
        return am._alertmanager_new_source_admission(cast(GitHubRead, api), _H, support_only=False)

    if diagnostic:
        with pytest.raises(RuntimeError, match="^" + diagnostic + "$"):
            admit()
        return
    result = admit()
    assert result["mode"] == "H"
    assert result["expected_C"] == selected
    assert result["prior_builds"] == sorted(api.starts.values())
    assert len(result["prior_builds"]) == 23


@pytest.mark.parametrize("kind", ["qualification", "support", "candidate"])
@pytest.mark.parametrize(
    "fault,diagnostic",
    [
        ("", "verified source handoff"),
        ("branch", "AM_xnet064_exact_source_branch"),
        ("actor", "AM_compress_dispatch_owner"),
        ("job", "AM_qualification_successful_unique_job"),
        ("tuple", "AM_xnet064_retained_input"),
    ],
)
def test_retained_2508_job_authentication_before_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, fault: str, diagnostic: str
) -> None:
    selected = am._alertmanager_accepted_producer()
    branch = "codex/caddy-retained-ordinary-consumer"
    source = selected["source"]
    coordinates = {
        "qualification": (
            50035475499,
            17107860381,
            154243863010,
            "alertmanager-module-qualification",
        ),
        "support": (50036894860, 17106228256, 154248767596, "alertmanager-input-inspection"),
        "candidate": (50038304182, 17110447930, 154253578466, _JOB),
    }
    run, artifact, job, name = coordinates[kind]
    monkeypatch.setenv("GITHUB_REF", "refs/pull/2508/merge")
    monkeypatch.setenv("GITHUB_SHA", _H)

    class Retained(_API):
        def json(self, endpoint: str) -> dict[str, Any]:
            if endpoint.endswith(f"/actions/runs/{run}"):
                record = _run(run, source, branch, "success")
                if fault == "actor":
                    record["actor"] = dict(_OWNER, id=9)
                return record
            if "/contents/" in endpoint:
                assert endpoint.endswith("?ref=" + source)
                raise RuntimeError("verified source handoff")
            return super().json(endpoint)

        def pages(self, endpoint: str, key: str | None, count: int) -> list[dict[str, Any]]:
            assert endpoint.endswith(f"/actions/runs/{run}/attempts/1/jobs")
            return [
                {
                    "id": job + (1 if fault == "job" else 0),
                    "name": name,
                    "run_id": run,
                    "head_sha": source,
                    "status": "completed",
                    "conclusion": "success",
                }
            ]

    options: dict[str, Any] = {}
    if kind != "candidate":
        options["current_source_files"] = {
            k: selected["source_files"][k] for k in am._ALERT_Q_SOURCE_FILES
        }
        options["current_artifact_digest"] = "sha256:" + am._ALERT_XNET064_INPUTS[kind][3]
    elif fault == "tuple":
        diagnostic = "AM_accepted_producer_exact_selectors"
    with pytest.raises(RuntimeError, match="^" + diagnostic + "$"):
        am._alertmanager_authenticated_inputs(
            cast(GitHubRead, Retained(tmp_path, False, "")),
            run,
            artifact + (1 if fault == "tuple" else 0),
            source,
            tmp_path / "retained.zip",
            kind=kind,
            source_branch=am._ALERT_COMPRESS_BRANCH if fault == "branch" else branch,
            upstream_version="0.34.2",
            **options,
        )


def test_retained_2508_prior_builds_match_the_observed_census() -> None:
    starts = am._alertmanager_compress_starts(xnet064=True)
    assert len(starts) == 22
    assert sha256(json.dumps(sorted(starts), separators=(",", ":")).encode()).hexdigest() == (
        "4ef89df85e7d2a025d58c8719742cea6ff145c4f65331cc8ed2f2117bf660cd8"  # pragma: allowlist secret - C prior builds
    )


def test_selected_2508_only_allows_explicit_protected_main_rebuild(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_SHA", _H)
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setenv("GITHUB_REF_PROTECTED", "true")
    monkeypatch.setenv("ALERTMANAGER_PRODUCER_PR", "2508")
    binding = {"source": _H, "source_files": _file_hashes()}
    assert am._alertmanager_xnet064_source(binding)
    assert not am._alertmanager_compress_source(binding)
    for key, value in (
        ("GITHUB_REF", "refs/heads/" + am._ALERT_XNET064_BRANCH),
        ("GITHUB_REF_PROTECTED", "false"),
        ("ALERTMANAGER_PRODUCER_PR", "2513"),
        ("ALERTMANAGER_PRODUCER_PR", ""),
    ):
        with monkeypatch.context() as changed:
            changed.setenv(key, value)
            assert not am._alertmanager_xnet064_source(binding)
            assert not am._alertmanager_compress_source(binding)


@pytest.mark.parametrize(
    "fault,diagnostic",
    [
        ("", ""),
        ("support", ""),
        ("actor", "AM_compress_dispatch_owner"),
        ("base", "AM_otel_actual_PR2507_branch"),
        ("missing-steps", "AM_host_install_step_inventory"),
        ("bad-step", "AM_host_install_step_inventory"),
        ("head", "AM_actual_open_PR2507_C"),
        ("old", "AM_otel_current_branch"),
        ("fork", "AM_current_C_H_API_binding"),
        ("closed", "AM_actual_open_PR2507_C"),
        ("omission", "AM_compress_exact_spent_history"),
        ("unexpected", "AM_compress_exact_spent_history"),
        ("missing-C", "AM_compress_exact_spent_history"),
        ("missing-H", "AM_compress_exact_spent_history"),
        ("wrong-H", "AM_compress_exact_spent_history"),
        ("wrong-job", "AM_otel_designated_producer"),
        ("wrong-pr", "AM_otel_designated_producer"),
        ("main", "AM_otel_designated_producer"),
    ],
)
def test_otel_preselection_requires_exact_open_pr_and_both_previous_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str, diagnostic: str
) -> None:
    support_only = fault == "support"
    job = "alertmanager-input-inspection" if support_only else _JOB

    class Branch(_API):
        def json(self, endpoint: str) -> dict[str, Any]:
            if endpoint.endswith("/pulls/2507"):
                pull = super().json("/pulls/2513")
                pull["number"] = 2507
                pull["head"]["ref"] = _OTEL_BRANCH
                pull["base"]["sha"] = _H if fault == "base" else _OTEL_BASE
                if fault == "fork":
                    pull["head"]["repo"]["id"] = 555
                if fault == "closed":
                    pull["state"] = "closed"
                return pull
            if endpoint.endswith("/git/ref/heads/" + self.branch) and fault == "old":
                return {"ref": "refs/heads/" + self.branch, "object": {"type": "commit", "sha": _H}}
            return super().json(endpoint)

        def pages(self, endpoint: str, key: str | None, count: int) -> list[dict[str, Any]]:
            rows = super().pages(endpoint, key, count)
            if endpoint.endswith("/runs/200/attempts/1/jobs"):
                rows[0]["name"] = job
                if fault == "missing-steps":
                    del rows[0]["steps"]
                if fault == "bad-step":
                    rows[0]["steps"].append(None)
            return rows

    api = Branch(tmp_path, False, fault)
    api.branch = _OTEL_BRANCH
    for row in am._ALERT_PR2513_BUILD_STARTS:
        api.starts[row[0]] = row
    if fault != "missing-C":
        api.starts[50038304182] = (
            50038304182,
            154253578466,
            "54dc9d25d821a70a9e667bc5f420336d9ee9b47e",  # pragma: allowlist secret - verified C
            "success",
            "codex/caddy-retained-ordinary-consumer",
        )
    if fault != "missing-H":
        api.starts[50480918661] = (
            50480918661,
            155762592125,
            _H if fault == "wrong-H" else _OTEL_BASE,
            "success",
            "main",
        )
    _otel_environment(monkeypatch, _C, job)
    if fault == "main":
        monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
        monkeypatch.setenv("GITHUB_REF_PROTECTED", "true")
    if fault == "wrong-pr":
        monkeypatch.setenv("ALERTMANAGER_PRODUCER_PR", "2508")
    if fault == "wrong-job":
        monkeypatch.setenv("GITHUB_JOB", "alertmanager-main-publication")
    edges: list[tuple[str, str]] = []
    monkeypatch.setattr(
        am, "_alertmanager_native_ancestor", lambda _, root, a, b: edges.append((a, b))
    )

    def admit() -> dict[str, Any]:
        return am._alertmanager_new_source_admission(
            cast(GitHubRead, api), _C, support_only=support_only
        )

    if diagnostic:
        with pytest.raises(RuntimeError, match="^" + diagnostic + "$"):
            admit()
        return
    result = admit()
    assert result["mode"] == "C"
    assert result["branch"] == _OTEL_BRANCH
    assert result["expected_C"] is result["merge_commit"] is None
    assert edges == [(_OTEL_BASE, _C)]
    if support_only:
        assert result["prior_builds"] == []
    else:
        starts = result["prior_builds"]
        assert len(starts) == 24
        assert sha256(json.dumps(starts, separators=(",", ":")).encode()).hexdigest() == (
            "3326cfe9991e45fb5ea048e509b1a43b7ad96592b526584fa17905d248c2c9a3"  # pragma: allowlist secret - 23 preceding starts plus H
        )


@pytest.mark.parametrize(
    "key,value",
    [
        ("GITHUB_REF", "refs/heads/main"),
        ("GITHUB_REF", "refs/pull/2507/merge"),
        ("GITHUB_WORKFLOW_REF", _REPO + "/.github/workflows/cd.yml@refs/heads/main"),
        ("GITHUB_ACTOR", "other"),
        ("GITHUB_ACTOR_ID", "0"),
        ("GITHUB_TRIGGERING_ACTOR", "other"),
        ("GITHUB_REPOSITORY_ID", "0"),
        ("GITHUB_REPOSITORY", "fork/PulsePlate"),
        ("GITHUB_EVENT_NAME", "push"),
        ("GITHUB_RUN_ATTEMPT", "2"),
        ("GITHUB_WORKFLOW_SHA", _H),
        ("GITHUB_SHA", _OTEL_BASE),
        ("GITHUB_JOB", _JOB),
        ("ALERTMANAGER_PRODUCER_PR", "2508"),
    ],
)
def test_otel_qualification_rejects_crossed_dispatch_before_acquisition(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, key: str, value: str
) -> None:
    _otel_environment(monkeypatch, _C, "alertmanager-module-qualification")
    assert am._alertmanager_otel_live_context()
    monkeypatch.setenv(key, value)
    if key == "GITHUB_SHA":
        monkeypatch.setenv("GITHUB_WORKFLOW_SHA", value)
    output = tmp_path / "metadata"
    with pytest.raises(RuntimeError, match="AM_compress_qualification_ref"):
        am._alertmanager_module_phase(output, 100.0, 825)
    assert not output.exists()


@pytest.mark.parametrize(
    "fault,diagnostic",
    [
        ("previous-epoch", "AM_062_report_epoch"),
        ("missing-xnet-capture", "AM_062_closed_member_inventory"),
        ("missing-otel-capture", "AM_062_closed_member_inventory"),
        ("extra", "AM_062_closed_member_inventory"),
        ("complete-member-list", "AM_frozen_inventory"),
    ],
)
def test_otel_archive_requires_separate_locks_for_both_replays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str, diagnostic: str
) -> None:
    from tests.test_docker_workflow_build_path_contract import (
        _alertmanager_payload_zip,
        _alertmanager_retained_fixture,
    )

    _otel_environment(monkeypatch, _C, "alertmanager-input-inspection")
    files = _alertmanager_retained_fixture(
        tmp_path,
        monkeypatch,
        {"go.mod": b"original", "go.sum": b"sums"},
        {"go.mod": b"terminal", "go.sum": b"final sums"},
    )
    report = json.loads(files["module-qualification.json"])
    report["derivation_epoch"] = (
        am._ALERT_XNET064_EPOCH if fault == "previous-epoch" else am._ALERT_OTEL_EPOCH
    )
    files["go-compiler-input-members.json"] = b"[]"
    # Stop at the frozen inventory boundary. This synthetic ZIP cannot qualify native inputs.
    files["frozen-inputs-inventory.json"] = b"{}"
    for number in (1, 2):
        prefix = f"replay{number}-"
        files[prefix + "original-source.json"] = b"[]"
        for stage in ("", "compress-", "xnet064-", "otel-"):
            for lock in ("go.mod", "go.sum"):
                files[prefix + stage + "post-get-" + lock] = stage.encode()
        for command in ("alertmanager", "amtool"):
            label = prefix + "baseline-" + command
            channels = {name: label + "." + name for name in ("stdout", "stderr")}
            report["native_records"].append(channels)
            files.update({name: b"[]" for name in channels.values()})
    if fault == "missing-xnet-capture":
        del files["replay1-xnet064-post-get-go.mod"]
    if fault == "missing-otel-capture":
        del files["replay2-otel-post-get-go.sum"]
    if fault == "extra":
        files["replay1-unverified-post-get-go.sum"] = b"extra"
    files["module-qualification.json"] = json.dumps(report).encode()
    archive = _alertmanager_payload_zip(tmp_path, files)
    binding = {
        "source": _C,
        "source_files": _file_hashes(),
        "run": 101,
        "artifact": 102,
        "attempt": 1,
        "zip_sha256": sha256(archive.read_bytes()).hexdigest(),
    }
    with pytest.raises(RuntimeError, match="^" + diagnostic + "$"):
        am._alertmanager_qualified_payload(archive, current=True, xnet062_qualification=binding)


def _otel_main_environment(monkeypatch: pytest.MonkeyPatch, sha: str, job: str) -> None:
    _otel_environment(monkeypatch, sha, job)
    ref = "refs/heads/main"
    monkeypatch.setenv("GITHUB_REF", ref)
    monkeypatch.setenv("GITHUB_WORKFLOW_REF", _REPO + "/.github/workflows/cd.yml@" + ref)
    monkeypatch.setenv("GITHUB_REF_PROTECTED", "true")


@pytest.mark.parametrize(
    "fault,diagnostic",
    [
        ("", ""),
        ("support", ""),
        ("branch", "AM_otel_designated_producer"),
        ("unprotected", "AM_otel_designated_producer"),
        ("actor", "AM_compress_dispatch_owner"),
        ("producer", "AM_otel_designated_producer"),
        ("different-merge", "AM_otel_actual_PR2507_squash"),
        ("parent", "AM_otel_PR2507_exact_tree_parent"),
        ("tree", "AM_otel_PR2507_exact_tree_parent"),
        ("graph", "AM_expected_C_in_actual_PR_graph"),
        ("missing-C", "AM_compress_exact_spent_history"),
        ("missing-2508-C", "AM_compress_exact_spent_history"),
        ("missing-2508-H", "AM_compress_exact_spent_history"),
        ("crossed", "AM_compress_exact_spent_history"),
        ("unexpected", "AM_compress_exact_spent_history"),
    ],
)
def test_selected_otel_main_rebuild_joins_original_c_and_all_spent_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str, diagnostic: str
) -> None:
    selected = _select_synthetic_otel(monkeypatch)
    final = "f" * 40
    support = fault == "support"
    job = "alertmanager-input-inspection" if support else _JOB
    _otel_main_environment(monkeypatch, _H, job)
    if fault == "branch":
        _otel_environment(monkeypatch, _H, job)
    elif fault == "producer":
        monkeypatch.setenv("ALERTMANAGER_PRODUCER_PR", "2508")
    elif fault == "unprotected":
        monkeypatch.setenv("GITHUB_REF_PROTECTED", "false")

    class Merged(_API):
        def json(self, endpoint: str) -> dict[str, Any]:
            if endpoint.endswith("/pulls/2507"):
                pr = super().json("/pulls/2513")
                pr.update(number=2507, merge_commit_sha=_C if fault == "different-merge" else _H)
                pr["head"].update(ref=_OTEL_BRANCH, sha=final)
                return pr
            if endpoint.endswith("/git/commits/" + _H):
                return {
                    "sha": _H,
                    "parents": [{"sha": _C if fault == "parent" else _OTEL_BASE}],
                    "tree": {"sha": "a" * 40},
                }
            if endpoint.endswith("/git/commits/" + final):
                return {"sha": final, "tree": {"sha": ("b" if fault == "tree" else "a") * 40}}
            return super().json(endpoint)

        def pages(self, endpoint: str, key: str | None, count: int) -> list[dict[str, Any]]:
            if endpoint.endswith("/pulls/2507/commits"):
                return [{"sha": _H if fault == "graph" else _C}, {"sha": final}]
            rows = super().pages(endpoint, key, count)
            if endpoint.endswith("/runs/200/attempts/1/jobs"):
                rows[0]["name"] = job
            return rows

    api = Merged(tmp_path, True, fault)
    api.starts.pop(101, None)
    prior = am._alertmanager_compress_starts(otel=True)
    assert len(prior) == 24
    assert sha256(json.dumps(sorted(prior), separators=(",", ":")).encode()).hexdigest() == (
        "3326cfe9991e45fb5ea048e509b1a43b7ad96592b526584fa17905d248c2c9a3"  # pragma: allowlist secret - observed public census
    )
    for row in prior:
        api.starts[row[0]] = row
    if fault != "missing-C":
        api.starts[121] = (121, 123, _C, "success", "main" if fault == "crossed" else _OTEL_BRANCH)
    if fault == "missing-2508-C":
        del api.starts[50038304182]
    if fault == "missing-2508-H":
        del api.starts[50480918661]
    edges: list[tuple[str, str]] = []
    monkeypatch.setattr(
        am, "_alertmanager_native_ancestor", lambda _, root, a, b: edges.append((a, b))
    )

    def retained(
        reader: GitHubRead, run: int, artifact: int, source: str, path: Path, **kwargs: Any
    ) -> dict[str, Any]:
        assert (run, artifact, source) == (121, 122, _C)
        assert kwargs["kind"] == "candidate" and kwargs["source_branch"] == _OTEL_BRANCH
        return selected

    monkeypatch.setattr(am, "_alertmanager_authenticated_inputs", retained)

    def admit() -> dict[str, Any]:
        return am._alertmanager_new_source_admission(
            cast(GitHubRead, api), _H, support_only=support
        )

    if diagnostic:
        with pytest.raises(RuntimeError, match="^" + diagnostic + "$"):
            admit()
        return
    result = admit()
    assert edges == [(_H, _H)]
    assert result["mode"] == "H" and result["merge_commit"] == _H
    assert result["expected_C"] == (None if support else selected)
    assert result["prior_builds"] == ([] if support else sorted(api.starts.values()))
    assert len(result["prior_builds"]) == (0 if support else 25)


@pytest.mark.parametrize("kind", ["qualification", "support", "candidate"])
@pytest.mark.parametrize("fault", ["", "branch", "actor", "archive", "job"])
def test_otel_retained_inputs_after_selection_are_bound_to_original_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, fault: str
) -> None:
    selected = _select_synthetic_otel(monkeypatch)
    _otel_main_environment(monkeypatch, _H, _JOB)
    coordinates = {
        "qualification": (101, 102, 103, "alertmanager-module-qualification"),
        "support": (111, 112, 113, "alertmanager-input-inspection"),
        "candidate": (121, 122, 123, _JOB),
    }
    run, artifact, job, name = coordinates[kind]

    class Retained(_API):
        def json(self, endpoint: str) -> dict[str, Any]:
            if endpoint.endswith(f"/actions/runs/{run}"):
                record = _run(run, _C, _OTEL_BRANCH, "success")
                if fault == "actor":
                    record["actor"] = dict(_OWNER, id=17)
                return record
            if "/contents/" in endpoint:
                assert endpoint.endswith("?ref=" + _C)
                raise RuntimeError("authenticated original source")
            return super().json(endpoint)

        def pages(self, endpoint: str, key: str | None, count: int) -> list[dict[str, Any]]:
            assert endpoint.endswith(f"/actions/runs/{run}/attempts/1/jobs")
            return [
                {
                    "id": job + (1 if fault == "job" else 0),
                    "name": name,
                    "run_id": run,
                    "head_sha": _C,
                    "status": "completed",
                    "conclusion": "success",
                }
            ]

    options: dict[str, Any] = {}
    if kind != "candidate":
        options["current_source_files"] = {
            k: selected["source_files"][k] for k in am._ALERT_Q_SOURCE_FILES
        }
        options["current_artifact_digest"] = "sha256:" + am._ALERT_OTEL_INPUTS[kind][3]
    diagnostic = {
        "": "authenticated original source",
        "actor": "AM_compress_dispatch_owner",
        "archive": (
            "AM_accepted_producer_exact_selectors"
            if kind == "candidate"
            else "AM_otel_retained_input"
        ),
        "branch": "AM_otel_exact_source_branch",
        "job": "AM_qualification_successful_unique_job",
    }[fault]
    with pytest.raises(RuntimeError, match="^" + diagnostic + "$"):
        am._alertmanager_authenticated_inputs(
            cast(GitHubRead, Retained(tmp_path, True, "")),
            run,
            artifact + (1 if fault == "archive" else 0),
            _C,
            tmp_path / "input.zip",
            kind=kind,
            upstream_version="0.34.2",
            source_branch="main" if fault == "branch" else _OTEL_BRANCH,
            **options,
        )
