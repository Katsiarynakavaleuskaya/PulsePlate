"""Promote the retained PR 2513 compiler on its trusted main push."""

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
    _publisher_account,
    _publisher_attempt_job,
    _publisher_time,
    caddy_stable_pages,
    publisher_repair_dispatch,
)
from scripts.ci.fetch_docker_source_artifacts import _alertmanager_repair_reader

PR = native.OWNER_BOOTSTRAP_PR
BRANCH = native.OWNER_BOOTSTRAP_REF.removeprefix("refs/heads/")
PREPARE = "Prepare the verified Caddy compiler publication inputs"
STEP = "Promote or verify the retained Caddy compiler"
UPLOAD = "Retain qualified Caddy compiler"
SUBJECT = native.CADDY_COMPILER_SOURCE
DIGEST = SUBJECT.partition("@")[2]
TAG = "caddy-compiler-go1.26.11-alpine3.23-" + DIGEST.removeprefix("sha256:")[:12]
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


def original_compiler(
    api: native.GitHubRead, read: Read, pr: dict[str, Any], before: str
) -> tuple[dict[str, Any], dict[str, Any]]:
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
        and source == grant["callers"]
        and _publisher_account(run["actor"])
        and _publisher_account(run["triggering_actor"])
        and _publisher_time(job["completed_at"]) < _publisher_time(pr["merged_at"]),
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
        and wr["head_branch"] == BRANCH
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


def copier_coordinates(
    api: native.GitHubRead, root: Path, pr: dict[str, Any], head: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Bind the selected P2 and its tool to the actual merged checkout."""
    event = native.one_object(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    native.require(
        main_source(event, os.environ, pr) == (head, head), "compiler_copier_merged_source"
    )
    name = native.MANIFEST_PATH
    selected = native.read_image_manifest(root / name)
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
        == event["before"],
        "compiler_copier_owner_generation",
    )
    native.exact_data(
        native.event_admission(api, root, event, "push", head),
        {
            "mode": "new_main_selection",
            "head": head,
            "publisher_head": head,
            "final_PR_head": pr["head"]["sha"],
        },
    )
    original = api.source_files(head, (name,))[name]
    native.require(
        native.file_hash(root / name, api.deadline, maximum_bytes=1024**2) == native.sha(original),
        "compiler_merged_manifest_bytes",
    )
    native.exact_data(native.one_object(original), selected)
    return candidate, tool


def qualified_copier(
    api: native.GitHubRead, root: Path, work: Path, coordinates: dict[str, Any]
) -> Path:
    # The candidate checks the original B outputs and downloads and verifies its retained T.
    payload = native.candidate_payload(api, root, work)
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
) -> None:
    """Reread the attempt-one run, job and unexpired artifact for each selected native predecessor."""
    producer, artifact = candidate["producer"], candidate["artifact"]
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


def live_source(
    api: native.GitHubRead, phase: str, seconds: int
) -> tuple[Read, dict[str, Any], str, str]:
    event = native.one_object(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    read = _alertmanager_repair_reader(api)
    pr = read(f"/pulls/{PR}")
    head, merge = main_source(event, os.environ, pr)

    native.require(head == merge, "compiler_exact_merged_push")

    current(read, head)
    run, job = _publisher_attempt_job(
        read,
        int(os.environ["GITHUB_RUN_ID"]),
        int(os.environ["GITHUB_RUN_ATTEMPT"]),
        head,
        "cd.yml",
        "build",
        "push",
    )
    if job is None:
        raise native.QualificationError("compiler_live_CD_job")
    native.require(
        job["status"] == "in_progress" and run["head_branch"] == job["head_branch"] == "main",
        "compiler_live_CD_job",
    )
    steps = job["steps"]
    prep = [step for step in steps if step["name"] == PREPARE]
    native.require(len(prep) == 1, "compiler_unique_preparation")
    if phase == "prepare":
        native.require(prep[0]["status"] == "in_progress", "compiler_live_preparation")
    else:
        writers = [step for step in steps if step["name"] == STEP]
        native.require(
            len(writers) == 1
            and writers[0]["status"] == "in_progress"
            and prep[0]["status"] == "completed"
            and prep[0]["conclusion"] == "success"
            and type(prep[0]["number"]) is int
            and type(writers[0]["number"]) is int
            and prep[0]["number"] < writers[0]["number"]
            and _publisher_time(prep[0]["started_at"])
            <= _publisher_time(prep[0]["completed_at"])
            <= _publisher_time(writers[0]["started_at"]),
            "compiler_successful_prior_preparation",
        )
    elapsed = (datetime.now(timezone.utc) - _publisher_time(prep[0]["started_at"])).total_seconds()
    native.require(0 <= elapsed < seconds, "compiler_shared_preparation_deadline")
    api.deadline = min(api.deadline, time.monotonic() + seconds - elapsed)
    return read, pr, event["before"], head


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
    candidate, coordinates = copier_coordinates(api, root, pr, head)
    tool = qualified_copier(api, root, scratch, coordinates)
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


def promote(
    api: native.GitHubRead,
    root: Path,
    work: Path,
    registry: native._RegistryState,
    stage: Path,
    seconds: int,
) -> dict[str, Any]:
    read, pr, before, head = live_source(api, "publish", seconds)
    _, receipt = original_compiler(api, read, pr, before)
    candidate, copier = copier_coordinates(api, root, pr, head)
    verify_copier_predecessors(api, read, candidate, copier)
    record = stage / "source.json"
    native.file_hash(record, api.deadline, maximum_bytes=4096)
    native.exact_data(native.one_object(record.read_bytes()), {"compiler": receipt, "tool": copier})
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
            stream = retained.extractfile(member)
            if stream is None:
                raise native.QualificationError("compiler_prepared_layout_file")
            with stream:
                native.require(
                    native.file_hash(layout / filename, api.deadline, maximum_bytes=65536)
                    == native.sha(stream.read(member.size)),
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
        selected = native.immutable_tag_state(versions, TAG, DIGEST)
        aliases = {
            tag
            for version in versions
            if version["name"] == DIGEST
            for tag in version["metadata"]["container"]["tags"]
        }
        return selected, aliases

    present, aliases = package_state()
    current(read, head)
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
        current(read, head)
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
        published and current_aliases <= final_aliases,
        "compiler_final_published_subject",
    )
    return {
        "main": head,
        "subject": SUBJECT,
        "source": receipt,
        "blobs": blobs,
        "copies": int(not present),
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
    native.require(phase in ("prepare", "publish", "cleanup"), "compiler_publication_phase")
    root = Path.cwd()
    event = native.one_object(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    head = main_push(event, os.environ)
    run, attempt = os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"]
    native.require(
        all(re.fullmatch("[1-9][0-9]*", v) for v in (run, attempt)), "compiler_run_coordinates"
    )
    base = Path(os.environ["RUNNER_TEMP"])
    stage = base / f"caddy-compiler-inputs-{head}-{run}-{attempt}"
    identity = os.environ.get("CADDY_PREPARED_DIRECTORY", "")
    if phase == "cleanup":
        remove_owned(stage, identity)
        return
    # Before the reader starts, failures may remove only a verified prepared stage.
    if phase == "publish" and identity:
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
        native.require(0 < seconds <= 1800 and 0 < cleanup <= 120, "compiler_publisher_budget")
        started = time.monotonic_ns()
        deadline = started / 1e9 + seconds
        if phase == "publish" and identity:
            origin = os.environ.get("CADDY_PREPARED_START_NS", "")
            native.require(
                re.fullmatch(r"[1-9][0-9]{0,19}", origin) is not None and int(origin) <= started,
                "compiler_prepared_clock",
            )
            deadline = int(origin) / 1e9 + seconds
            native.check_deadline(deadline)
        if not first_compiler_push(root, event, evidence, deadline):
            native.require(not identity, "compiler_unexpected_preparation")
            if phase == "publish":
                verify_ordinary_compiler(root, evidence, deadline, head)
            print("Ordinary staging build uses the compiler pinned in the Caddy Dockerfile.")
            return
        if phase == "publish":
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
    if phase == "publish":
        cleanup_steps.extend(
            (
                ("Compiler registry cleanup", lambda: registry.cleanup(api.begin_cleanup())),
                ("Compiler prepared cleanup", partial(remove_owned, stage, identity)),
            )
        )
    try:
        try:
            if phase == "prepare":
                native.fresh_directory(stage)
                owned_stage = directory_id(stage)
                native.fresh_directory(scratch)
                scratch_identity = directory_id(scratch)
                cleanup_steps.append(
                    ("Compiler input cleanup", partial(remove_owned, scratch, scratch_identity))
                )
                prepare_inputs(api, root, scratch, stage, seconds)
            else:
                result = promote(api, root, work, registry, stage, seconds)
        finally:
            _finish_publication(api, cleanup_steps)
        if phase == "prepare":
            with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="ascii") as output:
                output.write(f"directory={owned_stage}\nstarted_ns={started}\n")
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
