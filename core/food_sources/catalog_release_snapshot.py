"""Explicit fingerprint only. v2 has no activation or planner projection."""

from __future__ import annotations

import os
import re
import stat
import tempfile
from contextlib import suppress
from pathlib import Path

from .catalog_release import MAX_BYTES, Audit, Manifest, Totals, decode
from .catalog_release_postgres import Release


def _path(root: Path, fingerprint: str) -> Path:
    mode = root.lstat().st_mode
    if not stat.S_ISDIR(mode) or mode & 0o077 or not re.fullmatch("[0-9a-f]{64}", fingerprint):
        raise ValueError("private_directory_required")
    return root / (fingerprint + ".v2.jsonl")


def inspect_snapshot(
    root: Path,
    manifest: Manifest,
    selected: frozenset[str] | None = None,
) -> Totals:
    path = _path(root, manifest.fingerprint)
    audit = Audit(manifest.registry, selected)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        meta = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(meta.st_mode)
            or meta.st_mode & 0o077
            or meta.st_nlink != 1
            or meta.st_size != manifest.size
        ):
            raise ValueError("wrong_snapshot")
        while line := stream.readline(MAX_BYTES + 1):
            if len(line) > MAX_BYTES:
                raise ValueError("oversized_record")
            audit.add(decode(line), line)
    return audit.match(manifest)


def export_snapshot(root: Path, release: Release) -> Totals:
    """Cooperative private publisher, immutable destinations, fsync before success."""
    path = _path(root, release.manifest.fingerprint)
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as output:
        temporary = Path(output.name)
        try:
            expected = release.read(output.write)
            output.flush()
            os.fsync(output.fileno())
            # Retry may find an existing link after a failed directory sync.
            # Both paths must persist the directory and verify the immutable file.
            with suppress(FileExistsError):
                os.link(temporary, path)
        finally:
            temporary.unlink()
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    actual = inspect_snapshot(root, release.manifest)
    if actual != expected:
        raise ValueError("snapshot_mismatch")
    return actual
