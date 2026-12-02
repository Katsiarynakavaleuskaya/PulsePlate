"""Promote the retained PR 2491 compiler on its trusted main push."""

from __future__ import annotations

import os
import re
import shutil
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from scripts.ci import prometheus_source_image as native
from scripts.ci.caddy_compiler.retained import ZIP_LIMIT, compiler_member
from scripts.ci.check_docker_runtime_dependency_surface import (
    _publisher_attempt_job,
    _publisher_time,
    caddy_stable_pages,
    publisher_repair_dispatch,
)
from scripts.ci.fetch_docker_source_artifacts import _alertmanager_repair_reader

PR = 2491
BRANCH = "codex/rdev-01-remote-development"
STEP = "Promote or verify the retained Caddy compiler"
UPLOAD = "Retain qualified Caddy compiler"
TAG = "caddy-compiler-go1.26.11-alpine3.23-ab4ed51017cf"
SUBJECT = native.CADDY_COMPILER_SOURCE
DIGEST = SUBJECT.partition("@")[2]
REPOSITORY = native.GHCR_REPOSITORY
Read = Callable[[str], Any]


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


def uploaded_compiler(
    api: native.GitHubRead, read: Read, pr: dict[str, Any], before: str, work: Path
) -> tuple[Path, dict[str, Any]]:
    grant = publisher_repair_dispatch(read, pr, historical=True)
    if grant is None or grant["base"] != before or grant["pr"] != str(PR):
        raise native.QualificationError("compiler_original_candidate_required")
    run_id, source = int(grant["producer_run"]), grant["producer_head"]
    run, job = _publisher_attempt_job(
        read, run_id, 1, source, "frontend-ci.yml", "caddy-contract", "workflow_dispatch"
    )
    if job is None:
        raise native.QualificationError("compiler_original_job_missing")
    native.require(
        run["status"] == job["status"] == "completed"
        and run["conclusion"] == job["conclusion"] == "success"
        and run["head_branch"] == job["head_branch"] == BRANCH
        and source == grant["callers"],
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
        _publisher_time(qualification["completed_at"]) <= _publisher_time(upload["started_at"]),
        "compiler_upload_before_qualification",
    )
    name = f"caddy-compiler-{run_id}-1"

    def remaining(limit: float) -> float:
        native.check_deadline(api.deadline)
        return min(limit, float(api.deadline) - time.monotonic())

    rows = caddy_stable_pages(
        read,
        f"/actions/runs/{run_id}/artifacts",
        "artifacts",
        remaining,
    )
    matches = [r for r in rows if r["name"] == name]
    native.require(len(matches) == 1, "compiler_unique_original_artifact")
    artifact = read(f"/actions/artifacts/{matches[0]['id']}")
    native.exact_data(artifact, matches[0])
    wr = artifact["workflow_run"]
    native.require(
        artifact["expired"] is False
        and type(artifact["size_in_bytes"]) is int
        and 0 < artifact["size_in_bytes"] <= ZIP_LIMIT
        and wr["id"] == run_id
        and wr["head_sha"] == source
        and wr["head_branch"] == BRANCH
        and wr["repository_id"] == wr["head_repository_id"] == 1043311030
        and _publisher_time(upload["started_at"])
        <= _publisher_time(artifact["created_at"])
        <= _publisher_time(upload["completed_at"]),
        "compiler_native_artifact_binding",
    )
    raw = api.raw(f"/repos/{REPOSITORY}/actions/artifacts/{artifact['id']}/zip", maximum=ZIP_LIMIT)
    tar = compiler_member(raw, artifact)
    path = work / "compiler.oci.tar"
    with path.open("xb") as stream:
        stream.write(tar)
    return path, {
        "run": run_id,
        "job": job["id"],
        "source": source,
        "artifact": artifact["id"],
        "zip": artifact["digest"],
    }


def qualified_copier(api: native.GitHubRead, root: Path, work: Path) -> Path:
    # Historical producer files are DATA for the existing tool verifier, never imported.
    selected = root / native.MANIFEST_PATH
    coordinates = native.read_image_manifest(selected, preparation=True)["inputs"]["oras"][
        "retained"
    ]
    native.require(
        coordinates["artifact_id"] == 14354572705
        and coordinates["binary_sha256"]
        == "fd0f289bb157b3bc2daf79af5387ad0ff5100c41aee4c521aa90e4c9939fdb61",  # pragma: allowlist secret - qualified ORAS binary digest
        "compiler_designated_copier",
    )
    reference = work / "copier-input"
    files = api.source_files(coordinates["source_head"], native.PRODUCER_FILES)
    for name, raw in {**files, native.MANIFEST_PATH: selected.read_bytes()}.items():
        path = reference / name
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with path.open("xb") as out:
            out.write(raw)
    # Recompute the qualified source/input projection before opening its binary archive.
    projection = native.tool_input_projection(reference)
    native.require(
        "sha256:" + native.sha(native.canonical_data(projection)) == coordinates["input_digest"],
        "compiler_copier_source_projection",
    )
    tool, _ = native.retained_tool(api, reference, work)
    if not isinstance(tool, Path):
        raise native.QualificationError("compiler_copier_path")
    native.require(native.file_hash(tool) == coordinates["binary_sha256"], "compiler_copier_digest")
    return tool


def check_pullback(layout: Path) -> list[str]:
    index = native.one_object((layout / "index.json").read_bytes())
    native.require(
        len(index["manifests"]) == 1 and index["manifests"][0]["digest"] == DIGEST,
        "compiler_pullback_root",
    )
    manifest = native._blob(layout, {"digest": DIGEST, "size": 1517})
    native.caddy_compiler_manifest(manifest)
    graph = native.one_object(manifest)
    descriptors = [graph["config"], *graph["layers"]]
    native.require(len(descriptors) == 7, "compiler_pullback_config_layers")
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
    return not old


def require_unspent_attempts(read: Read, run_id: int, attempt: int, head: str) -> None:
    """Only positive evidence of a skipped publisher permits a later first copy."""
    native.require(1 <= attempt <= 100, "compiler_native_attempt_bound")
    for previous in range(1, attempt):
        run, job = _publisher_attempt_job(read, run_id, previous, head, "cd.yml", "build", "push")
        if job is None:
            raise native.QualificationError("compiler_prior_job_unknown")
        if (
            run["status"] == job["status"] == "completed"
            and run["head_branch"] == job["head_branch"] == "main"
            and job["conclusion"] == "skipped"
            and job["steps"] == []
        ):
            continue
        steps = [s for s in job["steps"] if s["name"] == STEP]
        native.require(
            run["status"] == job["status"] == "completed"
            and run["head_branch"] == job["head_branch"] == "main"
            and len(steps) == 1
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


def promote(
    api: native.GitHubRead, root: Path, work: Path, registry: native._RegistryState
) -> dict[str, Any]:
    event = native.one_object(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    read = _alertmanager_repair_reader(api)
    pr = read(f"/pulls/{PR}")
    head, merge = main_source(event, os.environ, pr)

    native.require(head == merge, "compiler_exact_merged_push")

    def current() -> dict[str, Any]:
        ref = read("/git/ref/heads/main")
        obj = ref["object"]
        if ref["ref"] != "refs/heads/main" or not isinstance(obj, dict):
            raise native.QualificationError("compiler_current_main_ref")
        return obj

    native.exact_data(
        current(),
        {
            "sha": head,
            "type": "commit",
            "url": f"https://api.github.com/repos/{REPOSITORY}/git/commits/{head}",
        },
    )
    run, job = _publisher_attempt_job(
        read,
        int(os.environ["GITHUB_RUN_ID"]),
        int(os.environ["GITHUB_RUN_ATTEMPT"]),
        head,
        "cd.yml",
        "build",
        "push",
    )
    native.require(
        job is not None
        and job["status"] == "in_progress"
        and run["head_branch"] == job["head_branch"] == "main",
        "compiler_live_CD_job",
    )
    archive, receipt = uploaded_compiler(api, read, pr, event["before"], work)
    tool = qualified_copier(api, root, work)
    shell, docker = shutil.which("bash"), shutil.which("docker")
    if shell is None or docker is None:
        raise native.QualificationError("compiler_native_tools")
    clean = {"PATH": "/usr/bin:/bin", "HOME": str(work), "LANG": "C.UTF-8"}
    prepared = work / "retained"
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

    def package_state() -> tuple[bool, set[str]]:
        _, versions = native.existing_public_package(api)
        selected = native.immutable_tag_state(versions, TAG, DIGEST)
        aliases = {
            tag
            for version in versions
            if version["name"] == DIGEST
            for tag in version["metadata"]["container"]["tags"]
        }
        return selected, aliases

    present, aliases = package_state()
    native.require(current()["sha"] == head, "compiler_main_before_registry")
    if not present:
        require_unspent_attempts(
            read, int(os.environ["GITHUB_RUN_ID"]), int(os.environ["GITHUB_RUN_ATTEMPT"]), head
        )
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
    confirmed, current_aliases = package_state()
    native.require(
        (not present or confirmed) and aliases <= current_aliases,
        "compiler_package_changed_before_copy",
    )
    present = confirmed
    if not present:
        native.require(
            current()["sha"] == head,
            "compiler_first_copy_main",
        )
        api._capture(
            [
                str(tool),
                "cp",
                "--to-registry-config",
                config,
                "--from-oci-layout",
                str(prepared / "layout") + "@" + DIGEST,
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
    native.require(
        published and current_aliases <= final_aliases and current()["sha"] == head,
        "compiler_final_published_subject",
    )
    return {
        "main": head,
        "subject": SUBJECT,
        "source": receipt,
        "blobs": blobs,
        "copies": int(not present),
    }


def main() -> None:
    root = Path.cwd()
    work = (
        Path(os.environ["RUNNER_TEMP"])
        / f"caddy-compiler-publication-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    )
    native.fresh_directory(work)
    evidence = work / "evidence"
    native.fresh_directory(evidence)
    seconds = int(os.environ["CADDY_COMPILER_PUBLICATION_SECONDS"])
    cleanup = int(os.environ["CADDY_COMPILER_CLEANUP_SECONDS"])
    native.require(0 < seconds <= 1800 and 0 < cleanup <= 120, "compiler_publisher_budget")
    deadline = time.monotonic() + seconds
    event = native.one_object(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    if not first_compiler_push(root, event, evidence, deadline):
        print("Ordinary staging build uses the compiler pinned in the Caddy Dockerfile.")
        return
    api = native.GitHubRead(work / "private", evidence, deadline, cleanup)
    registry = native._RegistryState("compiler", work / "registry", work / "unused-buildx")
    try:
        result = promote(api, root, work, registry)
    finally:
        primary = sys.exc_info()[1]
        try:
            try:
                api.close()
            finally:
                if api.process is None:
                    registry.cleanup(time.monotonic() + cleanup)
        except BaseException as cleanup_error:
            if primary is None:
                raise
            primary.add_note("Compiler publisher cleanup failed: " + type(cleanup_error).__name__)
    print(native.canonical_data(result).decode("utf-8"))


if __name__ == "__main__":
    main()
