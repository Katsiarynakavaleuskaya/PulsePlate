"""Bind the current Caddy compiler to its archive, image and native containers."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from scripts.ci import prometheus_source_image as native

# The signed Prometheus producer retains the historical Caddy profile. No
# current compiler, publisher or container can select that archive.
CADDY_COMPILER_SOURCE = (
    native.IMAGE_REPOSITORY
    + "@sha256:0a48824ab1969e2aa9fe82800d3961847b8795220ed8ca0bf1c25fcbc3c9fa89"
)
CADDY_RETAINED_COMPILER_SOURCE = (
    "sha256:8af6aae793495e32931a1f56f23cd7eed9b788953ccb8061436b0a88717791e5"
)
CADDY_RETAINED_COMPILER_BYTES = 72208384
CADDY_RETAINED_COMPILER_TAG = "pp2508-caddy-compiler:go1.26.12-alpine3.25"
_CADDY_COMPILER_MANIFEST = CADDY_COMPILER_SOURCE.partition("@")[2]
_CADDY_COMPILER_CONFIG = "sha256:f45c6eb00abf7d47419eb45dd80f361f5a747780adaabe1816a9f4fef1968b7b"
_MANIFEST_BYTES = 1516
_CADDY_RETAINED_DIFF_IDS = [
    "sha256:192ef72f2d77ba1ab2ecf129e48326122398b53a3b67f8b5301e97c807a02eb3",  # pragma: allowlist secret - public compiler layer
    "sha256:5ec647e662fa6ce9f30d9bd610efae60f72f703ef71403b5116e9a43169cb0cc",  # pragma: allowlist secret - public compiler layer
    "sha256:18f594b20d4bda479e13770613eabd4404faa771a028980752b1862dbb0e681e",  # pragma: allowlist secret - public compiler layer
    "sha256:57f53a29b6d96081e8e4b7bf710b895eec3748c3535a113aa15ae4ec84d6dce7",  # pragma: allowlist secret - public compiler layer
    "sha256:5f70bf18a086007016e948b04aed3b82103a36bea41755b6cddfaf10ace3c6ef",  # pragma: allowlist secret - public compiler layer
    "sha256:ed52831b16a28a2c0397196e2d4c1b0d4584bde6afc0caed57896bf850368665",  # pragma: allowlist secret - public compiler layer
]
CADDY_RETAINED_LAYER_COUNT = len(_CADDY_RETAINED_DIFF_IDS)
_CADDY_RETAINED_CONFIG_FIELDS = {
    "Env": [
        "PATH=/go/bin:/usr/local/go/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "GOLANG_VERSION=1.26.12",
        "GOTOOLCHAIN=local",
        "GOPATH=/go",
    ],
    "Cmd": ["/bin/sh"],
    "WorkingDir": "/go",
}
_CADDY_RETAINED_ANNOTATIONS = {
    "io.containerd.image.name": "docker.io/library/" + CADDY_RETAINED_COMPILER_TAG,
    "org.opencontainers.image.created": "2026-12-17T00:00:00Z",
    "org.opencontainers.image.ref.name": "go1.26.12-alpine3.25",
}
ZIP_LIMIT = CADDY_RETAINED_COMPILER_BYTES + 1024**2


def caddy_compiler_manifest(raw: bytes) -> dict[str, Any]:
    """Require the full direct manifest, including all six ordered descriptors."""
    native.require(
        type(raw) is bytes and len(raw) == _MANIFEST_BYTES, "caddy_compiler_direct_manifest_size"
    )
    digest = "sha256:" + native.sha(raw)
    native.require(
        native.IMAGE_REPOSITORY + "@" + digest == CADDY_COMPILER_SOURCE,
        "caddy_compiler_manifest_digest",
    )
    return {"mediaType": native.OCI_MANIFEST, "digest": digest, "size": len(raw)}


def _retained_caddy_relation() -> dict[str, Any]:
    return {
        "profile": "caddy-compiler-retained-oci",
        "representation": "manifest",
        "engine_id": _CADDY_COMPILER_MANIFEST,
        "operand": _CADDY_COMPILER_MANIFEST,
        "config_digest": _CADDY_COMPILER_CONFIG,
        "requested_root": CADDY_RETAINED_COMPILER_SOURCE,
        "manifest": {
            "mediaType": native.OCI_MANIFEST,
            "digest": _CADDY_COMPILER_MANIFEST,
            "size": _MANIFEST_BYTES,
        },
    }


def native_retained_caddy_compiler_identity(
    image: dict[str, Any],
    archive_path: Path,
    manifest_raw: bytes,
    *,
    deadline: float | None = None,
) -> dict[str, Any]:
    """Check the archive, imported image and engine representation before use."""
    native.require(
        archive_path.lstat().st_size == CADDY_RETAINED_COMPILER_BYTES
        and "sha256:"
        + native.file_hash(archive_path, deadline, maximum_bytes=CADDY_RETAINED_COMPILER_BYTES)
        == CADDY_RETAINED_COMPILER_SOURCE,
        "caddy_compiler_retained_archive",
    )
    descriptor = caddy_compiler_manifest(manifest_raw)
    native.require(type(image) is dict, "caddy_compiler_retained_image")
    native.exact_data([image.get("Os"), image.get("Architecture")], ["linux", "amd64"])
    native.exact_data(image.get("Id"), descriptor["digest"])
    native.exact_data(image.get("RepoTags"), [CADDY_RETAINED_COMPILER_TAG])
    repository = CADDY_RETAINED_COMPILER_TAG.partition(":")[0]
    native.exact_data(image.get("RepoDigests"), [repository + "@" + descriptor["digest"]])
    config = image.get("Config")
    fields: dict[str, object] = dict(_CADDY_RETAINED_CONFIG_FIELDS)
    defaults = native._CURRENT_NATIVE_GO_CLASSIC_DEFAULTS
    if isinstance(config, dict) and config.keys() & defaults.keys():
        fields.update(defaults)
    native.exact_data(config, fields)
    native.exact_data(image.get("RootFS"), {"Type": "layers", "Layers": _CADDY_RETAINED_DIFF_IDS})
    native.exact_data(
        image.get("Descriptor"), {**descriptor, "annotations": _CADDY_RETAINED_ANNOTATIONS}
    )
    return _retained_caddy_relation()


def native_container_image_identity(
    actual: dict[str, Any], relation: dict[str, Any], *, expected_source: str
) -> None:
    """Join each created container to the already verified compiler archive."""
    native.require(expected_source == CADDY_RETAINED_COMPILER_SOURCE, "caddy_compiler_source")
    expected = _retained_caddy_relation()
    native.exact_data(relation, expected)
    native.require(
        type(actual) is dict and type(actual.get("Config")) is dict,
        "caddy_compiler_retained_container",
    )
    native.exact_data(actual.get("Image"), expected["operand"])
    native.exact_data(actual["Config"].get("Image"), expected["operand"])
    native.exact_data(
        actual.get("ImageManifestDescriptor"),
        {
            **expected["manifest"],
            "annotations": _CADDY_RETAINED_ANNOTATIONS,
            "platform": {"architecture": "amd64", "os": "linux"},
        },
    )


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
            and members[0].file_size == CADDY_RETAINED_COMPILER_BYTES
            and members[0].compress_type in (ZIP_STORED, ZIP_DEFLATED)
            and 0 < members[0].compress_size <= len(raw)
            and not members[0].flag_bits & 1,
            "compiler_single_retained_tar",
        )
        data = archive.read(members[0])
    native.require(
        "sha256:" + native.sha(data) == CADDY_RETAINED_COMPILER_SOURCE,
        "compiler_retained_tar_digest",
    )
    return data
