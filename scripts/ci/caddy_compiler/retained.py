"""Read the single immutable compiler archive from its verified Actions download."""

from __future__ import annotations

import io
from typing import Any
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from scripts.ci import prometheus_source_image as native

ZIP_LIMIT = native.CADDY_RETAINED_COMPILER_BYTES + 1024**2


def compiler_member(raw: bytes, artifact: dict[str, Any]) -> bytes:
    native.require(
        type(raw) is bytes
        and type(artifact["size_in_bytes"]) is int
        and 0 < len(raw) == artifact["size_in_bytes"] <= ZIP_LIMIT
        and artifact["digest"] == "sha256:" + native.sha(raw),
        "compiler_native_zip_digest",
    )
    with ZipFile(io.BytesIO(raw)) as archive:
        members = archive.infolist()
        native.require(
            len(members) == 1
            and members[0].filename == "compiler.oci.tar"
            and members[0].file_size == native.CADDY_RETAINED_COMPILER_BYTES
            and members[0].compress_type in (ZIP_STORED, ZIP_DEFLATED)
            and 0 < members[0].compress_size <= len(raw)
            and not members[0].flag_bits & 1,
            "compiler_single_retained_tar",
        )
        data = archive.read(members[0])
    native.require(
        "sha256:" + native.sha(data) == native.CADDY_RETAINED_COMPILER_SOURCE,
        "compiler_retained_tar_digest",
    )
    return data
