"""Exercise the isolated manual staging path without contacting a host."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
import yaml

from scripts.ops import verify_staging_dispatch as dispatch

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/staging-manual.yml"
DRIVER = ROOT / "scripts/ops/run_manual_staging.sh"


def test_manual_dispatch_is_separate_and_preflight_only_by_default() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text())
    triggers = workflow.get("on", workflow.get(True))
    assert set(triggers) == {"workflow_dispatch"}
    inputs = triggers["workflow_dispatch"]["inputs"]
    assert set(inputs) == {"deploy", "controller_sha", "source_run"}
    assert inputs["deploy"]["default"] is False
    assert inputs["source_run"]["options"] == ["50776573645"]
    assert workflow["permissions"] == {}
    assert set(workflow["jobs"]) == {"authorize", "staging"}
    gate, stage = (workflow["jobs"][key] for key in ("authorize", "staging"))
    assert "environment" not in gate
    assert stage["needs"] == "authorize" and stage["environment"] == "staging"
    assert stage["permissions"] == {"contents": "read", "actions": "read"}
    assert stage["concurrency"] == {"group": "cd-build-main", "cancel-in-progress": False}
    steps = stage["steps"]
    assert [step.get("id") for step in steps] == [
        None,
        None,
        "release",
        "preflight",
        "recheck",
        "apply",
        None,
    ]
    assert steps[1]["with"]["persist-credentials"] is False
    assert steps[1]["with"]["fetch-depth"] == 0
    assert steps[2]["run"] == steps[4]["run"]
    assert all("continue-on-error" not in step for step in steps)
    assert [step["id"] for step in steps if "GHCR_READ_TOKEN" in step.get("env", {})] == ["apply"]
    assert "inputs.deploy && steps.preflight.outcome == 'success'" in steps[5]["if"]
    assert "steps.recheck.outcome == 'success'" in steps[5]["if"]
    for key in ("backend_ref", "caddy_ref", "bundle_sha256"):
        assert f"steps.recheck.outputs.{key} == steps.release.outputs.{key}" in steps[5]["if"]
    assert steps[-1]["if"] == "always()"
    assert "WEB_IOS_RELEASE_READY" not in WORKFLOW.read_text()
    assert "vars.WEB_IOS_RELEASE_READY == 'true'" in (ROOT / ".github/workflows/cd.yml").read_text()


def test_host_inventory_matches_the_existing_cd_owner() -> None:
    source = (ROOT / ".github/workflows/cd.yml").read_text()
    bundle = source.split('echo "deploy_script_sha256=', 1)[1].split('} >> "$GITHUB_OUTPUT"', 1)[0]
    paths = [
        line.split("sha256sum ", 1)[1].split()[0]
        for line in bundle.splitlines()
        if "sha256sum " in line
    ]
    assert sorted(paths) == sorted(dispatch.SOURCES)
    assert len(paths) == 25
    for path in paths:
        dest = dispatch.RENAMES.get(path, path.removeprefix("deploy/"))
        assert f"sha256sum ./{dest} " in source


def _shell_result(code: str, env: dict[str, str]) -> subprocess.CompletedProcess[bytes]:
    bash = shutil.which("bash")
    assert bash is not None
    return subprocess.run([bash, "-c", code], env=env, capture_output=True, check=False, timeout=10)


def _shell(code: str, env: dict[str, str]) -> int:
    return _shell_result(code, env).returncode


def _assert_outcome(result: subprocess.CompletedProcess[bytes], diagnostic: str) -> None:
    """Require a controlled rejection. Never echo raw subprocess output on failure."""
    expected = (diagnostic + "\n").encode() if diagnostic else b""
    if result.returncode != int(bool(diagnostic)) or result.stdout or result.stderr != expected:
        pytest.fail(f"Unexpected process outcome for {diagnostic or 'success'}", pytrace=False)


@pytest.mark.parametrize(
    "key,value",
    [
        ("GITHUB_REPOSITORY", "foreign/PulsePlate"),
        ("GITHUB_REPOSITORY_ID", "1"),
        ("GITHUB_ACTOR_ID", "1"),
        ("GITHUB_ACTOR", "other"),
        ("GITHUB_TRIGGERING_ACTOR", "other"),
        ("GITHUB_EVENT_NAME", "push"),
        ("GITHUB_REF", "refs/tags/v1.0.0"),
        ("GITHUB_REF_PROTECTED", "false"),
        ("GITHUB_RUN_ATTEMPT", "2"),
        ("EXPECTED_CONTROLLER", "b" * 40),
        ("SOURCE_RUN", "1"),
    ],
)
def test_dispatch_rejects_foreign_events_and_retries(key: str, value: str) -> None:
    step = yaml.safe_load(WORKFLOW.read_text())["jobs"]["authorize"]["steps"][0]
    valid = {
        "GITHUB_REPOSITORY": "Katsiarynakavaleuskaya/PulsePlate",
        "GITHUB_REPOSITORY_ID": "1043311030",
        "GITHUB_ACTOR_ID": "169792616",
        "GITHUB_ACTOR": "Katsiarynakavaleuskaya",
        "GITHUB_TRIGGERING_ACTOR": "Katsiarynakavaleuskaya",
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_REF_PROTECTED": "true",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_SHA": "a" * 40,
        "EXPECTED_CONTROLLER": "a" * 40,
        "SOURCE_RUN": "50776573645",
    }
    assert _shell(step["run"], valid) == 0
    assert _shell(step["run"], {**valid, key: value}) != 0


def test_manual_readiness_and_terminal_outcomes() -> None:
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["staging"]["steps"]
    env = dict(
        GITHUB_ACTOR="actor",
        GITHUB_TRIGGERING_ACTOR="actor",
        GITHUB_RUN_ATTEMPT="1",
        GITHUB_SHA="a" * 40,
        MANUAL_CONTROLLER="a" * 40,
        ENABLED="true",
        ATTESTED="true",
        REQUIRED="false",
        WEB_IOS_RELEASE_READY="false",
    )
    assert _shell(steps[0]["run"], env) == 0
    for key in ("ATTESTED", "ENABLED", "MANUAL_CONTROLLER", "GITHUB_RUN_ATTEMPT"):
        assert _shell(steps[0]["run"], {**env, key: ""}) != 0
    assert _shell(steps[0]["run"], {**env, "REQUIRED": "oops"}) != 0
    statuses = dict(RELEASE="success", PREFLIGHT="success", RECHECK="success", DEPLOYED="success")
    code = steps[-1]["run"]
    assert _shell(code, {**statuses, "REQUESTED": "true"}) == 0
    for key in statuses:
        for bad in ("failure", "skipped", "cancelled", ""):
            assert _shell(code, {**statuses, "REQUESTED": "true", key: bad}) != 0
    assert _shell(code, {**statuses, "REQUESTED": "false"}) != 0
    assert (
        _shell(
            code, {**statuses, "REQUESTED": "false", "RECHECK": "skipped", "DEPLOYED": "skipped"}
        )
        == 0
    )


def test_manual_host_checks_precede_access_and_claim() -> None:
    script = DRIVER.read_text()
    assert script.index("ssh-keygen -E sha256") < script.index('ssh "${ssh_args[@]}"')
    assert "StrictHostKeyChecking=yes" in script
    assert "ForwardAgent=no" in script
    assert script.index("instance-id") < script.index("deploy.sh --preflight-only")
    assert script.index("len(paths) != 25") < script.index("deploy.sh --preflight-only")
    assert script.index("deploy.sh --preflight-only") < script.index("read -r GHCR_TOKEN")
    assert script.index('mkdir -m 700 -- "$receipt"') < script.index(
        "GHCR_USER=Katsiarynakavaleuskaya"
    )
    assert script.index("unset GHCR_TOKEN") < script.index("staging_runtime_diagnostics.py")
    for condition in (
        '.status == "complete"',
        ".unknowns == []",
        ".errors == []",
        ".database.tls == true",
    ):
        assert condition in script
    assert "production" not in script


def _remote_guard(name: str) -> str:
    """Exercise the exact remote function without an SSH client or daemon."""
    remote = DRIVER.read_text().split("<<'REMOTE'\n", 1)[1].split("\nREMOTE\n", 1)[0]
    return name + "() {\n" + remote.split(name + "() {\n", 1)[1].split("\n}\n", 1)[0] + "\n}\n"


@pytest.mark.parametrize(
    "until,active,expected",
    [(3600, "inactive", False), (3601, "inactive", True), (7200, "active", False)],
)
def test_timer_window_blocks_contention(until: int, active: str, expected: bool) -> None:
    code = """set -euo pipefail
systemctl() {
    if [[ $1 == is-active ]]; then return 0; fi
    if [[ $4 == ActiveState ]]; then echo "$SERVICE"; else echo "$TIME"; fi
}
date() { if [[ $2 == +%s ]]; then echo 10000; else echo "$3"; fi; }
""" + _remote_guard("require_window") + "require_window"
    assert (_shell(code, {"SERVICE": active, "TIME": str(10000 + until)}) == 0) is expected


@pytest.mark.parametrize("fault", ["none", "image", "health", "missing", "template", "config"])
def test_monitoring_precondition_is_live(tmp_path: Path, fault: str) -> None:
    folder = tmp_path / "alertmanager"
    folder.mkdir()
    (folder / "alertmanager.yml").write_text("expected")
    (tmp_path / "sample").write_text("other" if fault == "config" else "expected")
    with tarfile.open(tmp_path / "config.tar", "w") as archive:
        archive.add(tmp_path / "sample", arcname="alertmanager.yml")
    code = r"""set -euo pipefail
cd "$CASE_DIR"
docker() {
    case "$1" in
        ps) if [[ $FAULT != missing ]]; then printf '%064d\n' 1; fi ;;
        inspect)
            if [[ $3 == *Config.Image* ]]; then
                if [[ $FAULT == image ]]; then echo old; else echo "$IMAGE"; fi
            elif [[ $FAULT == health ]]; then echo starting; else echo healthy; fi ;;
        cp) "$FIXTURE_PYTHON" -I -B -S -c 'import sys; sys.stdout.buffer.write(open("config.tar", "rb").read())' ;;
        exec)
            if [[ ${!#} == */api/v2/status ]]; then
                if [[ $FAULT == template ]]; then echo '{}'; else echo "$STATUS"; fi
            fi ;;
        *) return 1 ;;
    esac
}
""" + _remote_guard("require_monitoring") + "require_monitoring"
    # The reviewed remote path belongs to Ubuntu. The offline Oracle may
    # install its interpreter under /usr/local or the hosted tool cache.
    assert code.count("/usr/bin/python3 -I -B -S") == 2
    code = code.replace("/usr/bin/python3", '"$FIXTURE_PYTHON"')
    target = "https://github.com/Katsiarynakavaleuskaya/PulsePlate/blob/main/docs/deploy/OPERATIONAL_SIGNALS.md#daily-checkpoint"
    result = _shell(
        code,
        {
            "CASE_DIR": str(tmp_path),
            "FIXTURE_PYTHON": sys.executable,
            "FAULT": fault,
            "IMAGE": "ghcr.io/katsiarynakavaleuskaya/pulseplate@sha256:d0b41c49b0aae987524941941ae154e99505baf94a75ff842e479dde2b321d96",
            "STATUS": json.dumps(
                {
                    "versionInfo": {"version": "0.34.2"},
                    "config": {"original": target + " " + target},
                }
            ),
        },
    )
    assert result in (0, 1), f"invalid fixture runtime: {result}"
    assert (result == 0) is (fault == "none")


@pytest.mark.parametrize("fault", ["none", "absent", "stopped", "duplicate", "volume"])
def test_first_installation_is_ineligible(fault: str) -> None:
    code = r"""set -euo pipefail
docker() {
    case "$1" in
        ps)
            if [[ $FAULT != absent ]]; then printf '%064d\n' 1; fi
            if [[ $FAULT == duplicate ]]; then printf '%064d\n' 2; fi ;;
        inspect)
            if [[ $3 == *Mounts* ]]; then
                if [[ $FAULT == volume ]]; then echo other; else echo 'volume pulseplate-staging_postgres_data_v5 true'; fi
            elif [[ $FAULT == stopped ]]; then echo 'exited unhealthy'
            else echo 'running healthy'; fi ;;
        *) return 2 ;;
    esac
}
""" + _remote_guard("require_existing_postgres") + "require_existing_postgres"
    assert _shell(code, {"FAULT": fault}) == (0 if fault == "none" else 1)
    remote = DRIVER.read_text()
    assert remote.index("\nrequire_existing_postgres\n") < remote.index("read -r GHCR_TOKEN")


@pytest.mark.parametrize("fault", ["none", "missing", "metadata", "replay", "order", "invalid"])
def test_only_verified_backup_metadata_survives(fault: str, tmp_path: Path) -> None:
    driver = (ROOT / "scripts/deploy.sh").read_text()
    assert "Verified PostgreSQL backup metadata: %s" in driver
    assert "Verified pre-transition backup receipt: $backup_receipt" in driver
    meta = "Verified PostgreSQL backup metadata: size=70 sha256=" + "a" * 64
    path = "Verified pre-transition backup receipt: /mnt/pulseplate-staging-data/backups/pulseplate_20261221_000001_aB123cD4.dump"
    lines = {
        "none": [meta, path],
        "missing": [meta],
        "metadata": [path],
        "replay": [meta, path, path],
        "order": [path, meta],
        "invalid": [meta[:-1], path],
    }[fault]
    remote = _remote_guard("record_backup").replace("/usr/bin/python3", '"$FIXTURE_PYTHON"')
    code = "set -euo pipefail\n" + remote + 'printf "%s\\n" "$PROOF" | record_backup > "$OUT"'
    out = tmp_path / "metadata"
    result = _shell(
        code, {"PROOF": "\n".join(lines), "OUT": str(out), "FIXTURE_PYTHON": sys.executable}
    )
    assert result == (0 if fault == "none" else 1)
    if fault == "none":
        assert out.read_text() == meta + "\n"
    assert "backups/" not in out.read_text()


@pytest.mark.parametrize("driver_exit,expected", [(75, 75), (0, 1)])
def test_driver_failure_precedes_receipt_error(
    tmp_path: Path, driver_exit: int, expected: int
) -> None:
    (tmp_path / "deploy.sh").write_text(f"exit {driver_exit}\n")
    code = """set -euo pipefail
cd "$CASE_DIR"
backend=test
caddy=test
receipt="$CASE_DIR"
GHCR_TOKEN=synthetic
record_backup() { return 1; }
""" + _remote_guard("run_driver") + "run_driver"
    assert _shell(code, {"CASE_DIR": str(tmp_path)}) == expected


@pytest.mark.parametrize("apply", [False, True])
def test_deploy_reader_inherits_no_private_descriptors_while_parent_holds_lock(
    tmp_path: Path, apply: bool
) -> None:
    script = DRIVER.read_text()
    assert script.index("exec 8<&0") < script.index("\n{\n") < script.index("hostname -s")
    assert script.index("} 8<&-") < script.index("read -r GHCR_TOKEN")
    (tmp_path / "deploy.sh").write_text("""set -eu
"$FIXTURE_PYTHON" -I -S -c '
import errno, fcntl, os
for fd in (8, 9):
    try:
        os.fstat(fd)
    except OSError as exc:
        assert exc.errno == errno.EBADF
    else:
        raise SystemExit("private descriptor inherited")
with open("lock") as lock:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        pass
    else:
        raise SystemExit("parent released the checkpoint lock")
'
""")
    preflight = next(
        line
        for line in script.splitlines()
        if line.startswith("/bin/bash ./deploy.sh --preflight-only")
    )
    invoke = "exec 8<&-\nrun_driver" if apply else preflight
    code = (
        """set -euo pipefail
cd "$CASE_DIR"
backend=test
caddy=test
receipt="$CASE_DIR"
GHCR_TOKEN=synthetic
exec 8</dev/null 9<>lock
"$FIXTURE_PYTHON" -I -S -c 'import fcntl; fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)'
record_backup() { cat >/dev/null; }
"""
        + _remote_guard("run_driver")
        + invoke
        + """
[[ -e /dev/fd/9 ]]
"""
    )
    assert _shell(code, {"CASE_DIR": str(tmp_path), "FIXTURE_PYTHON": sys.executable}) == 0


@pytest.mark.parametrize(
    "failure", ["none", "preflight", "login", "app", "caddy", "db", "prom", "am"]
)
def test_manual_staging_preserves_the_input_line_across_preflight(
    tmp_path: Path, failure: str
) -> None:
    reject = failure != "none"
    script = DRIVER.read_text().split("<<'REMOTE'\n", 1)[1].split("\nREMOTE\n", 1)[0]
    # Replace unrelated host and Compose checks with an isolated lock and a probe.
    before = script[script.index("exec 8<&0") : script.index("[[ $(id -u)")]
    acquire = script[script.index('exec 9<>"$lock"') : script.index("require_window() {")]
    preflight = next(
        row
        for row in script.splitlines()
        if row.startswith("/bin/bash ./deploy.sh --preflight-only")
    )
    apply = script[script.index("} 8<&-") : script.index("record_backup() {")]
    run = script[script.index("run_driver() {") : script.index("phase=postflight")]
    (tmp_path / "deploy.sh").write_text("""set -eu
[[ ! -e /dev/fd/8 && ! -e /dev/fd/9 ]]
if [[ $1 == --preflight-only ]]; then
    [[ -z ${GHCR_TOKEN+x} && ! -e receipt ]]
    [[ $FAILURE != preflight ]]
    exit
fi
[[ $GHCR_TOKEN == synthetic-input && -d receipt ]]
printf '%s\\n' invoked >> invoked
""")
    code = (
        """set -euo pipefail
cd "$CASE_DIR"
backend=test
caddy=test
receipt="$CASE_DIR/receipt"
lock="$CASE_DIR/lock"
set -- apply test test test 71
registry_images=$'app\\ncaddy\\ndb\\nprom\\nam'
require_window() { [[ ! -e auth && ! -e receipt ]]; }
verify_postgres_registry() {
    [[ ! -e /dev/fd/8 && ! -e /dev/fd/9 && ! -e receipt && -f $1/config.json && $2 == db ]] || return 96
    echo db >> access
    [[ $FAILURE != db ]]
}
mktemp() { mkdir auth; printf '%s' "$PWD/auth"; }
timeout() {
    [[ ! -e /dev/fd/8 && ! -e /dev/fd/9 && ! -e receipt ]] || return 91
    [[ $1 == --kill-after=5s && $2 == 30s && $3 == docker && $4 == --config && $5 == "$PWD/auth" ]] || return 92
    if [[ $6 == login ]]; then
        [[ $7 == ghcr.io && $8 == -u && $9 == Katsiarynakavaleuskaya && ${10} == --password-stdin ]] || return 93
        [[ $(cat) == synthetic-input ]] || return 94
        touch auth/config.json
        echo login >> access
        [[ $FAILURE != login ]]
    else
        [[ $6 == manifest && $7 == inspect && -f auth/config.json ]] || return 95
        echo "$8" >> access
        [[ $FAILURE != "$8" ]]
    fi
}
exec 0<<<synthetic-input
"""
        + before
        + acquire
        + """
[[ ! -e /dev/fd/8 ]]
"""
        + preflight
        + "\n"
        + apply
        + """
record_backup() {
    [[ ! -e /dev/fd/8 && ! -e /dev/fd/9 ]]
    cat >/dev/null
}
"""
        + run
    )
    status = _shell(code, {"CASE_DIR": str(tmp_path), "FAILURE": failure})
    assert not (tmp_path / "auth").exists()
    steps = ["login", "app", "caddy", "db", "prom", "am"]
    if failure == "preflight":
        assert not (tmp_path / "access").exists()
    else:
        expected = steps[: steps.index(failure) + 1] if reject else steps
        assert (tmp_path / "access").read_text().splitlines() == expected
    assert status == int(reject)
    assert (tmp_path / "receipt").exists() is not reject
    if reject:
        assert not (tmp_path / "invoked").exists()
    else:
        assert (tmp_path / "invoked").read_text() == "invoked\n"


@pytest.mark.parametrize("link", ["none", "parent", "leaf", "hardlink"])
def test_ops03_manifest_reader_from_another_directory(tmp_path: Path, link: str) -> None:
    """Use the real reader and the exact controller argument, without SSH."""
    script = DRIVER.read_text()
    start = script.index("PROMETHEUS_RUNTIME_REF=$(")
    reader = script[start : script.index("export PROMETHEUS_RUNTIME_REF")]
    reader = reader.replace("/usr/bin/python3", '"$FIXTURE_PYTHON"')
    reader = reader.replace("scripts/ci/prometheus_source_image.py", '"$READER"')
    reader = reader.replace("/srv/pulseplate-staging/", "$DEPLOY_ROOT/")
    manifest = ROOT / "deploy/prometheus/image-manifest.json"
    deploy = tmp_path / "deploy"
    folder = deploy / "prometheus"
    folder.mkdir(parents=True)
    leaf = folder / manifest.name
    if link == "parent":
        folder.rmdir()
        folder.symlink_to(manifest.parent, target_is_directory=True)
    elif link == "leaf":
        leaf.symlink_to(manifest)
    else:
        shutil.copyfile(manifest, leaf)
        if link == "hardlink":
            (tmp_path / "extra").hardlink_to(leaf)
    code = 'set -eu\ncd "$CASE_DIR"\n' + reader + '[[ $PROMETHEUS_RUNTIME_REF == "$EXPECTED" ]]'
    result = _shell_result(
        code,
        {
            "CASE_DIR": str(tmp_path),
            "FIXTURE_PYTHON": sys.executable,
            "DEPLOY_ROOT": str(deploy),
            "READER": str(ROOT / "scripts/ci/prometheus_source_image.py"),
            "EXPECTED": json.loads(manifest.read_text())["selection"]["runtime_ref"],
        },
    )
    failure = {
        "parent": "QualificationError:nonreal_directory_chain",
        "leaf": "OSError",
        "hardlink": "QualificationError:manifest_bounded_regular_leaf",
    }
    diagnostic = "" if link == "none" else "Prometheus qualification failed: " + failure[link]
    _assert_outcome(result, diagnostic)


def test_ops03_tag_and_digest_require_independent_registry_reads(tmp_path: Path) -> None:
    """A combined PostgreSQL tag@digest is rejected by the simulated Docker CLI."""
    script = DRIVER.read_text()
    access = script[script.index("    count=0\n") : script.index(") 9>&- >/dev/null 2>&1")]
    code = r"""set -euo pipefail
cd "$CASE_DIR"
auth="$CASE_DIR"
registry_images=$(printf 'app\ncaddy\n%s\nprom\nam' "$PG_REF")
verify_postgres_registry() {
    [[ $1 == "$auth" && $2 == "$PG_REF" ]]
    printf 'verified\n' >>seen
}
timeout() {
    [[ $6 == manifest && $7 == inspect && $8 != *@sha256:* ]]
    printf '%s\n' "$8" >>seen
}
""" + access
    manifest = ROOT / "deploy/postgres-pgvector/image-manifest.json"
    assert (
        _shell(
            code,
            {"CASE_DIR": str(tmp_path), "PG_REF": json.loads(manifest.read_text())["runtime_ref"]},
        )
        == 0
    )
    assert (tmp_path / "seen").read_text().splitlines() == [
        "app",
        "caddy",
        "verified",
        "prom",
        "am",
    ]


@pytest.mark.parametrize(
    "fault",
    (
        "none",
        "docker",
        "duplicate",
        "missing",
        "platform",
        "tag",
        "size",
        "digest",
        "raw",
        "config",
        "media",
        "redirect",
        "unauthorized",
        "forbidden",
        "timeout",
        "attestation",
    ),
)
def test_ops03_raw_postgres_registry(tmp_path: Path, fault: str) -> None:
    """Exercise the actual verifier with synthetic wire bytes and no network."""
    media = "application/vnd.oci.image.manifest.v1+json"
    index_media = "application/vnd.oci.image.index.v1+json"
    config_media = "application/vnd.oci.image.config.v1+json"
    if fault == "docker":
        media = "application/vnd.docker.distribution.manifest.v2+json"
        index_media = "application/vnd.docker.distribution.manifest.list.v2+json"
        config_media = "application/vnd.docker.container.image.v1+json"
    config_digest = "sha256:" + "a" * 64
    child = {
        "schemaVersion": 2,
        "mediaType": media,
        "config": {"digest": config_digest, "size": 100, "mediaType": config_media},
        "layers": [],
    }
    raw = json.dumps(child, indent=2).encode()
    digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    repo = "ghcr.io/katsiarynakavaleuskaya/pulseplate"
    image = f"{repo}:pg@{digest}"
    selected = {
        "digest": "sha256:" + "d" * 64 if fault == "digest" else digest,
        "size": len(raw) + int(fault == "size"),
        "mediaType": media,
        "platform": {"os": "linux", "architecture": "arm64" if fault == "platform" else "amd64"},
    }
    attestation = {
        "digest": "sha256:" + "c" * 64,
        "size": 10,
        "mediaType": media,
        "platform": {"os": "unknown", "architecture": "unknown"},
        "annotations": {
            "vnd.docker.reference.type": "attestation-manifest",
            "vnd.docker.reference.digest": "bad" if fault == "attestation" else digest,
        },
    }
    count = {"duplicate": 2, "missing": 0}.get(fault, 1)
    index = {
        "schemaVersion": 2,
        "mediaType": index_media,
        "manifests": [selected] * count + [attestation],
    }
    pin = {
        "schema": "pulseplate.postgres_pgvector_image_manifest.v1",
        "tag": "other" if fault == "tag" else "pg",
        "repository": repo,
        "platform": "linux/amd64",
        "runtime_ref": image,
        "platform_manifest_digest": digest,
        "config_digest": digest if fault == "config" else config_digest,
    }
    (tmp_path / "postgres-pgvector").mkdir()
    (tmp_path / "postgres-pgvector/image-manifest.json").write_text(json.dumps(pin))
    (tmp_path / "config.json").write_text(json.dumps({"auths": {"ghcr.io": {"auth": "YWJj"}}}))
    (tmp_path / "index").write_text(json.dumps(index))
    wire = raw.replace(b"\n", b" ", 1) if fault == "raw" else raw
    if fault == "raw":
        assert wire != raw and len(wire) == len(raw)
        assert json.loads(wire) == child
    (tmp_path / "child").write_bytes(wire)
    script = DRIVER.read_text().split("verify_postgres_registry() {\n", 1)[1]
    script = script.split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
    transport = """
import os, pathlib, http.client
from email.message import Message
fault = os.environ["FAULT"]
class Offline:
    def __init__(self, host, timeout):
        assert host == "ghcr.io" and timeout <= 7
    def request(self, method, path, headers):
        assert method == "GET"
        self.status = 200
        if path == "/token?service=ghcr.io&scope=repository:katsiarynakavaleuskaya/pulseplate:pull":
            assert headers["Authorization"] == "Basic YWJj"
            self.data = b'{"token":"synthetic"}'
            kind = "application/json"
        else:
            assert headers["Authorization"] == "Bearer synthetic"
            stem = "/v2/katsiarynakavaleuskaya/pulseplate/manifests/"
            assert path in {stem+"pg", stem+os.environ["DIGEST"]}
            self.data = pathlib.Path("index" if path == stem+"pg" else "child").read_bytes()
            if fault == "timeout":
                raise TimeoutError
            self.status = {"redirect":302, "unauthorized":401, "forbidden":403}.get(fault, 200)
            kind = "text/html" if fault == "media" else json.loads(self.data)["mediaType"]
        self.headers = Message()
        self.headers["Content-Type"] = kind
    def getresponse(self):
        return self
    def read(self, n):
        return self.data[:n]
    def close(self):
        pass
http.client.HTTPSConnection = Offline
"""
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-S", "-", "config.json", image],
        input=(transport + script).encode(),
        capture_output=True,
        cwd=tmp_path,
        env={"FAULT": fault, "DIGEST": digest},
        timeout=5,
        check=False,
    )
    expected = {
        "none": "",
        "docker": "",
        "duplicate": "PG_PLATFORM_COUNT",
        "missing": "PG_PLATFORM_COUNT",
        "platform": "PG_PLATFORM",
        "tag": "PG_RUNTIME_REF",
        "digest": "PG_PLATFORM_DIGEST",
        "size": "PG_CHILD_SIZE",
        "raw": "PG_CHILD_DIGEST",
        "config": "PG_CONFIG_DIGEST",
        "media": "PG_CONTENT_TYPE",
        "redirect": "PG_HTTP_STATUS",
        "unauthorized": "PG_HTTP_STATUS",
        "forbidden": "PG_HTTP_STATUS",
        "timeout": "PG_TIMEOUT",
        "attestation": "PG_ATTESTATION",
    }
    _assert_outcome(result, expected[fault])


@pytest.mark.parametrize(
    "fault,expected,reason",
    [
        ("none", 0, "OK"),
        ("login", 46, "HTML"),
        ("redirect", 42, "REDIRECT"),
        ("bad_root", 49, "API_CONTRACT"),
        ("html", 46, "HTML"),
        ("db", 43, "HTTP_503"),
        ("tls", 60, "TLS"),
        ("timeout", 28, "TIMEOUT"),
        ("denied", 41, "ACCESS"),
        ("json", 48, "JSON"),
        ("duplicate", 48, "JSON"),
        ("nan", 48, "JSON"),
        ("overflow", 48, "JSON"),
        ("unknown", 44, "HTTP_STATUS"),
        ("mime", 47, "CONTENT_TYPE"),
    ],
)
@pytest.mark.parametrize("route", ["origin", "edge"])
def test_ops03_https_postflight(route: str, fault: str, expected: int, reason: str) -> None:
    probe = DRIVER.read_text().split("probe_https() {\n", 1)[1].split("\n}\n", 1)[0]
    probe = probe.replace("/usr/bin/python3", '"$FIXTURE_PYTHON"')
    code = (
        r"""set -euo pipefail
curl() {
    if [[ $ROUTE == origin ]]; then
        [[ $* == *"--resolve staging.pulseplate.app:443:127.0.0.1"* ]] || return 97
    else
        [[ $* != *--resolve* ]] || return 98
    fi
    case "$FAULT" in
        tls) return 60 ;;
        timeout) return 28 ;;
        denied) printf '{}\n403 text/html'; return ;;
        unknown) printf '{}\n500 text/html'; return ;;
        mime) printf '{}\n200 text/plain'; return ;;
        json) printf '{\n200 application/json'; return ;;
        duplicate) printf '{"service":"other","service":"pulseplate-api","surface":"api"}\n200 application/json'; return ;;
        nan) printf '{"service":"pulseplate-api","surface":"api","v":NaN}\n200 application/json'; return ;;
        overflow) printf '{"service":"pulseplate-api","surface":"api","v":1e400}\n200 application/json'; return ;;
        login) printf '<html>login</html>\n200 text/html'; return ;;
        redirect) printf '{}\n302 application/json'; return ;;
    esac
    case "${!#}" in
        */ready) if [[ $FAULT == db ]]; then printf '{}\n503 application/json'; return; fi ;;
        */) if [[ $FAULT == bad_root ]]; then printf '{}'; else
            printf '{"service":"pulseplate-api","surface":"api"}'; fi ;;
    esac
    if [[ ${!#} != */ ]]; then printf '{"status":"ok"}'; fi
    if [[ $FAULT == html ]]; then printf '\n200 text/html'; else
        printf '\n200 application/json; charset=utf-8'; fi
}
probe_https() {
"""
        + probe
        + """
}
if [[ $ROUTE == origin ]]; then
    # Exercise the same Bash serialization used to attach the function to the host script.
    program=$(declare -f probe_https)
    unset -f probe_https
    source /dev/stdin <<<"$program"
fi
rc=0
probe_https "$ROUTE" || rc=$?
[[ $PROBE_REASON == "$REASON" ]] || exit 99
exit "$rc"
"""
    )
    env = {"ROUTE": route, "FIXTURE_PYTHON": sys.executable, "FAULT": fault, "REASON": reason}
    assert _shell(code, env) == expected


@pytest.mark.parametrize(
    "fault,diagnostic",
    [
        ("none", ""),
        ("extra", "COMPOSE_ROLES"),
        ("missing", "COMPOSE_ROLES"),
        ("swap", "COMPOSE_ROLE_IMAGE"),
        ("platform", "COMPOSE_PG_PLATFORM"),
        ("worker", "COMPOSE_ROLE_IMAGE"),
        ("prometheus", "COMPOSE_ROLE_IMAGE"),
        ("pg", "COMPOSE_ROLE_IMAGE"),
        ("scheduler", "COMPOSE_SCHEDULER"),
        ("duplicate", "COMPOSE_UNIQUE_IMAGES"),
        ("syntax", "COMPOSE_IMAGE_SYNTAX"),
        ("tag", "COMPOSE_PG_REF"),
    ],
)
def test_registry_selection_pins_exact_roles(tmp_path: Path, fault: str, diagnostic: str) -> None:
    script = DRIVER.read_text()
    manifest = ROOT / "deploy/postgres-pgvector/image-manifest.json"
    (tmp_path / "postgres-pgvector").mkdir()
    shutil.copyfile(manifest, tmp_path / "postgres-pgvector/image-manifest.json")
    services = yaml.safe_load((ROOT / "deploy/docker-compose.staging.yaml").read_text())["services"]
    base = "ghcr.io/katsiarynakavaleuskaya/pulseplate@sha256:"
    app, caddy, prom = (base + c * 64 for c in ("1", "2", "3"))
    for name, ref in (("app", app), ("worker", app), ("caddy", caddy), ("prometheus", prom)):
        services[name]["image"] = ref
    for name in ("app", "worker"):
        services[name]["environment"] = {"FOOD_UPDATE_SCHEDULER_MODE": "external"}
    if fault == "extra":
        services["another"] = services["app"]
    elif fault == "missing":
        del services["alertmanager"]
    elif fault == "swap":
        services["app"]["image"] = services["worker"]["image"] = caddy
        services["caddy"]["image"] = app
    elif fault == "platform":
        services["postgres"]["platform"] = "linux/arm64"
    elif fault == "worker":
        services["worker"]["image"] = caddy
    elif fault == "prometheus":
        services["prometheus"]["image"] = base + "4" * 64
    elif fault == "pg":
        services["postgres"]["image"] = base + "5" * 64
    elif fault == "scheduler":
        services["worker"]["environment"]["FOOD_UPDATE_SCHEDULER_MODE"] = "other"
    elif fault in ("duplicate", "syntax"):
        prom = caddy if fault == "duplicate" else "invalid"
        services["prometheus"]["image"] = prom
    elif fault == "tag":
        pin = json.loads(manifest.read_text())
        pin["tag"] = "other"
        (tmp_path / "postgres-pgvector/image-manifest.json").write_text(json.dumps(pin))
    selection = script[script.index("registry_images=$(") : script.index("} 8<&-")]
    code = 'set -euo pipefail\ncd "$CASE_DIR"\ndocker() { echo "$MODEL"; }\n' + selection.replace(
        "/usr/bin/python3", '"$FIXTURE_PYTHON"'
    )
    result = _shell_result(
        code,
        {
            "STAGING_IMAGE_REF": app,
            "STAGING_CADDY_IMAGE_REF": caddy,
            "PROMETHEUS_RUNTIME_REF": prom,
            "CASE_DIR": str(tmp_path),
            "FIXTURE_PYTHON": sys.executable,
            "MODEL": json.dumps({"services": services}),
        },
    )
    _assert_outcome(result, diagnostic)


def test_lost_host_receipt_blocks_replay(tmp_path: Path) -> None:
    script = DRIVER.read_text()
    guard = next(line for line in script.splitlines() if line.startswith("[[ ! -e $receipt"))
    claim = script[script.index('mkdir -m 700 -- "$receipt"') : script.index("phase=driver")]
    receipt = tmp_path / "receipt"
    env = {"CASE": str(receipt)}
    code = 'set -eu\nreceipt="$CASE"\nset -- apply b c d 71\n' + guard + "\n" + claim
    assert _shell(code + "exit 75", env) == 75
    assert (receipt / "run-id").read_text() == "71\n"
    assert not (receipt / "host-status").exists()
    assert _shell(code, env) == 1
    dangling = tmp_path / "dangling"
    dangling.symlink_to(tmp_path / "absent")
    assert _shell(code, {"CASE": str(dangling)}) == 1
    assert not (tmp_path / "absent").exists()
