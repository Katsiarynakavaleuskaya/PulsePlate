"""Alertmanager 0.34.2 replacement keeps PR, first-main and published reads disjoint."""

from __future__ import annotations

import json
import shutil
from argparse import Namespace
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from scripts.ci import check_docker_runtime_dependency_surface as authority
from scripts.ci import fetch_docker_source_artifacts as source
from scripts.ci import prometheus_source_image as transport


@pytest.fixture(params=[2513, 2508])
def replacement(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> dict[str, Any]:
    if request.param == 2508:
        return source._alertmanager_accepted_producer()
    selected = deepcopy(source._ALERT_HISTORICAL_0342)
    selected.update(source="a" * 40, run=55, artifact=56, job=57, zip_sha256="a" * 64)
    selected["source_files"]["scripts/ci/fetch_docker_source_artifacts.py"] = "b" * 64
    selected["graph"]["manifest"]["digest"] = "sha256:" + "c" * 64
    selected["graph"]["config"]["digest"] = "sha256:" + "d" * 64
    monkeypatch.setattr(source, "_ALERT_ACCEPTED_CANDIDATE", selected)
    monkeypatch.setattr(source, "_ALERT_COMPRESS_PRODUCER_SHA256", "b" * 64)
    assert source._alertmanager_compress_source(source._alertmanager_accepted_producer())
    return selected


@pytest.mark.parametrize(
    "mode,fault,expected",
    [
        ("own", None, "repair_PR_retained"),
        ("own", "no-pin", "AM_compress_designated_repair"),
        ("own", "moved-base", "AM_compress_designated_repair"),
        ("own", "wrong-branch", "AM_receiver_branch"),
        ("own", "missing-D", "AM_repair_qualifying_dispatch_required"),
        ("own", "prior-C", "AM_repair_exact_accepted_subject"),
        ("other", None, "ordinary_published_PR"),
        ("other", "reused-branch", "AM_compress_designated_repair"),
        ("first", None, "genuine_first_main_retained"),
        ("first", "wrong-parent", "AM_compress_first_main_exact_squash"),
        ("first", "two-parents", "AM_compress_first_main_exact_squash"),
        ("first", "missing-D", "AM_compress_first_main_qualified_dispatch"),
        ("first", "prior-C", "AM_compress_first_main_qualified_dispatch"),
        ("first", "retry", "ordinary_published_main"),
        ("later", None, "ordinary_published_main"),
    ],
)
def test_compress_reader_route(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    replacement: dict[str, Any],
    mode: str,
    fault: str | None,
    expected: str,
) -> None:
    current = replacement["run"] == 50038304182
    base = source._ALERT_XNET064_BASE if current else source._ALERT_COMPRESS_BASE
    head, controller, squash = "b" * 40, "c" * 40, "d" * 40
    pr_event = mode in ("own", "other")
    number = 9999 if mode == "other" else (2508 if current else 2513)
    branch = source._ALERT_XNET064_BRANCH if current else source._ALERT_COMPRESS_BRANCH
    if fault == "wrong-branch" or (mode == "other" and fault != "reused-branch"):
        branch = "codex/other"
    current_main = {
        "own": "e" * 40 if fault == "moved-base" else base,
        "first": squash,
        "other": squash,
        "later": "f" * 40,
    }[mode]
    repo = {"id": 1043311030, "full_name": transport.GHCR_REPOSITORY}
    pr = {
        "number": number,
        "state": "open" if pr_event else "closed",
        "head": {"sha": head, "ref": branch, "repo": repo},
        "base": {"sha": current_main, "ref": "main", "repo": repo},
        "merged": not pr_event,
        "merge_commit_sha": None if pr_event else squash,
    }
    before = "e" * 40 if fault == "wrong-parent" else base
    event = {
        "repository": repo,
        "number": number,
        "pull_request": deepcopy(pr),
        "ref": "refs/heads/main",
        "after": current_main,
        "before": before,
        "deleted": False,
    }
    args = Namespace(
        source_sha=head if pr_event else current_main,
        material_root=tmp_path,
        alertmanager_controller_source=controller if pr_event else current_main,
        alertmanager_qualification_run=50035475499 if current else 51,
        alertmanager_qualification_artifact=17107860381 if current else 52,
        alertmanager_support_run=50036894860 if current else 53,
        alertmanager_support_artifact=17106228256 if current else 54,
        alertmanager_qualification_source=replacement["source"],
        alertmanager_support_source=replacement["source"],
    )
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request" if pr_event else "push")
    monkeypatch.setenv("GITHUB_REF", f"refs/pull/{number}/merge" if pr_event else "refs/heads/main")
    monkeypatch.setenv("GITHUB_SHA", args.source_sha)
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2" if fault == "retry" else "1")
    monkeypatch.setenv("ALERTMANAGER_CALLER_KIND", "shared-pr")
    monkeypatch.delenv("ALERTMANAGER_REPAIR_PIN_CHANGED", raising=False)
    if mode == "own" and fault != "no-pin":
        monkeypatch.setenv("ALERTMANAGER_REPAIR_PIN_CHANGED", "true")
    observed: list[str] = []

    class API:
        def json(self, path: str) -> dict[str, Any]:
            if path.endswith("/git/ref/heads/main"):
                return {"object": {"sha": current_main}}
            assert path.endswith(f"/pulls/{number}")
            return pr

    class Native:
        def __init__(self, *args: Any) -> None:
            pass

        def run(self, argv: list[str], *args: Any, **kwargs: Any) -> bytes:
            assert "rev-list" in argv and argv[-1] == squash
            return " ".join([squash, before] + ([head] if fault == "two-parents" else [])).encode()

    def dispatch(
        read: Any, record: dict[str, Any], *, subject: dict[str, str], historical: bool = False
    ) -> dict[str, str] | None:
        assert record == pr and historical == (mode == "first")
        assert subject == source._alertmanager_repair_subject(
            replacement,
            "50035475499/17107860381" if current else "51/52",
            "50036894860/17106228256" if current else "53/54",
        )
        observed.append("historical" if historical else "live")
        if fault == "missing-D":
            return None
        grant = dict(subject, base=base, controller=controller, callers=head)
        if fault == "prior-C":
            grant["c"] = "43811981051/14202207192"
        return grant

    monkeypatch.setattr(source, "_alertmanager_upstream_identity", lambda **kw: "0.34.2")
    monkeypatch.setattr(source, "_alertmanager_original_lineage", lambda *_: "0.34.2")
    monkeypatch.setattr(
        source, "_alertmanager_transition_successor", lambda *a, **k: observed.append("K/W")
    )
    monkeypatch.setattr(authority, "publisher_repair_dispatch", dispatch)
    monkeypatch.setattr(authority, "publisher_repair_run", lambda *a: observed.append("job"))
    monkeypatch.setattr(transport, "Native", Native)

    def invoke() -> dict[str, Any]:
        return source._alertmanager_reader_route(API(), args, event, tmp_path, 100)

    if expected.startswith("AM_"):
        with pytest.raises(transport.QualificationError, match=f"^{expected}$"):
            invoke()
        assert "job" not in observed
    else:
        assert invoke()["mode"] == expected
        assert observed == {
            "repair_PR_retained": ["live", "K/W", "job"],
            "genuine_first_main_retained": ["historical"],
        }.get(expected, [])


@pytest.mark.parametrize("fault", [None, "prior-missing", "source-unreachable"])
def test_compress_lineage_proves_both_pr_graphs(
    monkeypatch: pytest.MonkeyPatch, replacement: dict[str, Any], fault: str | None
) -> None:
    monkeypatch.setattr(source, "_alertmanager_upstream_identity", lambda **kw: "0.34.2")
    donor, old = source._ALERT_DONOR_SOURCE, source._ALERT_HISTORICAL_C10["source"]
    previous = source._ALERT_HISTORICAL_0342["source"]
    current = replacement["source"]
    repo = {"id": 1043311030}
    graph = {
        2494: [
            {"sha": old, "parents": []},
            {"sha": donor, "parents": [{"sha": old}]},
            {"sha": previous, "parents": [{"sha": donor}]},
        ],
        2513: [
            {"sha": current, "parents": []},
            {"sha": "d" * 40, "parents": [{"sha": current}]},
        ],
    }
    if replacement["run"] == 50038304182:
        graph[2508] = graph[2513]
        graph[2513] = [{"sha": source._ALERT_HISTORICAL_2513["source"], "parents": []}]
    if fault == "prior-missing":
        graph[2494].pop()
    elif fault == "source-unreachable":
        graph[2508 if 2508 in graph else 2513][-1]["parents"] = []
    seen: set[int] = set()

    class API:
        def json(self, path: str) -> dict[str, Any]:
            number = int(path.rsplit("/", 1)[1])
            branch = {
                2494: source._ALERT_Q_BRANCH,
                2513: source._ALERT_COMPRESS_BRANCH,
                2508: source._ALERT_XNET064_BRANCH,
            }[number]
            return {
                "number": number,
                "commits": len(graph[number]),
                "head": {"sha": graph[number][-1]["sha"], "ref": branch, "repo": repo},
                "base": {"ref": "main", "repo": repo},
            }

        def pages(self, path: str, key: Any, count: int) -> list[dict[str, Any]]:
            number = int(path.rsplit("/", 2)[-2])
            assert key is None and count == len(graph[number])
            seen.add(number)
            return graph[number]

    if fault is None:
        assert source._alertmanager_original_lineage(API()) == "0.34.2"
        assert seen == set(graph)
    else:
        reason = "membership" if fault == "prior-missing" else "ancestry"
        with pytest.raises(
            transport.QualificationError, match=f"AM_original_source_donor_{reason}"
        ):
            source._alertmanager_original_lineage(API())


@pytest.mark.parametrize(
    "fault,diagnostic",
    [
        (None, None),
        ("extra-raw-edit", "AM_before_reference_controller_and_disjoint_after"),
        ("duplicate-current", "AM_compress_unique_selection_change"),
        ("fetcher-drift", "AM_before_0342_pinned_BASE_fetcher"),
        ("native-current", "Alertmanager image identity differs"),
    ],
)
def test_compress_before_render_is_configuration_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    replacement: dict[str, Any],
    fault: str | None,
    diagnostic: str | None,
) -> None:
    from tests.test_deploy_contract_scripts import (
        ALERTMANAGER_RUNTIME_REF,
        _historical_AM_template,
        _staging_compose_fixture_json,
    )

    paths = source._ALERT_SELECTION_FILES
    xnet064 = replacement["run"] == 50038304182
    previous = source._alertmanager_contract_subject(
        historical_before=(
            source._ALERT_HISTORICAL_2513 if xnet064 else source._ALERT_HISTORICAL_0342
        )
    )[0]
    current = source._alertmanager_contract_subject()[0]
    templates = {p: (source.REPO_ROOT / p).read_bytes() for p in paths[:5]}
    before = templates.copy()
    for path in paths[:3]:
        raw = _historical_AM_template(source.REPO_ROOT / path)
        templates[path] = raw.replace(ALERTMANAGER_RUNTIME_REF.encode(), current.encode(), 1)
        before[path] = raw.replace(ALERTMANAGER_RUNTIME_REF.encode(), previous.encode(), 1)
    before[paths[5]] = b"inert historical fetcher"
    monkeypatch.setattr(
        source,
        "_ALERT_XNET064_BASE_FETCHER" if xnet064 else "_ALERT_COMPRESS_BASE_FETCHER",
        sha256(before[paths[5]]).hexdigest(),
    )
    if fault == "fetcher-drift":
        before[paths[5]] += b"!"
    elif fault == "extra-raw-edit":
        before[paths[1]] += b"# unexpected change\n"
    elif fault == "duplicate-current":
        templates[paths[0]] += current.encode()
    renders: list[str] = []

    class Native:
        def __init__(self, *args: Any) -> None:
            self.records: list[dict[str, Any]] = []

        def run(self, argv: list[str], label: str, env: dict[str, str], **kwargs: Any) -> bytes:
            assert argv[-3:] == ["config", "--format", "json"]
            assert not {"GH_TOKEN", "GITHUB_TOKEN", "GHCR_READ_TOKEN"} & env.keys()
            compose = Path(argv[argv.index("-f") + 1])
            model = json.loads(_staging_compose_fixture_json(compose.parent))
            model["services"]["alertmanager"]["image"] = (
                current if fault == "native-current" else previous
            )
            if "staging" not in compose.name:
                model["services"]["prometheus"]["environment"][
                    "PULSEPLATE_ENVIRONMENT"
                ] = "production"
                model["services"]["app"]["networks"] = {"web": {}, "observability": {}}
            renders.append(label)
            return json.dumps(model).encode()

    monkeypatch.setattr(transport, "Native", Native)
    monkeypatch.setattr(shutil, "which", lambda name: "/fixture/" + name)

    def invoke() -> None:
        source._alertmanager_render_source_contract(
            before,
            tmp_path / "render",
            1e20,
            expected_case="historical-AM0342-before",
            controller_templates=templates,
        )

    if diagnostic is None:
        invoke()
        assert len(renders) == 3
    else:
        with pytest.raises((transport.QualificationError, ValueError), match=diagnostic):
            invoke()
        assert len(renders) == (1 if fault == "native-current" else 0)
    assert source._alertmanager_accepted_producer() == replacement


@pytest.mark.parametrize("kind", ["qualification", "support", "candidate"])
def test_otel_branch_cannot_consume_relabelled_2508_receipts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, kind: str
) -> None:
    from unittest.mock import Mock

    incumbent = source._alertmanager_accepted_producer()
    monkeypatch.setenv("ALERTMANAGER_PRODUCER_PR", "2507")
    monkeypatch.setenv("GITHUB_REF", "refs/heads/codex/obs2a-rolling-staging-30d")
    api = Mock()
    kwargs: dict[str, Any] = {}
    run, artifact = incumbent["run"], incumbent["artifact"]
    if kind != "candidate":
        run, artifact, _, digest = source._ALERT_XNET064_INPUTS[kind]
        kwargs["current_source_files"] = {
            name: incumbent["source_files"][name] for name in source._ALERT_Q_SOURCE_FILES
        }
        kwargs["current_artifact_digest"] = "sha256:" + digest
    with pytest.raises(transport.QualificationError, match="AM_xnet064_exact_source_branch"):
        source._alertmanager_authenticated_inputs(
            api,
            run,
            artifact,
            incumbent["source"],
            tmp_path / "crossed.zip",
            kind=kind,
            source_branch="codex/obs2a-rolling-staging-30d",
            upstream_version="0.34.2",
            **kwargs,
        )
    assert not source._alertmanager_repair_plan_matches(
        incumbent, {"derivation_epoch": source._ALERT_OTEL_EPOCH}
    )
    api.json.assert_not_called()
    api.raw.assert_not_called()
    assert not (tmp_path / "crossed.zip").exists()
