"""Explicitly prepare the pinned CI/CD Prometheus Git evidence before offline tests."""

from __future__ import annotations

import os
import re
import shutil
import subprocess  # nosec B404: native Git evidence required (remove-by: 2027-03-01, ref: PR-2507)
import sys
import tempfile
from pathlib import Path

import yaml

from scripts.ci.check_dependabot_python_policy import UniqueKeyLoader
from scripts.orchestration.creative_code_patch_workspace import safe_git_config_args
from tests.helpers.prometheus_control import pinned_prometheus_control_bytes

PUBLIC_REPO = "https://github.com/Katsiarynakavaleuskaya/PulsePlate.git"
CONTROL = "scripts/ci/prometheus_source_image.py"


def _pin(path: Path, job: str) -> str:
    if not path.is_file() or path.resolve() != path:
        raise ValueError("Expected regular workflow")
    loader = UniqueKeyLoader(path.read_bytes())
    try:
        steps = loader.get_single_data()["jobs"][job]["steps"]
    finally:
        loader.dispose()
    (step,) = [item for item in steps if item.get("id") == "prometheus-control-checkout"]
    inputs = step["with"]
    revision = inputs["ref"]
    if (
        step["name"] != "Checkout fixed trusted Prometheus control"
        or not re.fullmatch(r"actions/checkout@[0-9a-f]{40}", step["uses"])
        or set(inputs)
        != {"ref", "persist-credentials", "path", "sparse-checkout", "sparse-checkout-cone-mode"}
        or inputs["persist-credentials"] is not False
        or inputs["sparse-checkout-cone-mode"] is not False
        or inputs["sparse-checkout"] != CONTROL
        or inputs["path"] != "artifacts/orchestration/prometheus-control"
        or not isinstance(revision, str)
        or not re.fullmatch(r"[0-9a-f]{40}", revision)
        or revision == "0" * 40
    ):
        raise ValueError("Invalid Prometheus control checkout")
    return revision


def _git(root: Path, *args: str, data: bytes = b"", public_objects: Path | None = None) -> bytes:
    binary = shutil.which("git", path=os.defpath)
    if not binary or not Path(binary).is_absolute():
        raise ValueError("Git unavailable")
    env = {
        "PATH": os.defpath,
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_ALLOW_PROTOCOL": "",
    }
    if public_objects is not None:
        env.update(
            HOME=str(root), GIT_OBJECT_DIRECTORY=str(public_objects), GIT_ALLOW_PROTOCOL="https"
        )
    result = subprocess.run(  # nosec B603: isolated Git with fixed argv (remove-by: 2027-03-01, ref: PR-2507)
        [binary, *safe_git_config_args(), *args],
        cwd=root,
        env=env,
        input=data,
        capture_output=True,
        timeout=120,
        check=False,
    )
    if result.returncode or result.stderr:
        operation = "fetch" if public_objects is not None else args[0]
        raise ValueError(f"Git {operation} failed or warned (exit {result.returncode})")
    return result.stdout


def _fetch(objects: Path, revision: str) -> None:
    # Attach only the object store. Never expose the receiver's config, refs or
    # hooks to the HTTPS client, even when the receiver is a linked worktree.
    with tempfile.TemporaryDirectory() as directory:
        bare = Path(directory).resolve()
        _git(bare, "init", "--quiet", "--bare", "--template=", "--initial-branch=main", ".")
        _git(
            bare,
            "-c",
            "credential.helper=",
            "-c",
            "http.extraHeader=",
            "-c",
            "http.followRedirects=false",
            "-c",
            "fetch.fsckObjects=true",
            "fetch",
            "--quiet",
            "--no-tags",
            "--no-recurse-submodules",
            "--no-auto-maintenance",
            "--no-write-fetch-head",
            PUBLIC_REPO,
            revision,
            public_objects=objects,
        )


def prepare(root: Path, *, offline: bool = False) -> str:
    """Return the exact verified revision, downloading only on positive absence outside hooks."""
    workflows = root / ".github/workflows"
    revision = _pin(workflows / "ci.yml", "lint")
    if _pin(workflows / "cd.yml", "prometheus-image-security-pr") != revision:
        raise ValueError("Crossed CI/CD controller pins")
    if not __debug__ or _git(root, "rev-parse", "--show-toplevel") != os.fsencode(root) + b"\n":
        raise ValueError("Expected repository root and enabled assertions")
    common = Path(os.fsdecode(_git(root, "rev-parse", "--git-common-dir").removesuffix(b"\n")))
    common = (root / common).resolve(strict=True)
    objects = common / "objects"
    keys = _git(root, "config", "--name-only", "--null", "--list").lower().split(b"\0")
    if (
        not objects.is_dir()
        or objects.is_symlink()
        or (objects / "info/alternates").exists()
        or (common / "info/grafts").exists()
        or any((objects / "pack").glob("*.promisor"))
        or any(k == b"extensions.partialclone" or k.endswith(b".promisor") for k in keys)
        or _git(root, "rev-parse", "--is-shallow-repository") != b"false\n"
        or _git(root, "for-each-ref", "refs/replace")
    ):
        raise ValueError("Expected complete, independent Git object store")

    # A missing object still named by a local ref indicates damage, not a cold checkout.
    _git(root, "show-ref", "--head", "--hash")
    oid = revision.encode("ascii")
    found = _git(root, "rev-parse", "--disambiguate=" + revision)
    identity = _git(root, "cat-file", "--batch-check=%(objectname) %(objecttype)", data=oid + b"\n")
    if not found and identity == oid + b" missing\n":
        if offline:
            raise ValueError("Missing local controller")
        _fetch(objects, revision)
    elif found != oid + b"\n" or identity != oid + b" commit\n":
        raise ValueError("Ambiguous or non-commit controller")
    pinned_prometheus_control_bytes(root, revision)
    commit = _git(root, "cat-file", "commit", revision)
    if _git(root, "hash-object", "-t", "commit", "--stdin", data=commit) != oid + b"\n":
        raise ValueError("Corrupt controller commit")
    if not offline:
        _git(root, "rev-list", "--objects", "--quiet", "--missing=error", revision)
    return revision


def main(*, offline: bool = False) -> int:
    try:
        print(f"Verified Prometheus controller {prepare(Path.cwd(), offline=offline)}")
    except (
        AssertionError,
        AttributeError,
        KeyError,
        OSError,
        TypeError,
        ValueError,
        subprocess.SubprocessError,
        yaml.YAMLError,
    ) as error:
        print(f"Prometheus control unavailable ({type(error).__name__})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--offline"]):
        raise SystemExit("Expected no arguments or --offline")
    raise SystemExit(main(offline=bool(sys.argv[1:])))
