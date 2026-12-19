#!/usr/bin/env python3
"""Build deterministic App Store reviewer-packet identity hashes."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

if __package__:
    from . import check_ios_appstore_verify as verify

SCHEMA_VERSION = "release-reviewer-packet-hashes.v1"
HASH_ALGORITHM = "sha256"
REVIEWER_NOTES_PATH = Path("ios/fastlane/metadata/review_information/notes.txt")
APP_PRIVACY_CONTEXT_PATH = Path("ios/fastlane/app_privacy_details.json")
METADATA_ROOT = Path("ios/fastlane/metadata")
REQUIRED_LOCALES = ("en-US", "ru-RU", "es-ES")
REQUIRED_METADATA_FILES = (
    "name.txt",
    "subtitle.txt",
    "description.txt",
    "keywords.txt",
    "promotional_text.txt",
    "release_notes.txt",
    "privacy_url.txt",
    "support_url.txt",
    "marketing_url.txt",
)


def canonical_utf8_bytes(raw: bytes, *, artifact_path: Path | None = None) -> bytes:
    """Return canonical UTF-8 bytes for reviewer packet text artifacts."""

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        artifact = artifact_path.as_posix() if artifact_path else "<unknown artifact>"
        raise UnicodeDecodeError(
            exc.encoding,
            exc.object,
            exc.start,
            exc.end,
            f"{exc.reason}; while decoding {artifact} as UTF-8",
        ) from exc
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
    return f"{normalized}\n".encode("utf-8")


def sha256_lower_hex(payload: bytes) -> str:
    """Return lowercase hex using the configured algorithm without a prefix."""

    return hashlib.new(HASH_ALGORITHM, payload).hexdigest()


def hash_text_artifact(path: Path) -> str:
    """Hash one UTF-8 text artifact using reviewer-packet canonicalization."""

    return sha256_lower_hex(canonical_utf8_bytes(path.read_bytes(), artifact_path=path))


def metadata_artifact_paths(repo_root: Path) -> list[Path]:
    """Return canonical localized metadata file paths in deterministic order."""

    paths: list[Path] = []
    missing_paths: list[Path] = []
    for locale in REQUIRED_LOCALES:
        for filename in REQUIRED_METADATA_FILES:
            relative_path = METADATA_ROOT / locale / filename
            absolute_path = repo_root / relative_path
            if not absolute_path.is_file():
                missing_paths.append(relative_path)
                continue
            paths.append(relative_path)
    if missing_paths:
        missing = ", ".join(path.as_posix() for path in missing_paths)
        raise FileNotFoundError(f"Missing App Store metadata artifacts: {missing}")
    return sorted(paths, key=lambda path: path.as_posix())


def _source_entry(kind: str, relative_path: Path, artifact_hash: str) -> dict[str, str]:
    return {
        "kind": kind,
        "path": relative_path.as_posix(),
        "hash": artifact_hash,
    }


def _canonical_json_bytes(payload: Any) -> bytes:
    serialized = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return f"{serialized}\n".encode("utf-8")


def build_reviewer_packet_hash_contract(repo_root: Path) -> dict[str, Any]:
    """Build the PR-1 reviewer-packet hash contract payload."""

    resolved_root = repo_root.resolve()
    reviewer_notes_path = resolved_root / REVIEWER_NOTES_PATH
    if not reviewer_notes_path.is_file():
        raise FileNotFoundError(f"Missing reviewer notes artifact: {REVIEWER_NOTES_PATH}")

    reviewer_notes_hash = hash_text_artifact(reviewer_notes_path)
    metadata_entries = [
        _source_entry(
            "appstore_metadata",
            relative_path,
            hash_text_artifact(resolved_root / relative_path),
        )
        for relative_path in metadata_artifact_paths(resolved_root)
    ]
    metadata_manifest = {
        "canonicalization": "utf8-lf-single-trailing-newline",
        "entries": metadata_entries,
        "schema_version": SCHEMA_VERSION,
    }
    appstore_metadata_hash = sha256_lower_hex(_canonical_json_bytes(metadata_manifest))

    source_artifacts: list[dict[str, str]] = [
        _source_entry("reviewer_notes", REVIEWER_NOTES_PATH, reviewer_notes_hash),
        *metadata_entries,
    ]

    app_privacy_path = resolved_root / APP_PRIVACY_CONTEXT_PATH
    if app_privacy_path.is_file():
        source_artifacts.append(
            _source_entry(
                "app_privacy_context",
                APP_PRIVACY_CONTEXT_PATH,
                hash_text_artifact(app_privacy_path),
            )
        )

    return {
        "schema_version": SCHEMA_VERSION,
        "hash_algorithm": HASH_ALGORITHM,
        "canonicalization": "utf8-lf-single-trailing-newline",
        "reviewer_notes_hash": reviewer_notes_hash,
        "appstore_metadata_hash": appstore_metadata_hash,
        "source_artifacts": source_artifacts,
    }


_TARGETS_PATH = Path("scripts/release/apple_locale_targets.json")
_STOREFRONTS = "en-US en-GB ar-SA el it ca zh-Hant nl-NL pl pt-BR pt-PT ru".split()
_PLATFORMS = ("ios", "macos")


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def _registry_differences(expected: object, actual: object, field: str = "") -> list[str]:
    """Walk only the fixed expected tree. Never echo untrusted names or values."""
    if not isinstance(expected, dict) or not isinstance(actual, dict):
        return [] if expected == actual else [field or "root"]
    prefix = f"{field}." if field else ""
    mismatches = [prefix + "<extra>"] if actual.keys() - expected.keys() else []
    for key, value in expected.items():
        mismatches.extend(_registry_differences(value, actual.get(key), prefix + key))
    return mismatches


def _apple_targets(root: Path, errors: list[str]) -> dict[str, dict[str, str]]:
    """Pin the approved mapping before using any registry value in a path."""
    record = json.loads(verify.apple_text(root, _TARGETS_PATH), object_pairs_hook=_unique_keys)
    resources = {"en-US": "en", "ar-SA": "ar", "nl-NL": "nl"}
    expected = {
        code: {
            "fastlane": "ru-RU" if code == "ru" else code,
            "resource": resources.get(code, code),
        }
        for code in _STOREFRONTS
    }
    contract = {"primary": "en-US", "platforms": list(_PLATFORMS), "locales": expected}
    for field in _registry_differences(contract, record):
        errors.append(f"{_TARGETS_PATH}: invalid locale registry: {field}")
    return expected


def _has_old_name(text: str) -> bool:
    return "fitchef" in unicodedata.normalize("NFKC", text).casefold()


def _valid_https(text: str) -> bool:
    """Check syntax only. Never dereference a release URL."""
    # Restrict release URLs to URI characters. A template such as /{locale}/
    # survives urlsplit but fails URI.parse in the Fastlane metadata validator.
    if re.search(r"[^A-Za-z0-9._~:/?#@!$&'()*+,;=%-]|%(?![0-9a-fA-F]{2})", text):
        return False
    try:
        url = urlsplit(text)
        return (
            url.scheme == "https"
            and url.username is None
            and not url.netloc.endswith(":")
            and url.port != 0
            and bool(url.hostname)
            and all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                for part in (url.hostname or "").split(".")
            )
        )
    except ValueError:
        return False


def _metadata_inventory(
    root: Path, platform: str, targets: dict[str, dict[str, str]], errors: list[str]
) -> dict[str, Any]:
    base = Path(platform) / "fastlane/metadata"
    present: list[str] = []
    missing: list[str] = []
    entries: list[dict[str, str]] = []
    folders = {row["fastlane"] for row in targets.values()}
    # The iOS working tree retains historical Spanish and non-localized notes.
    exceptions = {"es-ES", "review_information"} if platform == "ios" else set()
    try:
        names = verify.apple_names(root, base)
    except FileNotFoundError:
        names = set()
    except (OSError, ValueError):
        errors.append(f"{base}: unsafe or unreadable metadata root")
        names = set()
    for extra in sorted(names - folders - exceptions):
        errors.append(f"{base / extra}: unexpected metadata entry")
    for code, target in sorted(targets.items()):
        relative = base / target["fastlane"]
        if relative.name not in names:
            missing.append(code)
            errors.append(f"{platform}/{code}: {relative}: missing package")
            continue
        try:
            files = verify.apple_names(root, relative)
        except (OSError, ValueError):
            errors.append(f"{platform}/{code}: {relative}: invalid package directory")
            missing.append(code)
            continue
        present.append(code)
        for extra in sorted(files - set(REQUIRED_METADATA_FILES)):
            errors.append(f"{platform}/{code}: {relative / extra}: unexpected file")
        for name in REQUIRED_METADATA_FILES:
            path = relative / name
            label = f"{platform}/{code}: {path}"
            try:
                content = verify.apple_text(root, path)
            except (OSError, ValueError):
                errors.append(f"{label}: missing, unsafe or invalid UTF-8 file")
                continue
            text = content.strip()
            if not text or "\x00" in content:
                errors.append(f"{label}: empty or invalid field")
            elif name == "name.txt" and text != "PulsePlate":
                errors.append(f"{label}: unexpected product name")
            elif name.endswith("_url.txt"):
                if not _valid_https(content.replace("\r\n", "\n").removesuffix("\n")):
                    errors.append(f"{label}: invalid HTTPS URL")
            elif _has_old_name(text):
                errors.append(f"{label}: stale assistant name")
            digest = sha256_lower_hex(canonical_utf8_bytes(content.encode("utf-8")))
            entries.append(_source_entry("appstore_metadata", path, digest))
    return {
        "present": present,
        "missing": missing,
        "source_artifacts": entries,
        "metadata_hash": sha256_lower_hex(_canonical_json_bytes(entries)),
    }


def _check_unsupported_catalogs(root: Path, app: Path, errors: list[str]) -> None:
    """Report unsupported formats instead of silently omitting localized copy."""
    pending = [app]
    while pending:
        folder = pending.pop()
        try:
            with verify.apple_directory(root, folder) as fd, os.scandir(fd) as entries:
                for item in entries:
                    path = folder / item.name
                    if item.is_symlink():
                        errors.append(f"{path}: linked app asset")
                    elif item.name.casefold().endswith((".stringsdict", ".xcstrings")):
                        errors.append(f"{path}: unsupported localization format")
                    elif item.is_dir(follow_symlinks=False):
                        pending.append(path)
        except FileNotFoundError:
            if folder != app:
                errors.append(f"{folder}: incomplete app inventory")
        except OSError:
            errors.append(f"{folder}: unreadable app inventory")


def _check_display_copy(root: Path, resources: set[str], errors: list[str]) -> list[str]:
    """Scan visible values only. Missing UI translations are distinct from store assets."""
    app = Path("ios/PulsePlate")
    _check_unsupported_catalogs(root, app, errors)
    missing: list[str] = []
    for resource in sorted(resources | {"es"}):
        for filename in ("InfoPlist.strings", "Localizable.strings"):
            path = app / f"{resource}.lproj" / filename
            try:
                fields = verify.apple_strings(verify.apple_text(root, path))
            except FileNotFoundError:
                missing.append(path.as_posix())
                continue
            except (OSError, ValueError):
                errors.append(f"{path}: invalid strings file")
                continue
            for key, value in fields.items():
                if key == "NSHealthUpdateUsageDescription":
                    errors.append(f"{path}: forbidden HealthKit write permission")
                if _has_old_name(value):
                    errors.append(f"{path}: {key}: stale assistant name")

    # Bound this check to the existing companion pack's public text fields.
    for locale in verify.FITCHEF_LOCALES:
        path = Path("appstore/fitchef") / locale / "metadata/app_store_metadata.json"
        try:
            pack = json.loads(verify.apple_text(root, path), object_pairs_hook=_unique_keys)
            if not isinstance(pack, dict):
                raise ValueError("expected metadata object")
            visible = (
                "product_name",
                "subtitle",
                "keywords",
                "promo_text",
                "description_paragraphs",
            )
            for key in visible:
                value = pack.get(key, [])
                strings = value if isinstance(value, list) else [value]
                if not all(isinstance(item, str) for item in strings):
                    raise ValueError("invalid public field")
                if any(_has_old_name(item) for item in strings):
                    errors.append(f"{path}: {key}: stale assistant name")
        except FileNotFoundError:
            continue
        except (OSError, ValueError, RecursionError):
            errors.append(f"{path}: invalid companion metadata")
    return missing


def build_apple_locale_coverage(repo_root: Path) -> dict[str, Any]:
    """Inventory a checkout offline. This does not issue a release-readiness result."""
    root = repo_root.resolve()
    errors: list[str] = []
    try:
        targets = _apple_targets(root, errors)
    except (OSError, ValueError, RecursionError):
        return {"errors": [f"{_TARGETS_PATH}: invalid locale registry"]}
    if errors:
        return {"errors": errors}
    metadata = {
        platform: _metadata_inventory(root, platform, targets, errors) for platform in _PLATFORMS
    }
    resources = {row["resource"] for row in targets.values()}
    missing_resources = _check_display_copy(root, resources, errors)
    return {"metadata": metadata, "missing_resources": missing_resources, "errors": sorted(errors)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path.cwd(),
        help="Repository root containing ios/fastlane artifacts.",
    )
    parser.add_argument(
        "--apple-locale-coverage",
        action="store_true",
        help="Audit target packages separately from historical v1 hashes (use python -m).",
    )
    args = parser.parse_args(argv)
    if args.apple_locale_coverage:
        if not __package__:
            parser.error("use python -m scripts.release.reviewer_packet_hashes")
        report = build_apple_locale_coverage(args.repo_root)
        print(json.dumps(report, indent=2, sort_keys=True))
        return int(bool(report["errors"]))
    payload = build_reviewer_packet_hash_contract(args.repo_root)
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
