"""Post-C Alertmanager publication boundaries, with no GitHub or registry effects."""

from argparse import Namespace
from copy import deepcopy
import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from scripts.ci import fetch_docker_source_artifacts as am
from scripts.ci import prometheus_source_image as transport

_REPO = "/repos/Katsiarynakavaleuskaya/PulsePlate"
_H = "b" * 40
_C = "c" * 40


@pytest.fixture
def selection(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Distinct synthetic C and H identities for the real generation selector."""
    selected = deepcopy(am._ALERT_HISTORICAL_0342)
    selected.update(source=_C, run=21, job=22, artifact=23)
    selected["source_files"]["scripts/ci/fetch_docker_source_artifacts.py"] = "d" * 64
    selected["graph"]["manifest"]["digest"] = "sha256:" + "1" * 64
    selected["graph"]["config"]["digest"] = "sha256:" + "2" * 64
    monkeypatch.setattr(am, "_ALERT_ACCEPTED_CANDIDATE", selected)
    monkeypatch.setattr(am, "_ALERT_COMPRESS_PRODUCER_SHA256", "d" * 64)
    assert am._alertmanager_compress_source(am._alertmanager_accepted_producer())
    assert not am._alertmanager_compress_source(am._ALERT_HISTORICAL_0342)
    return selected


def _merged_pr() -> dict[str, Any]:
    return {
        "number": 2513,
        "state": "closed",
        "merged": True,
        "merge_commit_sha": _H,
        "commits": 1,
        "head": {"ref": am._ALERT_COMPRESS_BRANCH, "repo": {"id": 1043311030}, "sha": _C},
        "base": {"ref": "main", "repo": {"id": 1043311030}, "sha": am._ALERT_COMPRESS_BASE},
    }


def _run(identity: int, revision: str) -> dict[str, Any]:
    owner = {"id": 169792616, "login": "Katsiarynakavaleuskaya", "type": "User"}
    return {
        "id": identity,
        "workflow_id": 30,
        "head_sha": revision,
        "head_branch": "main",
        "event": "workflow_dispatch",
        "run_attempt": 1,
        "status": "completed",
        "conclusion": "success",
        "actor": owner,
        "triggering_actor": owner,
        "repository": {"id": 1043311030},
        "head_repository": {"id": 1043311030},
    }


@pytest.mark.parametrize(
    "fault,diagnostic",
    [
        ("none", "support handoff"),
        ("old-pr", "AM_publication_actual_H_selectors"),
        ("old-branch", "AM_separate_human_merge_observed"),
        ("later-main", "AM_compress_exact_squash_publication"),
        ("rerun", "AM_compress_current_publication_run"),
        ("wrong-owner", "AM_compress_dispatch_owner"),
        ("other-base", "AM_compress_actual_PR2513_squash"),
        ("missing-C", "AM_publication_accepted_C_actual_PR_graph"),
        ("other-Q", "AM_publication_exact_terminal_H_inputs"),
        ("historical-plan", "AM_publication_exact_upstream"),
    ],
)
@pytest.mark.parametrize("number", [2513, 2508, 2507])
def test_publication_binds_real_squash_and_same_h_inputs(
    number: int,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    request: pytest.FixtureRequest,
    fault: str,
    diagnostic: str,
) -> None:
    if number == 2507:
        from tests.test_alertmanager_compress_admission import (
            _otel_main_environment,
            _select_synthetic_otel,
        )

        selected = _select_synthetic_otel(monkeypatch)
        _otel_main_environment(monkeypatch, _H, "alertmanager-main-publication")
        base = am._ALERT_OTEL_BASE
        epoch = am._ALERT_OTEL_EPOCH
        if fault == "other-base":
            diagnostic = "AM_otel_PR2507_exact_tree_parent"
    elif number == 2508:
        monkeypatch.setattr(am, "_ALERT_ACCEPTED_CANDIDATE", am._ALERT_HISTORICAL_2508)
        selected = am._alertmanager_accepted_producer()
        base = am._ALERT_XNET064_BASE
        epoch = am._ALERT_XNET064_EPOCH
        diagnostic = diagnostic.replace("compress_actual_PR2513", "xnet064_actual_PR2508")
    else:
        selected = request.getfixturevalue("selection")
        base = am._ALERT_COMPRESS_BASE
        epoch = am._ALERT_COMPRESS_EPOCH
    for name, value in {
        "ALERTMANAGER_PRODUCER_PR": str(number),
        "GITHUB_REF_PROTECTED": "true",
        "GITHUB_ACTOR_ID": "169792616",
        "GITHUB_ACTOR": "Katsiarynakavaleuskaya",
        "GITHUB_TRIGGERING_ACTOR": "Katsiarynakavaleuskaya",
        "GITHUB_RUN_ID": "31",
    }.items():
        monkeypatch.setenv(name, value)
    pr = _merged_pr()
    if number == 2507:
        pr["number"] = number
        pr["head"].update(ref=am._ALERT_OTEL_BRANCH, sha="f" * 40)
        pr["base"]["sha"] = base
    elif number == 2508:
        pr["number"] = number
        pr["head"].update(ref=am._ALERT_XNET064_BRANCH, sha=selected["source"])
        pr["base"]["sha"] = base
    if fault == "old-branch":
        pr["head"]["ref"] = am._ALERT_Q_BRANCH
    if fault == "later-main":
        pr["merge_commit_sha"] = "f" * 40
    run = dict(_run(31, _H), status="in_progress", conclusion=None)
    if fault == "rerun":
        run["run_attempt"] = 2
    if fault == "wrong-owner":
        run["triggering_actor"] = dict(run["actor"], id=1)
    parent = "a" * 40 if fault == "other-base" else base
    responses = {
        "/git/ref/heads/main": {"ref": "refs/heads/main", "object": {"sha": _H, "type": "commit"}},
        f"/pulls/{number}": pr,
        "/actions/workflows/cd.yml": {"id": 30, "path": ".github/workflows/cd.yml"},
        "/actions/runs/31": run,
        "/git/commits/" + _H: {"sha": _H, "parents": [{"sha": parent}]},
    }
    if number == 2507:
        responses["/git/commits/" + _H]["tree"] = {"sha": "d" * 40}
        responses["/git/commits/" + "f" * 40] = {"sha": "f" * 40, "tree": {"sha": "d" * 40}}
    args = Namespace(alertmanager_pr=2494 if fault == "old-pr" else number, source_sha=_H)
    for i, kind in enumerate(("qualification", "support", "candidate"), start=1):
        responses[f"/actions/artifacts/{i}"] = {"digest": "sha256:" + str(i) * 64}
        setattr(args, f"alertmanager_{kind}_source", _H)
        setattr(args, f"alertmanager_{kind}_run", 10 + i)
        setattr(args, f"alertmanager_{kind}_artifact", i)
    if fault == "other-Q":
        args.alertmanager_qualification_source = _C
    api = Mock(private=tmp_path / "private", deadline=123)
    api.json.side_effect = {_REPO + path: value for path, value in responses.items()}.__getitem__
    api.pages.return_value = [{"sha": "a" * 40 if fault == "missing-C" else selected["source"]}]
    native = Mock(records=[])
    monkeypatch.setattr(transport, "Native", Mock(return_value=native))
    monkeypatch.setattr(am, "_alertmanager_support_space", Mock())
    monkeypatch.setattr(am, "_alertmanager_original_lineage", Mock(return_value="0.34.2"))
    monkeypatch.setattr(am, "_alertmanager_copy_merge", Mock())
    monkeypatch.setattr(am, "_alertmanager_whole_material", Mock(return_value={"source": _H}))
    monkeypatch.setattr(am, "_alertmanager_host_inputs", Mock(return_value={"checked": True}))
    snapshot = {path: path.encode() for path in selected["source_files"]}
    monkeypatch.setattr(am, "_alertmanager_source_snapshot", Mock(return_value=snapshot))
    read = Mock(return_value={"source": _H})
    monkeypatch.setattr(am, "_alertmanager_authenticated_inputs", read)
    if fault == "historical-plan":
        epoch = {
            2507: am._ALERT_XNET064_EPOCH,
            2508: am._ALERT_COMPRESS_EPOCH,
            2513: am._ALERT_XNET062_METADATA_EPOCH,
        }[number]
    inspected = {"root_inputs": {}, "plan": {"derivation_epoch": epoch}}
    monkeypatch.setattr(am, "_alertmanager_qualified_payload", Mock(return_value=inspected))
    monkeypatch.setattr(am, "_alertmanager_upstream_identity", Mock(return_value="0.34.2"))
    handoff = Mock(side_effect=RuntimeError("support handoff"))
    monkeypatch.setattr(am, "_alertmanager_support_payload", handoff)
    with pytest.raises(RuntimeError, match=diagnostic):
        am._alertmanager_publish(args, api, tmp_path, tmp_path, {}, {"CLEANUP_SECONDS": 45})
    if fault == "none":
        api.pages.assert_called_once_with(_REPO + f"/pulls/{number}/commits", None, 1)
        assert native.run.call_args.args[0][-2:] == [_H, _H]
        assert [
            (call.kwargs["kind"], *call.args[1:4], call.kwargs["source_branch"])
            for call in read.call_args_list
        ] == [
            ("qualification", 11, 1, _H, "main"),
            ("support", 12, 2, _H, "main"),
            ("candidate", 13, 3, _H, "main"),
        ]
        assert handoff.call_args.kwargs["original_producer"] == (_H, snapshot)
    else:
        handoff.assert_not_called()
    api._capture.assert_not_called()


@pytest.mark.parametrize("with_h", [False, True])
@pytest.mark.parametrize("number", [2513, 2507])
def test_ordinary_reader_never_reuses_2503_publication(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    selection: dict[str, Any],
    with_h: bool,
    number: int,
) -> None:
    historical = _run(45309200335, am._ALERT_PRIOR_REPAIR_MERGES[2503])
    runs = [historical, _run(31, _H)] if with_h else [historical]
    pr = _merged_pr()
    if number == 2507:
        from tests.test_alertmanager_compress_admission import _select_synthetic_otel

        selection = _select_synthetic_otel(monkeypatch)
        pr["number"] = number
        pr["head"].update(ref=am._ALERT_OTEL_BRANCH, sha="f" * 40)
        pr["base"]["sha"] = am._ALERT_OTEL_BASE
        # The prior H was a successful build. Its publication failed before copying.
        runs.extend(
            [
                _run(50480918661, am._ALERT_OTEL_BASE),
                dict(_run(50487486456, am._ALERT_OTEL_BASE), conclusion="failure"),
                dict(_run(48, _H), conclusion="failure"),
            ]
        )
    endpoint = _REPO + "/actions/workflows/cd.yml"
    listing = endpoint + "/runs?branch=main&event=workflow_dispatch&head_sha=" + _H
    jobs = _REPO + "/actions/runs/31/attempts/1/jobs"
    api = Mock()
    api.json.side_effect = {
        _REPO + f"/pulls/{number}": pr,
        _REPO
        + "/git/commits/"
        + _H: {
            "sha": _H,
            "tree": {"sha": "d" * 40},
            "parents": [{"sha": am._ALERT_OTEL_BASE}],
        },
        _REPO + "/git/commits/" + "f" * 40: {"sha": "f" * 40, "tree": {"sha": "d" * 40}},
        endpoint: {"id": 30, "path": ".github/workflows/cd.yml"},
        listing + "&per_page=100&page=1": {"total_count": len(runs)},
        jobs + "?per_page=100&page=1": {"total_count": 1},
    }.__getitem__
    job = dict(_run(31, _H), id=32, run_id=31, name="alertmanager-main-publication")
    api.pages.side_effect = [runs, [job]]
    native = Mock(records=[])
    native.run.return_value = b"false\n"
    monkeypatch.setattr(transport, "Native", Mock(return_value=native))
    monkeypatch.setattr(am, "_alertmanager_upstream_identity", Mock(return_value="0.34.2"))
    monkeypatch.setattr(am, "_alertmanager_original_lineage", Mock(return_value="0.34.2"))
    snapshot = Mock(side_effect=RuntimeError("H evidence handoff"))
    monkeypatch.setattr(am, "_alertmanager_source_snapshot", snapshot)
    diagnostic = "H evidence handoff" if with_h else "AM_positive_publication_predecessor_missing"
    with pytest.raises(RuntimeError, match=diagnostic):
        am._alertmanager_publication_predecessor(api, tmp_path, "e" * 40, tmp_path / "proof", 123)
    assert selection["source"] != _H
    if with_h:
        snapshot.assert_called_once_with(api, _H)
        assert [call.args[0][-2:] for call in native.run.call_args_list[1:]] == [
            [_H, _H],
            [_H, "e" * 40],
        ]
    else:
        snapshot.assert_not_called()
        assert native.run.call_count == 1


def test_previous_0342_is_private_before_only(tmp_path: Path, selection: dict[str, Any]) -> None:
    from tests.test_deploy_contract_scripts import (
        ALERTMANAGER_CONFIG_PATH,
        ALERTMANAGER_IGNORE_PATH,
        _staging_compose_fixture_json,
    )

    previous = am._ALERT_HISTORICAL_0342
    ref, config = am._alertmanager_contract_subject(historical_before=previous)
    assert ref != am._alertmanager_contract_subject()[0]
    model = json.loads(_staging_compose_fixture_json(tmp_path))
    model["services"]["alertmanager"]["image"] = ref
    compose = tmp_path / "compose.yaml"
    compose.write_text(f"- PULSEPLATE_ENVIRONMENT=staging\nimage: {ref}\n")

    def render(before: dict[str, Any] | None) -> str:
        return am._alertmanager_contract_candidate(
            model,
            compose,
            ALERTMANAGER_CONFIG_PATH,
            ALERTMANAGER_IGNORE_PATH,
            "staging",
            installed_compose=compose,
            historical_before=before,
        )

    assert render(previous) == "historical-AM0342-before"
    with pytest.raises(ValueError, match="Alertmanager image identity differs"):
        render(None)
    with pytest.raises(ValueError, match="AM_before_complete_historical_record"):
        render(dict(previous, run=selection["run"]))
    running = {
        "Id": config,
        "RepoDigests": [ref],
        "Architecture": "amd64",
        "Os": "linux",
        "RootFS": {"Layers": previous["graph"]["diff_ids"]},
    }
    with pytest.raises(ValueError, match="AM_contract_runtime_image"):
        am._alertmanager_contract_image([running], config)
    accepted_ref, accepted_config = am._alertmanager_contract_subject()
    running.update(Id=accepted_config, RepoDigests=[accepted_ref])
    assert am._alertmanager_contract_image([running], accepted_config) == "accepted"
    running["RepoDigests"] = [accepted_ref, ref]
    with pytest.raises(ValueError, match="AM_contract_runtime_image"):
        am._alertmanager_contract_image([running], accepted_config)


@pytest.mark.parametrize("key", ["manifest", "config"])
def test_cannot_relabel_previous_0342_as_new(selection: dict[str, Any], key: str) -> None:
    selection["graph"][key] = deepcopy(am._ALERT_HISTORICAL_0342["graph"][key])
    with pytest.raises(ValueError, match="AM_previous_0342_not_current_subject"):
        am._alertmanager_contract_subject()


@pytest.mark.parametrize("selected_pr", [2507, 2508])
def test_otel_preselection_cannot_publish_or_relabel_the_incumbent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, selected_pr: int
) -> None:
    monkeypatch.setenv("ALERTMANAGER_PRODUCER_PR", "2507")
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setenv("GITHUB_REF_PROTECTED", "true")
    monkeypatch.setattr(am, "_ALERT_ACCEPTED_CANDIDATE", am._ALERT_HISTORICAL_2508)
    incumbent = am._alertmanager_accepted_producer()
    assert am._alertmanager_repair_owner(incumbent)[0] == 2508
    api = Mock()
    args = Namespace(alertmanager_pr=selected_pr, source_sha=_H, alertmanager_candidate_source=_H)
    with pytest.raises(transport.QualificationError, match="AM_publication_actual_H_selectors"):
        am._alertmanager_publish(args, api, tmp_path, tmp_path, {}, {"CLEANUP_SECONDS": 45})
    api.json.assert_not_called()
    api.raw.assert_not_called()
    assert am._alertmanager_accepted_producer() == incumbent


@pytest.mark.parametrize(
    "key,value",
    [
        ("GITHUB_REF", "refs/heads/codex/obs2a-rolling-staging-30d"),
        ("GITHUB_REF_PROTECTED", "false"),
        ("GITHUB_JOB", "alertmanager-candidate-build"),
        ("ALERTMANAGER_PRODUCER_PR", "2508"),
        ("GITHUB_RUN_ATTEMPT", "2"),
        ("GITHUB_WORKFLOW_SHA", _C),
        ("GITHUB_TRIGGERING_ACTOR", "different"),
    ],
)
def test_otel_publication_requires_protected_main_before_reads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, key: str, value: str
) -> None:
    from tests.test_alertmanager_compress_admission import (
        _otel_main_environment,
        _select_synthetic_otel,
    )

    _select_synthetic_otel(monkeypatch)
    _otel_main_environment(monkeypatch, _H, "alertmanager-main-publication")
    monkeypatch.setenv(key, value)
    api = Mock()
    args = Namespace(alertmanager_pr=2507, source_sha=_H, alertmanager_candidate_source=_H)
    with pytest.raises(transport.QualificationError, match="AM_publication_actual_H_selectors"):
        am._alertmanager_publish(args, api, tmp_path, tmp_path, {}, {"CLEANUP_SECONDS": 45})
    api.json.assert_not_called()
    api.raw.assert_not_called()
    api._capture.assert_not_called()
