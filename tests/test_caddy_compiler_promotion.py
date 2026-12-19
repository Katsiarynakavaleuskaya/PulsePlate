"""Source and retained-byte checks for the trusted-main Caddy compiler publisher."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from datetime import datetime, timedelta, timezone
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pytest
import yaml

from scripts.ci.caddy_compiler import promote as publisher
from scripts.ci.caddy_compiler import retained as compiler


@pytest.fixture(autouse=True)
def isolate_publisher_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "GHCR_TOKEN",
        "GHCR_READ_TOKEN",
        "DOCKER_CONFIG",
        "GH_ENTERPRISE_TOKEN",
        "GITHUB_ENTERPRISE_TOKEN",
        "CADDY_RECOVERY_SOURCE",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GH_TOKEN", "synthetic-compiler-writer")
    monkeypatch.setenv("GITHUB_TOKEN", "synthetic-compiler-writer")


def promotion_source() -> tuple[dict[str, Any], dict[str, str], dict[str, Any]]:
    sha = "a" * 40
    repo = {"full_name": publisher.REPOSITORY, "id": 1043311030}
    event = dict(
        ref="refs/heads/main",
        after=sha,
        repository=repo,
        created=False,
        deleted=False,
        forced=False,
    )
    env = {
        "GITHUB_SHA": sha,
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_JOB": "build",
        "GITHUB_WORKFLOW_REF": publisher.REPOSITORY + "/.github/workflows/cd.yml@refs/heads/main",
        "GITHUB_WORKFLOW_SHA": sha,
        "GITHUB_REPOSITORY": publisher.REPOSITORY,
        "GITHUB_REPOSITORY_ID": "1043311030",
    }
    pr = {
        "number": publisher.PR,
        "state": "closed",
        "merged": True,
        "merged_at": "2026-12-01T12:00:00Z",
        "merge_commit_sha": sha,
        "head": {"ref": publisher.BRANCH, "repo": repo.copy()},
        "base": {"ref": "main", "repo": repo.copy()},
    }
    return event, env, pr


def recovery_source() -> tuple[dict[str, Any], dict[str, str], dict[str, Any]]:
    push, env, pr = promotion_source()
    owner = "Katsiarynakavaleuskaya"
    event = {
        "ref": "refs/heads/main",
        "repository": push["repository"],
        "sender": {"id": 169792616, "type": "User", "login": owner},
        "inputs": {
            "caddy_compiler_recovery": f"v1:{push['after']}:17",
            "alertmanager_mode": "disabled",
            "postgres_mode": "disabled",
        },
    }
    head = "b" * 40
    env.update(
        GITHUB_SHA=head,
        GITHUB_WORKFLOW_SHA=head,
        GITHUB_EVENT_NAME="workflow_dispatch",
        GITHUB_JOB="caddy-compiler-recovery",
        GITHUB_REF_PROTECTED="true",
        GITHUB_RUN_ATTEMPT="1",
        GITHUB_ACTOR=owner,
        GITHUB_TRIGGERING_ACTOR=owner,
    )
    return event, env, pr


@pytest.mark.parametrize(
    ("field", "value", "error"),
    (
        (None, "", ""),
        ("ref", "main", ""),
        ("ref", "refs/tags/v1", "compiler_trusted_recovery"),
        ("GITHUB_REF_PROTECTED", "false", "compiler_trusted_recovery"),
        ("GITHUB_TRIGGERING_ACTOR", "other", "compiler_trusted_recovery"),
        ("GITHUB_RUN_ATTEMPT", "2", "compiler_trusted_recovery"),
        ("GITHUB_WORKFLOW_SHA", "c" * 40, "compiler_trusted_recovery"),
        ("postgres_mode", "reuse", "compiler_trusted_recovery"),
        ("alertmanager_mode", "publish", "compiler_trusted_recovery"),
        ("unknown_input", "", "compiler_trusted_recovery"),
        ("caddy_compiler_recovery", "v1:" + "a" * 40 + ":017", "compiler_recovery_binding"),
        ("caddy_compiler_recovery", "v1:" + "b" * 40 + ":17", "compiler_recovery_squash"),
        ("sender", "other", "compiler_trusted_recovery"),
    ),
)
def test_recovery_binds_owner_run_and_merged_source(
    field: str | None, value: str, error: str
) -> None:
    event, env, pr = recovery_source()
    if field == "ref":
        event["ref"] = value
    elif field == "sender":
        event["sender"]["id"] += 1
    elif field is not None:
        target = env if field.startswith("GITHUB_") else event["inputs"]
        target[field] = value
    if error:
        with pytest.raises(publisher.native.QualificationError, match=error):
            publisher.main_source(event, env, pr)
    else:
        assert publisher.recovery_binding(event, env) == (pr["merge_commit_sha"], 17)
        assert publisher.main_source(event, env, pr) == (env["GITHUB_SHA"], pr["merge_commit_sha"])


@pytest.mark.parametrize(
    ("fault", "error"),
    (
        (None, ""),
        ("original-latest-entered", "compiler_prior_publication_not_proven_skipped"),
        ("old-recovery-entered", "compiler_prior_publication_not_proven_skipped"),
        ("successful-check-skipped-writer", "compiler_prior_subject_may_have_existed"),
        ("old-recovery-job-missing", "compiler_prior_job_unknown"),
        ("old-recovery-caller-drift", "compiler_prior_recovery_caller_drift"),
        ("verified-repair-caller", ""),
        ("unbound-repair-caller", "compiler_prior_recovery_caller_drift"),
        ("attempt-identity-drift", "compiler_prior_CD_identity"),
        ("competing-original", "compiler_unique_original_push"),
        ("run-number-gap", "compiler_incomplete_CD_history"),
        ("unstable-inventory", "Caddy API same-count inventory replacement"),
    ),
)
def test_recovery_first_copy_uses_complete_history_across_main_heads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fault: str | None, error: str
) -> None:
    event, env, pr = recovery_source()
    live, original, earlier = 19, 17, 18
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(event))
    for key, value in {
        **env,
        "GITHUB_EVENT_PATH": str(event_path),
        "GITHUB_RUN_ID": str(live),
    }.items():
        monkeypatch.setenv(key, value)

    workflow = {"id": 9, "path": ".github/workflows/cd.yml"}
    repo = {"id": 1043311030}
    rows = {
        run_id: {
            "id": run_id,
            "run_number": run_id + (1 if fault == "run-number-gap" and run_id == live else 0),
            "workflow_id": workflow["id"],
            "path": workflow["path"],
            "event": "push" if run_id == original else "workflow_dispatch",
            "head_sha": sha,
            "head_branch": "main",
            "created_at": f"2026-12-01T12:00:{run_id}Z",
            "repository": repo,
            "head_repository": repo,
            "run_attempt": 2 if run_id == original else 1,
            "status": "in_progress" if run_id == live else "completed",
            "conclusion": None if run_id == live else "failure",
        }
        for run_id, sha in (
            (original, pr["merge_commit_sha"]),
            (earlier, "c" * 40),
            (live, env["GITHUB_SHA"]),
        )
    }
    if fault == "competing-original":
        rows[earlier].update(event="push", head_sha=pr["merge_commit_sha"])
    history_reads = 0
    read_jobs: list[tuple[int, int]] = []

    def read(path: str) -> Any:
        nonlocal history_reads
        if path == "/actions/workflows/cd.yml":
            return workflow
        if path == (
            "/actions/workflows/cd.yml/runs?created=%3E%3D2026-12-01T12%3A00%3A00Z"
            "&per_page=100&page=1"
        ):
            history_reads += 1
            inventory = deepcopy(list(rows.values()))
            if fault == "unstable-inventory" and history_reads == 2:
                inventory[1]["head_sha"] = "d" * 40
            return {"total_count": len(inventory), "workflow_runs": inventory}
        for run_id, attempt in ((original, 1), (original, 2), (earlier, 1)):
            row = rows[run_id]
            endpoint = f"/actions/runs/{run_id}/attempts/{attempt}"
            if path == endpoint:
                observed = {**row, "run_attempt": attempt}
                if fault == "attempt-identity-drift" and run_id == earlier:
                    observed["created_at"] = "2026-12-01T12:01:00Z"
                return observed
            if path == endpoint + "/jobs?per_page=100&page=1":
                read_jobs.append((run_id, attempt))
                if run_id == earlier and fault == "old-recovery-job-missing":
                    return {"total_count": 0, "jobs": []}
                entered = (run_id, attempt, fault) in {
                    (original, 2, "original-latest-entered"),
                    (earlier, 1, "old-recovery-entered"),
                }
                job = {
                    "id": 10 * run_id + attempt,
                    "run_id": run_id,
                    "run_attempt": attempt,
                    "name": "build" if run_id == original else "caddy-compiler-recovery",
                    "head_sha": row["head_sha"],
                    "head_branch": "main",
                    "status": "completed",
                    "conclusion": "failure",
                    "steps": [
                        {
                            "name": "Promote or verify the retained Caddy compiler",
                            "status": "completed",
                            "conclusion": "failure" if entered else "skipped",
                            "started_at": None,
                            "completed_at": None,
                        }
                    ],
                }
                if fault == "successful-check-skipped-writer" and run_id == earlier:
                    job["steps"].insert(
                        0,
                        {
                            "name": "Verify Caddy compiler inputs before publication",
                            "status": "completed",
                            "conclusion": "success",
                        },
                    )
                return {"total_count": 1, "jobs": [job]}
        raise AssertionError(path)

    repair = "e" * 40
    ancestry = []
    if fault in ("verified-repair-caller", "unbound-repair-caller"):
        monkeypatch.setenv("CADDY_RECOVERY_SOURCE", repair)
        monkeypatch.setattr(publisher, "recovery_repair", lambda _, rev: {"merge_commit_sha": rev})
        monkeypatch.setattr(
            publisher.native,
            "require_native_ancestor",
            lambda _, a, b: ancestry.append((a, b)),
        )

    def prior_sources(_read: Any, revision: str, paths: tuple[str, ...]) -> dict[str, bytes]:
        assert revision in {pr["merge_commit_sha"], rows[earlier]["head_sha"], repair}
        assert paths == (".github/workflows/cd.yml",)
        if revision == repair:
            return {paths[0]: b"repaired"}
        if revision == rows[earlier]["head_sha"]:
            if fault == "verified-repair-caller":
                return {paths[0]: b"repaired"}
            if fault in ("old-recovery-caller-drift", "unbound-repair-caller"):
                return {paths[0]: b"unbound"}
        return {paths[0]: b"original"}

    monkeypatch.setattr(publisher, "_publisher_source_files", prior_sources)
    api: Any = SimpleNamespace(deadline=time.monotonic() + 60)
    if error:
        kind = ValueError if fault == "unstable-inventory" else publisher.native.QualificationError
        with pytest.raises(kind, match=error):
            publisher.require_unspent_attempts(api, read, pr, env["GITHUB_SHA"])
    else:
        publisher.require_unspent_attempts(api, read, pr, env["GITHUB_SHA"])
        assert history_reads == 4
        assert read_jobs == [(original, 1), (original, 2), (earlier, 1)] * 2
        if fault == "verified-repair-caller":
            assert ancestry == [(repair, "c" * 40), ("c" * 40, env["GITHUB_SHA"])]


@pytest.mark.parametrize("drift", ["none", "native", "checkout"])
def test_recovery_binds_the_squash_and_advanced_main_independently(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, drift: str
) -> None:
    n = publisher.native
    merge, live, final, producer_head = (character * 40 for character in "abcd")
    pr = {"merge_commit_sha": merge, "head": {"sha": final}, "state": "closed", "merged": True}
    selected = {
        "candidate": {
            "producer": {"source_head": producer_head, "source_ref": n.OWNER_BOOTSTRAP_REF}
        }
    }
    material = {name: b"exact material" for name in publisher.PROTECTED_PATHS}
    for name, content in material.items():
        leaf = tmp_path / name
        leaf.parent.mkdir(parents=True, exist_ok=True)
        leaf.write_bytes(content)
        leaf.chmod(0o644)
    recipe = "frontend/Dockerfile.caddy-spa"
    if drift == "checkout":
        (tmp_path / recipe).write_bytes(b"changed")

    def source_files(_read: Any, revision: str, paths: tuple[str, ...]) -> dict[str, bytes]:
        assert revision in {merge, live} and paths == publisher.PROTECTED_PATHS
        if revision == live and drift == "native":
            return {**material, recipe: b"changed on main"}
        return material

    observed: list[tuple[str, ...]] = []
    monkeypatch.setattr(publisher, "_publisher_source_files", source_files)
    monkeypatch.setattr(publisher, "_alertmanager_repair_reader", lambda *_args, **_opts: None)
    monkeypatch.setattr(
        n, "require_native_ancestor", lambda _api, m, h: observed.append(("ancestry", m, h))
    )
    monkeypatch.setattr(n, "authenticate_pr_source", lambda *_args: pr)
    monkeypatch.setattr(
        n,
        "_owner_selected_graph",
        lambda _api, _pr, _manifest, sha: observed.append(("graph", sha)),
    )

    def inputs(_api: Any, _root: Path, sha: str, *, compiler_artifact: Any) -> None:
        assert compiler_artifact == n.PREVIOUS_GO
        observed.append(("source", sha))

    monkeypatch.setattr(n, "authenticate_producer_inputs", inputs)

    def base_files(revision: str, paths: tuple[str, ...]) -> dict[str, bytes]:
        assert revision == n.OWNER_BOOTSTRAP_BASE
        return {
            name: b"before selection" if name == n.MANIFEST_PATH else material[name]
            for name in paths
        }

    api = SimpleNamespace(
        _capture=lambda *_args, **_opts: (merge + "\n").encode(),
        deadline=time.monotonic() + 30,
        source_files=base_files,
    )
    if drift != "none":
        diagnostic = (
            "compiler_recovery_protected_drift"
            if drift == "native"
            else "compiler_recovery_checkout"
        )
        with pytest.raises(n.QualificationError, match=diagnostic):
            publisher.recovery_selection(api, tmp_path, pr, live, selected, tmp_path)
        assert observed == [("ancestry", merge, live)]
    else:
        publisher.recovery_selection(api, tmp_path, pr, live, selected, tmp_path)
        assert observed == [("ancestry", merge, live), ("graph", final), ("source", producer_head)]


@pytest.mark.parametrize(
    ("fault", "error"),
    (
        (None, ""),
        ("changed-pair", "compiler_pair_report"),
        ("wrong-Q-source", "compiler_original_Q"),
        ("wrong-Q-job", "compiler_original_Q_job"),
        ("wrong-Q-artifact", "compiler_original_Q_artifact"),
        ("wrong-Q-digest", "compiler_original_Q_digest"),
    ),
)
def test_copier_qualification_revalidates_the_q_selected_by_the_pair(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fault: str | None, error: str
) -> None:
    n = publisher.native
    source = "e" * 40
    job_name = n.P062_JOB_NAMES["qualification"]
    pair_hash = n.sha(b"exact synthetic Q archive")
    pair = {
        "admission": {
            "actual_prior_invocations": [
                {
                    "head": "d" * 40 if fault == "wrong-Q-source" else source,
                    "job": job_name,
                    "run_id": 61,
                    "job_id": 67,
                }
            ]
        },
        "qualification_input_zip_sha256": pair_hash,
    }
    pair_bytes = n.canonical_data(pair)
    (tmp_path / "pair.json").write_bytes(b"{}" if fault == "changed-pair" else pair_bytes)
    producer = {"source_head": source}
    candidate = {
        "producer": producer,
        "outputs": {"pair_report_sha256": n.sha(pair_bytes)},
    }
    api: Any = SimpleNamespace(deadline=time.monotonic() + 60)
    run = {"id": 61}
    metadata = {
        "id": 69,
        "name": (
            "prometheus-source-qualification-61-2"
            if fault == "wrong-Q-artifact"
            else "prometheus-source-qualification-61-1"
        ),
        "digest": "sha256:" + (n.sha(b"other archive") if fault == "wrong-Q-digest" else pair_hash),
        "workflow_run": {"head_branch": publisher.BRANCH},
    }

    def read(endpoint: str) -> dict[str, Any]:
        assert endpoint == "/actions/runs/61/artifacts?per_page=100&page=1"
        return {"total_count": 1, "artifacts": [metadata]}

    def attempt(*args: Any) -> tuple[dict[str, int], dict[str, Any]]:
        assert args == (read, 61, 1, source, "build.yml", job_name, "workflow_dispatch")
        return run, {
            "id": 68 if fault == "wrong-Q-job" else 67,
            "head_branch": publisher.BRANCH,
            "status": "completed",
            "conclusion": "success",
        }

    def verify_owner(actual: Any, nominated: Any, purpose: str) -> None:
        assert actual == run and nominated == producer and purpose == "qualification"

    def artifact(reader: Any, artifact_id: int, *, expected_run: int, expected_head: str) -> Any:
        assert (
            reader is api and artifact_id == 69 and expected_run == 61 and expected_head == source
        )
        return metadata

    monkeypatch.setattr(publisher, "_publisher_attempt_job", attempt)
    monkeypatch.setattr(n, "_verified_owner_original", verify_owner)
    monkeypatch.setattr(n, "_read_artifact_metadata", artifact)
    if fault:
        with pytest.raises(n.QualificationError, match=error):
            publisher.verify_qualification(api, read, tmp_path, candidate)
    else:
        assert publisher.verify_qualification(api, read, tmp_path, candidate) == metadata


def test_promotion_binds_expected_main_and_pr() -> None:
    event, env, pr = promotion_source()
    assert publisher.main_source(event, env, pr) == (event["after"], pr["merge_commit_sha"])
    assert publisher.SUBJECT == compiler.CADDY_COMPILER_SOURCE
    assert publisher.SUBJECT != publisher.native.CADDY_COMPILER_SOURCE
    assert (
        compiler.CADDY_RETAINED_COMPILER_SOURCE != publisher.native.CADDY_RETAINED_COMPILER_SOURCE
    )
    expected = publisher.SUBJECT.partition("@sha256:")[2][:12]
    assert publisher.TAG == "caddy-compiler-go1.26.12-alpine3.25-" + expected


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("GITHUB_EVENT_NAME", "pull_request"),
        ("GITHUB_WORKFLOW_SHA", "b" * 40),
        ("GITHUB_REF", "refs/heads/topic"),
        ("GITHUB_JOB", "lint"),
        ("GITHUB_REPOSITORY_ID", "42"),
        ("GITHUB_WORKFLOW_REF", "unreviewed"),
    ],
)
def test_promotion_rejects_other_workflow_context(key: str, value: str) -> None:
    event, env, pr = promotion_source()
    env[key] = value
    with pytest.raises(publisher.native.QualificationError, match="compiler_trusted_main_push"):
        publisher.main_source(event, env, pr)


@pytest.mark.parametrize("field", ["created", "deleted", "forced"])
def test_promotion_requires_ordinary_push(field: str) -> None:
    event, env, pr = promotion_source()
    event[field] = True
    with pytest.raises(publisher.native.QualificationError, match="compiler_trusted_main_push"):
        publisher.main_source(event, env, pr)


@pytest.mark.parametrize("fault", ["not-merged", "other-pr", "other-branch", "fork"])
def test_promotion_rejects_other_pr_or_unmerged_source(fault: str) -> None:
    event, env, pr = promotion_source()
    if fault == "not-merged":
        pr["merged"] = False
    elif fault == "other-pr":
        pr["number"] = 2506
    elif fault == "other-branch":
        pr["head"]["ref"] = "other"
    else:
        pr["head"]["repo"]["id"] = 99
    with pytest.raises(publisher.native.QualificationError, match="compiler_merged_source_PR"):
        publisher.main_source(event, env, pr)


@pytest.mark.parametrize("method", [ZIP_STORED, ZIP_DEFLATED])
@pytest.mark.parametrize("fault", [None, "zip-digest", "content", "name", "extra", "size"])
def test_compiler_archive_requires_one_exact_member(
    monkeypatch: pytest.MonkeyPatch, method: int, fault: str | None
) -> None:
    content = b"synthetic retained compiler data"
    monkeypatch.setattr(compiler, "CADDY_RETAINED_COMPILER_BYTES", len(content))
    monkeypatch.setattr(
        compiler,
        "CADDY_RETAINED_COMPILER_SOURCE",
        "sha256:" + publisher.native.sha(content),
    )
    data = io.BytesIO()
    with ZipFile(data, "w", compression=method) as archive:
        archive.writestr(
            "renamed" if fault == "name" else "compiler.oci.tar",
            b"x" * len(content) if fault == "content" else content,
        )
        if fault == "extra":
            archive.writestr("extra", b"extra")
    raw = data.getvalue()
    metadata = {
        "size_in_bytes": 0 if fault == "size" else len(raw),
        "digest": "sha256:" + ("0" * 64 if fault == "zip-digest" else publisher.native.sha(raw)),
    }
    if fault is None:
        assert compiler.compiler_member(raw, metadata) == content
    else:
        expected = {
            "zip-digest": "compiler_native_zip_digest",
            "size": "compiler_native_zip_digest",
            "content": "compiler_retained_tar_digest",
            "extra": "compiler_single_retained_tar",
            "name": "compiler_single_retained_tar",
        }
        with pytest.raises(publisher.native.QualificationError, match=expected[fault]):
            compiler.compiler_member(raw, metadata)


@pytest.mark.parametrize(
    ("fault", "diagnostic"),
    [
        ("", None),
        ("no-grant", "compiler_original_candidate_required"),
        ("wrong-base", "compiler_original_candidate_required"),
        ("changed-history", "compiler_original_candidate_required"),
        ("automatic", "compiler_recovery_checkout_source"),
        ("wrong-caller", "compiler_recovery_repair_grant"),
        ("wrong-producer", "compiler_recovery_repair_grant"),
        ("wrong-action", "compiler_recovery_repair_grant"),
        ("wrong-window", "compiler_original_candidate_job"),
        ("wrong-branch", "compiler_original_candidate_job"),
        ("wrong-selection", "compiler_original_candidate_job"),
        ("retried", "compiler_original_attempt_only"),
        ("wrong-archive-source", "compiler_native_artifact_binding"),
        ("prior-archive", "compiler_retained_tar_digest"),
        ("wrong-job", "compiler_original_job_missing"),
        ("failed-original", "compiler_original_candidate_job"),
        ("other-operator", "compiler_original_candidate_job"),
        ("after-merge", "compiler_original_candidate_job"),
        ("missing-scan", "compiler_original_qualification_or_upload"),
        ("wrong-order", "compiler_upload_before_qualification"),
        ("multiple", "compiler_unique_original_artifact"),
        ("expired", "compiler_native_artifact_binding"),
        ("past-expiry", "compiler_native_artifact_binding"),
        ("wrong-run", "compiler_native_artifact_binding"),
        ("moved-upload", "compiler_native_artifact_binding"),
        ("api-drift", "declared_data_value"),
    ],
)
def test_publisher_requires_the_original_qualified_artifact(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fault: str, diagnostic: str | None
) -> None:
    from typing import cast

    head, base = "1" * 40, "2" * 40
    grant = dict(
        base=base, pr=str(publisher.PR), producer_run="17", producer_head=head, callers=head
    )
    if fault == "wrong-base":
        grant["base"] = "0" * 40
    if fault == "changed-history":
        grant["producer_head"] = "0" * 40
    start, mid, end = ("2026-12-02T01:00:00Z", "2026-12-02T01:01:00Z", "2026-12-02T01:02:00Z")
    _, _, pr = promotion_source()
    revision = "5" * 40
    repair = deepcopy(pr)
    repair.update(
        number=2508,
        merge_commit_sha=revision,
        merged_at=mid if fault == "after-merge" else "2026-12-02T01:03:00Z",
    )
    repair["head"]["ref"] = publisher._AM_READER_BRANCH
    replacement = {
        "pr": "2508",
        "action": "contract" if fault == "wrong-action" else "candidate-D",
        "run": "17",
        "job": "19" if fault == "wrong-selection" else "18",
        "producer_run": "16" if fault == "wrong-producer" else "17",
        "producer_head": head,
        "callers": "3" * 40 if fault == "wrong-caller" else head,
        "started": start,
        "created": end,
        "expires": end if fault == "wrong-window" else "2026-12-02T01:04:00Z",
    }

    def dispatch(
        _read: Any, selected: dict[str, Any], *, historical: bool
    ) -> dict[str, str] | None:
        assert historical
        if selected == pr:
            return None if fault == "no-grant" else grant
        assert selected == repair
        return replacement

    monkeypatch.setenv("CADDY_RECOVERY_SOURCE", revision)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push" if fault == "automatic" else "workflow_dispatch")
    monkeypatch.setattr(publisher, "publisher_repair_dispatch", dispatch)
    owner = {"login": publisher.REPOSITORY.split("/")[0], "type": "User", "id": 169792616}
    run = dict(
        status="completed",
        conclusion="failure" if fault == "failed-original" else "success",
        head_branch=publisher.BRANCH if fault == "wrong-branch" else publisher._AM_READER_BRANCH,
        actor=owner,
        triggering_actor=(
            {"id": 1, "login": "foreign", "type": "User"} if fault == "other-operator" else owner
        ),
    )
    steps = [
        dict(
            name="Qualify Caddy compiler and two independent root derivations",
            status="completed",
            conclusion="success",
            started_at=start,
            completed_at=end if fault == "wrong-order" else mid,
            number=4,
        ),
        dict(
            name=publisher.UPLOAD,
            status="completed",
            conclusion="success",
            started_at=mid,
            completed_at=end,
            number=5,
        ),
    ]
    job = {
        **run,
        "id": 18,
        "steps": steps[1:] if fault == "missing-scan" else steps,
        "started_at": start,
        "completed_at": end,
    }
    monkeypatch.setattr(
        publisher, "_publisher_attempt_job", lambda *a: (run, None if fault == "wrong-job" else job)
    )
    content = b"synthetic signed inputs"
    prior = b"x" * len(content)
    if fault == "prior-archive":
        monkeypatch.setattr(publisher.native, "CADDY_RETAINED_COMPILER_BYTES", len(prior))
        monkeypatch.setattr(
            publisher.native,
            "CADDY_RETAINED_COMPILER_SOURCE",
            "sha256:" + publisher.native.sha(prior),
        )
    monkeypatch.setattr(compiler, "CADDY_RETAINED_COMPILER_BYTES", len(content))
    monkeypatch.setattr(
        compiler,
        "CADDY_RETAINED_COMPILER_SOURCE",
        "sha256:" + publisher.native.sha(content),
    )
    buf = io.BytesIO()
    with ZipFile(buf, "w", compression=ZIP_STORED) as archive:
        archive.writestr("compiler.oci.tar", prior if fault == "prior-archive" else content)
    raw = buf.getvalue()
    artifact = dict(
        id=19,
        name="caddy-compiler-17-1",
        expired=fault == "expired",
        expires_at="2099-01-01T00:00:00Z",
        size_in_bytes=len(raw),
        created_at=start if fault == "moved-upload" else mid,
        digest="sha256:" + publisher.native.sha(raw),
        workflow_run=dict(
            id=7 if fault == "wrong-run" else 17,
            head_sha="4" * 40 if fault == "wrong-archive-source" else head,
            head_branch=publisher._AM_READER_BRANCH,
            repository_id=1043311030,
            head_repository_id=1043311030,
        ),
    )
    listing = [artifact, {**artifact, "id": 20}] if fault == "multiple" else [artifact]

    def read(path: str) -> Any:
        if path == "/pulls/2508":
            return repair
        if path == "/actions/runs/17":
            return {
                **run,
                "run_attempt": 2 if fault == "retried" else 1,
                "id": 17,
                "head_sha": head,
            }
        if path == "/actions/runs/17/artifacts?per_page=100&page=1":
            return dict(total_count=len(listing), artifacts=listing)
        assert path == "/actions/artifacts/19"
        return {**artifact, "created_at": end} if fault == "api-drift" else artifact

    downloads = []

    def download(path: str, *, maximum: int) -> bytes:
        assert path == f"/repos/{publisher.REPOSITORY}/actions/artifacts/19/zip"
        assert maximum == compiler.ZIP_LIMIT
        downloads.append(path)
        return raw

    api = cast(publisher.native.GitHubRead, SimpleNamespace(deadline=float("inf"), raw=download))
    if fault == "past-expiry":
        baseline, receipt = publisher.original_compiler(api, read, pr, base)
        assert baseline == artifact and receipt["artifact"] == artifact["id"]
        assert baseline["expired"] is False
        artifact["expires_at"] = "2025-01-01T00:00:00Z"
    if diagnostic is not None:
        with pytest.raises(publisher.native.QualificationError) as caught:
            publisher.uploaded_compiler(api, read, pr, base, tmp_path)
        assert str(caught.value) == diagnostic
        assert len(downloads) == int(fault == "prior-archive")
        assert not list(tmp_path.iterdir())
    else:
        path, receipt = publisher.uploaded_compiler(api, read, pr, base, tmp_path)
        assert path.read_bytes() == content
        assert receipt == {
            "run": 17,
            "job": 18,
            "source": head,
            "artifact": 19,
            "zip": artifact["digest"],
        }
        assert len(downloads) == 1


@pytest.mark.parametrize("bad", [b"", bytearray(b"wrong")])
def test_compiler_download_requires_nonempty_native_bytes(bad: Any) -> None:
    with pytest.raises(publisher.native.QualificationError, match="compiler_native_zip_digest"):
        compiler.compiler_member(
            bad, {"size_in_bytes": len(bad), "digest": "sha256:" + publisher.native.sha(bad)}
        )


@pytest.mark.parametrize(
    ("fault", "error"),
    [
        ("first", None),
        ("completed-copy", None),
        ("alias-only", None),
        ("tagless", None),
        ("subject-appears-after-check", None),
        ("skipped-step", None),
        ("skipped-job", None),
        ("unknown-job", "compiler_prior_job_unknown"),
        ("missing-step", "compiler_prior_publication_not_proven_skipped"),
        ("copy-unknown", "compiler_prior_publication_not_proven_skipped"),
        ("false-skip", "compiler_prior_publication_may_have_started"),
        ("tag-collision", "immutable_tag_existing_other_subject_HOLD"),
        ("main-drift", "declared_data_value"),
        ("alias-lost", "compiler_final_published_subject"),
        ("vanished-tag", "compiler_package_changed_before_copy"),
        ("different-merge", "compiler_exact_merged_push"),
        ("bad-readback", "compiler_pullback_root"),
        ("missing-published-subject", "synthetic_registry_manifest_missing"),
        ("cleanup-and-readback", "compiler_pullback_root"),
        ("registry-cleanup-error", "synthetic_registry_cleanup_failure"),
        ("registry-cleanup-and-readback", "compiler_pullback_root"),
        ("preparation-settles-on-close", "synthetic_materialization_failure"),
        ("preparation-stays-unsettled", "synthetic_materialization_failure"),
        ("close-error", "synthetic_cleanup_failure"),
        ("wrong-ref", "compiler_current_main_ref"),
        ("preparation-failed-then-skipped", None),
        ("missing-preparation", "compiler_unique_preparation"),
        ("duplicate-preparation", "compiler_unique_preparation"),
        ("failed-preparation", "compiler_successful_prior_preparation"),
        ("duplicate-writer", "compiler_successful_prior_preparation"),
        ("failed-check", "compiler_successful_prior_preparation"),
        ("archive-drift", "compiler_prepared_archive"),
        ("archive-digest-drift", "compiler_prepared_archive"),
        ("source-drift", "declared_data_value"),
        ("checked-source-drift", "compiler_checked_source"),
        ("copier-drift", "compiler_copier_digest"),
        ("copier-expired", "artifact_identity_expiry_size"),
        ("no-CD-job", "compiler_live_CD_job"),
        ("no-B-job", "compiler_current_copier_qualification"),
        ("missing-copier", "compiler_missing_selected_copier"),
        ("no-shell", "compiler_native_tools"),
        ("no-docker", "compiler_native_tools"),
        ("old-manifest", "compiler_copier_selected_PR"),
        ("foreign-B-ref", "compiler_copier_selected_PR"),
        ("other-generation", "declared_data_value"),
        ("manifest-substitution", "compiler_merged_manifest_bytes"),
        ("foreign-T-ref", "owner_producer_original_signed_source"),
        ("foreign-T-repo", "publisher_repair_actual_run_attempt"),
        ("wrong-T-id", "artifact_identity_expiry_size"),
        ("expired-B", "artifact_current_expiry"),
        ("wrong-B-job", "declared_data_value"),
        ("T-skipped", "compiler_current_copier_qualification"),
        ("unqualified-B", "fixture_corrupt_original_B"),
        ("wrong-qualified-T", "declared_data_value"),
        ("wrong-qualified-binary", "compiler_copier_digest"),
        ("custody-drift", "compiler_prepared_custody"),
        ("expired", "compiler_shared_preparation_deadline"),
        ("blob-drift", "blob_identity"),
        ("layout-index-drift", "compiler_prepared_layout_digest"),
        ("wrong-attempt", "publisher_repair_attempt_job_identity"),
        ("fresh-clock", None),
        ("elapsed-clock", "qualification_deadline"),
        ("bad-clock", "compiler_prepared_clock"),
    ],
)
def test_main_publisher_native_copy_and_retry(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fault: str,
    error: str | None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Exercise the registered main path, actual API reader, complete job inventory and auth cleanup."""
    n = publisher.native
    root = tmp_path / "checkout"
    root.mkdir()
    monkeypatch.chdir(root)
    event, env, pr = promotion_source()
    event["before"] = n.OWNER_BOOTSTRAP_BASE
    if fault == "different-merge":
        pr["merge_commit_sha"] = "c" * 40
    merge = event["after"]
    attempt = (
        2
        if fault
        in {
            "preparation-failed-then-skipped",
            "completed-copy",
            "skipped-step",
            "skipped-job",
            "unknown-job",
            "missing-step",
            "copy-unknown",
            "false-skip",
        }
        else 1
    )
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(event))
    for key, value in {
        **env,
        "GITHUB_EVENT_PATH": str(event_path),
        "GITHUB_RUN_ID": "17",
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_RUN_ATTEMPT": str(attempt),
        "CADDY_COMPILER_PUBLICATION_SECONDS": "900",
        "CADDY_COMPILER_CLEANUP_SECONDS": "60",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(publisher, "first_compiler_push", lambda *_: True)
    executable = tmp_path / "bin"
    executable.mkdir()
    for name in ("gh", "docker"):
        (executable / name).touch(mode=0o700)
    monkeypatch.setenv("PATH", str(executable) + os.pathsep + os.environ["PATH"])
    if fault in {"no-shell", "no-docker"}:
        missing = "bash" if fault == "no-shell" else "docker"
        which = shutil.which
        monkeypatch.setattr(shutil, "which", lambda name: None if name == missing else which(name))
    prior_preparation_failed = False
    elapsed_clock = 1_000_000_000
    if fault in {"fresh-clock", "elapsed-clock"}:
        clock = SimpleNamespace(
            monotonic=lambda: elapsed_clock / 1e9,
            monotonic_ns=lambda: elapsed_clock,
        )
        monkeypatch.setattr(publisher, "time", clock)
        monkeypatch.setattr(n, "time", clock)
    pr["head"]["sha"] = "c" * 40
    caddy_source = "d" * 40
    p0, p1 = "b" * 40, "e" * 40

    def owner_execution(source: str) -> dict[str, Any]:
        return {
            "executor_head": source,
            "executor_ref": n.OWNER_BOOTSTRAP_REF,
            "nomination": {
                "pr": str(publisher.PR),
                "base": event["before"],
                "control": "c" * 40,
                "p0": p0,
                "source": source,
                "source_digest": n.sha(b"synthetic selected producer"),
            },
        }

    copier_meta = {
        "source_head": p0,
        "run_id": 915,
        "artifact_id": 916,
        "artifact_name": "prometheus-oras-915-1",
        "artifact_digest": "sha256:" + n.sha(b"fixture copier archive"),
        "binary_bytes": len(b"synthetic-tool"),
        "binary_sha256": n.sha(b"synthetic-tool"),
        "owner_execution": owner_execution(p0),
    }
    pair = {
        "pr_number": 2494 if fault == "old-manifest" else publisher.PR,
        "source_ref": "refs/heads/other" if fault == "foreign-B-ref" else n.OWNER_BOOTSTRAP_REF,
        "source_head": p1,
        "run_id": 925,
        "job_ids": [928],
        "owner_execution": owner_execution(p1),
    }
    pair_artifact = {
        "id": 926,
        "name": "prometheus-pair-925-1",
        "digest": "sha256:" + n.sha(b"fixture pair archive"),
        "expires_at": "2099-01-01T00:00:00Z",
        "size": 4096,
    }
    selected_prom_manifest: dict[str, Any] = {
        "candidate": {"producer": pair, "artifact": pair_artifact},
        "inputs": {"oras": {"retained": None if fault == "missing-copier" else copier_meta}},
    }
    manifest_path = root / n.MANIFEST_PATH
    manifest_path.parent.mkdir(parents=True)
    manifest_path.write_bytes(n.canonical_data(selected_prom_manifest))
    original_manifest = deepcopy(selected_prom_manifest)
    if fault == "manifest-substitution":
        original_manifest["inputs"]["oras"]["retained"]["artifact_id"] = 917

    def selected_manifest(path: Path, *, compiler_artifact: Any) -> dict[str, Any]:
        assert compiler_artifact == n.PREVIOUS_GO
        assert path == root / n.MANIFEST_PATH
        return deepcopy(selected_prom_manifest)

    def selection(
        api: Any, checkout: Path, actual: dict[str, Any], event_name: str, sha: str
    ) -> dict[str, Any]:
        assert checkout == root and actual == event and event_name == "push" and sha == merge
        return {
            "mode": "unchanged_published" if fault == "other-generation" else "new_main_selection",
            "head": merge,
            "publisher_head": merge,
            "final_PR_head": pr["head"]["sha"],
        }

    def native_files(api: Any, revision: str, paths: tuple[str, ...]) -> dict[str, bytes]:
        assert revision == merge and paths == (n.MANIFEST_PATH,)
        return {n.MANIFEST_PATH: n.canonical_data(original_manifest)}

    monkeypatch.setattr(n, "read_image_manifest", selected_manifest)
    monkeypatch.setattr(n, "event_admission", selection)
    monkeypatch.setattr(n.GitHubRead, "source_files", native_files)
    current_phase = "prepare"
    read_main = 0
    output_file = tmp_path / "outputs.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))
    monkeypatch.delenv("CADDY_PREPARED_DIRECTORY", raising=False)
    monkeypatch.delenv("CADDY_PREPARED_START_NS", raising=False)
    monkeypatch.delenv("CADDY_CHECKED_SOURCE", raising=False)
    stage = tmp_path / f"caddy-compiler-inputs-{merge}-17-{attempt}"

    def timestamp(delta: int) -> str:
        return (datetime.now(timezone.utc) + timedelta(seconds=delta)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

    existing_tags = {
        "completed-copy": ["prior-alias", publisher.TAG],
        "alias-only": ["prior-alias"],
        "tagless": [],
        "alias-lost": ["prior-alias"],
        "vanished-tag": ["prior-alias", publisher.TAG],
        "missing-published-subject": ["prior-alias", publisher.TAG],
    }
    package: list[dict[str, Any]] = []
    if fault in existing_tags:
        package.append(
            {
                "name": publisher.DIGEST,
                "metadata": {"container": {"tags": existing_tags[fault].copy()}},
            }
        )
    if fault == "tag-collision":
        package.append(
            {"name": "sha256:" + "9" * 64, "metadata": {"container": {"tags": [publisher.TAG]}}}
        )
    native_commands: list[str] = []
    prefix = "/repos/" + publisher.REPOSITORY

    def cd_run(number: int) -> dict[str, Any]:
        completed = number < attempt
        return {
            "id": 17,
            "run_number": 21,
            "head_sha": merge,
            "head_branch": "main",
            "event": "push",
            "path": ".github/workflows/cd.yml",
            "workflow_id": 9,
            "run_attempt": number,
            "status": "completed" if completed else "in_progress",
            "conclusion": "failure" if completed else None,
            "created_at": "2026-12-01T12:00:01Z",
            "repository": {"id": 1043311030},
            "head_repository": {"id": 1043311030},
        }

    def gh_reads(endpoint: str) -> Any:
        nonlocal read_main
        assert endpoint.startswith(prefix)
        path = endpoint[len(prefix) :]
        if path == f"/pulls/{publisher.PR}":
            return pr
        if path == "/git/ref/heads/main":
            read_main += 1
            sha = "c" * 40 if fault == "main-drift" and current_phase == "publish" else merge
            return {
                "ref": "refs/heads/topic" if fault == "wrong-ref" else "refs/heads/main",
                "object": {
                    "type": "commit",
                    "sha": sha,
                    "url": f"https://api.github.com/repos/{publisher.REPOSITORY}/git/commits/{sha}",
                },
            }
        if path == "/actions/workflows/build.yml":
            return {"id": 199904435, "path": ".github/workflows/build.yml"}
        for purpose, selected, artifact_id, name, artifact_digest, job_id in (
            (
                "tool",
                copier_meta,
                copier_meta["artifact_id"],
                copier_meta["artifact_name"],
                copier_meta["artifact_digest"],
                918,
            ),
            (
                "pair",
                pair,
                pair_artifact["id"],
                pair_artifact["name"],
                pair_artifact["digest"],
                928,
            ),
        ):
            run_id, source = selected["run_id"], selected["source_head"]
            route = f"/actions/runs/{run_id}/attempts/1"
            tool_run = purpose == "tool"
            if path == route:
                owner = {
                    "type": "User",
                    "id": 169792616,
                    "login": publisher.REPOSITORY.split("/")[0],
                }
                stage_code = n._owner_stage_code(purpose)
                binding = n._owner_binding(selected["owner_execution"]["nomination"])
                return {
                    "id": run_id,
                    "run_attempt": 1,
                    "event": "workflow_dispatch",
                    "path": ".github/workflows/build.yml",
                    "workflow_id": 199904435,
                    "repository": {"id": 1043311030},
                    "head_repository": {
                        "id": 100 if fault == "foreign-T-repo" and tool_run else 1043311030
                    },
                    "head_sha": source,
                    "head_branch": (
                        "other" if fault == "foreign-T-ref" and tool_run else publisher.BRANCH
                    ),
                    "status": "completed",
                    "conclusion": "success",
                    "actor": owner,
                    "triggering_actor": owner,
                    "display_title": f"PP/{publisher.PR}/{stage_code}/{binding}",
                }
            if path == route + "/jobs?per_page=100&page=1":
                if fault == "no-B-job" and not tool_run:
                    return {"total_count": 0, "jobs": []}
                job = {
                    "run_id": run_id,
                    "id": job_id + 1 if fault == "wrong-B-job" and not tool_run else job_id,
                    "run_attempt": 1,
                    "name": n.OWNER_PRODUCER_STAGES[purpose][1],
                    "status": "completed",
                    "conclusion": "skipped" if fault == "T-skipped" and tool_run else "success",
                    "head_sha": source,
                    "head_branch": publisher.BRANCH,
                }
                return {"total_count": 1, "jobs": [job]}
            if path == f"/actions/artifacts/{artifact_id}":
                return {
                    "id": 990 if fault == "wrong-T-id" and tool_run else artifact_id,
                    "digest": artifact_digest,
                    "name": name,
                    "expired": fault == "copier-expired" and tool_run,
                    "expires_at": (
                        "2025-01-01T00:00:00Z"
                        if fault == "expired-B" and not tool_run
                        else pair_artifact["expires_at"]
                    ),
                    "size_in_bytes": pair_artifact["size"],
                    "workflow_run": {
                        "id": run_id,
                        "head_sha": source,
                        "head_branch": publisher.BRANCH,
                        "repository_id": 1043311030,
                        "head_repository_id": 1043311030,
                    },
                }
        if path == "/actions/workflows/cd.yml":
            return {"id": 9, "path": ".github/workflows/cd.yml"}
        if (
            path == "/actions/workflows/cd.yml/runs?created=%3E%3D2026-12-01T12%3A00%3A00Z"
            "&per_page=100&page=1"
        ):
            return {"total_count": 1, "workflow_runs": [cd_run(attempt)]}
        for a in (1, attempt):
            completed = a < attempt
            run = cd_run(a)
            job = dict(
                id=70 + a,
                run_id=17,
                name="build",
                run_attempt=a,
                head_sha=merge,
                head_branch="main",
                status=run["status"],
                conclusion="failure" if completed else None,
                steps=[],
            )
            if completed:
                job["steps"] = [
                    {
                        "name": publisher.STEP,
                        "status": "completed",
                        "conclusion": "skipped",
                        "started_at": None,
                        "completed_at": None,
                    }
                ]
                if fault == "copy-unknown":
                    job["steps"][0]["conclusion"] = "cancelled"
                if fault == "false-skip":
                    job["steps"][0].update(
                        started_at="2026-12-01T12:00:00Z", completed_at="2026-12-01T12:00:01Z"
                    )
                if fault in ("missing-step", "skipped-job"):
                    job["steps"] = []
                if fault == "skipped-job":
                    job["conclusion"] = "skipped"
            if not completed:
                prep_step = {
                    "name": publisher.PREPARE,
                    "number": 2,
                    "status": "in_progress",
                    "started_at": timestamp(-10),
                    "completed_at": None,
                    "conclusion": None,
                }
                check_step = {
                    "name": "Verify Caddy compiler inputs before publication",
                    "number": 3,
                    "status": "in_progress",
                    "started_at": timestamp(-4),
                    "completed_at": None,
                    "conclusion": None,
                }
                writer_step = {
                    "name": publisher.STEP,
                    "number": 4,
                    "status": "in_progress",
                    "started_at": timestamp(-1),
                    "completed_at": None,
                    "conclusion": None,
                }
                if current_phase != "prepare":
                    prep_step.update(
                        status="completed", conclusion="success", completed_at=timestamp(-5)
                    )
                    if fault == "failed-preparation":
                        prep_step["conclusion"] = "failure"
                    if fault == "expired":
                        prep_step["started_at"] = timestamp(-901)
                    job["steps"] = [prep_step, check_step]
                    if current_phase == "publish":
                        check_step.update(
                            status="completed", conclusion="success", completed_at=timestamp(-2)
                        )
                        if fault == "failed-check":
                            check_step["conclusion"] = "failure"
                        job["steps"].append(writer_step)
                    if fault == "wrong-attempt":
                        job["run_attempt"] = attempt + 1
                    if fault == "missing-preparation":
                        job["steps"].remove(prep_step)
                    if fault == "duplicate-preparation":
                        job["steps"].append(prep_step)
                    if fault == "duplicate-writer" and current_phase == "publish":
                        job["steps"].append(writer_step)
                else:
                    job["steps"] = [prep_step]
            if completed and prior_preparation_failed:
                job["steps"].insert(
                    0, {"name": publisher.PREPARE, "conclusion": "failure", "status": "completed"}
                )
            route = f"/actions/runs/17/attempts/{a}"
            if path == route:
                return run
            if path == route + "/jobs?per_page=100&page=1":
                absent = fault == "no-CD-job" or (completed and fault == "unknown-job")
                jobs = [] if absent else [job]
                return {"total_count": len(jobs), "jobs": jobs}
        raise AssertionError(path)

    # Keep native source admission and copier verification as separately tested producers.
    def source(*args: Any) -> tuple[Path, dict[str, Any]]:
        assert args[2] == pr and args[3] == event["before"]
        path = args[4] / "compiler.oci.tar"
        path.write_bytes(archive_bytes)
        return path, {"run": 91, "artifact": 92, "source": caddy_source}

    monkeypatch.setattr(publisher, "uploaded_compiler", source)

    def payload(api: Any, checkout: Path, work: Path, *, compiler_artifact: Any) -> dict[str, Any]:
        assert compiler_artifact == n.PREVIOUS_GO
        assert checkout == root and current_phase == "prepare"
        n.require(fault != "unqualified-B", "fixture_corrupt_original_B")
        path = work / "oras"
        path.write_bytes(b"corrupt" if fault == "wrong-qualified-binary" else b"synthetic-tool")
        path.chmod(0o755)
        pair_report = work / "candidate" / "pair.json"
        pair_report.parent.mkdir()
        pair_report.write_text("{}")
        observed = (
            {**copier_meta, "run_id": 999} if fault == "wrong-qualified-T" else copier_meta.copy()
        )
        return {"tool": path, "tool_record": {"coordinates": observed}}

    monkeypatch.setattr(
        publisher,
        "original_compiler",
        lambda *args: (
            {},
            {"run": 91, "artifact": 93 if fault == "source-drift" else 92, "source": caddy_source},
        ),
    )
    monkeypatch.setattr(n, "candidate_payload", payload)
    monkeypatch.setattr(publisher, "verify_qualification", lambda *_: {})
    monkeypatch.setattr(publisher, "checkout_digest", lambda *_: "a" * 64)
    monkeypatch.setattr(publisher, "refresh_artifacts", lambda *_: None)

    monkeypatch.setattr(n, "existing_public_package", lambda api: ({"id": 9374404}, package))

    # The synthetic registry returns real OCI files. Only the fixed production
    # digest oracle is replaced by a synthetic immutable manifest in this test.
    manifest_blobs = [bytes([v]) for v in range(1 + compiler.CADDY_RETAINED_LAYER_COUNT)]

    def digest(data: bytes) -> str:
        return "sha256:" + n.sha(data)

    descriptors = [{"digest": digest(b), "size": len(b)} for b in manifest_blobs]
    header = json.dumps({"config": descriptors[0], "layers": descriptors[1:]}).encode()
    manifest = header.ljust(compiler._retained_caddy_relation()["manifest"]["size"], b" ")
    monkeypatch.setattr(publisher, "DIGEST", digest(manifest))
    subject = n.IMAGE_REPOSITORY + "@" + digest(manifest)
    monkeypatch.setattr(publisher, "SUBJECT", subject)
    monkeypatch.setattr(compiler, "CADDY_COMPILER_SOURCE", subject)
    if fault in existing_tags:
        package[0]["name"] = digest(manifest)

    root_descriptor = {
        "digest": digest(manifest),
        "mediaType": n.OCI_MANIFEST,
        "size": len(manifest),
    }
    raw_files = {
        "oci-layout": b'{"imageLayoutVersion":"1.0.0"}',
        "index.json": json.dumps({"manifests": [root_descriptor]}).encode(),
    }
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w") as archive:
        for name, data in raw_files.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    archive_bytes = packed.getvalue()
    monkeypatch.setattr(compiler, "CADDY_RETAINED_COMPILER_BYTES", len(archive_bytes))
    monkeypatch.setattr(
        compiler, "CADDY_RETAINED_COMPILER_SOURCE", "sha256:" + n.sha(archive_bytes)
    )

    prepare_faults = {"preparation-settles-on-close", "preparation-stays-unsettled"}
    registry_faults = {"registry-cleanup-error", "registry-cleanup-and-readback"}
    materialization_error = n.QualificationError("synthetic_materialization_failure")
    registry_error = n.QualificationError("synthetic_registry_cleanup_failure")
    settlement_attempts: list[Path] = []
    registry_attempts: list[Path] = []
    owned_process = object()

    def settle(process: Any, witnesses: Any, *args: Any) -> None:
        scratch = tmp_path / "caddy-compiler-prepare-17-1/inputs"
        assert process is owned_process and witnesses == {17: ("synthetic",)}
        assert (scratch / "compiler.oci.tar").read_bytes() == archive_bytes
        settlement_attempts.append(scratch)
        if fault == "preparation-stays-unsettled":
            raise n.QualificationError("synthetic_group_unsettled")

    original_registry_cleanup = n._RegistryState.cleanup

    def reject_registry_cleanup(registry: Any, deadline: float) -> None:
        if current_phase != "publish":
            original_registry_cleanup(registry, deadline)
            return
        assert registry.leaf_identity is not None and (registry.auth / "config.json").is_file()
        assert stage.is_dir()
        registry_attempts.append(registry.auth)
        raise registry_error

    if fault in prepare_faults:
        monkeypatch.setattr(n, "cleanup_process", settle)
    if fault in registry_faults:
        monkeypatch.setattr(n._RegistryState, "cleanup", reject_registry_cleanup)

    def capture(
        api: Any,
        argv: list[str],
        maximum: int,
        *,
        environment: dict[str, str] | None = None,
        input_data: bytes | None = None,
    ) -> bytes:
        if argv[0] == api.gh:
            if argv[1:] == ["auth", "status", "--hostname", "github.com"]:
                return b""
            assert argv[1:6] == ["api", "--hostname", "github.com", "--method", "GET"]
            return json.dumps(gh_reads(argv[-1])).encode()
        assert environment is not None
        assert all("TOKEN" not in k for k in environment)
        assert not any("synthetic-compiler-writer" in v for v in argv)
        if Path(argv[0]).name == "bash":
            _, script, mode, prepared, archive = argv
            assert (
                script == str(root / "scripts/ci/caddy_compiler/produce.sh")
                and mode == "materialize"
            )
            assert Path(archive).name == "compiler.oci.tar"
            assert Path(environment["DOCKER_CONFIG"]).is_dir() and not list(
                Path(environment["DOCKER_CONFIG"]).iterdir()
            )
            if fault in prepare_faults:
                api.process = owned_process
                api.seen[17] = ("synthetic",)
                raise materialization_error
            layout = Path(prepared) / "layout"
            blobs = layout / "blobs/sha256"
            blobs.mkdir(parents=True)
            (layout / "oci-layout").write_text('{"imageLayoutVersion":"1.0.0"}')
            (layout / "index.json").write_text(json.dumps({"manifests": [root_descriptor]}))
            for data in [manifest, *manifest_blobs]:
                (blobs / n.sha(data)).write_bytes(data)
            native_commands.append("materialize")
        elif Path(argv[0]).name == "docker":
            assert argv[1:] == [
                "--config",
                environment["DOCKER_CONFIG"],
                "login",
                "ghcr.io",
                "--username",
                n.GHCR_OWNER,
                "--password-stdin",
            ]
            assert input_data == b"synthetic-compiler-writer\n"
            path = Path(environment["DOCKER_CONFIG"]) / "config.json"
            path.write_text('{"auths":{}}')
            path.chmod(0o600)
            if fault == "vanished-tag":
                package[0]["metadata"]["container"]["tags"].remove(publisher.TAG)
            native_commands.append("login")
        elif "--from-oci-layout" in argv:
            assert argv == [
                str(stage / "oras"),
                "cp",
                "--to-registry-config",
                environment["DOCKER_CONFIG"] + "/config.json",
                "--from-oci-layout",
                str(stage / "layout") + "@" + digest(manifest),
                n.IMAGE_REPOSITORY + ":" + publisher.TAG,
            ]
            assert package == []
            package.append(
                {"name": digest(manifest), "metadata": {"container": {"tags": [publisher.TAG]}}}
            )
            native_commands.append("copy")
        else:
            assert argv[1:6] == [
                "cp",
                "--from-registry-config",
                environment["DOCKER_CONFIG"] + "/config.json",
                "--to-oci-layout",
                subject,
            ]
            if fault == "missing-published-subject":
                raise n.QualificationError("synthetic_registry_manifest_missing")
            layout = Path(argv[-1].removesuffix(":pullback"))
            blobs = layout / "blobs" / "sha256"
            blobs.mkdir(parents=True)
            (layout / "index.json").write_text(
                json.dumps(
                    {
                        "manifests": [
                            {
                                **root_descriptor,
                                "digest": (
                                    digest(manifest)
                                    if fault
                                    not in {
                                        "bad-readback",
                                        "cleanup-and-readback",
                                        "registry-cleanup-and-readback",
                                    }
                                    else "bad"
                                ),
                            }
                        ]
                    }
                )
            )
            for data in [manifest, *manifest_blobs]:
                (blobs / n.sha(data)).write_bytes(data)
            if fault == "alias-lost":
                package[0]["metadata"]["container"]["tags"].remove("prior-alias")
            native_commands.append("pullback")
        return b""

    monkeypatch.setattr(n.GitHubRead, "_capture", capture)
    if fault in {"close-error", "cleanup-and-readback"}:
        original_close = n.GitHubRead.close

        def close_after_process_cleanup(api: Any) -> None:
            original_close(api)
            if current_phase == "publish":
                raise n.QualificationError("synthetic_cleanup_failure")

        monkeypatch.setattr(n.GitHubRead, "close", close_after_process_cleanup)

    def execute() -> None:
        nonlocal current_phase, attempt, prior_preparation_failed, elapsed_clock
        if fault == "preparation-failed-then-skipped":
            # Attempt 1 really executes the read-only path and fails before materialization/login.
            attempt = 1
            monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
            with monkeypatch.context() as m:

                def failed(*args: Any) -> Any:
                    raise n.QualificationError("synthetic_download_failure")

                m.setattr(publisher, "uploaded_compiler", failed)
                with pytest.raises(n.QualificationError, match="synthetic_download_failure"):
                    publisher.main("prepare")
            assert (
                native_commands == []
                and not (tmp_path / f"caddy-compiler-inputs-{merge}-17-1").exists()
            )
            prior_preparation_failed = True
            attempt = 2
            monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
        publisher.main("prepare")
        assert native_commands == ["materialize"]
        output = dict(line.split("=", 1) for line in output_file.read_text().splitlines())
        monkeypatch.setenv("CADDY_PREPARED_START_NS", output["started_ns"])
        monkeypatch.setenv("CADDY_PREPARED_DIRECTORY", output["directory"])
        if fault == "archive-drift":
            (stage / "compiler.oci.tar").write_bytes(b"other")
        if fault == "archive-digest-drift":
            (stage / "compiler.oci.tar").write_bytes(b"x" * len(archive_bytes))
        if fault == "copier-drift":
            (stage / "oras").write_bytes(b"other")
        if fault == "custody-drift":
            monkeypatch.setenv("CADDY_PREPARED_DIRECTORY", "0:0")
        if fault == "blob-drift":
            (stage / "layout" / "blobs" / "sha256" / n.sha(manifest_blobs[1])).write_bytes(b"other")
        if fault == "layout-index-drift":
            (stage / "layout" / "index.json").write_text("{}")
        if fault in {"fresh-clock", "elapsed-clock"}:
            assert int(output["started_ns"]) == elapsed_clock
            elapsed_seconds = 901 if fault == "elapsed-clock" else 100
            elapsed_clock += elapsed_seconds * 1_000_000_000
        if fault == "bad-clock":
            monkeypatch.setenv("CADDY_PREPARED_START_NS", "unbound")
        current_phase = "check"
        try:
            publisher.main("check")
            check_output = dict(line.split("=", 1) for line in output_file.read_text().splitlines())
            copy_required = fault not in existing_tags
            assert check_output.get("copy_required") == ("true" if copy_required else None)
            if copy_required:
                source_digest = check_output["source_digest"]
                if fault == "checked-source-drift":
                    source_digest = n.sha(b"other checked source")
                monkeypatch.setenv("CADDY_CHECKED_SOURCE", source_digest)
                current_phase = "publish"
                if fault == "subject-appears-after-check":
                    package.append(
                        {"name": digest(manifest), "metadata": {"container": {"tags": []}}}
                    )
                publisher.main("publish")
        finally:
            if fault == "custody-drift":
                with pytest.raises(n.QualificationError, match="compiler_prepared_custody"):
                    publisher.main("cleanup")
                assert stage.exists()
                monkeypatch.setenv("CADDY_PREPARED_DIRECTORY", output["directory"])
            if stage.exists() and current_phase == "check":
                publisher.main("cleanup")
        assert not stage.exists()

    if error:
        with pytest.raises(n.QualificationError) as caught:
            execute()
        assert str(caught.value) == error
        if fault in prepare_faults:
            scratch = tmp_path / "caddy-compiler-prepare-17-1/inputs"
            assert caught.value is materialization_error
            assert settlement_attempts == [scratch]
            retained = fault == "preparation-stays-unsettled"
            assert scratch.exists() is retained
            assert stage.exists() is retained
            assert native_commands == [] and not output_file.exists()
        else:
            assert not stage.exists()
        if fault in registry_faults:
            assert native_commands == ["materialize", "login", "login", "copy", "pullback"]
            assert registry_attempts == [tmp_path / "caddy-compiler-publish-17-1/registry"]
            if fault == "registry-cleanup-error":
                assert caught.value is registry_error
            else:
                assert any(
                    "Compiler registry cleanup failed" in note for note in caught.value.__notes__
                )
        elif fault not in {"bad-readback", "alias-lost", "close-error", "cleanup-and-readback"}:
            assert "copy" not in native_commands
    else:
        execute()
        output = json.loads(capsys.readouterr().out)
        already_present = fault in existing_tags
        appeared = fault == "subject-appears-after-check"
        copied = not already_present and not appeared
        assert output["copies"] == int(copied)
        assert output["subject"] == subject
        assert output["blobs"] == [r["digest"] for r in descriptors]
        operations = ["materialize", "login"]
        if not already_present:
            operations.append("login")
        if copied:
            operations.append("copy")
        assert native_commands == [*operations, "pullback"]
        expected_tags = [publisher.TAG] if copied else existing_tags.get(fault, [])
        assert package[0]["metadata"]["container"]["tags"] == expected_tags
    for work in tmp_path.glob("caddy-compiler-*-17-*"):
        retained_private = fault == "preparation-stays-unsettled" and work.name.startswith(
            "caddy-compiler-prepare-"
        )
        assert (work / "private").exists() is retained_private
        assert (work / "registry").exists() is (
            fault in registry_faults and "-publish-" in work.name
        )
        if (work / "evidence").is_dir():
            assert all(
                b"synthetic-compiler-writer" not in f.read_bytes()
                for f in (work / "evidence").iterdir()
                if f.is_file()
            )


@pytest.mark.parametrize(
    ("fault", "diagnostic", "spawned", "retained"),
    [
        ("expired-clock", "qualification_deadline", False, False),
        ("absent-stage", "compiler_prepared_custody", False, False),
        ("wrong-directory", "compiler_prepared_custody", False, True),
        ("work-setup", "synthetic_publish_setup_failure", False, False),
        ("evidence-setup", "synthetic_publish_setup_failure", False, False),
        ("replaced-during-setup", "synthetic_publish_setup_failure", False, True),
        ("invalid-budget", "compiler_publisher_budget", False, False),
        ("no-credential", "GitHub_credential_missing", False, False),
        ("before-spawn", "synthetic_constructor_read_failure", False, False),
        ("settled", "synthetic_constructor_read_failure", True, False),
        ("live-unresolved", "synthetic_constructor_read_failure", True, True),
        ("leader-exited-unsettled", "synthetic_constructor_read_failure", True, True),
        ("outstanding-witness", "synthetic_constructor_read_failure", True, True),
        ("replaced-after-settlement", "synthetic_constructor_read_failure", True, True),
    ],
)
def test_publication_constructor_preserves_process_and_directory_custody(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
    diagnostic: str,
    spawned: bool,
    retained: bool,
) -> None:
    n = publisher.native
    event, env, _ = promotion_source()
    head = env["GITHUB_SHA"]
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(event))
    stage = tmp_path / f"caddy-compiler-inputs-{head}-17-1"
    stage.mkdir(mode=0o700)
    marker = stage / "marker"
    marker.write_bytes(b"original")
    identity = publisher.directory_id(stage)
    if fault == "absent-stage":
        marker.unlink()
        stage.rmdir()
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "gh").touch(mode=0o700)
    if fault == "expired-clock":
        # Keep this 901-second interval independent of the runner's actual uptime.
        clock = SimpleNamespace(monotonic=lambda: 902.0, monotonic_ns=lambda: 902_000_000_000)
        monkeypatch.setattr(publisher, "time", clock)
        monkeypatch.setattr(n, "time", clock)
        prepared_start_ns = 1_000_000_000
    else:
        prepared_start_ns = time.monotonic_ns()
    for key, value in {
        **env,
        "GITHUB_EVENT_PATH": str(event_path),
        "GITHUB_RUN_ID": "17",
        "GITHUB_RUN_ATTEMPT": "1",
        "RUNNER_TEMP": str(tmp_path),
        "PATH": str(tools),
        "CADDY_COMPILER_PUBLICATION_SECONDS": "900",
        "CADDY_COMPILER_CLEANUP_SECONDS": "121" if fault == "invalid-budget" else "60",
        "CADDY_PREPARED_DIRECTORY": "0:0" if fault == "wrong-directory" else identity,
        "CADDY_PREPARED_START_NS": str(prepared_start_ns),
    }.items():
        monkeypatch.setenv(key, value)
    if fault == "no-credential":
        for key in ("GH_TOKEN", "GITHUB_TOKEN"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(publisher, "first_compiler_push", lambda *_: True)
    primary = n.QualificationError("synthetic_constructor_read_failure")
    setup_failure = OSError("synthetic_publish_setup_failure")
    setup_faults = {"work-setup", "evidence-setup", "replaced-during-setup"}
    original_fresh_directory = n.fresh_directory
    publish_work = tmp_path / "caddy-compiler-publish-17-1"
    fail_at = publish_work if fault == "work-setup" else publish_work / "evidence"

    def fail_setup(path: Path) -> None:
        if path == fail_at:
            assert marker.read_bytes() == b"original"
            if fault == "replaced-during-setup":
                stage.rename(tmp_path / "original-stage")
                stage.mkdir(mode=0o700)
                marker.write_bytes(b"replacement")
            raise setup_failure
        original_fresh_directory(path)

    if fault in setup_faults:
        monkeypatch.setattr(n, "fresh_directory", fail_setup)
    child_processes: list[subprocess.Popen[bytes]] = []

    def capture(reader: Any, argv: list[str], maximum: int) -> bytes:
        assert argv[1:3] == ["auth", "status"]
        if fault == "before-spawn":
            raise primary
        # Only this synthetic child runs. Its environment contains no host credentials.
        child = subprocess.Popen(
            [sys.executable, "-I", "-c", "import sys; sys.stdin.buffer.read(1)"],
            env={"PATH": "/usr/bin:/bin"},
            start_new_session=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        child_processes.append(child)
        if fault == "outstanding-witness":
            # A missing leader handle alone cannot settle an existing native group witness.
            reader.seen[child.pid] = ("synthetic-unsettled",)
        else:
            reader.process = child
        raise primary

    def settle(child: subprocess.Popen[bytes], *args: Any) -> None:
        assert child in child_processes
        if fault == "live-unresolved":
            assert child.poll() is None
            raise n.QualificationError("synthetic_child_unresolved")
        assert child.stdin is not None
        child.stdin.close()
        child.wait(timeout=5)
        if fault == "leader-exited-unsettled":
            raise n.QualificationError("synthetic_child_unresolved")
        if fault == "replaced-after-settlement":
            stage.rename(tmp_path / "original-stage")
            stage.mkdir(mode=0o700)
            marker.write_bytes(b"replacement")

    monkeypatch.setattr(n.GitHubRead, "_capture", capture)
    monkeypatch.setattr(n, "cleanup_process", settle)
    try:
        error_type = OSError if fault in setup_faults else n.QualificationError
        with pytest.raises(error_type) as caught:
            publisher.main("publish")
        assert str(caught.value) == diagnostic
        if fault in setup_faults:
            assert caught.value is setup_failure
        if fault == "wrong-directory":
            assert not publish_work.exists()
        assert bool(child_processes) is spawned
        assert marker.exists() is retained
        if diagnostic == "synthetic_constructor_read_failure":
            assert caught.value is primary
        if child_processes:
            assert (child_processes[0].poll() is None) is (
                fault in ("live-unresolved", "outstanding-witness")
            )
        if fault in ("live-unresolved", "leader-exited-unsettled"):
            assert any("synthetic_child_unresolved" in note for note in primary.__notes__)
        if fault in ("live-unresolved", "leader-exited-unsettled", "outstanding-witness"):
            assert marker.read_bytes() == b"original"
            assert any("settlement unconfirmed" in note for note in primary.__notes__)
        if fault in {"replaced-after-settlement", "replaced-during-setup"}:
            assert marker.read_bytes() == b"replacement"
            assert (tmp_path / "original-stage/marker").read_bytes() == b"original"
            assert any("Compiler input cleanup failed" in note for note in caught.value.__notes__)
    finally:
        for child in child_processes:
            if child.stdin is not None:
                child.stdin.close()
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)


def test_read_only_compiler_preparation_is_adjacent_to_the_sole_writer() -> None:
    workflow = Path(__file__).resolve().parents[1] / ".github/workflows/cd.yml"
    job = yaml.safe_load(workflow.read_text())["jobs"]["build"]
    steps = job["steps"]
    names = [step["name"] for step in steps]
    check_name = "Verify Caddy compiler inputs before publication"
    assert all(names.count(step) == 1 for step in (publisher.PREPARE, check_name, publisher.STEP))
    index = names.index(publisher.PREPARE)
    assert names[index - 1 : index + 5] == [
        "Verify immutable backend revision",
        publisher.PREPARE,
        check_name,
        publisher.STEP,
        "Clean up prepared compiler inputs",
        "Build & Push Caddy image (staging)",
    ]
    assert (
        names.index("Log in to Container Registry")
        < names.index("Build & Push backend image (staging)")
        < index - 1
    )
    assert job["env"]["CADDY_COMPILER_PUBLICATION_SECONDS"] == "900"
    assert job["env"]["CADDY_COMPILER_CLEANUP_SECONDS"] == "60"
    prep, check, writer, cleanup = steps[index : index + 4]
    assert "if" not in prep and "if" not in check
    assert prep["run"].endswith(".promote prepare")
    assert check["run"].endswith(".promote check")
    assert writer["run"].endswith(".promote publish")
    assert (
        writer["if"] == "${{ success() && steps.compiler-check.outputs.copy_required == 'true' }}"
    )
    assert writer["env"] == {
        **check["env"],
        "CADDY_CHECKED_SOURCE": "${{ steps.compiler-check.outputs.source_digest }}",
    }
    assert (
        writer["env"]["CADDY_PREPARED_DIRECTORY"]
        == "${{ steps.compiler-prepare.outputs.directory }}"
    )
    assert (
        writer["env"]["CADDY_PREPARED_START_NS"]
        == "${{ steps.compiler-prepare.outputs.started_ns }}"
    )
    assert (
        cleanup["if"]
        == "${{ always() && steps.compiler-publisher.outcome == 'skipped' && steps.compiler-prepare.outputs.directory != '' }}"
    )
    assert "GH_TOKEN" not in cleanup["env"]


@pytest.mark.parametrize(
    ("fault", "diagnostic"),
    [
        (None, None),
        ("other-compiler", "compiler_ordinary_recipe_pin"),
        ("prior-compiler", "compiler_ordinary_recipe_pin"),
        ("checkout-modified", "compiler_ordinary_recipe_checkout"),
        ("mutable-pin", "compiler_ordinary_recipe_pin"),
        ("unavailable", "compiler_ordinary_incumbent_manifest_unverified"),
        ("changed-manifest", "compiler_ordinary_incumbent_manifest_unverified"),
    ],
)
def test_ordinary_caddy_manifest_read_cannot_publish(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault: str | None,
    diagnostic: str | None,
) -> None:
    from scripts.ci import prometheus_source_image as n

    recipe_name = "frontend/Dockerfile.caddy-spa"
    path = tmp_path / recipe_name
    path.parent.mkdir()
    subject = publisher.SUBJECT
    if fault == "prior-compiler":
        subject = n.CADDY_COMPILER_SOURCE
    elif fault == "other-compiler":
        subject = "ghcr.io/owner/compiler@sha256:" + "f" * 64
    elif fault == "mutable-pin":
        subject = "ghcr.io/owner/compiler:mutable"
    recipe = f"FROM {subject} AS caddy-build\n".encode()
    path.write_bytes(recipe + b"# modified\n" if fault == "checkout-modified" else recipe)
    config = tmp_path / "docker"
    config.mkdir()
    (config / "config.json").write_text("{}")
    monkeypatch.setenv("DOCKER_CONFIG", str(config))
    monkeypatch.setenv("GH_TOKEN", "synthetic-credential-excluded")
    monkeypatch.setattr(publisher.shutil, "which", lambda binary: "/usr/bin/" + binary)
    observations: list[str] = []

    def run(self: Any, argv: list[str], label: str, env: dict[str, str], **bounds: Any) -> bytes:
        assert "GH_TOKEN" not in env
        observations.append(label)
        if label == "ordinary-recipe-tree":
            return f"100644 blob {'1' * 40}\t{recipe_name}\x00".encode()
        if label == "ordinary-recipe-blob":
            assert argv[-1] == f"{'2' * 40}:{recipe_name}"
            return recipe
        assert argv == [
            "/usr/bin/docker",
            "buildx",
            "imagetools",
            "inspect",
            "--raw",
            publisher.SUBJECT,
        ]
        assert env["DOCKER_CONFIG"] == str(config)
        assert bounds["output_bound"] == 65536 and bounds["maximum_seconds"] == 30
        if fault == "unavailable":
            raise n.QualificationError("synthetic_read_failure")
        return b"changed" if fault == "changed-manifest" else b"immutable synthetic manifest"

    def manifest(raw: bytes) -> dict[str, Any]:
        n.require(raw == b"immutable synthetic manifest", "synthetic_manifest_differs")
        return {}

    monkeypatch.setattr(n.Native, "run", run)
    monkeypatch.setattr(compiler, "caddy_compiler_manifest", manifest)
    if diagnostic is None:
        publisher.verify_ordinary_compiler(tmp_path, tmp_path, time.monotonic() + 30, "2" * 40)
    else:
        with pytest.raises(n.QualificationError, match=diagnostic):
            publisher.verify_ordinary_compiler(tmp_path, tmp_path, time.monotonic() + 30, "2" * 40)
    assert observations[:2] == ["ordinary-recipe-tree", "ordinary-recipe-blob"]
    assert ("ordinary-compiler-manifest" in observations) == (
        fault not in {"prior-compiler", "other-compiler", "checkout-modified", "mutable-pin"}
    )


def test_ordinary_main_after_251_commits_does_not_read_expired_pr_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.orchestration.creative_code_patch_workspace import (
        git_env_without_parent_state,
        safe_git_config_args,
    )

    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.chdir(repo)
    git = shutil.which("git")
    assert git
    git_env = git_env_without_parent_state()

    def command(*argv: str, data: bytes | None = None) -> str:
        return (
            subprocess.run(
                [git, *safe_git_config_args(), *argv],
                input=data,
                env=git_env,
                stdout=subprocess.PIPE,
                check=True,
            )
            .stdout.decode()
            .strip()
        )

    command("init", "--quiet", "-b", "main")
    command("config", "maintenance.auto", "false")
    command("config", "gc.auto", "0")
    # Keep the issuer independent of the distance from the original merge.
    stream = bytearray()
    for revision in range(253):
        stream.extend(
            f"commit refs/heads/main\ncommitter CI Test <ci@example.invalid> {1750000000+revision} +0000\ndata 1\nx\n".encode()
        )
        if revision == 1:
            stream.extend(b"M 100644 inline scripts/ci/caddy_compiler/promote.py\ndata 1\nx\n")
        stream.extend(b"\n")
    command("fast-import", "--quiet", data=bytes(stream))
    assert command("rev-list", "--count", "HEAD") == "253"
    event, env, _ = promotion_source()
    event["before"] = command("rev-parse", "HEAD^")
    event["after"] = env["GITHUB_SHA"] = env["GITHUB_WORKFLOW_SHA"] = command("rev-parse", "HEAD")
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(event))
    for k, v in {
        **env,
        "GITHUB_EVENT_PATH": str(event_path),
        "GITHUB_RUN_ID": "35",
        "GITHUB_RUN_ATTEMPT": "1",
        "RUNNER_TEMP": str(tmp_path),
        "CADDY_COMPILER_PUBLICATION_SECONDS": "40",
        "CADDY_COMPILER_CLEANUP_SECONDS": "5",
    }.items():
        monkeypatch.setenv(k, v)

    def expired(*args: Any) -> None:
        pytest.fail(
            "Ordinary staging must not depend on expired historical Actions objects or registry writes"
        )

    monkeypatch.setattr(publisher, "_PublicationReader", expired)
    verified: list[str] = []

    def checked(root: Path, evidence: Path, deadline: float, head: str) -> None:
        assert root == repo and evidence.is_dir() and deadline > time.monotonic()
        verified.append(head)

    monkeypatch.setattr(publisher, "verify_ordinary_compiler", checked)
    publisher.main("prepare")
    assert not verified
    output = tmp_path / "outputs.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    publisher.main("check")
    assert not output.exists()
    assert verified == [env["GITHUB_SHA"]]
    assert "Ordinary staging" in capsys.readouterr().out
    assert not list(tmp_path.glob("caddy-compiler-*-35-1/registry"))

    # Test against the real introducing edge and independent mutations of its binds.
    bootstrap = command("rev-list", "--reverse", "main").splitlines()[1]
    command("checkout", "--quiet", "--detach", bootstrap)
    event["before"] = command("rev-parse", "HEAD^")
    event["after"] = bootstrap
    monkeypatch.setenv("GITHUB_SHA", bootstrap)
    monkeypatch.setenv("GITHUB_WORKFLOW_SHA", bootstrap)
    path = repo / "scripts/ci/caddy_compiler/promote.py"
    original = path.read_bytes()
    edge = tmp_path / "edge"
    edge.mkdir()
    assert publisher.first_compiler_push(repo, event, edge, time.monotonic() + 12)
    other_parent = command(
        "-c",
        "user.name=CI Test",
        "-c",
        "user.email=ci@example.invalid",
        "commit-tree",
        command("rev-parse", "HEAD^^{tree}"),
        "-m",
        "Synthetic sibling",
    )
    for fault, expected in (
        ("malformed-parent", "compiler_main_parent"),
        ("wrong-git", "compiler_native_git"),
        ("missing-git-bytes", "compiler_native_git_bytes"),
        ("wrong-parent", "compiler_main_squash_parent"),
        ("dirty-publisher", "compiler_main_worktree_publisher"),
        ("wrong-checkout", "compiler_actual_main_checkout"),
    ):
        evidence = tmp_path / fault
        evidence.mkdir()
        selected = event.copy()
        with monkeypatch.context() as patch:
            if fault == "malformed-parent":
                selected["before"] = "missing"
            elif fault == "wrong-git":
                patch.setattr(shutil, "which", lambda name: None)
            elif fault == "missing-git-bytes":
                patch.setattr(publisher.native.Native, "run", lambda *args, **kwargs: {})
            elif fault == "wrong-parent":
                selected["before"] = other_parent
            elif fault == "dirty-publisher":
                path.write_bytes(b"other")
            elif fault == "wrong-checkout":
                command("checkout", "--quiet", "main")
            with pytest.raises(publisher.native.QualificationError, match=expected):
                publisher.first_compiler_push(repo, selected, evidence, time.monotonic() + 12)
            if fault == "dirty-publisher":
                path.write_bytes(original)


@pytest.mark.parametrize(
    "fault,error",
    [
        (None, ""),
        ("wrong-branch", "compiler_recovery_repair_PR"),
        ("wrong-squash", "compiler_recovery_repair_PR"),
        ("foreign", "compiler_recovery_repair_PR"),
        ("open", "compiler_recovery_repair_PR"),
        ("missing-grant", "compiler_recovery_repair_grant"),
        ("wrong-grant", "compiler_recovery_repair_grant"),
        ("pre-repair", "compiler_recovery_protected_drift"),
        ("post-repair", "compiler_recovery_protected_drift"),
        ("retained-drift", "compiler_recovery_protected_drift"),
        ("recipe", "compiler_recovery_repair_inventory"),
        ("missing-promoter", "compiler_recovery_repair_inventory"),
        ("missing-compiler", "compiler_recovery_repair_inventory"),
        ("missing-retained", "compiler_recovery_repair_inventory"),
        ("missing-prometheus", "compiler_recovery_repair_inventory"),
        ("missing-rego", "compiler_recovery_repair_inventory"),
        ("manifest", "compiler_recovery_repair_inventory"),
        ("producer-recipe", "compiler_recovery_repair_inventory"),
        ("build-workflow", "compiler_recovery_repair_inventory"),
    ],
)
def test_compiler_recovery_exact_repair_lineage(
    monkeypatch: pytest.MonkeyPatch, fault: str | None, error: str
) -> None:
    merge, base, revision, head = (c * 40 for c in "abcd")
    _, _, repair = promotion_source()
    repair.update(number=2508, merge_commit_sha=revision)
    repair["head"]["ref"] = "codex/caddy-retained-ordinary-consumer"
    if fault == "wrong-branch":
        repair["head"]["ref"] = "other"
    elif fault == "wrong-squash":
        repair["merge_commit_sha"] = head
    elif fault == "foreign":
        repair["head"]["repo"]["id"] = 1
    elif fault == "open":
        repair["state"] = "open"
    original = {name: b"original" for name in publisher.PROTECTED_PATHS}
    repaired = original.copy()
    for name in (
        ".github/workflows/cd.yml",
        ".github/workflows/ci.yml",
        ".github/workflows/frontend-ci.yml",
        ".github/workflows/build.yml",
        "frontend/Dockerfile.caddy-spa",
        "scripts/ci/caddy_compiler/Dockerfile",
        "scripts/ci/caddy_compiler/payload.pinned",
        "scripts/ci/caddy_compiler/produce.sh",
        "scripts/ci/caddy_compiler/repair.sh",
        "scripts/ci/caddy_compiler/retained.py",
        publisher.native.MANIFEST_PATH,
        "scripts/ci/check_docker_runtime_dependency_surface.py",
        "scripts/ci/caddy_compiler/promote.py",
        "scripts/ci/fetch_docker_source_artifacts.py",
        "scripts/ci/prometheus_source_image.py",
        "trivy/ignore-policy.rego",
    ):
        repaired[name] = b"reviewed"
    if fault == "recipe":
        repaired["frontend/Dockerfile.caddy-spa"] = b"original"
    if fault == "missing-promoter":
        repaired["scripts/ci/caddy_compiler/promote.py"] = b"original"
    if fault == "missing-compiler":
        repaired["scripts/ci/caddy_compiler/payload.pinned"] = b"original"
    if fault == "missing-retained":
        repaired["scripts/ci/caddy_compiler/retained.py"] = b"original"
    if fault == "missing-prometheus":
        repaired["scripts/ci/prometheus_source_image.py"] = b"original"
    if fault == "missing-rego":
        repaired["trivy/ignore-policy.rego"] = b"original"
    if fault == "manifest":
        repaired[publisher.native.MANIFEST_PATH] = b"original"
    if fault == "producer-recipe":
        repaired["deploy/prometheus/Containerfile"] = b"changed recipe"
    if fault == "build-workflow":
        repaired[".github/workflows/build.yml"] = b"original"
    files = {merge: original, base: original.copy(), revision: repaired, head: repaired.copy()}
    if fault == "pre-repair":
        files[base]["scripts/ci/prometheus_source_image.py"] = b"drift"
    if fault == "post-repair":
        files[head][".github/workflows/cd.yml"] = b"drift"
    if fault == "retained-drift":
        files[head]["scripts/ci/caddy_compiler/retained.py"] = b"drift"
    ancestry = []

    def grant(read: Any, pr: dict[str, Any], *, historical: bool) -> dict[str, str] | None:
        assert historical and pr == repair and read("/pulls/2508") == pr
        if fault == "missing-grant":
            return None
        return {
            "base": base,
            "pr": "2513" if fault == "wrong-grant" else "2508",
            "action": "candidate-D",
            "producer_head": "e" * 40,
            "callers": "e" * 40,
            "producer_run": "55",
            "run": "55",
        }

    def sources(read: Any, sha: str, paths: tuple[str, ...]) -> dict[str, bytes]:
        assert paths == publisher.PROTECTED_PATHS
        return files[sha]

    monkeypatch.setattr(publisher, "publisher_repair_dispatch", grant)
    monkeypatch.setattr(publisher, "_publisher_source_files", sources)
    monkeypatch.setattr(
        publisher.native, "require_native_ancestor", lambda _, a, b: ancestry.append((a, b))
    )
    read = {"/pulls/2508": repair}.__getitem__
    api = SimpleNamespace()
    if error:
        with pytest.raises(publisher.native.QualificationError, match=f"^{error}$"):
            publisher.recovery_material(api, read, merge, revision, head)
    else:
        assert publisher.recovery_material(api, read, merge, revision, head) == (
            base,
            original,
            repaired,
        )
        assert ancestry == [(merge, base), (revision, head)]


@pytest.mark.parametrize(
    "phase,elapsed,remaining",
    [
        ("prepare", 0, 3600),
        ("check", 517, 3083),
        ("publish", 517 + 383, 2700),
        ("publish", 3600, None),
        ("check", -1, None),
    ],
)
def test_recovery_shares_elapsed_preparation_budget(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    phase: str,
    elapsed: int,
    remaining: int | None,
) -> None:
    event, env, pr = recovery_source()
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(event))
    for key, value in {**env, "GITHUB_EVENT_PATH": str(event_path), "GITHUB_RUN_ID": "19"}.items():
        monkeypatch.setenv(key, value)
    start = datetime(2026, 12, 15, tzinfo=timezone.utc)
    stamp = start.strftime("%Y-%m-%dT%H:%M:%SZ")
    now = start + timedelta(seconds=elapsed)
    monkeypatch.setattr(publisher, "datetime", SimpleNamespace(now=lambda tz: now))
    monkeypatch.setattr(publisher, "time", SimpleNamespace(monotonic=lambda: 50.0))
    actor = event["sender"]
    steps = []
    for index, name in enumerate((publisher.PREPARE, publisher.CHECK, publisher.STEP), 1):
        steps.append(
            dict(
                number=index,
                name=name,
                started_at=stamp,
                completed_at=stamp,
                status="completed",
                conclusion="success",
            )
        )
        if index == ("prepare", "check", "publish").index(phase) + 1:
            steps[-1]["status"] = "in_progress"
            break
    run = {
        "status": "in_progress",
        "head_branch": "main",
        "actor": actor,
        "triggering_actor": actor,
        "display_title": publisher.TITLE + event["inputs"]["caddy_compiler_recovery"],
    }
    job = {"status": "in_progress", "head_branch": "main", "steps": steps}
    monkeypatch.setattr(publisher, "_publisher_attempt_job", lambda *a: (run, job))
    monkeypatch.setattr(
        publisher, "_alertmanager_repair_reader", lambda *a, **kw: {"/pulls/2513": pr}.__getitem__
    )
    monkeypatch.setattr(publisher, "current", lambda *a: None)
    api = SimpleNamespace(deadline=5000.0)
    if remaining is None:
        with pytest.raises(
            publisher.native.QualificationError, match="compiler_shared_preparation"
        ):
            publisher.live_source(api, phase, 3600)
    else:
        publisher.live_source(api, phase, 3600)
        assert api.deadline == 50 + remaining
        api.deadline = 60.0
        publisher.live_source(api, phase, 3600)
        assert api.deadline == 60.0


@pytest.mark.parametrize(
    "seconds,cleanup,elapsed,error",
    [
        (3601, 60, 10, "compiler_publisher_budget"),
        (3600, 61, 10, "compiler_publisher_budget"),
        (3600, 60, 3600, "qualification_deadline"),
        (3600, 60, -1, "compiler_prepared_clock"),
        (3600, 60, 900, "bounded reader"),
    ],
)
def test_recovery_prepared_clock_not_reset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    seconds: int,
    cleanup: int,
    elapsed: int,
    error: str,
) -> None:
    event, env, pr = recovery_source()
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(event))
    stage = tmp_path / f"caddy-compiler-inputs-{env['GITHUB_SHA']}-19-1"
    stage.mkdir(mode=0o700)
    origin = 100
    clock = SimpleNamespace(
        monotonic=lambda: float(origin + elapsed),
        monotonic_ns=lambda: (origin + elapsed) * 10**9,
    )
    monkeypatch.setattr(publisher, "time", clock)
    monkeypatch.setattr(publisher.native, "time", clock)
    for key, value in {
        **env,
        "GITHUB_EVENT_PATH": str(event_path),
        "GITHUB_RUN_ID": "19",
        "RUNNER_TEMP": str(tmp_path),
        "CADDY_RECOVERY_SOURCE": "c" * 40,
        "CADDY_COMPILER_PUBLICATION_SECONDS": str(seconds),
        "CADDY_COMPILER_CLEANUP_SECONDS": str(cleanup),
        "CADDY_PREPARED_START_NS": str(origin * 10**9),
        "CADDY_PREPARED_DIRECTORY": publisher.directory_id(stage),
    }.items():
        monkeypatch.setenv(key, value)

    def stop(_private: Path, _evidence: Path, deadline: float, *rest: Any) -> None:
        assert deadline == origin + 3600
        raise RuntimeError("bounded reader")

    monkeypatch.setattr(publisher, "_PublicationReader", stop)
    with pytest.raises(RuntimeError, match=f"^{error}$"):
        publisher.main("check")
    monkeypatch.setenv("CADDY_RECOVERY_SOURCE", pr["merge_commit_sha"])
    with pytest.raises(
        publisher.native.QualificationError, match="compiler_recovery_checkout_source"
    ):
        publisher.main("prepare")


@pytest.mark.parametrize(
    "fault,diagnostic",
    [
        (None, "qualified copier received original data"),
        ("source", "full_raw_producer_input_drift"),
        ("recipe", "historical_recipe_drift"),
        ("selection", "historical_selected_manifest"),
        ("rebound", "compiler_recovery_original_data"),
        ("stale-P2", "compiler_replacement_selected_PR"),
        ("wrong-P2-base", "compiler_replacement_selected_PR"),
        ("P2-source", "full_raw_producer_input_drift"),
        ("P2-graph", "synthetic_replacement_graph_drift"),
        ("checkout", "compiler_recovery_checkout"),
        ("missing", "source_change_inventory"),
    ],
)
def test_recovery_copier_uses_original_prometheus_data_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fault: str | None, diagnostic: str
) -> None:
    """Use the real historical materializer and the real producer-input comparison."""
    n = publisher.native
    event, env, pr = recovery_source()
    merge, head = pr["merge_commit_sha"], env["GITHUB_SHA"]
    base, revision, final = (n.OWNER_2508_BASE, "d" * 40, "e" * 40)
    pr["head"]["sha"] = final
    pr["commits"] = 2
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(event))
    for name, value in {
        **env,
        "GITHUB_EVENT_PATH": str(event_path),
        "CADDY_RECOVERY_SOURCE": revision,
    }.items():
        monkeypatch.setenv(name, value)
    root = tmp_path / "checkout"
    work = tmp_path / "private"
    work.mkdir(mode=0o700)

    def synthetic_selection(number: int, ref: str, parent: str, source: str) -> dict[str, Any]:
        p0 = "0" * 40

        def execution(sha: str) -> dict[str, Any]:
            return {
                "executor_head": sha,
                "executor_ref": ref,
                "nomination": {
                    "pr": str(number),
                    "base": parent,
                    "control": "6" * 40,
                    "p0": p0,
                    "source": sha,
                    "source_digest": n.sha(sha.encode()),
                },
            }

        return {
            "schema": n.IMAGE_SCHEMA,
            "phase": "candidate_selected",
            "inputs": {"oras": {"retained": {"source_head": p0, "owner_execution": execution(p0)}}},
            "candidate": {
                "producer": {
                    "pr_number": number,
                    "source_head": source,
                    "source_ref": ref,
                    "owner_execution": execution(source),
                }
            },
        }

    source, p1 = "1" * 40, "2" * 40
    selected = synthetic_selection(2513, n.OWNER_BOOTSTRAP_REF, n.OWNER_BOOTSTRAP_BASE, source)
    replacement = synthetic_selection(2508, n.OWNER_2508_REF, base, p1)
    repair = deepcopy(pr)
    repair.update(number=2508, merge_commit_sha=revision)
    repair["head"].update(sha="7" * 40, ref=publisher._AM_READER_BRANCH)

    def parse(path: Path, *, preparation: bool = False, compiler_artifact: Any = None) -> Any:
        if path == root / n.MANIFEST_PATH:
            assert compiler_artifact in (None, n.CURRENT_GO)
        else:
            assert path == work / "historical-source" / n.MANIFEST_PATH
            assert compiler_artifact == n.PREVIOUS_GO
        return n.one_object(path.read_bytes())

    monkeypatch.setattr(n, "read_image_manifest", parse)
    original = dict.fromkeys(publisher.PROTECTED_PATHS, b"reviewed source")
    original[n.MANIFEST_PATH] = n.canonical_data(selected)
    helper = n.PRODUCER_FILES[0]
    original[helper] = b"raise AssertionError('original data must never execute')\n"
    repaired = {
        **original,
        helper: b"new consumer helper",
        ".github/workflows/build.yml": b"new producer",
        "trivy/ignore-policy.rego": b"new",
        n.MANIFEST_PATH: n.canonical_data(selected if fault == "stale-P2" else replacement),
    }
    for path, raw in repaired.items():
        leaf = root / path
        leaf.parent.mkdir(parents=True, exist_ok=True)
        leaf.write_bytes(raw)
        leaf.chmod(0o644)
    if fault == "checkout":
        (root / helper).write_bytes(original[helper])
    prepared = {**selected, "phase": "source_prepared", "selection": None, "candidate": None}
    introduced = original.copy()
    producing = {**original, n.MANIFEST_PATH: n.canonical_data(prepared)}
    if fault == "source":
        producing[helper] = repaired[helper]
    if fault == "recipe":
        introduced[n.PRODUCER_FILES[2]] = b"substituted recipe"
    if fault == "selection":
        introduced[n.MANIFEST_PATH] += b" "
    if fault == "rebound":
        introduced[helper] = producing[helper] = b"different historical helper"
    if fault == "missing":
        del introduced[helper]
    new_producer = {
        **repaired,
        n.MANIFEST_PATH: n.canonical_data(
            {**replacement, "phase": "source_prepared", "selection": None, "candidate": None}
        ),
    }
    if fault == "P2-source":
        new_producer[helper] = original[helper]
    originals = {
        p1: new_producer,
        n.OWNER_BOOTSTRAP_BASE: producing,
        source: producing,
        merge: introduced,
        head: repaired,
    }
    calls = []

    class API:
        deadline = time.monotonic() + 60

        def _capture(self, argv: list[str], *args: Any, **kwargs: Any) -> bytes:
            assert argv[-2:] == ["rev-parse", "HEAD"]
            return (revision + "\n").encode()

        def source_files(self, sha: str, paths: tuple[str, ...]) -> dict[str, bytes]:
            calls.append(sha)
            return {path: originals[sha][path] for path in paths if path in originals[sha]}

        def json(self, path: str) -> dict[str, Any]:
            assert path == f"/repos/{publisher.REPOSITORY}/pulls/2513"
            return pr

        def pages(self, path: str, key: None, count: int) -> list[dict[str, Any]]:
            assert path.endswith("/pulls/2513/commits") and key is None and count == 2
            return [{"sha": source, "parents": []}, {"sha": final, "parents": [{"sha": source}]}]

    api = API()
    graphs: list[int] = []

    def graph(_api: Any, record: dict[str, Any], manifest: dict[str, Any], sha: str) -> None:
        assert sha == record["head"]["sha"]
        graphs.append(record["number"])
        if record == pr:
            assert manifest == selected
        else:
            assert record == repair and manifest == replacement
            n.require(fault != "P2-graph", "synthetic_replacement_graph_drift")

    monkeypatch.setattr(n, "_owner_selected_graph", graph)
    read = {"/pulls/2508": repair}.__getitem__
    monkeypatch.setattr(
        publisher, "live_source", lambda *_: (read, pr, n.OWNER_BOOTSTRAP_BASE, head)
    )
    monkeypatch.setattr(publisher, "uploaded_compiler", lambda *_: (work / "original.tar", {}))
    comparison_base = "9" * 40 if fault == "wrong-P2-base" else base
    monkeypatch.setattr(
        publisher, "recovery_material", lambda *_: (comparison_base, original, repaired)
    )

    def payload(
        reader: Any, checkout: Path, scratch: Path, *, compiler_artifact: Any
    ) -> dict[str, Any]:
        assert reader is api and scratch == work and compiler_artifact == n.PREVIOUS_GO
        assert checkout == work / "historical-source"
        assert set(
            p.relative_to(checkout).as_posix() for p in checkout.rglob("*") if p.is_file()
        ) == {
            *n.PRODUCER_FILES,
            n.MANIFEST_PATH,
        }
        for name in (*n.PRODUCER_FILES, n.MANIFEST_PATH):
            assert (checkout / name).read_bytes() == original[name]
            assert (checkout / name).stat().st_mode & 0o777 == 0o600
        assert (root / helper).read_bytes() == repaired[helper]
        assert graphs == [2513, 2508]
        assert source in calls and p1 in calls
        raise RuntimeError("qualified copier received original data")

    monkeypatch.setattr(n, "candidate_payload", payload)
    with pytest.raises(RuntimeError, match=f"^{diagnostic}$"):
        publisher.prepare_inputs(api, root, work, tmp_path / "stage", 3600)
    if fault in ("missing", "selection", "checkout", "recipe"):
        assert not (work / "historical-source").exists()
