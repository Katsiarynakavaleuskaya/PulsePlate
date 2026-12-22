"""Offline construction of Pillow 13.0.0+pulseplate.1 for CVE-2026-137940.

Each extension is an independently built input for upstream correction
f1d7ae17507a9131ee5f7599dd045a6ef4d40e08. This module neither executes
wheel code nor establishes native compatibility or publication. The retained
upstream SBOM describes the original build only.
"""

from __future__ import annotations

import argparse
import copy
import csv
from dataclasses import dataclass
import hashlib
import io
import os
from pathlib import Path
import stat
import sys
import zipfile

from scripts.ci.build_fastembed_compat_wheel import (
    _directory_fd,
    _read_regular,
    _record_hash,
    _validate_record,
)

PRIVATE_VERSION = "13.0.0+pulseplate.1"
SOURCE_INFO = "pillow-13.0.0.dist-info/"
PRIVATE_INFO = f"pillow-{PRIVATE_VERSION}.dist-info/"
SOURCE_LIMIT = 12 * 1024 * 1024
EXTENSION_LIMIT = 2 * 1024 * 1024
PAYLOAD_LIMIT = 24 * 1024 * 1024


@dataclass(frozen=True)
class WheelPair:
    """An upstream wheel and its one permitted replacement extension."""

    python: str
    arch: str
    source_sha256: str
    extension_sha256: str

    @property
    def abi(self) -> str:
        return f"cp{self.python}-cp{self.python}"

    @property
    def source_filename(self) -> str:
        return f"pillow-13.0.0-{self.abi}-manylinux_2_27_{self.arch}.manylinux_2_28_{self.arch}.whl"

    @property
    def output_filename(self) -> str:
        return f"pillow-{PRIVATE_VERSION}-{self.abi}-manylinux_2_36_{self.arch}.whl"

    @property
    def member(self) -> str:
        return f"PIL/_imagingmath.cpython-{self.python}-{self.arch}-linux-gnu.so"


PAIRS = (
    WheelPair(
        "311",
        "x86_64",
        "a625df9a2a5597fa5e5266e01aefc82604bb85d291e3547981e863560d75da6c",
        "274d4acbbee4f58a68ee81c362f15c959336fa38f490a6ba640b54b68b8f802e",
    ),
    WheelPair(
        "312",
        "x86_64",
        "42d63be3af4f9b951b199b0a9d23365d37ab14687e6d77b74940432c8515c4ca",
        "239c30874a44da1a8c341beb3a25b3be5e2a66b06d353ee896814fcab0c58004",
    ),
    WheelPair(
        "313",
        "x86_64",
        "5f56499c1a74d2b862beb0c33b8016f99d095858455df9d21583bbbc1c15b582",
        "61892b5ee86ca245dfcf81e131336ea32bf6da62d0c98355aa661884bdd63791",
    ),
    WheelPair(
        "313",
        "aarch64",
        "19b66ca0a4d25cc0200b381ce824c7ea090db61427315e73cfb05dbf1b35c369",
        "9aa616042ede30feaa57c1e7c23597341b142604f41634ba5396f83a65eb7c44",
    ),
)


def _metadata(content: bytes) -> bytes:
    headers, separator, body = content.partition(b"\n\n")
    lines = headers.split(b"\n")
    if (
        not separator
        or [line.lower() for line in lines if line.lower().startswith(b"name:")]
        != [b"name: pillow"]
        or [line for line in lines if line.lower().startswith(b"version:")] != [b"Version: 13.0.0"]
    ):
        raise ValueError("metadata_identity")
    lines[lines.index(b"Version: 13.0.0")] = f"Version: {PRIVATE_VERSION}".encode("ascii")
    return b"\n".join(lines) + separator + body


def _wheel(content: bytes, pair: WheelPair) -> bytes:
    lines = content.split(b"\n")
    expected = [
        f"Tag: {pair.abi}-manylinux_2_{minor}_{pair.arch}".encode("ascii") for minor in (27, 28)
    ]
    if [line for line in lines if line.lower().startswith(b"tag:")] != expected:
        raise ValueError("wheel_tags")
    lines[lines.index(expected[0])] = f"Tag: {pair.abi}-manylinux_2_36_{pair.arch}".encode("ascii")
    lines.remove(expected[1])
    return b"\n".join(lines)


def _members(archive: zipfile.ZipFile, pair: WheelPair) -> dict[str, bytes]:
    infos = archive.infolist()
    if len(infos) > 160 or sum(info.file_size for info in infos) > PAYLOAD_LIMIT:
        raise ValueError("wheel_size_limit")
    if len({info.filename for info in infos}) != len(infos):
        raise ValueError("duplicate_member")
    members: dict[str, bytes] = {}
    for info in infos:
        name = info.filename
        parts = name.removesuffix("/").split("/")
        expected_type = stat.S_IFDIR if info.is_dir() else stat.S_IFREG
        if (
            info.orig_filename != name
            or "\\" in name
            or any(part in {"", ".", ".."} for part in parts)
            or parts[0] not in {"PIL", "pillow.libs", SOURCE_INFO[:-1]}
            or stat.S_IFMT(info.external_attr >> 16) not in {0, expected_type}
            or info.compress_type not in {zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED}
            or info.flag_bits & 1
            or (info.is_dir() and info.file_size)
        ):
            raise ValueError("invalid_wheel_member")
        if not info.is_dir():
            members[name] = archive.read(info)
    native_math = {
        name for name in members if name.startswith("PIL/_imagingmath.") and name.endswith(".so")
    }
    if (
        native_math != {pair.member}
        or not {SOURCE_INFO + key for key in ("WHEEL", "METADATA", "RECORD")} <= members.keys()
        or "PIL/_version.py" not in members
        or any(SOURCE_INFO + key in members for key in ("RECORD.jws", "RECORD.p7s"))
    ):
        raise ValueError("unexpected_wheel_inventory")
    _validate_record(members, SOURCE_INFO + "RECORD")
    return members


def transform_wheel(source_filename: str, source: bytes, extension: bytes) -> tuple[str, bytes]:
    """Return the canonical filename and bytes for an exact admitted input pair."""
    pair = next((item for item in PAIRS if item.source_filename == source_filename), None)
    if pair is None:
        raise ValueError("unsupported_source_filename")
    if len(source) > SOURCE_LIMIT or hashlib.sha256(source).hexdigest() != pair.source_sha256:
        raise ValueError("source_identity")
    if (
        len(extension) > EXTENSION_LIMIT
        or hashlib.sha256(extension).hexdigest() != pair.extension_sha256
    ):
        raise ValueError("extension_identity")

    with zipfile.ZipFile(io.BytesIO(source)) as original:
        members = _members(original, pair)
        members[pair.member] = extension
        # PIL._version must continue to agree with the unchanged native imaging core.
        members[SOURCE_INFO + "METADATA"] = _metadata(members[SOURCE_INFO + "METADATA"])
        members[SOURCE_INFO + "WHEEL"] = _wheel(members[SOURCE_INFO + "WHEEL"], pair)
        renamed = {
            name: (
                name.replace(SOURCE_INFO, PRIVATE_INFO, 1) if name.startswith(SOURCE_INFO) else name
            )
            for name in original.namelist()
        }
        record = io.StringIO(newline="")
        writer = csv.writer(record, lineterminator="\n")
        for name, content in members.items():
            if name != SOURCE_INFO + "RECORD":
                writer.writerow((renamed[name], _record_hash(content), len(content)))
        writer.writerow((PRIVATE_INFO + "RECORD", "", ""))
        members[SOURCE_INFO + "RECORD"] = record.getvalue().encode("utf-8")

        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as destination:
            destination.comment = original.comment
            for info in original.infolist():
                item = copy.copy(info)
                item.filename = item.orig_filename = renamed[info.filename]
                item.compress_type = zipfile.ZIP_STORED
                destination.writestr(item, b"" if info.is_dir() else members[info.filename])
    return pair.output_filename, output.getvalue()


def build_wheel(source_wheel: Path, extension: Path, output_dir: Path) -> Path:
    """Write exactly one new wheel under an existing no-follow output directory."""
    filename, payload = transform_wheel(
        source_wheel.name,
        _read_regular(source_wheel, SOURCE_LIMIT),
        _read_regular(extension, EXTENSION_LIMIT),
    )
    directory = _directory_fd(output_dir)
    try:
        descriptor = os.open(
            filename,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=directory,
        )
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.fsync(directory)
    finally:
        os.close(directory)
    return output_dir / filename


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source-wheel", type=Path, required=True)
    parser.add_argument("--extension", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = build_wheel(args.source_wheel, args.extension, args.output_dir)
    except (OSError, ValueError, csv.Error, zipfile.BadZipFile) as exc:
        detail = str(exc) if type(exc) is ValueError else type(exc).__name__
        print(f"ERROR: Pillow backport: {detail}", file=sys.stderr)
        return 1
    print(f"Created {result.name}. Native qualification and publication remain separate.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
