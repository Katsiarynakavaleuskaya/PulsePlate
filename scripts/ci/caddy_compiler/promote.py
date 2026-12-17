"""Publish the #2508 compiler under the protected CD lock with the original #2513 copier."""

from __future__ import annotations

import os
import re
import shutil
import stat
import sys
import tarfile
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any

from scripts.ci import prometheus_source_image as native
from scripts.ci.caddy_compiler.retained import ZIP_LIMIT, compiler_member
from scripts.ci.check_docker_runtime_dependency_surface import (
    CADDY_CI_FIXED_SOURCES,
    _AM_READER_BRANCH,
    _publisher_account,
    _publisher_attempt_job,
    _publisher_source_files,
    _publisher_time,
    caddy_stable_pages,
    publisher_repair_dispatch,
)
from scripts.ci.fetch_docker_source_artifacts import _alertmanager_repair_reader

PR = native.OWNER_BOOTSTRAP_PR
BRANCH = native.OWNER_BOOTSTRAP_REF.removeprefix("refs/heads/")
PREPARE = "Prepare the verified Caddy compiler publication inputs"
CHECK = "Verify Caddy compiler inputs before publication"
RECOVERY = "caddy-compiler-recovery"
TITLE = "PP/CADDY-COMPILER-RECOVERY/"
STEP = "Promote or verify the retained Caddy compiler"
UPLOAD = "Retain qualified Caddy compiler"
SUBJECT = native.CADDY_COMPILER_SOURCE
DIGEST = SUBJECT.partition("@")[2]
TAG = "caddy-compiler-go1.26.12-alpine3.25-" + DIGEST.removeprefix("sha256:")[:12]
REPOSITORY = native.GHCR_REPOSITORY
Read = Callable[[str], Any]
PROTECTED_PATHS = tuple(
    sorted(
        CADDY_CI_FIXED_SOURCES
        | {
            ".github/workflows/cd.yml",
            ".github/workflows/ci.yml",
            "scripts/ci/caddy_compiler/promote.py",
            "scripts/ci/fetch_docker_source_artifacts.py",
            "frontend/Dockerfile.caddy-spa",
            *native.PRODUCER_FILES,
            native.MANIFEST_PATH,
        }
    )
)


def recovery_binding(event: dict[str, Any], env: Mapping[str, str]) -> tuple[str, int]:
    """Only the protected, owner-triggered CD job can request recovery."""
    inputs = event["inputs"]
    binding = re.fullmatch(
        r"v1:([0-9a-f]{40}):([1-9][0-9]{0,18})", inputs["caddy_compiler_recovery"]
    )
    if binding is None:
        raise native.QualificationError("compiler_recovery_binding")
    allowed = {
        "source_sha",
        "alertmanager_pr",
        *(
            f"alertmanager_{stage}_{field}"
            for stage in ("qualification", "support", "candidate")
            for field in ("run", "artifact", "source")
        ),
    }
    native.require(
        env["GITHUB_EVENT_NAME"] == "workflow_dispatch"
        and env["GITHUB_JOB"] == RECOVERY
        and env["GITHUB_RUN_ATTEMPT"] == "1"
        and env["GITHUB_REF_PROTECTED"] == "true"
        and env["GITHUB_REF"] == "refs/heads/main"
        and event["ref"] in ("main", "refs/heads/main")
        and env["GITHUB_WORKFLOW_REF"] == REPOSITORY + "/.github/workflows/cd.yml@refs/heads/main"
        and env["GITHUB_WORKFLOW_SHA"] == env["GITHUB_SHA"]
        and re.fullmatch(r"[0-9a-f]{40}", env["GITHUB_SHA"]) is not None
        and env["GITHUB_REPOSITORY"] == event["repository"]["full_name"] == REPOSITORY
        and env["GITHUB_REPOSITORY_ID"] == "1043311030"
        and event["repository"]["id"] == 1043311030
        and _publisher_account(event["sender"])
        and env["GITHUB_ACTOR"] == env["GITHUB_TRIGGERING_ACTOR"] == event["sender"]["login"]
        and inputs["postgres_mode"] == inputs["alertmanager_mode"] == "disabled"
        and all(
            key in allowed and inputs[key] == ""
            for key in set(inputs)
            - {"postgres_mode", "alertmanager_mode", "caddy_compiler_recovery"}
        ),
        "compiler_trusted_recovery",
    )
    return binding[1], int(binding[2])


def main_push(event: dict[str, Any], env: Mapping[str, str]) -> str:
    head = env["GITHUB_SHA"]
    native.require(
        env["GITHUB_EVENT_NAME"] == "push"
        and env["GITHUB_REF"] == event["ref"] == "refs/heads/main"
        and env["GITHUB_JOB"] == "build"
        and env["GITHUB_WORKFLOW_REF"] == REPOSITORY + "/.github/workflows/cd.yml@refs/heads/main"
        and env["GITHUB_WORKFLOW_SHA"] == event["after"] == head
        and re.fullmatch(r"[0-9a-f]{40}", head) is not None
        and env["GITHUB_REPOSITORY"] == event["repository"]["full_name"] == REPOSITORY
        and env["GITHUB_REPOSITORY_ID"] == "1043311030"
        and event["repository"]["id"] == 1043311030
        and event["created"] is False
        and event["deleted"] is False
        and event["forced"] is False,
        "compiler_trusted_main_push",
    )
    return head


def main_source(
    event: dict[str, Any], env: Mapping[str, str], pr: dict[str, Any]
) -> tuple[str, str]:
    if env["GITHUB_EVENT_NAME"] == "workflow_dispatch":
        merge, _ = recovery_binding(event, env)
        native.require(merge == pr["merge_commit_sha"], "compiler_recovery_squash")
        head = env["GITHUB_SHA"]
    else:
        head = main_push(event, env)
    native.require(
        pr["number"] == PR
        and pr["state"] == "closed"
        and pr["merged"] is True
        and pr["head"]["ref"] == BRANCH
        and pr["base"]["ref"] == "main"
        and all(
            pr[side]["repo"]["id"] == 1043311030 and pr[side]["repo"]["full_name"] == REPOSITORY
            for side in ("head", "base")
        )
        and re.fullmatch(r"[0-9a-f]{40}", pr["merge_commit_sha"]) is not None,
        "compiler_merged_source_PR",
    )
    return head, pr["merge_commit_sha"]


def remaining(api: native.GitHubRead, limit: float) -> float:
    native.check_deadline(api.deadline)
    return min(limit, float(api.deadline) - time.monotonic())


def original_compiler(
    api: native.GitHubRead, read: Read, pr: dict[str, Any], before: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    grant = publisher_repair_dispatch(read, pr, historical=True)
    if (
        grant is None
        or grant["base"] != before
        or grant["pr"] != str(PR)
        or grant["producer_head"] != grant["callers"]
    ):
        raise native.QualificationError("compiler_original_candidate_required")
    # M identifies the historical writer and copier. Only the separately merged
    # repair's designated W can supply the replacement compiler archive.
    revision = os.environ.get("CADDY_RECOVERY_SOURCE", "")
    native.require(
        os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
        and revision != pr["merge_commit_sha"],
        "compiler_recovery_checkout_source",
    )
    repair = recovery_repair(read, revision)
    grant = replacement_grant(read, repair)
    run_id, source = int(grant["producer_run"]), grant["producer_head"]
    run, job = _publisher_attempt_job(
        read, run_id, 1, source, "frontend-ci.yml", "caddy-contract", "workflow_dispatch"
    )
    if job is None:
        raise native.QualificationError("compiler_original_job_missing")
    latest = read(f"/actions/runs/{run_id}")
    native.require(
        type(latest["run_attempt"]) is int
        and latest["run_attempt"] == 1
        and latest["id"] == run_id
        and latest["head_sha"] == source
        and latest["status"] == "completed"
        and latest["conclusion"] == run["conclusion"],
        "compiler_original_attempt_only",
    )
    native.require(
        run["status"] == job["status"] == "completed"
        and run["conclusion"] == job["conclusion"] == "success"
        and run["head_branch"] == job["head_branch"] == _AM_READER_BRANCH
        and str(job["id"]) == grant["job"]
        and _publisher_time(grant["started"]) <= _publisher_time(job["started_at"])
        and _publisher_time(job["completed_at"]) == _publisher_time(grant["created"])
        and _publisher_time(job["completed_at"]) < _publisher_time(grant["expires"])
        and _publisher_account(run["actor"])
        and _publisher_account(run["triggering_actor"])
        and _publisher_time(job["completed_at"]) < _publisher_time(repair["merged_at"]),
        "compiler_original_candidate_job",
    )
    required_steps = ("Qualify Caddy compiler and two independent root derivations", UPLOAD)
    completed = []
    for name in required_steps:
        matches = [step for step in job["steps"] if step["name"] == name]
        native.require(
            len(matches) == 1
            and matches[0]["status"] == "completed"
            and matches[0]["conclusion"] == "success",
            "compiler_original_qualification_or_upload",
        )
        completed.append(matches[0])
    qualification, upload = completed
    native.require(
        type(qualification["number"]) is int
        and type(upload["number"]) is int
        and 0 < qualification["number"] < upload["number"]
        and _publisher_time(job["started_at"])
        <= _publisher_time(qualification["started_at"])
        <= _publisher_time(qualification["completed_at"])
        <= _publisher_time(upload["started_at"])
        <= _publisher_time(upload["completed_at"])
        <= _publisher_time(job["completed_at"]),
        "compiler_upload_before_qualification",
    )
    name = f"caddy-compiler-{run_id}-1"

    rows = caddy_stable_pages(
        read,
        f"/actions/runs/{run_id}/artifacts",
        "artifacts",
        partial(remaining, api),
    )
    matches = [r for r in rows if r["name"] == name]
    native.require(len(matches) == 1, "compiler_unique_original_artifact")
    artifact = read(f"/actions/artifacts/{matches[0]['id']}")
    native.exact_data(artifact, matches[0])
    wr = artifact["workflow_run"]
    native.require(
        type(artifact["id"]) is int
        and artifact["id"] > 0
        and type(artifact["digest"]) is str
        and re.fullmatch(r"sha256:[0-9a-f]{64}", artifact["digest"]) is not None
        and artifact["expired"] is False
        and _publisher_time(artifact["expires_at"]) > datetime.now(timezone.utc)
        and type(artifact["size_in_bytes"]) is int
        and 0 < artifact["size_in_bytes"] <= ZIP_LIMIT
        and wr["id"] == run_id
        and wr["head_sha"] == source
        and wr["head_branch"] == _AM_READER_BRANCH
        and wr["repository_id"] == wr["head_repository_id"] == 1043311030
        and _publisher_time(upload["started_at"])
        <= _publisher_time(artifact["created_at"])
        <= _publisher_time(upload["completed_at"]),
        "compiler_native_artifact_binding",
    )
    return artifact, {
        "run": run_id,
        "job": job["id"],
        "source": source,
        "artifact": artifact["id"],
        "zip": artifact["digest"],
    }


def uploaded_compiler(
    api: native.GitHubRead, read: Read, pr: dict[str, Any], before: str, work: Path
) -> tuple[Path, dict[str, Any]]:
    artifact, receipt = original_compiler(api, read, pr, before)
    raw = api.raw(f"/repos/{REPOSITORY}/actions/artifacts/{artifact['id']}/zip", maximum=ZIP_LIMIT)
    tar = compiler_member(raw, artifact)
    path = work / "compiler.oci.tar"
    with path.open("xb") as stream:
        stream.write(tar)
    return path, receipt


def recovery_repair(read: Read, revision: str) -> dict[str, Any]:
    """Authenticate the repair squash independently of the historical #2513 source."""
    repair = read("/pulls/2508")
    native.require(
        type(repair["number"]) is int
        and repair["number"] == 2508
        and repair["state"] == "closed"
        and repair["merged"] is True
        and repair["base"]["ref"] == "main"
        and repair["head"]["ref"] == _AM_READER_BRANCH
        and all(
            type(repair[side]["repo"]["id"]) is int
            and repair[side]["repo"]["id"] == 1043311030
            and repair[side]["repo"]["full_name"] == REPOSITORY
            for side in ("base", "head")
        )
        and re.fullmatch(r"[0-9a-f]{40}", revision) is not None
        and repair["merge_commit_sha"] == revision,
        "compiler_recovery_repair_PR",
    )
    return dict(repair)


def replacement_grant(read: Read, repair: dict[str, Any]) -> dict[str, str]:
    """Use only the successful original build on W with both pre-merge reads."""
    grant = publisher_repair_dispatch(read, repair, historical=True)
    if (
        grant is None
        or grant["pr"] != "2508"
        or grant["action"] != "candidate-D"
        or grant["producer_run"] != grant["run"]
        or grant["producer_head"] != grant["callers"]
    ):
        raise native.QualificationError("compiler_recovery_repair_grant")
    return dict(grant)


def recovery_material(
    api: native.GitHubRead, read: Read, merge: str, revision: str, head: str
) -> tuple[str, dict[str, bytes], dict[str, bytes]]:
    """Authenticate M→B, the reviewed repair squash R, and R→H without executing H."""
    repair = recovery_repair(read, revision)
    base = replacement_grant(read, repair)["base"]
    native.require_native_ancestor(api, merge, base)
    native.require_native_ancestor(api, revision, head)
    original: dict[str, bytes] = _publisher_source_files(read, merge, PROTECTED_PATHS)
    repaired: dict[str, bytes] = _publisher_source_files(read, revision, PROTECTED_PATHS)
    native.require(
        original == _publisher_source_files(read, base, PROTECTED_PATHS)
        and repaired == _publisher_source_files(read, head, PROTECTED_PATHS),
        "compiler_recovery_protected_drift",
    )
    # The independent publisher grant authenticates the reviewed B/K/W bytes.
    # This generation also requires the exact compiler and P2 transition paths.
    changed = {name for name in PROTECTED_PATHS if original[name] != repaired[name]}
    native.require(
        changed
        == {
            ".github/workflows/cd.yml",
            ".github/workflows/ci.yml",
            ".github/workflows/frontend-ci.yml",
            ".github/workflows/build.yml",
            "frontend/Dockerfile.caddy-spa",
            "scripts/ci/caddy_compiler/Dockerfile",
            "scripts/ci/caddy_compiler/payload.pinned",
            "scripts/ci/caddy_compiler/produce.sh",
            "scripts/ci/caddy_compiler/repair.sh",
            native.MANIFEST_PATH,
            "scripts/ci/check_docker_runtime_dependency_surface.py",
            "scripts/ci/caddy_compiler/promote.py",
            "scripts/ci/fetch_docker_source_artifacts.py",
            "scripts/ci/prometheus_source_image.py",
            "trivy/ignore-policy.rego",
        },
        "compiler_recovery_repair_inventory",
    )
    return base, original, repaired


def verify_replacement_selection(
    api: native.GitHubRead, read: Read, root: Path, revision: str, base: str
) -> None:
    """Prove the new P2 independently. Its tool cannot replace the historical copier."""
    repair = recovery_repair(read, revision)
    selected = native.read_image_manifest(root / native.MANIFEST_PATH)
    producer = selected["candidate"]["producer"]
    execution = native._owner_execution(producer, "pair")
    native.require(
        producer["pr_number"] == 2508
        and producer["source_ref"] == "refs/heads/" + _AM_READER_BRANCH
        and execution is not None
        and execution["nomination"]["base"] == base,
        "compiler_replacement_selected_PR",
    )
    native._owner_selected_graph(api, repair, selected, repair["head"]["sha"])
    native.authenticate_producer_inputs(api, root, producer["source_head"])


def recovery_selection(
    api: native.GitHubRead,
    root: Path,
    pr: dict[str, Any],
    head: str,
    selected: dict[str, Any],
    work: Path,
    read: Read | None = None,
) -> Path:
    """Use M as producer data only while executing the authenticated recovery checkout."""
    merge, final = pr["merge_commit_sha"], pr["head"]["sha"]
    revision = os.environ.get("CADDY_RECOVERY_SOURCE", merge)
    git = shutil.which("git")
    if git is None:
        raise native.QualificationError("compiler_native_git")
    native.require(
        api._capture(
            [git, "--no-replace-objects", "-C", str(root), "rev-parse", "HEAD"],
            128,
            environment={"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1"},
        )
        == (revision + "\n").encode(),
        "compiler_actual_main_checkout",
    )
    if read is None:
        read = _alertmanager_repair_reader(api, reuse_git_objects=True)
    base = merge
    if revision == merge:
        # The original workflow checked out M. Never retry this case on a failed repair.
        native.require_native_ancestor(api, merge, head)
        material = _publisher_source_files(read, merge, PROTECTED_PATHS)
        native.require(
            material == _publisher_source_files(read, head, PROTECTED_PATHS),
            "compiler_recovery_protected_drift",
        )
        original = material
    else:
        base, original, material = recovery_material(api, read, merge, revision, head)
    for name, data in material.items():
        path = root / name
        native.real_directory(path.parent)
        native.require(
            stat.S_IMODE(path.lstat().st_mode) == 0o644
            and native.file_hash(path, api.deadline, maximum_bytes=1024**2) == native.sha(data),
            "compiler_recovery_checkout",
        )
    producers = (*native.PRODUCER_FILES, native.MANIFEST_PATH)
    merged = {name: original[name] for name in producers}
    native.authenticate_material_files(
        root, {name: material[name] for name in producers}, api.deadline
    )
    previous = api.source_files(native.OWNER_BOOTSTRAP_BASE, producers)
    native.require(
        native.classify_source_change(previous, merged) == "manifest_changed",
        "compiler_recovery_original_selection",
    )
    producer = selected["candidate"]["producer"]
    authenticated = native.authenticate_pr_source(
        api, PR, producer["source_head"], final, producer["source_ref"]
    )
    native.require(
        authenticated["state"] == "closed"
        and authenticated["merged"] is True
        and authenticated["merge_commit_sha"] == merge,
        "compiler_recovery_original_PR",
    )
    native._owner_selected_graph(api, authenticated, selected, final)
    if revision == merge:
        native.authenticate_producer_inputs(
            api, root, producer["source_head"], compiler_artifact=native.PREVIOUS_GO
        )
        return root
    verify_replacement_selection(api, read, root, revision, base)
    # R has its own P2. Authenticate the original M data independently against
    # both native Git views and the original P1, never executing historical code.
    observed = api.source_files(merge, producers)
    native.classify_source_change(merged, observed, historical=True)
    native.require(merged == observed, "compiler_recovery_original_data")
    native.exact_data(native.one_object(merged[native.MANIFEST_PATH]), selected)
    data_root = work / "historical-source"
    native.fresh_directory(data_root)
    for name, raw in merged.items():
        leaf = data_root / name
        leaf.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        native.real_directory(leaf.parent)
        with leaf.open("xb") as stream:
            stream.write(raw)
        leaf.chmod(0o600)
        native.require(
            stat.S_IMODE(leaf.lstat().st_mode) == 0o600
            and native.file_hash(leaf, api.deadline, maximum_bytes=1024**2) == native.sha(raw),
            "compiler_recovery_original_data",
        )
    native.exact_data(
        native.read_image_manifest(
            data_root / native.MANIFEST_PATH, compiler_artifact=native.PREVIOUS_GO
        ),
        selected,
    )
    native.authenticate_producer_inputs(
        api, data_root, producer["source_head"], compiler_artifact=native.PREVIOUS_GO
    )
    return data_root


def copier_coordinates(
    api: native.GitHubRead, root: Path, pr: dict[str, Any], head: str, read: Read, work: Path
) -> tuple[dict[str, Any], dict[str, Any], Path]:
    """Bind the selected P2 and its tool to the actual merged checkout."""
    event = native.one_object(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    actual, merge = main_source(event, os.environ, pr)
    recovery = os.environ["GITHUB_EVENT_NAME"] == "workflow_dispatch"
    native.require(actual == head and (recovery or head == merge), "compiler_copier_merged_source")
    name = native.MANIFEST_PATH
    selected = (
        native.one_object(api.source_files(merge, (name,))[name])
        if recovery
        else native.read_image_manifest(root / name, compiler_artifact=native.PREVIOUS_GO)
    )
    candidate = selected["candidate"]
    producer = candidate["producer"]
    tool = selected["inputs"]["oras"]["retained"]
    native.require(
        producer["pr_number"] == PR and producer["source_ref"] == native.OWNER_BOOTSTRAP_REF,
        "compiler_copier_selected_PR",
    )
    if not isinstance(tool, dict):
        raise native.QualificationError("compiler_missing_selected_copier")
    pair_execution = native._owner_execution(producer, "pair")
    tool_execution = native._owner_execution(tool, "tool")
    native.require(
        pair_execution is not None
        and tool_execution is not None
        and pair_execution["nomination"]["pr"] == tool_execution["nomination"]["pr"] == str(PR)
        and pair_execution["nomination"]["base"]
        == tool_execution["nomination"]["base"]
        == (native.OWNER_BOOTSTRAP_BASE if recovery else event["before"]),
        "compiler_copier_owner_generation",
    )
    if recovery:
        data_root = recovery_selection(api, root, pr, head, selected, work, read)
    else:
        data_root = root
        native.exact_data(
            native.event_admission(api, root, event, "push", head),
            {
                "mode": "new_main_selection",
                "head": head,
                "publisher_head": head,
                "final_PR_head": pr["head"]["sha"],
            },
        )
    original = api.source_files(merge, (name,))[name]
    native.require(
        native.file_hash(data_root / name, api.deadline, maximum_bytes=1024**2)
        == native.sha(original),
        "compiler_merged_manifest_bytes",
    )
    native.exact_data(native.one_object(original), selected)
    return candidate, tool, data_root


def qualified_copier(
    api: native.GitHubRead, root: Path, work: Path, coordinates: dict[str, Any]
) -> Path:
    # The candidate checks the original B outputs and downloads and verifies its retained T.
    payload = native.candidate_payload(api, root, work, compiler_artifact=native.PREVIOUS_GO)
    native.exact_data(payload["tool_record"]["coordinates"], coordinates)
    tool = payload["tool"]
    if not isinstance(tool, Path) or not verified_copier(api, tool, coordinates):
        raise native.QualificationError("compiler_copier_digest")
    return tool


def verified_copier(api: native.GitHubRead, tool: Path, coordinates: dict[str, Any]) -> bool:
    info = tool.lstat()
    return (
        stat.S_IMODE(info.st_mode) == 0o755
        and info.st_size == coordinates["binary_bytes"]
        and native.file_hash(tool, api.deadline) == coordinates["binary_sha256"]
    )


def verify_copier_predecessors(
    api: native.GitHubRead, read: Read, candidate: dict[str, Any], tool: dict[str, Any]
) -> list[dict[str, Any]]:
    """Reread the attempt-one run, job and unexpired artifact for each selected native predecessor."""
    producer, artifact = candidate["producer"], candidate["artifact"]
    records = []
    for purpose, coordinates, artifact_id, artifact_name, digest in (
        ("pair", producer, artifact["id"], artifact["name"], artifact["digest"]),
        ("tool", tool, tool["artifact_id"], tool["artifact_name"], tool["artifact_digest"]),
    ):
        run, job = _publisher_attempt_job(
            read,
            coordinates["run_id"],
            1,
            coordinates["source_head"],
            "build.yml",
            native.OWNER_PRODUCER_STAGES[purpose][1],
            "workflow_dispatch",
        )
        native._verified_owner_original(run, coordinates, purpose)
        if job is None:
            raise native.QualificationError("compiler_current_copier_qualification")
        native.require(
            job["status"] == "completed"
            and job["conclusion"] == "success"
            and job["head_branch"] == BRANCH,
            "compiler_current_copier_qualification",
        )
        if purpose == "pair":
            native.exact_data([job["id"]], producer["job_ids"])
        meta = native._read_artifact_metadata(
            api,
            artifact_id,
            expected_run=coordinates["run_id"],
            expected_head=coordinates["source_head"],
        )
        native.require(
            meta["name"] == artifact_name
            and meta["digest"] == digest
            and meta["workflow_run"]["head_branch"] == BRANCH,
            "compiler_current_copier_artifact",
        )
        if purpose == "pair":
            native.require(
                meta["expires_at"] == artifact["expires_at"]
                and meta["size_in_bytes"] == artifact["size"],
                "compiler_current_copier_artifact",
            )
        records.append(meta)
    return records


def verify_qualification(
    api: native.GitHubRead, read: Read, stage: Path, candidate: dict[str, Any]
) -> dict[str, Any]:
    """Revalidate the exact Q artifact consumed by the selected, digest-bound pair B."""
    report = stage / "pair.json"
    native.require(
        native.file_hash(report, api.deadline, maximum_bytes=16 * 1024**2)
        == candidate["outputs"]["pair_report_sha256"],
        "compiler_pair_report",
    )
    pair = native.one_object(report.read_bytes())
    producer = candidate["producer"]
    source = producer["source_head"]
    job_name = native.P062_JOB_NAMES["qualification"]
    original = [
        row
        for row in pair["admission"]["actual_prior_invocations"]
        if row["head"] == source and row["job"] == job_name
    ]
    native.require(len(original) == 1, "compiler_original_Q")
    run_id = original[0]["run_id"]
    run, job = _publisher_attempt_job(
        read, run_id, 1, source, "build.yml", job_name, "workflow_dispatch"
    )
    native._verified_owner_original(run, producer, "qualification")
    native.require(
        job is not None
        and job["id"] == original[0]["job_id"]
        and job["head_branch"] == BRANCH
        and job["status"] == "completed"
        and job["conclusion"] == "success",
        "compiler_original_Q_job",
    )
    artifacts = caddy_stable_pages(
        read, f"/actions/runs/{run_id}/artifacts", "artifacts", partial(remaining, api)
    )
    name = f"prometheus-source-qualification-{run_id}-1"
    matches = [r for r in artifacts if r["name"] == name]
    native.require(len(matches) == 1, "compiler_original_Q_artifact")
    meta: dict[str, Any] = native._read_artifact_metadata(
        api, matches[0]["id"], expected_run=run_id, expected_head=source
    )
    native.exact_data(matches[0], meta)
    native.require(
        meta["digest"] == "sha256:" + pair["qualification_input_zip_sha256"]
        and meta["workflow_run"]["head_branch"] == BRANCH,
        "compiler_original_Q_digest",
    )
    return meta


def check_pullback(layout: Path) -> list[str]:
    index_path = layout / "index.json"
    native.file_hash(index_path, maximum_bytes=65536)
    index = native.one_object(index_path.read_bytes())
    native.require(
        len(index["manifests"]) == 1
        and index["manifests"][0]["digest"] == DIGEST
        and index["manifests"][0]["mediaType"] == native.OCI_MANIFEST
        and type(index["manifests"][0]["size"]) is int
        and 0 < index["manifests"][0]["size"] <= 65536,
        "compiler_pullback_root",
    )
    manifest = native._blob(layout, {"digest": DIGEST, "size": index["manifests"][0]["size"]})
    native.caddy_compiler_manifest(manifest)
    graph = native.one_object(manifest)
    descriptors = [graph["config"], *graph["layers"]]
    native.require(
        len(descriptors) == 1 + native.CADDY_RETAINED_LAYER_COUNT, "compiler_pullback_config_layers"
    )
    for item in descriptors:
        native._blob(layout, item)
    return [item["digest"] for item in descriptors]


def first_compiler_push(root: Path, event: dict[str, Any], evidence: Path, deadline: float) -> bool:
    """Only the Git transition introducing this publisher can initiate publication."""
    head = main_push(event, os.environ)
    before = event["before"]
    if not isinstance(before, str) or re.fullmatch(r"[0-9a-f]{40}", before) is None:
        raise native.QualificationError("compiler_main_parent")
    git = shutil.which("git")
    if git is None:
        raise native.QualificationError("compiler_native_git")
    process = native.Native(evidence, deadline, 10)
    env = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    argv = [
        git,
        "--no-replace-objects",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "core.hooksPath=" + os.devnull,
    ]

    def query(label: str, *args: str) -> bytes:
        raw = process.run(
            [*argv, *args], label, env, cwd=root, maximum_seconds=15, output_bound=4096
        )
        if not isinstance(raw, bytes):
            raise native.QualificationError("compiler_native_git_bytes")
        return raw

    native.require(
        query("compiler-checkout", "rev-parse", "HEAD") == (head + "\n").encode(),
        "compiler_actual_main_checkout",
    )
    name = "scripts/ci/caddy_compiler/promote.py"
    regular = rb"100644 blob [0-9a-f]{40}\t" + re.escape(name.encode()) + rb"\x00"
    old = query("compiler-before", "ls-tree", "-z", before, "--", name)
    new = query("compiler-after", "ls-tree", "-z", head, "--", name)
    native.require(
        re.fullmatch(regular, new) is not None
        and (not old or re.fullmatch(regular, old) is not None),
        "compiler_main_publisher_tree_entry",
    )
    if old:
        return False
    native.require(
        query("compiler-squash-parent", "rev-list", "--parents", "-n", "1", head)
        == f"{head} {before}\n".encode(),
        "compiler_main_squash_parent",
    )
    native.require(
        stat.S_ISREG((root / name).lstat().st_mode)
        and query("compiler-checkout-blob", "hash-object", "--no-filters", name)
        == new.split(b" ")[2].partition(b"\t")[0] + b"\n",
        "compiler_main_worktree_publisher",
    )
    return True


def verify_ordinary_compiler(root: Path, evidence: Path, deadline: float, head: str) -> None:
    """Ensure the immutable incumbent manifest is available before ordinary staging."""
    recipe_name = "frontend/Dockerfile.caddy-spa"
    limit = 128 * 1024
    git = shutil.which("git")
    if git is None:
        raise native.QualificationError("compiler_native_git")
    process = native.Native(evidence, deadline, 10)
    git_env = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    entry = process.run(
        [git, "--no-replace-objects", "ls-tree", "-z", head, "--", recipe_name],
        "ordinary-recipe-tree",
        git_env,
        cwd=root,
        maximum_seconds=15,
        output_bound=4096,
    )
    native.require(
        re.fullmatch(
            rb"100644 blob [0-9a-f]{40}\t" + re.escape(recipe_name.encode()) + rb"\x00", entry
        )
        is not None,
        "compiler_ordinary_recipe_entry",
    )
    recipe = process.run(
        [git, "--no-replace-objects", "cat-file", "blob", f"{head}:{recipe_name}"],
        "ordinary-recipe-blob",
        git_env,
        cwd=root,
        maximum_seconds=15,
        output_bound=limit,
    )
    native.require(
        native.sha(recipe) == native.file_hash(root / recipe_name, deadline, maximum_bytes=limit),
        "compiler_ordinary_recipe_checkout",
    )
    pinned = re.findall(rb"(?m)^FROM ([^ \t]+) AS caddy-build[ \t]*$", recipe)
    native.require(
        len(pinned) == 1 and re.fullmatch(rb"[^@]+@sha256:[0-9a-f]{64}", pinned[0]) is not None,
        "compiler_ordinary_recipe_pin",
    )
    if pinned[0] != SUBJECT.encode():
        return
    docker = shutil.which("docker")
    if docker is None:
        raise native.QualificationError("compiler_native_tools")
    home = str(Path.home())
    config = Path(os.environ.get("DOCKER_CONFIG") or os.path.join(home, ".docker"))
    native.require(
        config.is_absolute() and (config / "config.json").is_file(),
        "compiler_ordinary_docker_login",
    )
    docker_env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "HOME": home,
        "DOCKER_CONFIG": str(config),
    }
    try:
        raw = process.run(
            [docker, "buildx", "imagetools", "inspect", "--raw", SUBJECT],
            "ordinary-compiler-manifest",
            docker_env,
            cwd=root,
            maximum_seconds=30,
            output_bound=65536,
        )
        native.caddy_compiler_manifest(raw)
    except native.QualificationError as error:
        raise native.QualificationError(
            "compiler_ordinary_incumbent_manifest_unverified"
        ) from error


def require_skipped(run: dict[str, Any], job: dict[str, Any]) -> None:
    """A missing job, cancellation or ambiguous start never establishes nonexecution."""
    native.require(
        run["status"] == job["status"] == "completed"
        and run["head_branch"] == job["head_branch"] == "main",
        "compiler_prior_publication_not_proven_skipped",
    )
    if job["conclusion"] == "skipped" and job["steps"] == []:
        return
    checks = [s for s in job["steps"] if s["name"] == CHECK]
    # A successful check can mean the digest was once present and has since vanished.
    native.require(
        not checks
        or (
            len(checks) == 1
            and checks[0]["status"] == "completed"
            and checks[0]["conclusion"] in ("skipped", "failure", "cancelled", "timed_out")
        ),
        "compiler_prior_subject_may_have_existed",
    )
    steps = [s for s in job["steps"] if s["name"] == STEP]
    native.require(
        len(steps) == 1
        and steps[0]["status"] == "completed"
        and steps[0]["conclusion"] == "skipped",
        "compiler_prior_publication_not_proven_skipped",
    )
    started, finished = steps[0]["started_at"], steps[0]["completed_at"]
    native.require(
        (started is None and finished is None)
        or (
            isinstance(started, str)
            and isinstance(finished, str)
            and _publisher_time(started) == _publisher_time(finished)
        ),
        "compiler_prior_publication_may_have_started",
    )


def require_unspent_attempts(
    api: native.GitHubRead,
    read: Read,
    pr: dict[str, Any],
    head: str,
    *,
    read_only: bool = False,
) -> None:
    """Observe all CD events since M, including dispatches at earlier main tips."""
    merge = pr["merge_commit_sha"]
    event = native.one_object(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    live = int(os.environ["GITHUB_RUN_ID"])
    attempt = int(os.environ["GITHUB_RUN_ATTEMPT"])
    recovery = os.environ["GITHUB_EVENT_NAME"] == "workflow_dispatch"
    original = recovery_binding(event, os.environ)[1] if recovery else live
    cutoff = _publisher_time(pr["merged_at"])
    stamp = cutoff.strftime("%Y-%m-%dT%H:%M:%SZ").replace(":", "%3A")
    path = "/actions/workflows/cd.yml/runs?created=%3E%3D" + stamp
    workflow = read("/actions/workflows/cd.yml")

    def observe() -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = caddy_stable_pages(
            read, path, "workflow_runs", partial(remaining, api)
        )
        native.require(0 < len(rows) < 1000, "compiler_complete_CD_history")
        for row in rows:
            native.require(
                all(
                    type(row[key]) is int and row[key] > 0
                    for key in ("run_number", "run_attempt", "workflow_id")
                )
                and row["workflow_id"] == workflow["id"]
                and row["path"] == workflow["path"] == ".github/workflows/cd.yml"
                and row["repository"]["id"] == 1043311030
                and isinstance(row["event"], str)
                and row["event"]
                and isinstance(row["head_branch"], str)
                and re.fullmatch(r"[0-9a-f]{40}", row["head_sha"]) is not None
                and _publisher_time(row["created_at"]) >= cutoff,
                "compiler_CD_history_identity",
            )
        introductions = [
            r
            for r in rows
            if r["event"] == "push" and r["head_branch"] == "main" and r["head_sha"] == merge
        ]
        native.require(
            len(introductions) == 1 and introductions[0]["id"] == original,
            "compiler_unique_original_push",
        )
        numbers = sorted(r["run_number"] for r in rows)
        native.require(
            numbers == list(range(numbers[0], numbers[0] + len(numbers))),
            "compiler_incomplete_CD_history",
        )
        current_runs = [r for r in rows if r["id"] == live]
        native.require(
            len(current_runs) == 1
            and current_runs[0]["head_sha"] == head
            and current_runs[0]["head_branch"] == "main"
            and current_runs[0]["event"] == os.environ["GITHUB_EVENT_NAME"]
            and current_runs[0]["run_attempt"] == attempt
            and current_runs[0]["status"] == "in_progress"
            and current_runs[0]["conclusion"] is None
            and (not recovery or current_runs[0]["run_number"] > introductions[0]["run_number"]),
            "compiler_live_CD_history",
        )
        return rows

    rows = observe()
    evidence = []
    for row in rows:
        run_id = row["id"]
        if run_id != original and not (
            row["event"] == "workflow_dispatch" and row["head_branch"] == "main"
        ):
            continue
        native.require(
            row["head_repository"]["id"] == 1043311030 and row["run_attempt"] <= 100,
            "compiler_native_attempt_bound",
        )
        if read_only and run_id != original:
            continue
        job_name = "build" if run_id == original else RECOVERY
        for number in range(1, row["run_attempt"] + 1):
            if run_id == live and number == attempt:
                continue
            args = (run_id, number, row["head_sha"], "cd.yml", job_name, row["event"])
            run, job = _publisher_attempt_job(read, *args, workflow_record=workflow)
            if job is None:
                raise native.QualificationError("compiler_prior_job_unknown")
            native.require(
                run["head_branch"] == job["head_branch"] == "main"
                and run["status"] == job["status"] == "completed"
                and run["run_number"] == row["run_number"]
                and run["created_at"] == row["created_at"]
                and (
                    number != row["run_attempt"]
                    or (run["status"], run["conclusion"]) == (row["status"], row["conclusion"])
                ),
                "compiler_prior_CD_identity",
            )
            if not read_only:
                require_skipped(run, job)
                if run_id != original and job["steps"] and row["head_sha"] != merge:
                    caller = (".github/workflows/cd.yml",)
                    previous = _publisher_source_files(read, row["head_sha"], caller)
                    if previous != _publisher_source_files(read, merge, caller):
                        # A later caller must be the same reviewed CD workflow in
                        # the checked repair lineage. The original push stays at M.
                        revision = os.environ.get("CADDY_RECOVERY_SOURCE", merge)
                        native.require(
                            recovery
                            and revision != merge
                            and previous == _publisher_source_files(read, revision, caller),
                            "compiler_prior_recovery_caller_drift",
                        )
                        recovery_repair(read, revision)
                        native.require_native_ancestor(api, revision, row["head_sha"])
                        native.require_native_ancestor(api, row["head_sha"], head)
            evidence.append((args, run, job))
    for args, run, job in evidence:
        observed, step_job = _publisher_attempt_job(read, *args, workflow_record=workflow)
        native.exact_data([observed, step_job], [run, job])
    native.exact_data(rows, observe())


def live_source(
    api: native.GitHubRead, phase: str, seconds: int
) -> tuple[Read, dict[str, Any], str, str]:
    event = native.one_object(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    read = _alertmanager_repair_reader(api, reuse_git_objects=True)
    pr = read(f"/pulls/{PR}")
    head, merge = main_source(event, os.environ, pr)
    recovery = os.environ["GITHUB_EVENT_NAME"] == "workflow_dispatch"
    native.require(recovery or head == merge, "compiler_exact_merged_push")
    current(read, head)
    run, job = _publisher_attempt_job(
        read,
        int(os.environ["GITHUB_RUN_ID"]),
        int(os.environ["GITHUB_RUN_ATTEMPT"]),
        head,
        "cd.yml",
        RECOVERY if recovery else "build",
        os.environ["GITHUB_EVENT_NAME"],
    )
    if job is None:
        raise native.QualificationError("compiler_live_CD_job")
    native.require(
        run["status"] == job["status"] == "in_progress"
        and run["head_branch"] == job["head_branch"] == "main",
        "compiler_live_CD_job",
    )
    if recovery:
        native.require(
            run["display_title"] == TITLE + event["inputs"]["caddy_compiler_recovery"]
            and _publisher_account(run["actor"])
            and _publisher_account(run["triggering_actor"]),
            "compiler_live_recovery_owner",
        )
    steps = job["steps"]
    prep = [step for step in steps if step["name"] == PREPARE]
    native.require(len(prep) == 1, "compiler_unique_preparation")
    if phase == "prepare":
        native.require(prep[0]["status"] == "in_progress", "compiler_live_preparation")
    else:
        checks = [step for step in steps if step["name"] == CHECK]
        native.require(len(checks) == 1, "compiler_unique_check")
        sequence = [prep[0], checks[0]]
        if phase == "publish":
            writers = [step for step in steps if step["name"] == STEP]
            native.require(len(writers) == 1, "compiler_successful_prior_preparation")
            sequence.append(writers[0])
        native.require(
            sequence[-1]["status"] == "in_progress"
            and all(
                prior["status"] == "completed"
                and prior["conclusion"] == "success"
                and type(prior["number"]) is int
                and type(later["number"]) is int
                and 0 < prior["number"] < later["number"]
                and _publisher_time(prior["started_at"])
                <= _publisher_time(prior["completed_at"])
                <= _publisher_time(later["started_at"])
                for prior, later in zip(sequence[:-1], sequence[1:], strict=True)
            ),
            "compiler_successful_prior_preparation",
        )
    elapsed = (datetime.now(timezone.utc) - _publisher_time(prep[0]["started_at"])).total_seconds()
    native.require(0 <= elapsed < seconds, "compiler_shared_preparation_deadline")
    api.deadline = min(api.deadline, time.monotonic() + seconds - elapsed)
    return read, pr, native.OWNER_BOOTSTRAP_BASE if recovery else event["before"], head


def current(read: Read, head: str) -> None:
    ref = read("/git/ref/heads/main")
    native.require(ref["ref"] == "refs/heads/main", "compiler_current_main_ref")
    native.exact_data(
        ref["object"],
        {
            "sha": head,
            "type": "commit",
            "url": f"https://api.github.com/repos/{REPOSITORY}/git/commits/{head}",
        },
    )


def prepare_inputs(
    api: native.GitHubRead, root: Path, scratch: Path, stage: Path, seconds: int
) -> None:
    read, pr, before, head = live_source(api, "prepare", seconds)
    archive, receipt = uploaded_compiler(api, read, pr, before, scratch)
    candidate, coordinates, data_root = copier_coordinates(api, root, pr, head, read, scratch)
    tool = qualified_copier(api, data_root, scratch, coordinates)
    (scratch / "candidate" / "pair.json").rename(stage / "pair.json")
    verify_qualification(api, read, stage, candidate)
    verify_copier_predecessors(api, read, candidate, coordinates)
    shell = shutil.which("bash")
    if shell is None:
        raise native.QualificationError("compiler_native_tools")
    docker_config = scratch / "empty-docker-config"
    native.fresh_directory(docker_config)
    clean = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(scratch),
        "DOCKER_CONFIG": str(docker_config),
        "LANG": "C.UTF-8",
    }
    prepared = scratch / "retained"
    api._capture(
        [
            shell,
            str(root / "scripts/ci/caddy_compiler/produce.sh"),
            "materialize",
            str(prepared),
            str(archive),
        ],
        65536,
        environment=clean,
    )
    current(read, head)
    native.check_deadline(api.deadline)
    (prepared / "layout").rename(stage / "layout")
    archive.rename(stage / "compiler.oci.tar")
    tool.rename(stage / "oras")
    with (stage / "source.json").open("xb") as stream:
        stream.write(native.canonical_data({"compiler": receipt, "tool": coordinates}))


def checkout_digest(api: native.GitHubRead, root: Path) -> str:
    """Bind the checked regular files to the same job's isolated writer."""
    files = {}
    for name in PROTECTED_PATHS:
        path = root / name
        native.require(stat.S_IMODE(path.lstat().st_mode) == 0o644, "compiler_publication_mode")
        files[name] = native.file_hash(path, api.deadline, maximum_bytes=1024**2)
    checkout_sha: str = native.sha(native.canonical_data(files))
    return checkout_sha


def refresh_artifacts(api: native.GitHubRead, artifacts: list[dict[str, Any]]) -> None:
    """Use the checked IDs, including Q, without replaying downloads under the writer."""
    native.require(len(artifacts) == 4, "compiler_checked_predecessors")
    for record in artifacts:
        run = record["workflow_run"]
        current_record = native._read_artifact_metadata(
            api, record["id"], expected_run=run["id"], expected_head=run["head_sha"]
        )
        native.exact_data(current_record, record)


def promote(
    api: native.GitHubRead,
    root: Path,
    work: Path,
    registry: native._RegistryState,
    stage: Path,
    seconds: int,
    phase: str,
) -> dict[str, Any] | str:
    read, pr, before, head = live_source(api, phase, seconds)
    record = stage / "source.json"
    native.file_hash(record, api.deadline, maximum_bytes=4096)
    prepared = native.one_object(record.read_bytes())
    metadata = stage / "artifacts.json"
    if phase == "check":
        compiler, receipt = original_compiler(api, read, pr, before)
        candidate, copier, _ = copier_coordinates(api, root, pr, head, read, work / "inputs")
        qualification = verify_qualification(api, read, stage, candidate)
        pair, tool_record = verify_copier_predecessors(api, read, candidate, copier)
        native.exact_data(prepared, {"compiler": receipt, "tool": copier})
        artifacts = [compiler, qualification, pair, tool_record]
        with metadata.open("xb") as stream:
            stream.write(native.canonical_data({"artifacts": artifacts}))
    else:
        native.file_hash(metadata, api.deadline, maximum_bytes=65536)
        artifacts = native.one_object(metadata.read_bytes())["artifacts"]
        receipt, copier = prepared["compiler"], prepared["tool"]
    # This ephemeral checksum crosses only the two adjacent native steps in one job.
    # Job chronology, custody, current main, package and history are checked independently.
    checked_digest: str = native.sha(
        native.canonical_data(
            {
                "checkout": checkout_digest(api, root),
                "checkout_revision": os.environ.get("CADDY_RECOVERY_SOURCE", head),
                "source": prepared,
                "artifacts": artifacts,
                "pr_head": pr["head"]["sha"],
                "merge": pr["merge_commit_sha"],
                "merged_at": pr["merged_at"],
                "before": before,
                "head": head,
                "directory": directory_id(stage),
                "run": os.environ["GITHUB_RUN_ID"],
                "attempt": os.environ["GITHUB_RUN_ATTEMPT"],
            }
        )
    )
    if phase == "publish":
        native.require(
            checked_digest == os.environ.get("CADDY_CHECKED_SOURCE"), "compiler_checked_source"
        )
    archive = stage / "compiler.oci.tar"
    native.require(
        archive.lstat().st_size == native.CADDY_RETAINED_COMPILER_BYTES
        and "sha256:"
        + native.file_hash(
            archive, api.deadline, maximum_bytes=native.CADDY_RETAINED_COMPILER_BYTES
        )
        == native.CADDY_RETAINED_COMPILER_SOURCE,
        "compiler_prepared_archive",
    )
    tool = stage / "oras"
    native.require(verified_copier(api, tool, copier), "compiler_copier_digest")
    layout = stage / "layout"
    native.real_directory(layout)
    with tarfile.open(archive, mode="r:") as retained:
        for filename in ("index.json", "oci-layout"):
            member = retained.getmember(filename)
            native.require(
                member.isfile() and 0 < member.size <= 65536, "compiler_prepared_layout_file"
            )
            member_stream = retained.extractfile(member)
            if member_stream is None:
                raise native.QualificationError("compiler_prepared_layout_file")
            with member_stream:
                native.require(
                    native.file_hash(layout / filename, api.deadline, maximum_bytes=65536)
                    == native.sha(member_stream.read(member.size)),
                    "compiler_prepared_layout_digest",
                )
    check_pullback(layout)
    native.check_deadline(api.deadline)
    docker = shutil.which("docker")
    if docker is None:
        raise native.QualificationError("compiler_native_tools")
    clean = {"PATH": "/usr/bin:/bin", "HOME": str(work), "LANG": "C.UTF-8"}

    def package_state() -> tuple[bool, set[str]]:
        _, versions = native.existing_public_package(api)
        native.immutable_tag_state(versions, TAG, DIGEST)
        native.require(
            all(
                type(version["name"]) is str
                and re.fullmatch(r"sha256:[0-9a-f]{64}", version["name"]) is not None
                for version in versions
            ),
            "compiler_package_digest_inventory",
        )
        rows = [version for version in versions if version["name"] == DIGEST]
        native.require(len(rows) <= 1, "compiler_package_duplicate_subject")
        aliases = rows[0]["metadata"]["container"]["tags"] if rows else []
        native.require(
            len(aliases) == len(set(aliases)) and all(aliases), "compiler_package_alias_inventory"
        )
        return bool(rows), set(aliases)

    present, aliases = package_state()
    current(read, head)
    registry.create_auth()
    config = str(registry.auth / "config.json")
    env = {**clean, "DOCKER_CONFIG": str(registry.auth)}
    api._capture(
        [
            docker,
            "--config",
            str(registry.auth),
            "login",
            "ghcr.io",
            "--username",
            native.GHCR_OWNER,
            "--password-stdin",
        ],
        65536,
        environment=env,
        input_data=api.known + b"\n",
    )
    registry.bind_login()
    if not present or os.environ["GITHUB_EVENT_NAME"] == "workflow_dispatch":
        require_unspent_attempts(api, read, pr, head, read_only=present)
    refresh_artifacts(api, artifacts)
    # The check phase can request a write but has no path to the registry writer.
    # Repeat both observations in the only live writer before the irreversible command.
    confirmed, current_aliases = package_state()
    native.require(
        (not present or confirmed) and aliases <= current_aliases,
        "compiler_package_changed_before_copy",
    )
    if os.environ["GITHUB_EVENT_NAME"] == "workflow_dispatch":
        revision = os.environ["CADDY_RECOVERY_SOURCE"]
        if revision != pr["merge_commit_sha"]:
            recovery_repair(read, revision)
    current(read, head)
    native.check_deadline(api.deadline)
    if not confirmed:
        if phase == "check":
            return checked_digest
        native.require(phase == "publish", "compiler_publication_phase")
        api._capture(
            [
                str(tool),
                "cp",
                "--to-registry-config",
                config,
                "--from-oci-layout",
                str(layout) + "@" + DIGEST,
                native.IMAGE_REPOSITORY + ":" + TAG,
            ],
            2 * 1024**2,
            environment=env,
        )
    pullback = work / "pullback"
    api._capture(
        [
            str(tool),
            "cp",
            "--from-registry-config",
            config,
            "--to-oci-layout",
            SUBJECT,
            str(pullback) + ":pullback",
        ],
        2 * 1024**2,
        environment=env,
    )
    blobs = check_pullback(pullback)
    published, final_aliases = package_state()
    current(read, head)
    native.require(
        published and current_aliases <= final_aliases and (confirmed or TAG in final_aliases),
        "compiler_final_published_subject",
    )
    return {
        "main": head,
        "subject": SUBJECT,
        "source": receipt,
        "blobs": blobs,
        "copies": int(not confirmed),
    }


def directory_id(stage: Path) -> str:
    native.real_directory(stage)
    info = stage.lstat()
    native.require(
        info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700,
        "compiler_prepared_directory",
    )
    return f"{info.st_dev}:{info.st_ino}"


def remove_owned(stage: Path, identity: str) -> None:
    native.require(
        directory_id(stage) == identity and shutil.rmtree.avoids_symlink_attacks,
        "compiler_prepared_custody",
    )
    shutil.rmtree(stage)
    native.require(not stage.exists() and not stage.is_symlink(), "compiler_prepared_cleanup")


def remove_after_failure(stage: Path, identity: str, primary: BaseException) -> None:
    """Keep the initiating failure if cleanup cannot prove ownership of the prepared files."""
    try:
        remove_owned(stage, identity)
    except BaseException as cleanup_error:
        primary.add_note("Compiler input cleanup failed: " + type(cleanup_error).__name__)


class _PublicationReader(native.GitHubRead):
    """Retain the native process witness even when the initial authentication read raises."""

    def __init__(
        self,
        private: Path,
        evidence: Path,
        deadline: float,
        cleanup: int,
        stage: Path,
        identity: str,
    ) -> None:
        # Credential/tool checks may fail before the base constructor installs its witnesses.
        self.process = None
        self.seen: dict[int, tuple[Any, ...]] = {}
        try:
            super().__init__(private, evidence, deadline, cleanup)
        except BaseException as error:
            if identity:
                if self.process is None and not self.seen:
                    remove_after_failure(stage, identity, error)
                else:
                    error.add_note(
                        "Compiler inputs retained: reader process-group settlement unconfirmed"
                    )
            raise


def _finish_publication(
    api: native.GitHubRead,
    steps: list[tuple[str, Callable[[], None]]],
) -> None:
    primary = sys.exc_info()[1]
    failure = primary

    def attempt(label: str, cleanup: Callable[[], None]) -> None:
        nonlocal failure
        try:
            cleanup()
        except BaseException as error:
            if failure is None:
                failure = error
            elif error is not failure:
                failure.add_note(f"{label} failed: {type(error).__name__}")

    attempt("Compiler reader cleanup", api.close)
    if api.process is None and not api.seen:
        for label, cleanup in steps:
            attempt(label, cleanup)
    elif failure is None:
        failure = native.QualificationError("compiler_publication_process_unsettled")
    else:
        failure.add_note("Compiler inputs retained: reader process-group settlement unconfirmed")
    if failure is not None and failure is not primary:
        raise failure


def main(phase: str = "publish") -> None:
    native.require(
        phase in ("prepare", "check", "publish", "cleanup"), "compiler_publication_phase"
    )
    root = Path.cwd()
    event = native.one_object(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    recovery = os.environ["GITHUB_EVENT_NAME"] == "workflow_dispatch"
    if recovery:
        merge, _ = recovery_binding(event, os.environ)
        revision = os.environ.get("CADDY_RECOVERY_SOURCE", "")
        native.require(
            re.fullmatch(r"[0-9a-f]{40}", revision) is not None and revision != merge,
            "compiler_recovery_checkout_source",
        )
        head = os.environ["GITHUB_SHA"]
    else:
        head = main_push(event, os.environ)
    run, attempt = os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"]
    native.require(
        all(re.fullmatch("[1-9][0-9]*", v) for v in (run, attempt)), "compiler_run_coordinates"
    )
    base = Path(os.environ["RUNNER_TEMP"])
    stage = base / f"caddy-compiler-inputs-{head}-{run}-{attempt}"
    identity = os.environ.get("CADDY_PREPARED_DIRECTORY", "")
    checking = stage / ".check-in-progress"
    if phase == "cleanup":
        native.require(
            not checking.exists() and not checking.is_symlink(), "compiler_check_unsettled"
        )
        remove_owned(stage, identity)
        return
    # Before the reader starts, failures may remove only a verified prepared stage.
    if phase in ("check", "publish") and identity:
        native.require(
            stage.exists() and directory_id(stage) == identity, "compiler_prepared_custody"
        )
    try:
        work = base / f"caddy-compiler-{phase}-{run}-{attempt}"
        native.fresh_directory(work)
        evidence = work / "evidence"
        native.fresh_directory(evidence)
        seconds = int(os.environ["CADDY_COMPILER_PUBLICATION_SECONDS"])
        cleanup = int(os.environ["CADDY_COMPILER_CLEANUP_SECONDS"])
        native.require(
            (
                (seconds == 3600 and cleanup == 60)
                if recovery
                else (0 < seconds <= 1800 and 0 < cleanup <= 120)
            ),
            "compiler_publisher_budget",
        )
        started = time.monotonic_ns()
        deadline = started / 1e9 + seconds
        if phase in ("check", "publish") and identity:
            origin = os.environ.get("CADDY_PREPARED_START_NS", "")
            native.require(
                re.fullmatch(r"[1-9][0-9]{0,19}", origin) is not None and int(origin) <= started,
                "compiler_prepared_clock",
            )
            deadline = int(origin) / 1e9 + seconds
            native.check_deadline(deadline)
        if not recovery and not first_compiler_push(root, event, evidence, deadline):
            native.require(not identity, "compiler_unexpected_preparation")
            native.require(phase != "publish", "compiler_ordinary_writer")
            if phase == "check":
                verify_ordinary_compiler(root, evidence, deadline, head)
            print("Ordinary staging build uses the compiler pinned in the Caddy Dockerfile.")
            return
        if phase in ("check", "publish"):
            native.require(bool(identity), "compiler_prepared_custody")
    except BaseException as error:
        if phase == "publish" and identity:
            remove_after_failure(stage, identity, error)
        raise
    api = _PublicationReader(
        work / "private", evidence, deadline, cleanup, stage, identity if phase == "publish" else ""
    )
    registry = native._RegistryState("compiler", work / "registry", work / "unused-buildx")
    owned_stage = None
    scratch = work / "inputs"
    cleanup_steps: list[tuple[str, Callable[[], None]]] = []
    if phase in ("check", "publish"):
        cleanup_steps.append(
            ("Compiler registry cleanup", lambda: registry.cleanup(api.begin_cleanup()))
        )
    if phase == "publish":
        cleanup_steps.append(("Compiler prepared cleanup", partial(remove_owned, stage, identity)))
    try:
        try:
            if phase == "prepare":
                native.fresh_directory(stage)
                owned_stage = directory_id(stage)
            if phase == "prepare" or (phase == "check" and recovery):
                native.fresh_directory(scratch)
                scratch_identity = directory_id(scratch)
                cleanup_steps.append(
                    ("Compiler input cleanup", partial(remove_owned, scratch, scratch_identity))
                )
            if phase == "prepare":
                prepare_inputs(api, root, scratch, stage, seconds)
            else:
                if phase == "check":
                    # A cancelled or unsettled process can still be reading the owned inputs.
                    checking.touch(mode=0o600, exist_ok=False)
                    cleanup_steps.append(("Compiler check settlement", checking.unlink))
                result = promote(api, root, work, registry, stage, seconds, phase)
        finally:
            _finish_publication(api, cleanup_steps)
        if phase == "prepare":
            with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="ascii") as output:
                output.write(f"directory={owned_stage}\nstarted_ns={started}\n")
        elif isinstance(result, str):
            native.require(phase == "check", "compiler_publication_phase")
            with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="ascii") as output:
                output.write(f"source_digest={result}\ncopy_required=true\n")
        else:
            print(native.canonical_data(result).decode("utf-8"))
    except BaseException as error:
        if owned_stage is not None and api.process is None and not api.seen:
            try:
                remove_owned(stage, owned_stage)
            except BaseException as cleanup_error:
                error.add_note(
                    "Compiler preparation cleanup failed: " + type(cleanup_error).__name__
                )
        raise


if __name__ == "__main__":
    main(sys.argv[1])
