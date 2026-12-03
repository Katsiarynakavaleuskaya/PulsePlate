"""Source and retained-byte checks for the trusted-main Caddy compiler publisher."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pytest

from scripts.ci.caddy_compiler import promote as publisher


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
        "number": 2491,
        "state": "closed",
        "merged": True,
        "merge_commit_sha": sha,
        "head": {"ref": publisher.BRANCH, "repo": repo.copy()},
        "base": {"ref": "main", "repo": repo.copy()},
    }
    return event, env, pr


def test_promotion_binds_expected_main_and_pr() -> None:
    event, env, pr = promotion_source()
    assert publisher.main_source(event, env, pr) == (event["after"], pr["merge_commit_sha"])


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
    monkeypatch.setattr(publisher.native, "CADDY_RETAINED_COMPILER_BYTES", len(content))
    monkeypatch.setattr(
        publisher.native,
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
        assert publisher.compiler_member(raw, metadata) == content
    else:
        expected = {
            "zip-digest": "compiler_native_zip_digest",
            "size": "compiler_native_zip_digest",
            "content": "compiler_retained_tar_digest",
            "extra": "compiler_single_retained_tar",
            "name": "compiler_single_retained_tar",
        }
        with pytest.raises(publisher.native.QualificationError, match=expected[fault]):
            publisher.compiler_member(raw, metadata)


@pytest.mark.parametrize(
    ("fault", "diagnostic"),
    [
        ("", None),
        ("no-grant", "compiler_original_candidate_required"),
        ("wrong-base", "compiler_original_candidate_required"),
        ("wrong-job", "compiler_original_job_missing"),
        ("missing-scan", "compiler_original_qualification_or_upload"),
        ("wrong-order", "compiler_upload_before_qualification"),
        ("multiple", "compiler_unique_original_artifact"),
        ("expired", "compiler_native_artifact_binding"),
        ("wrong-run", "compiler_native_artifact_binding"),
        ("moved-upload", "compiler_native_artifact_binding"),
        ("api-drift", "declared_data_value"),
    ],
)
def test_publisher_requires_the_original_qualified_artifact(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fault: str, diagnostic: str | None
) -> None:
    from types import SimpleNamespace
    from typing import cast

    head, base = "1" * 40, "2" * 40
    grant = dict(base=base, pr="2491", producer_run="17", producer_head=head, callers=head)
    if fault == "wrong-base":
        grant["base"] = "0" * 40
    monkeypatch.setattr(
        publisher,
        "publisher_repair_dispatch",
        lambda *a, **kw: None if fault == "no-grant" else grant,
    )
    start, mid, end = ("2026-12-02T01:00:00Z", "2026-12-02T01:01:00Z", "2026-12-02T01:02:00Z")
    run = dict(status="completed", conclusion="success", head_branch=publisher.BRANCH)
    steps = [
        dict(
            name="Qualify Caddy compiler and two independent root derivations",
            status="completed",
            conclusion="success",
            started_at=start,
            completed_at=end if fault == "wrong-order" else mid,
        ),
        dict(
            name=publisher.UPLOAD,
            status="completed",
            conclusion="success",
            started_at=mid,
            completed_at=end,
        ),
    ]
    job = {**run, "id": 18, "steps": steps[1:] if fault == "missing-scan" else steps}
    monkeypatch.setattr(
        publisher, "_publisher_attempt_job", lambda *a: (run, None if fault == "wrong-job" else job)
    )
    content = b"synthetic signed inputs"
    monkeypatch.setattr(publisher.native, "CADDY_RETAINED_COMPILER_BYTES", len(content))
    monkeypatch.setattr(
        publisher.native,
        "CADDY_RETAINED_COMPILER_SOURCE",
        "sha256:" + publisher.native.sha(content),
    )
    buf = io.BytesIO()
    with ZipFile(buf, "w", compression=ZIP_STORED) as archive:
        archive.writestr("compiler.oci.tar", content)
    raw = buf.getvalue()
    artifact = dict(
        id=19,
        name="caddy-compiler-17-1",
        expired=fault == "expired",
        size_in_bytes=len(raw),
        created_at=start if fault == "moved-upload" else mid,
        digest="sha256:" + publisher.native.sha(raw),
        workflow_run=dict(
            id=7 if fault == "wrong-run" else 17,
            head_sha=head,
            head_branch=publisher.BRANCH,
            repository_id=1043311030,
            head_repository_id=1043311030,
        ),
    )
    listing = [artifact, {**artifact, "id": 20}] if fault == "multiple" else [artifact]

    def read(path: str) -> Any:
        if path == "/actions/runs/17/artifacts?per_page=100&page=1":
            return dict(total_count=len(listing), artifacts=listing)
        assert path == "/actions/artifacts/19"
        return {**artifact, "created_at": end} if fault == "api-drift" else artifact

    downloads = []

    def download(path: str, *, maximum: int) -> bytes:
        assert path == f"/repos/{publisher.REPOSITORY}/actions/artifacts/19/zip"
        assert maximum == publisher.ZIP_LIMIT
        downloads.append(path)
        return raw

    api = cast(publisher.native.GitHubRead, SimpleNamespace(deadline=float("inf"), raw=download))
    if diagnostic is not None:
        with pytest.raises(publisher.native.QualificationError) as caught:
            publisher.uploaded_compiler(api, read, {"number": 2491}, base, tmp_path)
        assert str(caught.value) == diagnostic
        assert not downloads and not list(tmp_path.iterdir())
    else:
        path, receipt = publisher.uploaded_compiler(api, read, {"number": 2491}, base, tmp_path)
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
        publisher.compiler_member(
            bad, {"size_in_bytes": len(bad), "digest": "sha256:" + publisher.native.sha(bad)}
        )


@pytest.mark.parametrize(
    ("fault", "error"),
    [
        ("first", None),
        ("completed-copy", None),
        ("skipped-step", None),
        ("skipped-job", None),
        ("unknown-job", "compiler_prior_job_unknown"),
        ("missing-step", "compiler_prior_publication_not_proven_skipped"),
        ("copy-unknown", "compiler_prior_publication_not_proven_skipped"),
        ("false-skip", "compiler_prior_publication_may_have_started"),
        ("tag-collision", "immutable_tag_existing_other_subject_HOLD"),
        ("main-drift", "compiler_main_before_registry"),
        ("alias-lost", "compiler_final_published_subject"),
        ("vanished-tag", "compiler_package_changed_before_copy"),
        ("different-merge", "compiler_exact_merged_push"),
        ("bad-readback", "compiler_pullback_root"),
        ("cleanup-and-readback", "compiler_pullback_root"),
        ("close-error", "synthetic_cleanup_failure"),
        ("wrong-ref", "compiler_current_main_ref"),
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
    root = Path.cwd()
    event, env, pr = promotion_source()
    event["before"] = "b" * 40
    if fault == "different-merge":
        pr["merge_commit_sha"] = "c" * 40
    merge = event["after"]
    attempt = (
        2
        if fault
        in {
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
    read_main = 0
    package: list[dict[str, Any]] = [
        {"name": publisher.DIGEST, "metadata": {"container": {"tags": ["prior-alias"]}}}
    ]
    if fault in {"completed-copy", "vanished-tag"}:
        package[0]["metadata"]["container"]["tags"].append(publisher.TAG)
    if fault == "tag-collision":
        package.append(
            {"name": "sha256:" + "9" * 64, "metadata": {"container": {"tags": [publisher.TAG]}}}
        )
    native_commands: list[str] = []
    prefix = "/repos/" + publisher.REPOSITORY

    def gh_reads(endpoint: str) -> Any:
        nonlocal read_main
        assert endpoint.startswith(prefix)
        path = endpoint[len(prefix) :]
        if path == "/pulls/2491":
            return pr
        if path == "/git/ref/heads/main":
            read_main += 1
            sha = "c" * 40 if fault == "main-drift" and read_main > 1 else merge
            return {
                "ref": "refs/heads/topic" if fault == "wrong-ref" else "refs/heads/main",
                "object": {
                    "type": "commit",
                    "sha": sha,
                    "url": f"https://api.github.com/repos/{publisher.REPOSITORY}/git/commits/{sha}",
                },
            }
        if path == "/actions/workflows/cd.yml":
            return {"id": 9, "path": ".github/workflows/cd.yml"}
        for a in (1, attempt):
            completed = a < attempt
            run = dict(
                id=17,
                head_sha=merge,
                head_branch="main",
                event="push",
                path=".github/workflows/cd.yml",
                workflow_id=9,
                run_attempt=a,
                status="completed" if completed else "in_progress",
                repository={"id": 1043311030},
                head_repository={"id": 1043311030},
            )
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
            route = f"/actions/runs/17/attempts/{a}"
            if path == route:
                return run
            if path == route + "/jobs?per_page=100&page=1":
                jobs = [] if completed and fault == "unknown-job" else [job]
                return {"total_count": len(jobs), "jobs": jobs}
        raise AssertionError(path)

    # Keep native source admission and copier verification as separately tested producers.
    def source(*args: Any) -> tuple[Path, dict[str, Any]]:
        assert args[2] == pr and args[3] == event["before"]
        return args[4] / "compiler.oci.tar", {"run": 91, "artifact": 92}

    monkeypatch.setattr(publisher, "uploaded_compiler", source)
    monkeypatch.setattr(publisher, "qualified_copier", lambda api, r, w: w / "oras")
    monkeypatch.setattr(n, "existing_public_package", lambda api: ({"id": 9374404}, package))

    # The synthetic registry returns real OCI files. Only the fixed production
    # digest oracle is replaced by a synthetic immutable manifest in this test.
    manifest_blobs = [bytes([v]) for v in range(7)]

    def digest(data: bytes) -> str:
        return "sha256:" + n.sha(data)

    descriptors = [{"digest": digest(b), "size": len(b)} for b in manifest_blobs]
    header = json.dumps({"config": descriptors[0], "layers": descriptors[1:]}).encode()
    manifest = header.ljust(1517, b" ")
    monkeypatch.setattr(publisher, "DIGEST", digest(manifest))
    subject = n.IMAGE_REPOSITORY + "@" + digest(manifest)
    monkeypatch.setattr(publisher, "SUBJECT", subject)
    monkeypatch.setattr(n, "CADDY_COMPILER_SOURCE", subject)
    package[0]["name"] = digest(manifest)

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
            Path(prepared).mkdir()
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
                str(Path(environment["HOME"]) / "oras"),
                "cp",
                "--to-registry-config",
                environment["DOCKER_CONFIG"] + "/config.json",
                "--from-oci-layout",
                environment["HOME"] + "/retained/layout@" + digest(manifest),
                n.IMAGE_REPOSITORY + ":" + publisher.TAG,
            ]
            package[0]["metadata"]["container"]["tags"].append(publisher.TAG)
            native_commands.append("copy")
        else:
            assert argv[1:6] == [
                "cp",
                "--from-registry-config",
                environment["DOCKER_CONFIG"] + "/config.json",
                "--to-oci-layout",
                subject,
            ]
            layout = Path(argv[-1].removesuffix(":pullback"))
            blobs = layout / "blobs" / "sha256"
            blobs.mkdir(parents=True)
            (layout / "index.json").write_text(
                json.dumps(
                    {
                        "manifests": [
                            {
                                "digest": (
                                    digest(manifest)
                                    if fault not in {"bad-readback", "cleanup-and-readback"}
                                    else "bad"
                                )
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
            raise n.QualificationError("synthetic_cleanup_failure")

        monkeypatch.setattr(n.GitHubRead, "close", close_after_process_cleanup)
    if error:
        with pytest.raises(n.QualificationError, match=error):
            publisher.main()
        if fault not in {"bad-readback", "alias-lost", "close-error", "cleanup-and-readback"}:
            assert "copy" not in native_commands
    else:
        publisher.main()
        output = json.loads(capsys.readouterr().out)
        assert output["copies"] == int(fault != "completed-copy")
        assert output["blobs"] == [r["digest"] for r in descriptors]
        assert native_commands == [
            "materialize",
            "login",
            *([] if fault == "completed-copy" else ["copy"]),
            "pullback",
        ]
        assert package[0]["metadata"]["container"]["tags"] == ["prior-alias", publisher.TAG]
    work = tmp_path / f"caddy-compiler-publication-17-{attempt}"
    assert not (work / "private").exists() and not (work / "registry").exists()
    assert all(
        b"synthetic-compiler-writer" not in f.read_bytes()
        for f in (work / "evidence").iterdir()
        if f.is_file()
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
    # Build an actual 253-commit history in one Git process.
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

    monkeypatch.setattr(publisher.native, "GitHubRead", expired)
    publisher.main()
    assert "Ordinary staging" in capsys.readouterr().out
    assert not (tmp_path / "caddy-compiler-publication-35-1/registry").exists()

    # The authentic introducing edge is selected and a mismatched local checkout fails.
    bootstrap = command("rev-list", "--reverse", "main").splitlines()[1]
    command("checkout", "--quiet", "--detach", bootstrap)
    event["before"] = command("rev-parse", "HEAD^")
    event["after"] = bootstrap
    monkeypatch.setenv("GITHUB_SHA", bootstrap)
    monkeypatch.setenv("GITHUB_WORKFLOW_SHA", bootstrap)
    for label in ("first", "wrong"):
        evidence = tmp_path / label
        evidence.mkdir()
        if label == "first":
            assert publisher.first_compiler_push(repo, event, evidence, time.monotonic() + 12)
        else:
            command("checkout", "--quiet", "main")
            with pytest.raises(
                publisher.native.QualificationError, match="compiler_actual_main_checkout"
            ):
                publisher.first_compiler_push(repo, event, evidence, time.monotonic() + 12)


def prepared_compiler_manifest() -> dict[str, Any]:
    native = publisher.native
    return {
        "schema": native.IMAGE_SCHEMA,
        "phase": "source_prepared",
        "inputs": native.declared_inputs(),
        "selection": None,
        "candidate": None,
    }


def selected_copier_coordinates() -> dict[str, Any]:
    # The historical publisher pins this artifact ID and binary digest. All other
    # coordinates belong to this test and never identify a new producer run.
    return {
        "source_head": "a" * 40,
        "run_id": 17,
        "artifact_id": 14354572705,
        "artifact_name": "prometheus-oras-17-1",
        "artifact_digest": "sha256:" + publisher.native.sha(b"fixture copier archive"),
        "binary_sha256": "fd0f289bb157b3bc2daf79af5387ad0ff5100c41aee4c521aa90e4c9939fdb61",  # pragma: allowlist secret - public historical ORAS SHA256
        "binary_bytes": len(b"local synthetic copier"),
        "input_digest": "sha256:" + publisher.native.sha(b"fixture input projection"),
    }


def test_prepared_manifest_has_no_consumable_copier(tmp_path: Path) -> None:
    from typing import cast

    native = publisher.native
    path = tmp_path / native.MANIFEST_PATH
    path.parent.mkdir(parents=True)
    path.write_bytes(native.canonical_data(prepared_compiler_manifest()))
    prepared = native.read_image_manifest(path, preparation=True)
    assert prepared["inputs"]["oras"]["retained"] is None
    assert prepared["selection"] is None and prepared["candidate"] is None
    with pytest.raises(native.QualificationError, match=r"^source_prepared_not_consumable$"):
        native.read_image_manifest(path)
    with pytest.raises(native.QualificationError, match=r"^qualified_retained_tool_not_selected$"):
        native.retained_tool(cast(native.GitHubRead, object()), tmp_path, tmp_path)
    assert not (tmp_path / "tool-input.zip").exists()


@pytest.mark.parametrize("fault", ["", "altered-source", "wrong-tool"])
def test_copier_recomputes_qualified_historical_input_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    from types import SimpleNamespace
    from typing import cast

    native = publisher.native
    selected = prepared_compiler_manifest()
    root = tmp_path / "main"
    historical = tmp_path / "recorded"
    work = tmp_path / "work"
    work.mkdir()
    original = {}
    for name in native.PRODUCER_FILES:
        raw = ("qualified historical input " + name).encode()
        original[name] = raw
        path = historical / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    source_manifest = historical / native.MANIFEST_PATH
    source_manifest.parent.mkdir(parents=True, exist_ok=True)
    source_manifest.write_bytes(native.canonical_data(selected))
    coordinates = selected_copier_coordinates()
    selected["inputs"]["oras"]["retained"] = coordinates
    coordinates["input_digest"] = "sha256:" + native.sha(
        native.canonical_data(native.tool_input_projection(historical))
    )
    current_manifest = root / native.MANIFEST_PATH
    current_manifest.parent.mkdir(parents=True)
    current_manifest.write_bytes(native.canonical_data(selected))

    def files(source: str, paths: tuple[str, ...]) -> dict[str, bytes]:
        assert source == coordinates["source_head"] and paths == native.PRODUCER_FILES
        return (
            {**original, paths[0]: b"different source"} if fault == "altered-source" else original
        )

    def retained(api: Any, selected_root: Path, location: Path) -> tuple[Path, dict[str, Any]]:
        assert selected_root == work / "copier-input" and location == work
        assert (selected_root / native.MANIFEST_PATH).read_bytes() == current_manifest.read_bytes()
        assert all((selected_root / f).read_bytes() == data for f, data in original.items())
        assert native.tool_input_projection(historical) == native.tool_input_projection(
            selected_root
        )
        tool = work / "oras"
        tool.write_bytes(b"local synthetic copier")
        return tool, {}

    api = cast(native.GitHubRead, SimpleNamespace(source_files=files))
    monkeypatch.setattr(native, "retained_tool", retained)
    file_hash = native.file_hash

    def hash_tool(path: Path, *args: Any, **kwargs: Any) -> str:
        if path == work / "oras" and fault != "wrong-tool":
            return str(coordinates["binary_sha256"])
        return file_hash(path, *args, **kwargs)

    monkeypatch.setattr(native, "file_hash", hash_tool)
    if fault:
        with pytest.raises(
            native.QualificationError,
            match=(
                "compiler_copier_source_projection"
                if fault == "altered-source"
                else "compiler_copier_digest"
            ),
        ):
            publisher.qualified_copier(api, root, work)
    else:
        assert publisher.qualified_copier(api, root, work) == work / "oras"
