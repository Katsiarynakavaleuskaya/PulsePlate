from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

from scripts.release import reviewer_packet_hashes

REPO_ROOT = Path(__file__).resolve().parents[1]
HASH_RE = re.compile(r"^[0-9a-f]{64}$")


def _write_metadata_pack(repo_root: Path) -> None:
    notes_path = repo_root / "ios/fastlane/metadata/review_information/notes.txt"
    notes_path.parent.mkdir(parents=True, exist_ok=True)
    notes_path.write_text("Reviewer note\r\n", encoding="utf-8")

    privacy_path = repo_root / "ios/fastlane/app_privacy_details.json"
    privacy_path.parent.mkdir(parents=True, exist_ok=True)
    privacy_path.write_text('[{"data_protections":["DATA_NOT_COLLECTED"]}]\n', encoding="utf-8")

    for locale in reviewer_packet_hashes.REQUIRED_LOCALES:
        locale_dir = repo_root / "ios/fastlane/metadata" / locale
        locale_dir.mkdir(parents=True, exist_ok=True)
        for filename in reviewer_packet_hashes.REQUIRED_METADATA_FILES:
            (locale_dir / filename).write_text(
                f"{locale}:{filename}\r\n",
                encoding="utf-8",
            )


def test_canonical_utf8_bytes_normalizes_line_endings_and_trailing_lf() -> None:
    assert reviewer_packet_hashes.canonical_utf8_bytes(b"a\r\nb\rc\n\n") == b"a\nb\nc\n"
    assert reviewer_packet_hashes.canonical_utf8_bytes("wellness".encode("utf-8")) == b"wellness\n"


def test_canonical_utf8_bytes_reports_artifact_path_on_decode_failure() -> None:
    with pytest.raises(UnicodeDecodeError, match="bad.txt as UTF-8"):
        reviewer_packet_hashes.canonical_utf8_bytes(
            b"\xff",
            artifact_path=Path("ios/fastlane/metadata/en-US/bad.txt"),
        )


def test_sha256_contract_is_lowercase_hex_without_prefix() -> None:
    digest = reviewer_packet_hashes.sha256_lower_hex(b"reviewer")

    assert digest == hashlib.sha256(b"reviewer").hexdigest()
    assert HASH_RE.fullmatch(digest)
    assert not digest.startswith("sha256:")


def test_build_contract_emits_schema_hash_fields_and_current_artifact_names(
    tmp_path: Path,
) -> None:
    _write_metadata_pack(tmp_path)

    payload = reviewer_packet_hashes.build_reviewer_packet_hash_contract(tmp_path)
    artifact_paths = {entry["path"] for entry in payload["source_artifacts"]}

    assert payload["schema_version"] == "release-reviewer-packet-hashes.v1"
    assert payload["hash_algorithm"] == "sha256"
    assert payload["canonicalization"] == "utf8-lf-single-trailing-newline"
    assert HASH_RE.fullmatch(payload["reviewer_notes_hash"])
    assert HASH_RE.fullmatch(payload["appstore_metadata_hash"])
    assert "ios/fastlane/metadata/review_information/notes.txt" in artifact_paths
    assert "ios/fastlane/app_privacy_details.json" in artifact_paths
    assert "ios/fastlane/metadata/en-US/name.txt" in artifact_paths
    assert "ios/fastlane/metadata/ru-RU/release_notes.txt" in artifact_paths
    assert "ios/fastlane/metadata/es-ES/support_url.txt" in artifact_paths


def test_reviewer_notes_hash_is_independent_from_metadata_hash(tmp_path: Path) -> None:
    _write_metadata_pack(tmp_path)
    first = reviewer_packet_hashes.build_reviewer_packet_hash_contract(tmp_path)

    notes_path = tmp_path / "ios/fastlane/metadata/review_information/notes.txt"
    notes_path.write_text("Changed reviewer note\n", encoding="utf-8")
    second = reviewer_packet_hashes.build_reviewer_packet_hash_contract(tmp_path)

    assert second["reviewer_notes_hash"] != first["reviewer_notes_hash"]
    assert second["appstore_metadata_hash"] == first["appstore_metadata_hash"]


def test_metadata_hash_is_stable_for_discovery_order_and_changes_on_content(
    tmp_path: Path,
) -> None:
    _write_metadata_pack(tmp_path)
    first = reviewer_packet_hashes.build_reviewer_packet_hash_contract(tmp_path)
    second = reviewer_packet_hashes.build_reviewer_packet_hash_contract(tmp_path)

    assert second["appstore_metadata_hash"] == first["appstore_metadata_hash"]

    metadata_path = tmp_path / "ios/fastlane/metadata/es-ES/keywords.txt"
    metadata_path.write_text("nutrition,wellness,release\n", encoding="utf-8")
    changed = reviewer_packet_hashes.build_reviewer_packet_hash_contract(tmp_path)

    assert changed["appstore_metadata_hash"] != first["appstore_metadata_hash"]
    assert changed["reviewer_notes_hash"] == first["reviewer_notes_hash"]


def test_metadata_artifact_paths_are_sorted_deterministically(tmp_path: Path) -> None:
    _write_metadata_pack(tmp_path)

    paths = reviewer_packet_hashes.metadata_artifact_paths(tmp_path)

    assert paths == sorted(paths, key=lambda path: path.as_posix())


def test_metadata_artifact_paths_reports_all_missing_files(tmp_path: Path) -> None:
    _write_metadata_pack(tmp_path)
    (tmp_path / "ios/fastlane/metadata/en-US/name.txt").unlink()
    (tmp_path / "ios/fastlane/metadata/es-ES/support_url.txt").unlink()

    with pytest.raises(FileNotFoundError) as exc_info:
        reviewer_packet_hashes.metadata_artifact_paths(tmp_path)

    message = str(exc_info.value)
    assert "ios/fastlane/metadata/en-US/name.txt" in message
    assert "ios/fastlane/metadata/es-ES/support_url.txt" in message


def test_schema_file_matches_emitted_payload_shape(tmp_path: Path) -> None:
    _write_metadata_pack(tmp_path)
    payload = reviewer_packet_hashes.build_reviewer_packet_hash_contract(tmp_path)
    schema = json.loads(
        (REPO_ROOT / "docs/release/REVIEWER_PACKET_HASH_CONTRACT.schema.json").read_text(
            encoding="utf-8"
        )
    )

    required = set(schema["required"])
    assert required <= set(payload)
    assert payload["schema_version"] == schema["properties"]["schema_version"]["const"]
    assert payload["hash_algorithm"] == schema["properties"]["hash_algorithm"]["const"]
    assert payload["canonicalization"] == schema["properties"]["canonicalization"]["const"]
    assert HASH_RE.fullmatch(payload["reviewer_notes_hash"])
    assert HASH_RE.fullmatch(payload["appstore_metadata_hash"])


@pytest.mark.parametrize(
    "relative_path",
    [
        "ios/fastlane/metadata/review_information/notes.txt",
        "ios/fastlane/metadata/en-US/name.txt",
        "ios/fastlane/metadata/ru-RU/description.txt",
        "ios/fastlane/metadata/es-ES/release_notes.txt",
    ],
)
def test_landed_appstore_readiness_artifacts_exist(relative_path: str) -> None:
    assert (REPO_ROOT / relative_path).is_file()


# Independent expectations from the approved storefront inventory, never from the registry.
APPLE_CODES = "en-US en-GB ar-SA el it ca zh-Hant nl-NL pl pt-BR pt-PT ru".split()
APPLE_FILES = (
    "name subtitle description keywords promotional_text release_notes "
    "privacy_url support_url marketing_url"
).split()
REGISTRY = Path("scripts/release/apple_locale_targets.json")


@pytest.fixture
def apple_checkout(tmp_path: Path) -> Path:
    (tmp_path / REGISTRY).parent.mkdir(parents=True)
    (tmp_path / REGISTRY).write_bytes((REPO_ROOT / REGISTRY).read_bytes())
    for platform in ("ios", "macos"):
        for code in APPLE_CODES:
            folder = "ru-RU" if code == "ru" else code
            directory = tmp_path / platform / "fastlane/metadata" / folder
            directory.mkdir(parents=True)
            for field in APPLE_FILES:
                value = f"{platform}/{code}/{field}"
                if field.endswith("_url"):
                    value = f"https://example.org/{value}"
                elif field == "name":
                    value = "PulsePlate"
                (directory / f"{field}.txt").write_text(value, encoding="utf-8")
    for resource in "en en-GB ar el it ca zh-Hant nl pl pt-BR pt-PT ru es".split():
        directory = tmp_path / "ios/PulsePlate" / f"{resource}.lproj"
        directory.mkdir(parents=True)
        (directory / "Localizable.strings").write_text(
            '/* FitChef */\n// FitChef\n"fitchef.accessibility_hint" = "Ask the assistant";',
            encoding="utf-8",
        )
        (directory / "InfoPlist.strings").write_text(
            '"NSHealthShareUsageDescription" = "Read";', encoding="utf-8"
        )
    for locale in ("en-US", "ru-RU", "es-ES"):
        pack = tmp_path / "appstore/fitchef" / locale / "metadata/app_store_metadata.json"
        pack.parent.mkdir(parents=True)
        pack.write_text(
            '{"brand_mascot":"FitChef","subtitle":"PulsePlate Assistant",'
            '"description_paragraphs":["Ask the assistant"]}',
            encoding="utf-8",
        )
    report = reviewer_packet_hashes.build_apple_locale_coverage(tmp_path)
    assert report["errors"] == []
    assert report["missing_resources"] == []
    for platform in ("ios", "macos"):
        assert len(report["metadata"][platform]["source_artifacts"]) == 108
    return tmp_path


STRINGS = "ios/PulsePlate/en.lproj/Localizable.strings"
PLIST = "ios/PulsePlate/en.lproj/InfoPlist.strings"
COMPANION = "appstore/fitchef/en-US/metadata/app_store_metadata.json"


@pytest.mark.parametrize(
    ("relative", "before", "after", "diagnostic"),
    [
        pytest.param(
            STRINGS,
            b"Ask the assistant",
            b"Open FitChef now",
            "fitchef.accessibility_hint: stale assistant name",
            id="accessibility",
        ),
        pytest.param(
            COMPANION,
            b"Ask the assistant",
            b"Try FITCHEF today",
            "description_paragraphs: stale assistant name",
            id="companion-description",
        ),
        pytest.param(
            STRINGS,
            b"Ask the assistant",
            b"\xff",
            "invalid strings file",
            id="invalid-utf8",
        ),
        pytest.param(
            COMPANION,
            b'"PulsePlate Assistant"',
            b"5",
            "invalid companion metadata",
            id="non-string-subtitle",
        ),
        pytest.param(
            COMPANION,
            None,
            b"[]",
            "invalid companion metadata",
            id="non-object-metadata",
        ),
        pytest.param(
            PLIST,
            b'Read";',
            b'Read";\n"NSHealthUpdateUsageDescription" = "Write";',
            "forbidden HealthKit write permission",
            id="write-permission",
        ),
    ],
)
def test_apple_display_policy_checks_copy_not_technical_identifiers(
    apple_checkout: Path, relative: str, before: bytes | None, after: bytes, diagnostic: str
) -> None:
    target = apple_checkout / relative
    original = target.read_bytes()
    if before is not None:
        assert original.count(before) == 1
    target.write_bytes(after if before is None else original.replace(before, after))
    report = reviewer_packet_hashes.build_apple_locale_coverage(apple_checkout)
    assert report["errors"] == [f"{relative}: {diagnostic}"]
    assert report["missing_resources"] == []
    assert "Open FitChef now" not in json.dumps(report)
    assert "Try FITCHEF today" not in json.dumps(report)


def test_missing_resource_is_separate_from_package_errors(apple_checkout: Path) -> None:
    relative = "ios/PulsePlate/ca.lproj/Localizable.strings"
    (apple_checkout / relative).unlink()
    report = reviewer_packet_hashes.build_apple_locale_coverage(apple_checkout)
    assert report["errors"] == []
    assert report["missing_resources"] == [relative]


def test_apple_coverage_tracks_only_target_paths_and_hashes(
    apple_checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ios = apple_checkout / "ios/fastlane/metadata"
    (ios / "es-ES").mkdir()
    (ios / "review_information").mkdir()
    args = ["--repo-root", str(apple_checkout), "--apple-locale-coverage"]
    assert reviewer_packet_hashes.main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["errors"] == []
    for platform in ("ios", "macos"):
        data = report["metadata"][platform]
        assert data["present"] == sorted(APPLE_CODES)
        assert data["missing"] == []
        assert {item["path"] for item in data["source_artifacts"]} == {
            f"{platform}/fastlane/metadata/{'ru-RU' if code == 'ru' else code}/{field}.txt"
            for code in APPLE_CODES
            for field in APPLE_FILES
        }
        expected_entries = []
        for code in sorted(APPLE_CODES):
            language = "ru-RU" if code == "ru" else code
            for field in APPLE_FILES:
                relative = f"{platform}/fastlane/metadata/{language}/{field}.txt"
                content = (apple_checkout / relative).read_bytes()
                expected_entries.append(
                    {
                        "kind": "appstore_metadata",
                        "path": relative,
                        "hash": hashlib.sha256(content + b"\n").hexdigest(),
                    }
                )
        assert data["source_artifacts"] == expected_entries
        canonical = json.dumps(expected_entries, sort_keys=True, separators=(",", ":"))
        expected_hash = hashlib.sha256((canonical + "\n").encode()).hexdigest()
        assert data["metadata_hash"] == expected_hash
    (ios / "ca/description.txt").write_text("Revised copy", encoding="utf-8")
    new = reviewer_packet_hashes.build_apple_locale_coverage(apple_checkout)
    assert new["metadata"]["ios"]["metadata_hash"] != report["metadata"]["ios"]["metadata_hash"]
    assert new["metadata"]["macos"] == report["metadata"]["macos"]
    (ios / "ca/description.txt").unlink()
    assert reviewer_packet_hashes.main(args) == 1
    assert "ca/description.txt" in capsys.readouterr().out


def test_apple_inventory_detects_substitution_and_unknown_files(apple_checkout: Path) -> None:
    root = apple_checkout / "macos/fastlane/metadata"
    (root / "ca").rename(root / "es-ES")
    (root / "pt-BR/untracked.txt").write_text("not in manifest", encoding="utf-8")
    (root / "en-GB").rename(root / "en_GB")
    report = reviewer_packet_hashes.build_apple_locale_coverage(apple_checkout)
    assert report["metadata"]["macos"]["missing"] == ["ca", "en-GB"]
    assert not report["metadata"]["ios"]["missing"]
    errors = "\n".join(report["errors"])
    for path in ("macos/ca", "es-ES", "en_GB", "pt-BR/untracked.txt"):
        assert path in errors


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        ('"primary": "en-US"', '"primary": "en-GB"'),
        ('"ca"', '"es-ES"'),
        ('"zh-Hant"', '"zh"'),
        ('"pt-PT"', '"pt-BR"'),
        ('"fastlane": "ru-RU"', '"fastlane": "../ru"'),
        ('"resource": "en"', '"resource": "en", "resource": "en"'),
    ],
)
def test_apple_registry_cannot_authorize_drift(
    apple_checkout: Path, original: str, replacement: str
) -> None:
    candidate = apple_checkout / REGISTRY
    source = candidate.read_text(encoding="utf-8")
    assert original in source
    candidate.write_text(source.replace(original, replacement), encoding="utf-8")
    report = reviewer_packet_hashes.build_apple_locale_coverage(apple_checkout)
    assert "invalid locale registry" in report["errors"][0]


def test_registry_reports_all_expected_fields_without_echoing_inputs(apple_checkout: Path) -> None:
    candidate = apple_checkout / REGISTRY
    record = json.loads(candidate.read_text(encoding="utf-8"))
    record["primary"] = "private-value"
    record["locales"]["private-key"] = record["locales"].pop("ca")
    record["locales"]["ru"]["fastlane"] = "private-path"
    candidate.write_text(json.dumps(record), encoding="utf-8")
    report = reviewer_packet_hashes.build_apple_locale_coverage(apple_checkout)
    assert set(report) == {"errors"}
    assert {error.rsplit(": ", 1)[1] for error in report["errors"]} == {
        "primary",
        "locales.<extra>",
        "locales.ca",
        "locales.ru.fastlane",
    }
    assert "private-" not in json.dumps(report)


def test_apple_inventory_rejects_invalid_fields_and_redacts(apple_checkout: Path) -> None:
    base = apple_checkout / "ios/fastlane/metadata"
    invalid = {
        "en-US/name.txt": b"Another product",
        "ar-SA/subtitle.txt": b" \n",
        "ar-SA/keywords.txt": b"\xff",
        "it/description.txt": b"fitchef private copy",
        "pl/promotional_text.txt": b"x" * (1024 * 1024 + 1),
        "pl/privacy_url.txt": b"http://example.org",
        "pl/support_url.txt": b"https://user@example.org",
        "pl/marketing_url.txt": b"https://example.org:65536",
        "el/support_url.txt": b"https://invalid host",
        "el/privacy_url.txt": b"https://example.org/%zz",
        "pt-PT/support_url.txt": b" https://example.org/help",
        "pt-BR/privacy_url.txt": b"https://example.org/privacy \n",
        "pt-PT/privacy_url.txt": b"https://example.org/privacy\n\n",
        "ca/support_url.txt": b"https://example.org/{locale}/help",
        "ca/privacy_url.txt": b"https://example.org/help?lang={code}",
    }
    (base / "ca/marketing_url.txt").write_text(
        "https://example.org/men%C3%BA?lang=ca&tab=about#faq", encoding="utf-8"
    )
    (base / "pt-BR/support_url.txt").write_bytes(b"https://example.org/help\r\n")
    for path, value in invalid.items():
        (base / path).write_bytes(value)
    report = reviewer_packet_hashes.build_apple_locale_coverage(apple_checkout)
    assert len(report["errors"]) == len(invalid)
    for path in invalid:
        assert any(path in error for error in report["errors"])
    assert "private copy" not in json.dumps(report)
    assert "user@example.org" not in json.dumps(report)


def test_apple_inventory_rejects_links_at_every_level(apple_checkout: Path) -> None:
    root = apple_checkout / "ios/fastlane/metadata"
    for relative in ("en-US/keywords.txt", "it", "macos"):
        path = apple_checkout / relative if relative == "macos" else root / relative
        target = apple_checkout / f"redirected-{path.name}"
        path.rename(target)
        path.symlink_to(target)
    report = reviewer_packet_hashes.build_apple_locale_coverage(apple_checkout)
    errors = "\n".join(report["errors"])
    assert "en-US/keywords.txt" in errors and "ios/it:" in errors
    assert "unsafe or unreadable metadata root" in errors
    assert report["metadata"]["macos"]["missing"] == sorted(APPLE_CODES)
    assert len(report["metadata"]["ios"]["source_artifacts"]) == 98


def test_legacy_cli_preserves_contract(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_metadata_pack(tmp_path)
    module = reviewer_packet_hashes
    assert module.main(["--repo-root", str(tmp_path)]) == 0
    expected = module.build_reviewer_packet_hash_contract(tmp_path)
    assert json.loads(capsys.readouterr().out) == expected
    monkeypatch.setattr(module, "__package__", "")
    with pytest.raises(SystemExit) as err:
        module.main(["--apple-locale-coverage"])
    assert err.value.code == 2


def test_unsupported_catalogs_cannot_pass_silently(apple_checkout: Path) -> None:
    app = apple_checkout / "ios/PulsePlate"
    nested = app / "Strings/fr.lproj"
    nested.mkdir(parents=True)
    for path in (app / "Labels.xcstrings", nested / "Localizable.stringsdict"):
        path.write_text("private content", encoding="utf-8")
    (app / "external").symlink_to(apple_checkout, target_is_directory=True)
    errors = reviewer_packet_hashes.build_apple_locale_coverage(apple_checkout)["errors"]
    assert errors == [
        "ios/PulsePlate/Labels.xcstrings: unsupported localization format",
        "ios/PulsePlate/Strings/fr.lproj/Localizable.stringsdict: unsupported localization format",
        "ios/PulsePlate/external: linked app asset",
    ]
    app.rename(apple_checkout / "moved")
    app.symlink_to(apple_checkout / "moved", target_is_directory=True)
    report = reviewer_packet_hashes.build_apple_locale_coverage(apple_checkout)
    assert "ios/PulsePlate: unreadable app inventory" in report["errors"]
