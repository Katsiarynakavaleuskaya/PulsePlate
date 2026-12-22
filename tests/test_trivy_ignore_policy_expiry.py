from __future__ import annotations

import asyncio
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

import pytest

from scripts.ci import check_trivy_ignore_policy_expiry as expiry_guard
from scripts.ci import check_trivy_ignore_policy_native as native_policy
from scripts.ci.check_trivy_ignore_policy_expiry import evaluate_policy_file
from tests.fixtures import check_trivy_bookworm_backport as backport_policy

REPO_ROOT = Path(__file__).resolve().parents[1]
POLICY_PATH = REPO_ROOT / "trivy" / "ignore-policy.rego"
TRIVYIGNORE_PATH = REPO_ROOT / ".trivyignore"
SECURITY_DOC_48959_PATH = REPO_ROOT / "docs" / "security" / "CVE-2026-48959-perl-base.md"
SECURITY_DOC_48962_PATH = REPO_ROOT / "docs" / "security" / "CVE-2026-48962-perl-base.md"
SECURITY_DOC_8058_PATH = REPO_ROOT / "docs" / "security" / "CVE-2025-8058-glibc.md"
SECURITY_DOC_ARCHIVE_TAR_PATH = (
    REPO_ROOT / "docs" / "security" / "CVE-2026-archive-tar-perl-runtime-removal.md"
)
SECURITY_DOC_SQLITE_PATH = REPO_ROOT / "docs" / "security" / "CVE-2026-sqlite-runtime-removal.md"
SECURITY_DOC_GPGV_24882_PATH = REPO_ROOT / "docs" / "security" / "CVE-2026-24882-gpgv.md"
SECURITY_DOC_GPGV_24883_PATH = REPO_ROOT / "docs" / "security" / "CVE-2026-24883-gpgv.md"
SECURITY_DOC_GZIP_PATH = REPO_ROOT / "docs" / "security" / "CVE-2026-41992-gzip.md"
SECURITY_DOC_FARADAY_PATH = REPO_ROOT / "docs" / "security" / "CVE-2026-54297-faraday-fastlane.md"
SECURITY_DOC_REACT_ROUTER_RSC_PATH = (
    REPO_ROOT / "docs" / "security" / "GHSA-qwww-vcr4-c8h2-react-router.md"
)
SECURITY_DOC_OPENSSL_14456_PATH = REPO_ROOT / "docs" / "security" / "CVE-2026-14456-openssl.md"
BACKLOG_PATH = REPO_ROOT / "docs" / "roadmap" / "BACKLOG_LEDGER.md"
LOCAL_ONLY_SCAN_DIRS = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "artifacts",
    "build",
    "dist",
    "node_modules",
    "worktrees",
}

REMOVED_PERL_RUNTIME_CVES = (
    "CVE-2023-31484",
    "CVE-2023-31486",
    "CVE-2025-40909",
    "CVE-2026-48959",
    "CVE-2026-48962",
    "CVE-2026-9538",
    "CVE-2026-42497",
    "CVE-2026-8376",
    "CVE-2026-42496",
)
REMEDIATED_SQLITE_CVES = (
    "CVE-2025-7458",
    "CVE-2025-6965",
    "CVE-2025-29088",
    "CVE-2026-11822",
    "CVE-2026-11824",
)
REMOVED_PRODUCTION_TOOLING_CVES = (
    "CVE-2022-3219",
    "CVE-2026-24882",
    "CVE-2026-24883",
    "CVE-2025-68972",
    "CVE-2025-68973",
    "CVE-2025-9820",
    "CVE-2025-30258",
)
REMOVED_ACL_ATTR_CVES = (
    "CVE-2026-54369",
    "CVE-2026-54371",
)
REMOVED_GZIP_CVES = ("CVE-2026-41992",)
REMOVED_ACL_ATTR_PACKAGES = (
    "libacl1",
    "libattr1",
)
_CANONICAL_RSC_RULE_BODY = "\n".join(
    (
        '\tinput.VulnerabilityID == "GHSA-qwww-vcr4-c8h2"',
        '\tinput.PkgName == "react-router"',
        '\tinput.InstalledVersion == "7.18.1"',
        '\tinput.PkgID == "react-router@7.18.1"',
        '\tinput.FixedVersion == "8.3.0"',
    )
)


def _policy_text() -> str:
    return POLICY_PATH.read_text(encoding="utf-8")


def _ledger_perl_entry() -> str:
    backlog_text = BACKLOG_PATH.read_text(encoding="utf-8")
    ledger_start = backlog_text.index('<a id="ledger-p1-container-perl-cve-remediation"></a>')
    next_anchor = backlog_text.find("<a id=", ledger_start + 1)
    ledger_end = next_anchor if next_anchor != -1 else len(backlog_text)
    return backlog_text[ledger_start:ledger_end]


def _ledger_gpgv_entry() -> str:
    backlog_text = BACKLOG_PATH.read_text(encoding="utf-8")
    ledger_start = backlog_text.index(
        "- [x] Remove Trivy suppression for gpgv CVE (CVE-2026-24883)"
    )
    next_item = backlog_text.find("\n- [", ledger_start + 1)
    ledger_end = next_item if next_item != -1 else len(backlog_text)
    return backlog_text[ledger_start:ledger_end]


def _ledger_gzip_entry() -> str:
    backlog_text = BACKLOG_PATH.read_text(encoding="utf-8")
    ledger_start = backlog_text.index('<a id="ledger-p1-container-gzip-cve-remediation"></a>')
    next_anchor = backlog_text.find("<a id=", ledger_start + 1)
    ledger_end = next_anchor if next_anchor != -1 else len(backlog_text)
    return backlog_text[ledger_start:ledger_end]


def _ledger_faraday_entry() -> str:
    backlog_text = BACKLOG_PATH.read_text(encoding="utf-8")
    ledger_start = backlog_text.index(
        '<a id="ledger-p1-remove-trivy-suppression-faraday-cve-2026-54297"></a>'
    )
    next_anchor = backlog_text.find("<a id=", ledger_start + 1)
    ledger_end = next_anchor if next_anchor != -1 else len(backlog_text)
    return backlog_text[ledger_start:ledger_end]


def _ledger_react_router_entry() -> str:
    backlog_text = BACKLOG_PATH.read_text(encoding="utf-8")
    ledger_start = backlog_text.index('<a id="ledger-p1-react-router-rsc-advisory-monitor"></a>')
    next_anchor = backlog_text.find("<a id=", ledger_start + 1)
    ledger_end = next_anchor if next_anchor != -1 else len(backlog_text)
    return backlog_text[ledger_start:ledger_end]


def _ledger_openssl_14456_entry() -> str:
    backlog_text = BACKLOG_PATH.read_text(encoding="utf-8")
    ledger_start = backlog_text.index(
        '<a id="ledger-p1-remove-trivy-suppression-openssl-cve-2026-14456"></a>'
    )
    current_item = backlog_text.index("\n- [", ledger_start + 1)
    next_item = backlog_text.find("\n- [", current_item + 1)
    ledger_end = next_item if next_item != -1 else len(backlog_text)
    return backlog_text[ledger_start:ledger_end]


def _repository_gemfile_locks(repo_root: Path) -> list[Path]:
    """Return repository lockfiles without descending into local-only trees."""

    lockfiles: list[Path] = []

    def raise_traversal_error(error: OSError) -> None:
        raise error

    for root, dirnames, filenames in os.walk(repo_root, onerror=raise_traversal_error):
        dirnames[:] = sorted(dirname for dirname in dirnames if dirname not in LOCAL_ONLY_SCAN_DIRS)
        if "Gemfile.lock" in filenames:
            lockfiles.append(Path(root) / "Gemfile.lock")
    return sorted(lockfiles)


@pytest.mark.parametrize("today", [date(2026, 10, 5), date(2026, 10, 6)])
def test_historical_review_deadline_remains_inclusive(tmp_path: Path, today: date) -> None:
    policy = tmp_path / "historical.rego"
    policy.write_text(
        "package trivy\n# Suppression expires: 2026-10-07 (manual removal)\n"
        "# Review-by: 2026-10-05 (manual removal)\n"
        "# Review-by: 2026-10-07 (manual removal)\ndefault ignore := false\n"
    )
    expected = (
        [
            f"Stale Trivy suppression review date: {policy}:3 "
            f"(review-by 2026-10-05, today {today})"
        ]
        if today == date(2026, 10, 6)
        else []
    )
    assert evaluate_policy_file(policy, today=today) == expected


@pytest.mark.parametrize("day", [7, 8])
def test_historical_util_linux_review_is_distinct_from_shared_expiry(
    tmp_path: Path, day: int
) -> None:
    policy = tmp_path / "historical-util-review.rego"
    policy.write_text(
        "package trivy\n# Suppression expires: 2026-10-30 (manual removal)\n"
        "# Review-by: 2026-10-07 (manual removal)\ndefault ignore := false\n"
    )
    expected = (
        []
        if day == 7
        else [
            f"Stale Trivy suppression review date: {policy}:3 "
            "(review-by 2026-10-07, today 2026-10-08)"
        ]
    )
    assert evaluate_policy_file(policy, today=date(2026, 10, day)) == expected


@pytest.mark.parametrize("expiry_day,next_day", [(7, 8), (30, 31)])
def test_historical_and_candidate_hard_expiry_isolated_from_reviews(
    tmp_path: Path, expiry_day: int, next_day: int
) -> None:
    policy = tmp_path / "expiry.rego"
    policy.write_text(
        "package trivy\n"
        f"# Suppression expires: 2026-10-{expiry_day:02d} (manual removal)\n"
        "# Review-by: 2099-01-01 (manual removal)\ndefault ignore := false\n"
    )
    assert evaluate_policy_file(policy, today=date(2026, 10, expiry_day)) == []
    failures = evaluate_policy_file(policy, today=date(2026, 10, next_day))
    assert len(failures) == 1
    assert "Expired Trivy ignore policy" in failures[0]


@pytest.mark.parametrize("day", [6, 8, 21, 22, 30, 31])
def test_active_review_and_expiry_remain_conjunctive(tmp_path: Path, day: int) -> None:
    policy = tmp_path / "active.rego"
    policy.write_text(
        "package trivy\n\nimport rego.v1\n"
        "# Suppression expires: 2026-10-30 (manual removal)\n"
        + "# Review-by: 2026-10-21 (manual removal)\n" * 3
        + 'default ignore := false\nignore if {\n\tinput.VulnerabilityID == "CVE-0000-0000"\n}\n',
        encoding="utf-8",
    )
    policy_lines = policy.read_text(encoding="utf-8").splitlines()
    assert [line for line in policy_lines if line.startswith("# Review-by:")] == [
        "# Review-by: 2026-10-21 (manual removal)"
    ] * 3
    failures = evaluate_policy_file(policy, today=date(2026, 10, day))
    if day <= 21:
        assert failures == []
    elif day <= 30:
        review_lines = [
            number
            for number, line in enumerate(policy_lines, start=1)
            if line.startswith("# Review-by:")
        ]
        assert failures == [
            f"Stale Trivy suppression review date: {policy}:{number} "
            f"(review-by 2026-10-21, today 2026-10-{day:02d})"
            for number in review_lines
        ]
    else:
        assert any("Expired Trivy ignore policy" in failure for failure in failures)


def test_trivy_policy_guard_accepts_unexpired_policy_and_review_dates(tmp_path: Path) -> None:
    policy = tmp_path / "ignore-policy.rego"
    policy.write_text(
        "\n".join(
            [
                "package trivy",
                "# Suppression expires: 2026-05-27 (manual removal)",
                "# Review-by: 2026-05-27 (manual removal)",
                "default ignore := false",
            ]
        ),
        encoding="utf-8",
    )

    assert evaluate_policy_file(policy, today=date(2026, 5, 19)) == []


@pytest.mark.parametrize("review", ("", "# Review-by:\n", "# Review-by: next-week\n"))
def test_active_policy_requires_a_valid_nonempty_review_bound(tmp_path: Path, review: str) -> None:
    policy = tmp_path / "active.rego"
    policy.write_text(
        "package trivy\n\nimport rego.v1\n\n"
        "# Suppression expires: 2099-01-01\n"
        + review
        + 'default ignore := false\nignore if {\n    input.VulnerabilityID == "CVE-0000-0000"\n}\n',
        encoding="utf-8",
    )
    assert evaluate_policy_file(policy, today=date(2026, 10, 7)) == [
        f"Missing 'Review-by: YYYY-MM-DD' in {policy}"
    ]


@pytest.mark.parametrize(
    "decoy",
    (
        "\n".join(
            (
                "decoy := `",
                "# Suppression expires: 2000-01-01 decoy",
                "# Review-by: 2000-01-01 decoy",
                "`",
            )
        ),
        "\n".join(
            (
                'expiry_decoy := "# Suppression expires: 2000-01-01 decoy"',
                'review_decoy := "# Review-by: 2000-01-01 decoy"',
            )
        ),
    ),
)
def test_trivy_policy_dates_ignore_raw_and_quoted_string_decoys(
    tmp_path: Path,
    decoy: str,
) -> None:
    policy = tmp_path / "ignore-policy.rego"
    policy.write_text(
        "\n".join(
            (
                "package trivy",
                decoy,
                "# Suppression expires: 2099-01-01 (manual removal)",
                "# Review-by: 2099-01-01 (manual removal)",
                "default ignore := false",
            )
        ),
        encoding="utf-8",
    )

    assert evaluate_policy_file(policy, today=date(2026, 5, 19)) == []


def test_trivy_policy_guard_fails_stale_review_by_dates(tmp_path: Path) -> None:
    policy = tmp_path / "ignore-policy.rego"
    policy.write_text(
        "\n".join(
            [
                "package trivy",
                "# Suppression expires: 2026-05-27 (manual removal)",
                "# Review-by: 2026-05-18 (manual removal)",
                "default ignore := false",
            ]
        ),
        encoding="utf-8",
    )

    failures = evaluate_policy_file(policy, today=date(2026, 5, 19))

    assert failures == [
        f"Stale Trivy suppression review date: {policy}:3 "
        "(review-by 2026-05-18, today 2026-05-19)"
    ]


def test_trivy_policy_guard_still_rejects_multiple_file_expiry_markers(tmp_path: Path) -> None:
    policy = tmp_path / "ignore-policy.rego"
    policy.write_text(
        "\n".join(
            [
                "package trivy",
                "# Suppression expires: 2026-05-27 (manual removal)",
                "# Suppression expires: 2026-06-27 (manual removal)",
                "# Review-by: 2026-05-27 (manual removal)",
                "default ignore := false",
            ]
        ),
        encoding="utf-8",
    )

    failures = evaluate_policy_file(policy, today=date(2026, 5, 19))

    assert failures == [
        f"Multiple 'Suppression expires: YYYY-MM-DD' entries found in {policy}; "
        "expected exactly one expiry per policy file"
    ]


def test_trivy_policy_guard_reports_invalid_review_by_dates(tmp_path: Path) -> None:
    policy = tmp_path / "ignore-policy.rego"
    policy.write_text(
        "\n".join(
            [
                "package trivy",
                "# Suppression expires: 2026-05-27 (manual removal)",
                "# Review-by: 2026-13-99 (manual removal)",
                "default ignore := false",
            ]
        ),
        encoding="utf-8",
    )

    failures = evaluate_policy_file(policy, today=date(2026, 5, 19))

    assert failures == [
        f"Invalid 'Review-by' date in {policy}:3: 2026-13-99 (month must be in 1..12)"
    ]


def test_trivy_policy_guard_reports_invalid_file_expiry_dates(tmp_path: Path) -> None:
    policy = tmp_path / "ignore-policy.rego"
    policy.write_text(
        "\n".join(
            [
                "package trivy",
                "# Suppression expires: 2026-13-99 (manual removal)",
                "# Review-by: 2026-05-27 (manual removal)",
                "default ignore := false",
            ]
        ),
        encoding="utf-8",
    )

    failures = evaluate_policy_file(policy, today=date(2026, 5, 19))

    assert failures == [
        f"Invalid 'Suppression expires' date in {policy}:2: 2026-13-99 " "(month must be in 1..12)"
    ]


def test_removed_perl_runtime_cves_are_not_suppressed_in_rego_policy() -> None:
    policy = _policy_text()

    for cve in (
        REMOVED_PERL_RUNTIME_CVES
        + REMEDIATED_SQLITE_CVES
        + REMOVED_PRODUCTION_TOOLING_CVES
        + REMOVED_ACL_ATTR_CVES
        + REMOVED_GZIP_CVES
    ):
        assert cve not in policy
    assert "perl-base" not in policy
    assert "perl-modules" not in policy
    assert "libsqlite3-0" not in policy
    for package in REMOVED_ACL_ATTR_PACKAGES:
        assert package not in policy
    assert "gzip" not in policy


def test_remediated_container_cves_are_not_broadly_ignored_in_trivyignore() -> None:
    trivyignore = TRIVYIGNORE_PATH.read_text(encoding="utf-8")

    assert "CVE-2025-8058" not in trivyignore
    assert "CVE-2025-8869" not in trivyignore
    for cve in (
        REMOVED_PERL_RUNTIME_CVES
        + REMEDIATED_SQLITE_CVES
        + REMOVED_PRODUCTION_TOOLING_CVES
        + REMOVED_ACL_ATTR_CVES
        + REMOVED_GZIP_CVES
    ):
        assert cve not in trivyignore
    assert "SQLite" not in trivyignore
    assert "libsqlite3-0" not in trivyignore
    for package in REMOVED_ACL_ATTR_PACKAGES:
        assert package not in trivyignore
    assert "gzip" not in trivyignore
    assert "gpgv retained as Debian system dependency" not in trivyignore
    assert "libgnutls30 is installed in the Debian production image" not in trivyignore


def test_perl_runtime_removal_docs_and_backlog_coupling() -> None:
    doc_48959 = SECURITY_DOC_48959_PATH.read_text(encoding="utf-8")
    doc_48962 = SECURITY_DOC_48962_PATH.read_text(encoding="utf-8")
    archive_doc = SECURITY_DOC_ARCHIVE_TAR_PATH.read_text(encoding="utf-8")
    ledger_entry = _ledger_perl_entry()

    for doc_text in (doc_48959, doc_48962, archive_doc):
        assert "fixed by production package removal" in doc_text
        assert "perl-base" in doc_text
        assert "perl-modules-5.36" in doc_text
        assert "trivy/ignore-policy.rego" in doc_text
        assert "removed" in doc_text
        assert "temporary, exact Trivy Rego policy suppression" not in doc_text
        assert "fixed version remains unavailable" not in doc_text

    for cve in ("CVE-2026-48959", "CVE-2026-48962"):
        assert cve in doc_48959 + doc_48962
    for cve in ("CVE-2026-9538", "CVE-2026-42497", "CVE-2026-8376", "CVE-2026-42496"):
        assert cve in archive_doc
        assert cve in ledger_entry

    assert "Status: In progress" in ledger_entry
    assert "package removal from the production target" in ledger_entry
    assert ".trivyignore" in ledger_entry
    assert "trivy/ignore-policy.rego" in ledger_entry


def test_glibc_cve_2025_8058_doc_records_package_update_not_ignore() -> None:
    doc_text = SECURITY_DOC_8058_PATH.read_text(encoding="utf-8")

    assert "CVE-2025-8058" in doc_text
    assert "fixed by package update" in doc_text
    assert "2.36-9+deb12u13" in doc_text
    assert "Dockerfile" in doc_text
    assert ".trivyignore" in doc_text
    assert "removed" in doc_text


def test_sqlite_runtime_doc_records_source_update_and_package_removal() -> None:
    doc_text = SECURITY_DOC_SQLITE_PATH.read_text(encoding="utf-8")

    for cve in ("CVE-2026-11822", "CVE-2026-11824"):
        assert cve in doc_text
    for prior_cve in ("CVE-2025-7458", "CVE-2025-6965", "CVE-2025-29088"):
        assert prior_cve in doc_text
    assert "fixed by source update and production package removal" in doc_text
    assert "sqlite-autoconf-3530200.tar.gz" in doc_text
    sqlite_sha3 = "".join(
        (
            "025328da",
            "165109f4",
            "8abccc6e",
            "74785080",
            "60804412",
            "bed2bd81",
            "d47e98ba",
            "1b72983b",
        )
    )
    assert sqlite_sha3 in doc_text
    current = doc_text.split("## Current source and runtime floor", 1)[1]
    manifest = json.loads((REPO_ROOT / "scripts/ci/docker_source_artifacts.json").read_text())
    source = next(item for item in manifest["artifacts"] if item["name"] == "sqlite-autoconf")
    assert source["url"] in current
    assert "".join(source["sha3_256_parts"]) in current
    dockerfile = (REPO_ROOT / "Dockerfile").read_text()
    assert f'COPY build/docker-sources/{source["filename"]} ' in dockerfile
    assert "if version < (3, 54, 1):" in dockerfile
    assert "sqlite3.sqlite_version >= 3.54.1" in current
    assert "libsqlite3-0" in doc_text
    assert ".trivyignore" in doc_text
    assert "removed" in doc_text


def test_gpgv_docs_and_backlog_record_production_package_removal() -> None:
    docs_text = "\n".join(
        (
            SECURITY_DOC_GPGV_24882_PATH.read_text(encoding="utf-8"),
            SECURITY_DOC_GPGV_24883_PATH.read_text(encoding="utf-8"),
        )
    )
    ledger_entry = _ledger_gpgv_entry()

    for cve in ("CVE-2026-24882", "CVE-2026-24883"):
        assert cve in docs_text
    assert "RESOLVED for the production Docker target by package removal" in docs_text
    assert "The final `production` Docker target no longer retains `gpgv`" in docs_text
    assert "old waiver posture" in docs_text
    assert "Removing `gpgv` would break the base system" not in docs_text
    assert "Why This CVE is Suppressed" not in docs_text

    assert "Status: Closed by production package removal" in ledger_entry
    assert "codex/fix-main-trivy-container-cves" in ledger_entry
    assert "Final production image removes `gpgv`" in ledger_entry
    assert "do not suppress CVE-2026-24883" in ledger_entry


def test_gzip_docs_and_backlog_record_production_package_removal() -> None:
    doc_text = SECURITY_DOC_GZIP_PATH.read_text(encoding="utf-8")
    ledger_entry = _ledger_gzip_entry()

    assert "CVE-2026-41992" in doc_text
    assert "RESOLVED for the production Docker target by package removal" in doc_text
    assert "The final `production` Docker target no longer retains `gzip`" in doc_text
    assert "`gzip`, `gunzip`, and `zcat`" in doc_text
    assert "Python stdlib `gzip`" in doc_text
    assert "old waiver posture" in doc_text
    assert "Why This CVE is Suppressed" not in doc_text
    assert "temporary, exact Trivy Rego policy suppression" not in doc_text

    assert "Container image gzip CVE remediation (CVE-2026-41992)" in ledger_entry
    assert "codex/fix-main-docker-publish-" in ledger_entry
    assert "gzip-cve-2026-41992" in ledger_entry
    assert "Production image removes `gzip`" in ledger_entry
    assert "do not suppress CVE-2026-41992" in ledger_entry


def test_faraday_fastlane_suppression_removed_after_scanner_lag_resolved() -> None:
    policy = _policy_text()
    trivyignore = TRIVYIGNORE_PATH.read_text(encoding="utf-8")
    ledger_entry = _ledger_faraday_entry()

    for suppressed_text in (policy, trivyignore):
        assert "CVE-2026-54297" not in suppressed_text
        assert "GHSA-98m9-hrrm-r99r" not in suppressed_text
        assert "faraday@1.10.5" not in suppressed_text
        assert "faraday@1.10.6" not in suppressed_text
        assert "pkg:gem/faraday" not in suppressed_text

    assert "Remove Trivy suppression for Ruby Faraday CVE-2026-54297" in ledger_entry
    assert "- [x] P1: Remove Trivy suppression for Ruby Faraday CVE-2026-54297" in ledger_entry
    assert "codex/dependency-cleanup-faraday-runtime-drift" in ledger_entry
    assert "codex/fix-trivy-ignore-policy-expiry" in ledger_entry
    assert "faraday@1.10.6" in ledger_entry
    assert "temporary scanner-lag suppression was removed" in ledger_entry


def test_faraday_fastlane_doc_records_scanner_lag_removal() -> None:
    doc_text = SECURITY_DOC_FARADAY_PATH.read_text(encoding="utf-8")

    assert "temporary Trivy scanner-lag" in doc_text
    assert "suppression for `faraday@1.10.6` was removed" in doc_text
    assert "faraday@1.10.6" in doc_text
    assert "fastlane (2.237.0)" in doc_text
    assert "Fixed versions per advisory: `1.10.6` and `2.14.3`" in doc_text
    assert "2026-07-05 recheck" in doc_text
    assert "no longer reported any HIGH/CRITICAL finding" in doc_text
    assert "skip-dirs: trivy" in doc_text
    assert "transient upstream `trivy/go.mod`" in doc_text
    assert "`trivy/ignore-policy.rego`" in doc_text
    assert (
        "`docs/roadmap/BACKLOG_LEDGER.md#ledger-p1-remove-trivy-suppression-faraday-cve-2026-54297`"
        in doc_text
    )


def test_faraday_1_10_6_is_only_locked_in_ios_fastlane_lockfile() -> None:
    matching_lockfiles: list[str] = []

    # Prune volatile dependency trees before descent. Python 3.11's ``Path.rglob``
    # can raise FileNotFoundError when a parallel OpenAPI test replaces
    # ``frontend/node_modules`` with ``npm ci``.
    for lockfile in _repository_gemfile_locks(REPO_ROOT):
        relative = lockfile.relative_to(REPO_ROOT)
        lockfile_text = lockfile.read_text(encoding="utf-8")
        assert "    faraday (1.10.5)" not in lockfile_text
        if "    faraday (1.10.6)" in lockfile_text:
            matching_lockfiles.append(relative.as_posix())

    assert sorted(matching_lockfiles) == ["ios/Gemfile.lock"]


def test_gemfile_scan_preserves_retained_local_artifacts(tmp_path: Path) -> None:
    ios_lock = tmp_path / "ios" / "Gemfile.lock"
    ios_lock.parent.mkdir()
    ios_lock.write_text("    faraday (1.10.6)\n", encoding="utf-8")
    retained_lock = (
        tmp_path / "artifacts" / "orchestration" / "experiments" / "retained" / "Gemfile.lock"
    )
    retained_lock.parent.mkdir(parents=True)
    retained_lock.write_text("creative evidence\n", encoding="utf-8")

    lockfiles = _repository_gemfile_locks(tmp_path)

    assert [path.relative_to(tmp_path).as_posix() for path in lockfiles] == ["ios/Gemfile.lock"]


def test_gemfile_scan_fails_closed_on_traversal_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def deny_traversal(_path: object) -> None:
        raise PermissionError("lockfile traversal denied")

    monkeypatch.setattr(os, "scandir", deny_traversal)

    with pytest.raises(PermissionError, match="lockfile traversal denied"):
        _repository_gemfile_locks(tmp_path)


@pytest.mark.parametrize(
    "cve,exclusive_helpers",
    (
        ("CVE-2026-27171", ("cve_2026_27171_version_match", "cve_2026_27171_pkgid_match")),
        (
            "CVE-2025-69720",
            (
                "cve_2025_69720_pkg_match",
                "cve_2025_69720_version_match",
                "cve_2025_69720_pkgid_match",
            ),
        ),
        ("CVE-2026-84782", ("cve_2026_84782_pkgid_match",)),
    ),
)
def test_retired_r1_families_and_exclusive_helpers_are_absent(
    cve: str, exclusive_helpers: tuple[str, ...]
) -> None:
    policy = _policy_text()
    assert cve not in policy
    assert all(helper not in policy for helper in exclusive_helpers)


def _native_report_output(finding: dict[str, object], count: int) -> bytes:
    report = json.loads(native_policy._report_bytes(finding))
    if count == 0:
        del report["Results"][0]["Vulnerabilities"]
    elif finding.get("FixedVersion") in (None, ""):
        report["Results"][0]["Vulnerabilities"][0].pop("FixedVersion", None)
    return json.dumps(report).encode()


def test_exact_terminal_policy_is_expiry_free_at_current_and_forecast(tmp_path: Path) -> None:
    policy = tmp_path / "terminal.rego"
    policy.write_bytes(b"package trivy\n\nimport rego.v1\n\ndefault ignore := false\n")
    for today in (date(2026, 10, 21), date(2026, 10, 25), date(2027, 1, 1)):
        assert evaluate_policy_file(policy, today=today) == []


@pytest.mark.parametrize(
    "body",
    (
        b"default ignore := false\n",
        b"package trivy\n\ndefault ignore := false\n",
        b"package trivy\n\nimport rego.v1\n\ndefault ignore := false\n# extra\n",
        b"package trivy\n\nimport rego.v1\n\ndefault ignore := false\nother := true\n",
        b"package trivy\n\nimport rego.v1\n\ndefault ignore := false\nignore if { true }\n",
        b"package trivy\r\n\r\nimport rego.v1\r\n\r\ndefault ignore := false\r\n",
        b"\xff",
    ),
)
def test_partial_or_extra_policy_has_no_terminal_exemption(tmp_path: Path, body: bytes) -> None:
    policy = tmp_path / "policy.rego"
    policy.write_bytes(body)
    assert evaluate_policy_file(policy, today=date(2026, 10, 6))


def test_terminal_text_cannot_replace_missing_or_unreadable_policy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    canonical = "package trivy\n\nimport rego.v1\n\ndefault ignore := false\n"
    policy = tmp_path / "missing.rego"
    assert evaluate_policy_file(policy, today=date(2026, 10, 6), text=canonical)
    policy.write_text(canonical)

    def unreadable(path: Path) -> bytes:
        raise PermissionError("unreadable policy")

    monkeypatch.setattr(Path, "read_bytes", unreadable)
    assert evaluate_policy_file(policy, today=date(2026, 10, 6), text=canonical)


@pytest.mark.parametrize("fixed", (None, ""))
def test_native_retained_finding_uses_real_fixedversion_omission(fixed: object) -> None:
    finding = {**native_policy._cases()[0][1], "FixedVersion": fixed}
    native_policy._validate_output(_native_report_output(finding, 1), finding, 1)
    raw = json.loads(_native_report_output(finding, 1))
    raw["Results"][0]["Vulnerabilities"][0]["PkgID"] = "different@0"
    with pytest.raises(ValueError, match="different finding identity"):
        native_policy._validate_output(json.dumps(raw).encode(), finding, 1)


def test_native_trivy_case_inventory_is_exact_and_bounded() -> None:
    cases = native_policy._cases()

    assert len(native_policy.TUPLES) == 5
    assert len(cases) == 45
    assert len({case_id for case_id, _, _ in cases}) == 45
    assert {case_id.rsplit("/", 1)[1] for case_id, _, _ in cases} == {
        "missing",
        "empty",
        "null",
        "nonempty",
        "wrong-cve",
        "wrong-package",
        "wrong-version",
        "wrong-pkgid",
        "integer",
    }
    assert [finding["PkgName"] for _, finding, _ in cases[::9]] == [
        "zlib1g",
        "libncursesw6",
        "libtinfo6",
        "ncurses-base",
        "ncurses-bin",
    ]
    assert all(expected is None for _, _, expected in cases[8::9])


def test_native_trivy_policy_copy_rejects_symlink_hardlink_and_drift(tmp_path: Path) -> None:
    source = tmp_path / "source.rego"
    scan_copy = tmp_path / "scan.rego"
    source.write_bytes(b"package trivy\n")
    scan_copy.write_bytes(source.read_bytes())
    native_policy._verify_policy_copy(source, scan_copy)

    scan_copy.write_bytes(b"different")
    with pytest.raises(ValueError, match="differs"):
        native_policy._verify_policy_copy(source, scan_copy)
    scan_copy.unlink()
    scan_copy.symlink_to(source)
    with pytest.raises(ValueError, match="real single-link"):
        native_policy._verify_policy_copy(source, scan_copy)
    scan_copy.unlink()
    os.link(source, scan_copy)
    with pytest.raises(ValueError, match="real single-link"):
        native_policy._verify_policy_copy(source, scan_copy)
    scan_copy.unlink()
    with pytest.raises(ValueError, match="Unable to read"):
        native_policy._verify_policy_copy(source, scan_copy)


def test_native_trivy_binary_requires_real_absolute_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(native_policy.shutil, "which", lambda _name: None)
    with pytest.raises(ValueError, match="missing"):
        native_policy._trivy_binary()

    binary = tmp_path / "trivy"
    binary.write_bytes(b"synthetic executable")
    monkeypatch.setattr(native_policy.shutil, "which", lambda _name: str(binary))
    with pytest.raises(ValueError, match="not an executable"):
        native_policy._trivy_binary()
    binary.chmod(0o700)
    monkeypatch.setattr(
        native_policy, "LINUX_X86_64_TRIVY_SHA256", hashlib.sha256(binary.read_bytes()).hexdigest()
    )
    monkeypatch.setattr(native_policy.sys, "platform", "linux")
    monkeypatch.setattr(native_policy.platform, "machine", lambda: "x86_64")
    assert native_policy._trivy_binary() == str(binary.resolve())

    def unreadable(_path: Path, _mode: str) -> None:
        raise PermissionError("synthetic read failure")

    with monkeypatch.context() as scoped:
        scoped.setattr(Path, "open", unreadable)
        with pytest.raises(ValueError, match="Unable to hash"):
            native_policy._trivy_binary()
    binary.unlink()
    with pytest.raises(ValueError, match="Unable to resolve"):
        native_policy._trivy_binary()


def test_native_trivy_linux_executable_digest_matches_reviewed_scanner() -> None:
    from scripts.ci.fetch_docker_source_artifacts import _ALERT_TRIVY_SHA256

    assert native_policy.LINUX_X86_64_TRIVY_SHA256 == _ALERT_TRIVY_SHA256


@pytest.mark.parametrize(
    ("system", "machine", "reject"),
    [
        ("linux", "x86_64", True),
        ("linux", "aarch64", False),
        ("darwin", "arm64", False),
    ],
)
def test_native_trivy_matching_version_cannot_bypass_linux_binary_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, system: str, machine: str, reject: bool
) -> None:
    private = tmp_path / "private"
    private.mkdir()
    executable = tmp_path / "candidate"
    executable.write_text("#!/bin/sh\nprintf tested > invoked\nprintf 'Version: 0.74.0\\n'\n")
    executable.chmod(0o700)
    link = tmp_path / "trivy"
    link.symlink_to(executable)
    monkeypatch.setattr(native_policy.sys, "platform", system)
    monkeypatch.setattr(native_policy.platform, "machine", lambda: machine)
    monkeypatch.setattr(native_policy.shutil, "which", lambda _name: str(link))
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
    if reject:
        with pytest.raises(ValueError, match="executable SHA-256 differs"):
            native_policy._require_version(native_policy._trivy_binary(), private)
        assert not (private / "invoked").exists()
    else:
        assert native_policy._trivy_binary() == str(executable.resolve())
        native_policy._require_version(native_policy._trivy_binary(), private)
        assert (private / "invoked").read_text() == "tested"


def test_native_trivy_runner_distinguishes_timeout_and_start_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def timeout(*_args: object, **_kwargs: object) -> None:
        raise subprocess.TimeoutExpired(cmd="trivy", timeout=10)

    monkeypatch.setattr(native_policy.subprocess, "run", timeout)
    with pytest.raises(ValueError, match="timed out"):
        native_policy._invoke(["/usr/bin/trivy", "convert"], tmp_path)

    def cannot_start(*_args: object, **_kwargs: object) -> None:
        raise OSError("synthetic failure")

    monkeypatch.setattr(native_policy.subprocess, "run", cannot_start)
    with pytest.raises(ValueError, match="could not start"):
        native_policy._invoke(["/usr/bin/trivy", "convert"], tmp_path)


@pytest.mark.parametrize("payload", [None, b"synthetic"])
def test_native_trivy_runner_uses_fixed_local_subprocess_boundary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    payload: bytes | None,
) -> None:
    for key in (
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "GHCR_READ_TOKEN",
        "HTTP_PROXY",
        "TRIVY_CONFIG",
        "LD_PRELOAD",
        "PYTHONPATH",
        "BASH_ENV",
    ):
        monkeypatch.setenv(key, "synthetic-parent-only")
    captured: dict[str, object] = {}

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        captured.update({"argv": argv, **kwargs})
        return subprocess.CompletedProcess(argv, 0, b"{}", b"")

    monkeypatch.setattr(native_policy.subprocess, "run", run)
    command = "convert" if payload is not None else "--version"
    result = native_policy._invoke(["/usr/bin/trivy", command], tmp_path, payload=payload)

    assert result.returncode == 0
    assert captured["argv"] == ["/usr/bin/trivy", command]
    assert captured["input"] == payload
    assert captured["stdin"] == (subprocess.DEVNULL if payload is None else None)
    assert captured["cwd"] == tmp_path
    assert captured["env"] == {
        "PATH": "/usr/bin:/bin",
        "LANG": "C",
        "LC_ALL": "C",
        "HOME": str(tmp_path),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "TMPDIR": str(tmp_path / "tmp"),
    }
    assert captured["timeout"] == native_policy.TIMEOUT_SECONDS
    assert captured["check"] is False
    assert "shell" not in captured


def test_native_trivy_version_requires_exact_pinned_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for returncode, stdout in (
        (0, b"Version: 0.74.0\n"),
        (1, b"Version: 0.74.0\n"),
        (0, b"Version: 0.75.0\n"),
    ):
        monkeypatch.setattr(
            native_policy,
            "_invoke",
            lambda _argv, _private, *, payload=None: subprocess.CompletedProcess(
                args=[], returncode=returncode, stdout=stdout, stderr=b""
            ),
        )
        if returncode == 0 and stdout == b"Version: 0.74.0\n":
            native_policy._require_version("/usr/bin/trivy", tmp_path)
        else:
            with pytest.raises(ValueError, match="exactly version 0.74.0"):
                native_policy._require_version("/usr/bin/trivy", tmp_path)


def test_native_trivy_output_requires_exact_schema_identity_count_and_finding() -> None:
    finding = native_policy._cases()[3][1]
    visible = json.loads(_native_report_output(finding, 1))
    native_policy._validate_output(_native_report_output(finding, 0), finding, 0)
    native_policy._validate_output(_native_report_output(finding, 1), finding, 1)

    bad_reports: list[tuple[object, str]] = [(b"not-json", "invalid JSON")]
    for edit, expected in (
        (lambda report: report.update({"Extra": True}), "unexpected report shape"),
        (lambda report: report.update({"SchemaVersion": "2"}), "different report identity"),
        (lambda report: report["Results"].append({}), "different report identity"),
        (
            lambda report: report["Results"][0].update({"Target": "other"}),
            "different result identity",
        ),
        (lambda report: report["Results"][0].update({"Extra": True}), "different result identity"),
        (lambda report: report["Results"][0].update({"Vulnerabilities": {}}), "finding count"),
        (lambda report: report["Results"][0]["Vulnerabilities"].append(finding), "finding count"),
        (
            lambda report: report["Results"][0]["Vulnerabilities"][0].update({"PkgID": "other"}),
            "different finding identity",
        ),
    ):
        mutated = json.loads(json.dumps(visible))
        edit(mutated)
        bad_reports.append((json.dumps(mutated).encode(), expected))
    for raw, expected in bad_reports:
        with pytest.raises(ValueError, match=expected):
            native_policy._validate_output(raw, finding, 1)


def test_native_trivy_contract_runs_each_case_with_fixed_argv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cases = (
        native_policy._cases()
        + native_policy._openssl_cases()
        + native_policy._identity_cases()
        + native_policy._retired_util_linux_cases()
        + native_policy._visible_source_cases()
    )
    calls: list[list[str]] = []

    def convert(
        argv: list[str], private: Path, *, payload: bytes | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        case_id, finding, expected = cases[len(calls)]
        calls.append(argv)
        assert json.loads(payload or b"")["Results"][0]["Vulnerabilities"] == [finding]
        if expected is None:
            return subprocess.CompletedProcess(
                argv, 1, b"", b"json decode error FixedVersion of type string"
            )
        return subprocess.CompletedProcess(argv, 0, _native_report_output(finding, expected), b"")

    monkeypatch.setattr(native_policy, "_invoke", convert)
    assert native_policy._run_contract("/usr/bin/trivy", Path("/tmp/policy.rego"), tmp_path) == 122
    assert len(calls) == 122
    assert all(
        call
        == [
            "/usr/bin/trivy",
            "convert",
            "--quiet",
            "--format",
            "json",
            "--ignore-policy",
            "/tmp/policy.rego",
            "--ignorefile",
            "/dev/null",
            "/dev/stdin",
        ]
        for call in calls
    )


def test_native_trivy_contract_rejects_other_errors_and_wrong_counts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case_id, finding, _ = native_policy._cases()[0]

    def failure(
        argv: list[str], private: Path, *, payload: bytes | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(argv, 1, b"", b"network error")

    monkeypatch.setattr(native_policy, "_invoke", failure)
    with pytest.raises(ValueError, match="conversion failed"):
        native_policy._run_contract("/usr/bin/trivy", Path("/tmp/policy.rego"), tmp_path)

    def wrong_count(
        argv: list[str], private: Path, *, payload: bytes | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(argv, 0, _native_report_output(finding, 0), b"")

    monkeypatch.setattr(native_policy, "_invoke", wrong_count)
    with pytest.raises(ValueError, match="finding count"):
        native_policy._run_contract("/usr/bin/trivy", Path("/tmp/policy.rego"), tmp_path)


def test_native_trivy_integer_case_rejects_unrelated_process_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cases = native_policy._cases()
    calls = 0

    def convert(
        argv: list[str], private: Path, *, payload: bytes | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        nonlocal calls
        _, finding, expected = cases[calls]
        calls += 1
        if expected is None:
            return subprocess.CompletedProcess(argv, 1, b"", b"network error")
        return subprocess.CompletedProcess(argv, 0, _native_report_output(finding, expected), b"")

    monkeypatch.setattr(native_policy, "_invoke", convert)
    with pytest.raises(ValueError, match="expected native FixedVersion type rejection"):
        native_policy._run_contract("/usr/bin/trivy", Path("/tmp/policy.rego"), tmp_path)
    assert calls == 9


@pytest.mark.parametrize("activated", [False, True])
def test_native_trivy_main_fails_closed_and_passes_bound_inputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    activated: bool,
) -> None:
    source = tmp_path / "tracked.rego"
    scan_copy = tmp_path / "copy.rego"
    shared = POLICY_PATH.read_bytes()
    image_id = "sha256:" + ("a" if activated else "0") * 64
    active = native_policy.backend_policy_bytes(shared, image_id)
    source.write_bytes(shared)
    scan_copy.write_bytes(active if activated else shared)
    monkeypatch.setattr(native_policy, "SOURCE_POLICY", source)
    monkeypatch.setattr(native_policy, "SCAN_POLICY", scan_copy)
    monkeypatch.setattr(native_policy, "_trivy_binary", lambda: "/usr/bin/trivy")
    contexts: list[Path] = []
    checks: list[str] = []

    def version(_binary: str, private: Path) -> None:
        contexts.append(private)
        assert private.stat().st_mode & 0o777 == 0o700
        assert (private / "cache").is_dir() and (private / "tmp").is_dir()

    def contract(_binary: str, policy: Path, private: Path) -> int:
        assert contexts[-1] == private == policy.parent
        assert policy.read_bytes() == active
        checks.append("retirement")
        return 122

    def dpkg_contract(binary: str, policy: Path, private: Path) -> int:
        assert binary == "/usr/bin/trivy"
        assert contexts[-1] == private == policy.parent
        assert policy.read_bytes() == active
        checks.append("dpkg")
        return 28

    def glibc_contract(binary: str, policy: Path, private: Path) -> int:
        assert binary == "/usr/bin/trivy"
        assert contexts[-1] == private == policy.parent
        assert policy.read_bytes() == active
        checks.append("glibc")
        return 74

    monkeypatch.setattr(native_policy, "_require_version", version)
    monkeypatch.setattr(native_policy, "_run_contract", contract)
    monkeypatch.setattr(native_policy, "_run_dpkg_contract", dpkg_contract)
    monkeypatch.setattr(native_policy, "_run_glibc_contract", glibc_contract)
    assert native_policy.main() == 0
    assert "passed: 122 cases" in capsys.readouterr().out
    assert source.read_bytes() == shared
    assert scan_copy.read_bytes() == (active if activated else shared)
    assert len(contexts) == 1 and not contexts[0].exists()
    assert checks == ["retirement", "dpkg", "glibc"]

    def reject(_binary: str, policy: Path, private: Path) -> int:
        assert contexts[-1] == private == policy.parent
        assert policy.read_bytes() == active
        raise ValueError("synthetic conversion failure")

    monkeypatch.setattr(native_policy, "_run_contract", reject)
    assert native_policy.main() == 1
    assert "synthetic conversion failure" in capsys.readouterr().err
    assert len(contexts) == 2 and not contexts[1].exists()
    scan_copy.write_bytes(b"drift")
    assert native_policy.main() == 1
    assert "differs" in capsys.readouterr().err
    assert checks == ["retirement", "dpkg", "glibc"]


def test_retired_util_linux_3184_suppression_stays_absent() -> None:
    policy = _policy_text()
    assert 'input.VulnerabilityID == "CVE-2026-3184"' not in policy
    assert "cve_2026_3184_pkgid_match" not in policy
    assert "util_linux_bookworm_pkg_match" not in policy
    assert "util_linux_bookworm_version_match" not in policy


@pytest.mark.parametrize(
    "cve,helper",
    [
        ("CVE-2026-53613", "cve_2026_53613_pkgid_match"),
        ("CVE-2026-53615", "cve_2026_53615_pkgid_match"),
        ("CVE-2026-14456", "cve_2026_14456_pkgid_match"),
    ],
)
def test_retired_util_linux_and_openssl_rules_have_no_policy_or_fallback(
    cve: str, helper: str
) -> None:
    policy = _policy_text()
    assert cve not in policy
    assert helper not in policy
    assert cve not in TRIVYIGNORE_PATH.read_text(encoding="utf-8")
    assert "default ignore := false" in policy
    assert "cve_2026_53615_pkgid_match" not in policy
    assert "util_linux_bookworm_pkg_match" not in policy
    assert "util_linux_bookworm_version_match" not in policy


def test_openssl_cve_2026_14456_document_and_removal_ledger_are_coupled() -> None:
    policy = _policy_text()
    security_doc = SECURITY_DOC_OPENSSL_14456_PATH.read_text(encoding="utf-8")
    ledger_entry = _ledger_openssl_14456_entry()

    for evidence in (
        "32368859081",
        "96424514194",
        "32368859126",
        "96424915657",
        "sha256:bb92cf07ffbdb41bb3ec05dc5014dd5280798cf2a3c01f5119847277a8611298",
        "https://openssl-library.org/news/secadv/20260813.txt",
        "https://security-tracker.debian.org/tracker/CVE-2026-14456",
        "metadata-correction retirement",
        "Shared policy expiry:** 2026-10-07",
        "scanner false-positive disposition",
        "not remediation",
    ):
        assert evidence in security_doc

    assert "CVE-2026-14456" not in policy
    assert "Owner: @katsiaryna_kavaleuskaya (Security/SRE)" in ledger_entry
    assert "Priority: P1" in ledger_entry
    assert "Target PR: PR #2400" in ledger_entry
    assert "docs/security/CVE-2026-14456-openssl.md" in ledger_entry
    assert "Remove only the exact CVE-2026-14456 Rego rule" in ledger_entry
    assert "package tuple changes" in ledger_entry
    assert "finding disappears" in ledger_entry


def test_react_router_rsc_suppression_is_absent_and_guarded_against_reintroduction() -> None:
    policy = _policy_text()
    trivyignore = TRIVYIGNORE_PATH.read_text(encoding="utf-8")

    assert "GHSA-qwww-vcr4-c8h2" not in policy
    assert (
        expiry_guard._validate_react_router_rsc_trivyignore_absent(
            TRIVYIGNORE_PATH,
            text=trivyignore,
        )
        == []
    )
    assert expiry_guard._RETIRED_REACT_ROUTER_RSC_ADVISORY == "GHSA-qwww-vcr4-c8h2"


def test_react_router_rsc_trivyignore_reintroduction_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_expiry_wrapper_policy(tmp_path)
    (tmp_path / ".trivyignore").write_text(
        "# unrelated comment\nGHSA-qwww-vcr4-c8h2 exp:2099-01-01\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("TRIVY_IGNORE_POLICY_PATH", raising=False)
    monkeypatch.setattr(expiry_guard, "REPO_ROOT", tmp_path)

    assert expiry_guard.main() == 1
    output = capsys.readouterr().out
    assert "Retired React Router suppression must remain absent" in output
    assert "GHSA-qwww-vcr4-c8h2" in output


def test_react_router_rsc_trivyignore_comment_is_not_active(tmp_path: Path) -> None:
    ignore_file = tmp_path / ".trivyignore"
    text = "# retired: GHSA-qwww-vcr4-c8h2\nCVE-2023-45853\n"

    assert (
        expiry_guard._validate_react_router_rsc_trivyignore_absent(
            ignore_file,
            text=text,
        )
        == []
    )


def test_rego_os_read_error_returns_stable_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    policy_path = tmp_path / "trivy" / "ignore-policy.rego"
    policy_path.parent.mkdir()
    policy_path.write_text("package trivy\n", encoding="utf-8")
    original_read_bytes = Path.read_bytes

    def deny_policy_read(
        path: Path,
    ) -> bytes:
        if path == policy_path:
            raise PermissionError("test denial")
        return original_read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", deny_policy_read)

    assert evaluate_policy_file(policy_path, today=date(2026, 7, 27)) == [
        f"Unable to read Trivy ignore policy {policy_path}: test denial"
    ]
    monkeypatch.delenv("TRIVY_IGNORE_POLICY_PATH", raising=False)
    monkeypatch.setattr(expiry_guard, "REPO_ROOT", tmp_path)

    assert expiry_guard.main() == 1
    assert (
        f"- Unable to read Trivy ignore policy {policy_path}: test denial"
        in capsys.readouterr().out
    )


def test_rego_unicode_read_error_returns_stable_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    policy_path = tmp_path / "trivy" / "ignore-policy.rego"
    policy_path.parent.mkdir()
    policy_path.write_bytes(b"\xff")

    failures = evaluate_policy_file(policy_path, today=date(2026, 7, 27))

    assert len(failures) == 1
    assert failures[0].startswith(f"Unable to read Trivy ignore policy {policy_path}: ")
    assert "can't decode byte 0xff" in failures[0]
    monkeypatch.delenv("TRIVY_IGNORE_POLICY_PATH", raising=False)
    monkeypatch.setattr(expiry_guard, "REPO_ROOT", tmp_path)

    assert expiry_guard.main() == 1
    assert f"- Unable to read Trivy ignore policy {policy_path}: " in capsys.readouterr().out


def test_trivy_main_reuses_one_rego_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_expiry_wrapper_policy(tmp_path)
    policy_path = tmp_path / "trivy" / "ignore-policy.rego"
    original_read_bytes = Path.read_bytes
    read_count = 0

    def read_policy_once(
        path: Path,
    ) -> bytes:
        nonlocal read_count
        if path == policy_path:
            read_count += 1
            if read_count > 1:
                raise PermissionError("second read must not occur")
        return original_read_bytes(path)

    monkeypatch.delenv("TRIVY_IGNORE_POLICY_PATH", raising=False)
    monkeypatch.setattr(Path, "read_bytes", read_policy_once)
    monkeypatch.setattr(expiry_guard, "REPO_ROOT", tmp_path)

    assert expiry_guard.main() == 0
    assert read_count == 1


@pytest.mark.parametrize(
    "body",
    (
        _CANONICAL_RSC_RULE_BODY,
        '\tinput.VulnerabilityID == "GHSA-qwww-vcr4-c8h2"',
        '\tinput.PkgName == "react-router"',
        "\ttrue",
    ),
)
def test_react_router_rsc_suppression_rejects_any_target_capable_rule(
    tmp_path: Path,
    body: str,
) -> None:
    policy_path = _write_expiry_wrapper_policy_with_body(tmp_path, body)
    failures = expiry_guard.evaluate_policy_file(policy_path, today=date(2026, 7, 27))

    assert any("Retired React Router suppression must remain absent" in item for item in failures)


def test_react_router_rsc_remediation_policy_doc_and_backlog_are_coupled() -> None:
    policy = _policy_text()
    security_doc = SECURITY_DOC_REACT_ROUTER_RSC_PATH.read_text(encoding="utf-8")
    ledger_entry = _ledger_react_router_entry()

    assert "GHSA-qwww-vcr4-c8h2" not in policy
    assert "GHSA-qwww-vcr4-c8h2" in security_doc
    assert "Base installed version: `7.18.1`" in security_doc
    assert "Selected fixed version: `7.18.2`" in security_doc
    assert "exact suppression was deleted" in security_doc
    assert "scripts/ci/check_react_router_rsc_premise.py" not in security_doc
    assert "scripts/ci/check_trivy_ignore_policy_expiry.py" in security_doc
    assert "tests/test_trivy_ignore_policy_expiry.py" in security_doc
    assert '<a id="ledger-p1-react-router-rsc-advisory-monitor"></a>' in ledger_entry
    assert "- [ ] P1: Remove React Router unstable RSC advisory suppression" in ledger_entry
    assert "Target PR: PR #2247" in ledger_entry
    assert "suppression is deleted" in ledger_entry
    assert "exact-head Trivy confirmation is pending" in ledger_entry
    assert "scripts/ci/check_react_router_rsc_premise.py" not in ledger_entry
    assert "scripts/ci/check_trivy_ignore_policy_expiry.py" in ledger_entry
    assert "tests/test_trivy_ignore_policy_expiry.py" in ledger_entry


def _write_expiry_wrapper_policy(repo_root: Path) -> None:
    policy_dir = repo_root / "trivy"
    policy_dir.mkdir(parents=True)
    (repo_root / ".trivyignore").write_text("", encoding="utf-8")
    lines = [
        "package trivy",
        "# Suppression expires: 2099-01-01 (manual removal)",
        "default ignore := false",
        "# Review-by: 2099-01-01 (manual removal)",
        "ignore if {",
        '\tinput.VulnerabilityID == "CVE-2026-27171"',
        '\tinput.PkgName == "zlib1g"',
        "}",
    ]
    (policy_dir / "ignore-policy.rego").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )


def _write_expiry_wrapper_policy_with_rule(repo_root: Path, rule: str) -> Path:
    policy_dir = repo_root / "trivy"
    policy_dir.mkdir(parents=True)
    policy_path = policy_dir / "ignore-policy.rego"
    policy_path.write_text(
        "\n".join(
            (
                "package trivy",
                "# Suppression expires: 2099-01-01 (manual removal)",
                "default ignore := false",
                "# Review-by: 2099-01-01 (manual removal)",
                rule,
                "",
            )
        ),
        encoding="utf-8",
    )
    return policy_path


def _write_expiry_wrapper_policy_with_body(repo_root: Path, body: str) -> Path:
    return _write_expiry_wrapper_policy_with_rule(
        repo_root,
        "\n".join(("ignore if {", body, "}")),
    )


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "\n".join(
                (
                    '\tinput.VulnerabilityID=="GHSA-qwww-vcr4-c8h2"',
                    '\tinput.PkgName == "react-router"',
                    '\tinput.InstalledVersion == "7.18.1"',
                    '\tinput.PkgID == "react-router@7.18.1"',
                    '\tinput.FixedVersion == "8.3.0"',
                )
            ),
            id="no-space-target-equality",
        ),
        pytest.param(
            "\n".join(
                (
                    '\t"GHSA-qwww-vcr4-c8h2" == input.VulnerabilityID',
                    '\tinput.PkgName == "react-router"',
                    '\tinput.InstalledVersion == "7.18.1"',
                    '\tinput.PkgID == "react-router@7.18.1"',
                    '\tinput.FixedVersion == "8.3.0"',
                )
            ),
            id="reversed-target-equality",
        ),
        pytest.param(
            '\tinput.VulnerabilityID == "\\u0047HSA-qwww-vcr4-c8h2"',
            id="escaped-target-literal",
        ),
        pytest.param(
            "\treact_router_rsc_target_match",
            id="opaque-helper-predicate",
        ),
        pytest.param(
            "\n".join(
                (
                    '\ttarget_vulnerabilities := {"GHSA-qwww-vcr4-c8h2"}',
                    "\ttarget_vulnerabilities[input.VulnerabilityID]",
                )
            ),
            id="set-member-expression",
        ),
        pytest.param(
            "\n".join(
                (
                    "\tdecoy := `payload",
                    '\tinput.VulnerabilityID == "CVE-NOT-THE-TARGET"',
                    "\t`",
                    "\ttrue",
                )
            ),
            id="raw-string-conflicting-decoy",
        ),
        pytest.param(
            "\n".join(
                (
                    '\tinput.VulnerabilityID == "CVE-2026-27171"',
                    "\t# The modifier is part of the equality expression despite the newline.",
                    '\twith input.VulnerabilityID as "GHSA-qwww-vcr4-c8h2"',
                )
            ),
            id="following-with-overrides-same-input-field",
        ),
        pytest.param(
            "\n".join(
                (
                    '\t"CVE-2026-27171" == input.VulnerabilityID',
                    '\twith input as {"VulnerabilityID": "GHSA-qwww-vcr4-c8h2"}',
                )
            ),
            id="following-with-overrides-input-root",
        ),
        pytest.param(
            "\n".join(
                (
                    '\tinput.VulnerabilityID == "CVE-2026-27171"',
                    '\twith input["VulnerabilityID"] as "GHSA-qwww-vcr4-c8h2"',
                )
            ),
            id="following-with-overrides-bracket-input-field",
        ),
        pytest.param(
            "\n".join(
                (
                    '\tinput.VulnerabilityID == "CVE-2026-27171"',
                    '\twith input.PkgName as "react-router" with input.VulnerabilityID as "GHSA-qwww-vcr4-c8h2"',
                )
            ),
            id="chained-with-second-modifier-overrides-input-field",
        ),
        pytest.param(
            "\n".join(
                (
                    '\tinput.VulnerabilityID == "CVE-2026-27171"',
                    '\twith data.PkgName as "react-router" with input["VulnerabilityID"] as "GHSA-qwww-vcr4-c8h2"',
                )
            ),
            id="chained-with-second-bracket-modifier-overrides-input-field",
        ),
        pytest.param(
            "\n".join(
                (
                    '\tinput.VulnerabilityID == "CVE-2026-27171"',
                    "\twith",
                    '\tinput.VulnerabilityID as "GHSA-qwww-vcr4-c8h2"',
                )
            ),
            id="split-following-with-fails-closed",
        ),
        pytest.param(
            "\n".join(
                (
                    "\tdecoy := (",
                    '\t\tinput.VulnerabilityID == "CVE-2026-27171"',
                    "\t)",
                    "\ttrue",
                )
            ),
            id="wrapped-assignment-is-not-a-conflicting-predicate",
        ),
    ],
)
def test_noncanonical_target_capable_rule_is_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    body: str,
) -> None:
    _write_expiry_wrapper_policy_with_body(tmp_path, body)
    monkeypatch.delenv("TRIVY_IGNORE_POLICY_PATH", raising=False)
    monkeypatch.setattr(expiry_guard, "REPO_ROOT", tmp_path)

    assert expiry_guard.main() == 1
    assert "Retired React Router suppression must remain absent" in capsys.readouterr().out


@pytest.mark.parametrize(
    "vulnerability_predicate",
    [
        'input.VulnerabilityID=="CVE-2026-27171"',
        '"CVE-2026-27171" == input.VulnerabilityID',
        '(\n\tinput.VulnerabilityID == "CVE-2026-27171"\n)',
    ],
)
def test_unrelated_rule_with_explicit_conflicting_vulnerability_stays_valid(
    tmp_path: Path,
    vulnerability_predicate: str,
) -> None:
    policy_path = _write_expiry_wrapper_policy_with_body(
        tmp_path,
        "\n".join(
            (
                f"\t{vulnerability_predicate}",
                '\taffected_packages := {"react-router", "zlib1g"}',
                "\taffected_packages[input.PkgName]",
            )
        ),
    )
    assert evaluate_policy_file(policy_path, today=date(2026, 7, 27)) == []


@pytest.mark.parametrize(
    "modifier",
    [
        pytest.param(
            'with input.PkgName as "react-router"',
            id="different-input-field",
        ),
        pytest.param(
            'with input["PkgName"] as "react-router"',
            id="different-bracket-input-field",
        ),
        pytest.param(
            'with input.VulnerabilityIDExtra as "GHSA-qwww-vcr4-c8h2"',
            id="input-field-prefix-near-miss",
        ),
        pytest.param(
            'with data.VulnerabilityID as "GHSA-qwww-vcr4-c8h2"',
            id="data-document-near-miss",
        ),
        pytest.param(
            'with input.PkgName as "react-router" with data.VulnerabilityID as "GHSA-qwww-vcr4-c8h2"',
            id="chained-non-overlapping-modifiers",
        ),
    ],
)
def test_unrelated_rule_with_non_overlapping_modifier_stays_valid(
    tmp_path: Path,
    modifier: str,
) -> None:
    policy_path = _write_expiry_wrapper_policy_with_body(
        tmp_path,
        "\n".join(
            (
                '\tinput.VulnerabilityID == "CVE-2026-27171"',
                f"\t{modifier}",
                "\ttrue",
            )
        ),
    )
    assert evaluate_policy_file(policy_path, today=date(2026, 7, 27)) == []


@pytest.mark.parametrize(
    "rule",
    [
        pytest.param(
            "\n".join(("ignore := true if {", _CANONICAL_RSC_RULE_BODY, "}")),
            id="assignment-colon-equals",
        ),
        pytest.param(
            "\n".join(("ignore = true if {", _CANONICAL_RSC_RULE_BODY, "}")),
            id="assignment-equals",
        ),
        pytest.param(
            'ignore := input.VulnerabilityID == "GHSA-qwww-vcr4-c8h2"',
            id="direct-boolean-expression",
        ),
        pytest.param(
            "\n".join(("ignore {", _CANONICAL_RSC_RULE_BODY, "}")),
            id="legacy-unsupported-head",
        ),
        pytest.param(
            "\n".join(("ignore", "if {", "true", "}")),
            id="newline-between-head",
        ),
        pytest.param(
            "\n".join(("ignore # comment between head tokens", "if {", "true", "}")),
            id="comment-between-head",
        ),
        pytest.param(
            "\n".join(
                (
                    "rsc_target if {",
                    _CANONICAL_RSC_RULE_BODY,
                    "}",
                    "ignore if rsc_target",
                )
            ),
            id="helper-expression-head",
        ),
        pytest.param(
            "\n".join(
                (
                    "ignore if {",
                    '\tinput.VulnerabilityID == "CVE-2026-27171"',
                    "} else if {",
                    _CANONICAL_RSC_RULE_BODY,
                    "}",
                )
            ),
            id="else-chain-target",
        ),
        pytest.param(
            "\n".join(
                (
                    "decoy := `ignore if {",
                    _CANONICAL_RSC_RULE_BODY,
                    "}`",
                    "ignore := true if {",
                    "\ttrue",
                    "}",
                )
            ),
            id="raw-canonical-decoy-plus-alternate-head",
        ),
    ],
)
def test_unsupported_top_level_ignore_head_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    rule: str,
) -> None:
    _write_expiry_wrapper_policy_with_rule(tmp_path, rule)
    monkeypatch.delenv("TRIVY_IGNORE_POLICY_PATH", raising=False)
    monkeypatch.setattr(expiry_guard, "REPO_ROOT", tmp_path)

    assert expiry_guard.main() == 1
    assert "unsupported top-level ignore rule" in capsys.readouterr().out


def test_ignore_text_in_comments_does_not_create_suppression_rule(
    tmp_path: Path,
) -> None:
    policy_path = _write_expiry_wrapper_policy_with_rule(
        tmp_path,
        "\n".join(
            (
                "# ignore := true if {",
                "# ignore = true if {",
                "# ignore if {",
                "# }",
            )
        ),
    )
    assert evaluate_policy_file(policy_path, today=date(2026, 7, 27)) == []


def test_current_policy_uses_only_supported_ignore_rule_heads() -> None:
    assert evaluate_policy_file(POLICY_PATH, today=date(2026, 7, 27)) == []


def test_shared_policy_keeps_the_time_bound_w8_dpkg_rule_disabled() -> None:
    policy = _policy_text()
    trivyignore = TRIVYIGNORE_PATH.read_text(encoding="utf-8")
    assert "CVE-2026-124851" not in trivyignore
    assert "CVE-2026-150246" not in trivyignore
    assert "CVE-2026-91094" not in trivyignore
    assert "CVE-2026-146838" not in trivyignore
    terminal = expiry_guard._CANONICAL_NEVER_IGNORE_POLICY
    assert policy.startswith(terminal)
    remaining = policy.removeprefix(terminal).splitlines()
    assert [line for line in remaining if line.startswith("# Suppression expires:")] == [
        "# Suppression expires: 2027-01-15"
    ]
    assert [line for line in remaining if line.startswith("# Review-by:")] == [
        "# Review-by: 2027-01-15"
    ]
    rule = [
        line.strip() for line in remaining if line.strip() and not line.lstrip().startswith("#")
    ]
    assert rule.pop(0) == 'backend_scope := "disabled"  # backend-image: disabled'
    split = rule.index("}") + 1
    glibc, rule = rule[split:], rule[:split]
    assert rule[0] == "ignore if {" and rule[-1] == "}"
    expected_predicates = {
        'backend_scope in {"dpkg", "dpkg-glibc"}',
        'input.VulnerabilityID == "CVE-2026-91094"',
        'input.PkgName == "dpkg"',
        'input.PkgID == "dpkg@1.21.23"',
        'input.InstalledVersion == "1.21.23"',
        'input.PkgIdentifier.PURL == "pkg:deb/debian/dpkg@1.21.23?arch=amd64&distro=debian-12.15"',
        "input.Layer.DiffID == "
        '"sha256:81f823b9617547261c907396f63f770deaa554748ff739bedfa650e3bb74595a"',
        'input.DataSource.ID == "debian"',
        'input.DataSource.Name == "Debian Security Tracker"',
        'input.DataSource.URL == "https://salsa.debian.org/security-tracker-team/security-tracker"',
        'input.Severity == "HIGH"',
        'input.Status == "fix_deferred"',
        'object.get(input, "FixedVersion", "") == ""',
        'time.now_ns() < time.parse_rfc3339_ns("2027-01-16T00:00:00Z")',
    }
    assert set(rule[1:-1]) == expected_predicates
    assert len(rule[1:-1]) == len(expected_predicates)
    assert glibc == [
        "ignore if {",
        'backend_scope == "dpkg-glibc"',
        'input.VulnerabilityID == "CVE-2026-146838"',
        'input.PkgName in {"libc-bin", "libc6"}',
        'input.InstalledVersion == "2.36-9+deb12u15"',
        'input.PkgID == concat("", [input.PkgName, "@2.36-9+deb12u15"])',
        'input.PkgIdentifier.PURL == concat("", ["pkg:deb/debian/", input.PkgName, '
        '"@2.36-9%2Bdeb12u15?arch=amd64&distro=debian-12.15"])',
        'input.DataSource.ID == "debian"',
        'input.DataSource.Name == "Debian Security Tracker"',
        'input.DataSource.URL == "https://salsa.debian.org/security-tracker-team/security-tracker"',
        'input.Severity == "HIGH"',
        'input.Status == "affected"',
        'object.get(input, "FixedVersion", "") == ""',
        'time.now_ns() < time.parse_rfc3339_ns("2027-01-22T00:00:00Z")',
        "}",
    ]
    assert evaluate_policy_file(POLICY_PATH, today=date(2027, 1, 15)) == []
    expired = evaluate_policy_file(POLICY_PATH, today=date(2027, 1, 16))
    assert len(expired) == 2
    assert expired[0].startswith("Expired Trivy ignore policy:")
    assert expired[1].startswith("Stale Trivy suppression review date:")


def test_backend_policy_binds_only_the_reviewed_copy_to_one_config(tmp_path: Path) -> None:
    shared = POLICY_PATH.read_bytes()
    image_id = "sha256:" + "abcdef01" * 8
    active = native_policy.backend_policy_bytes(shared, image_id)
    disabled = b'backend_scope := "disabled"  # backend-image: disabled\n'
    enabled = f'backend_scope := "dpkg"  # backend-image: {image_id}\n'.encode()
    assert shared.count(disabled) == 1
    assert active == shared.replace(disabled, enabled)
    assert native_policy.backend_policy_image_id(shared, active) == image_id
    qualified = native_policy.backend_policy_bytes(shared, image_id, glibc=True)
    assert qualified == active.replace(b' := "dpkg" ', b' := "dpkg-glibc" ', 1)
    assert native_policy.backend_policy_image_id(shared, qualified) == image_id
    assert native_policy.recover_shared_policy(qualified) == shared
    with pytest.raises(ValueError, match="expected activation"):
        native_policy.recover_shared_policy(qualified + enabled)
    other = "sha256:" + "b" * 64
    rebound = native_policy.backend_policy_bytes(shared, other)
    assert rebound != active and native_policy.backend_policy_image_id(shared, rebound) == other
    standalone = tmp_path / "standalone.rego"
    standalone.write_bytes(active)
    with pytest.raises(ValueError, match="differs from tracked policy"):
        native_policy._verify_policy_copy(POLICY_PATH, standalone)

    for wrong in (
        shared.replace(disabled, b""),
        shared + disabled,
        shared.replace(b"2027-01-16", b"2027-01-17"),
        active,
    ):
        with pytest.raises(ValueError, match="differs from reviewed source"):
            native_policy.backend_policy_bytes(wrong, image_id)
        with pytest.raises(ValueError, match="differs from reviewed source"):
            native_policy.backend_policy_image_id(wrong, active)
    for wrong in (
        shared,
        active + enabled,
        active.replace(b"fix_deferred", b"affected"),
        active + b"ignore if { true }\n",
        active.replace(enabled, enabled + b"ignore if { true }\n"),
        active.rstrip(),
    ):
        with pytest.raises(ValueError, match="differs from expected activation"):
            native_policy.backend_policy_image_id(shared, wrong)
    with pytest.raises(ValueError, match="Invalid backend image ID"):
        native_policy.backend_policy_image_id(shared, active.replace(image_id.encode(), b"\xff"))


@pytest.mark.parametrize(
    "image_id",
    [
        "",
        "sha256:" + "0" * 63,
        "sha256:" + "0" * 65,
        "sha256:" + "A" * 64,
        "sha256:" + "g" * 64,
        "sha256:" + "\uff10" * 64,
        "SHA256:" + "0" * 64,
        "sha256:" + "0" * 64 + "\r",
    ],
)
def test_backend_policy_rejects_malformed_image_ids(image_id: str) -> None:
    shared = POLICY_PATH.read_bytes()
    with pytest.raises(ValueError, match="Invalid backend image ID"):
        native_policy.backend_policy_bytes(shared, image_id)
    valid = "sha256:" + "1" * 64
    active = native_policy.backend_policy_bytes(shared, valid)
    mutated = active.replace(valid.encode(), image_id.encode())
    with pytest.raises(ValueError, match="Invalid backend image ID"):
        native_policy.backend_policy_image_id(shared, mutated)


def test_backend_policy_recovery_requires_an_exact_activation_after_cache_miss(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "trivy" / "ignore-policy.rego"
    monkeypatch.setattr(native_policy, "SOURCE_POLICY", source)
    shared = POLICY_PATH.read_bytes()
    image_id = "sha256:" + "a" * 64
    active = native_policy.backend_policy_bytes(shared, image_id)
    assert native_policy.recover_shared_policy(active) == shared
    assert not source.parent.exists()
    scan = tmp_path / "scan.rego"
    scan.write_bytes(shared)
    with pytest.raises(ValueError, match="Unable to read Trivy policy"):
        native_policy._active_control_policy(scan, tmp_path)
    for damaged in (shared, active + active, active.replace(b"fix_deferred", b"affected")):
        with pytest.raises(ValueError, match="differs"):
            native_policy.recover_shared_policy(damaged)
    with pytest.raises(ValueError, match="Invalid backend image ID"):
        native_policy.recover_shared_policy(active.replace(image_id.encode(), b"invalid"))


def test_backend_policy_recovery_rejects_substituted_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "trivy" / "ignore-policy.rego"
    monkeypatch.setattr(native_policy, "SOURCE_POLICY", source)
    shared = POLICY_PATH.read_bytes()
    active = native_policy.backend_policy_bytes(shared, "sha256:" + "a" * 64)
    source.parent.symlink_to(tmp_path / "missing", target_is_directory=True)
    with pytest.raises(ValueError, match="directory must not be a symlink"):
        native_policy.recover_shared_policy(active)
    source.parent.unlink()
    source.parent.mkdir()
    target = tmp_path / "other.rego"
    source.symlink_to(target)
    with pytest.raises(ValueError, match="real single-link file"):
        native_policy.recover_shared_policy(active)
    target.write_bytes(shared)
    with pytest.raises(ValueError, match="real single-link file"):
        native_policy.recover_shared_policy(active)
    source.unlink()
    source.hardlink_to(target)
    with pytest.raises(ValueError, match="real single-link file"):
        native_policy.recover_shared_policy(active)
    source.unlink()
    source.write_bytes(shared + b"\n")
    with pytest.raises(ValueError, match="differs from reviewed source"):
        native_policy.recover_shared_policy(active)
    source.write_bytes(shared)
    assert native_policy.recover_shared_policy(active) == shared


@pytest.mark.parametrize("cache_miss", [False, True])
def test_native_retired_policy_runs_visible_controls_without_activation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cache_miss: bool
) -> None:
    retired = expiry_guard._CANONICAL_NEVER_IGNORE_POLICY.encode()
    assert retired == native_policy.RETIRED_POLICY == backport_policy._RETIRED_POLICY
    source = tmp_path / "trivy" / "ignore-policy.rego"
    if not cache_miss:
        source.parent.mkdir()
        source.write_bytes(retired)
    scan = tmp_path / "scan.rego"
    scan.write_bytes(retired)
    monkeypatch.setattr(native_policy, "SOURCE_POLICY", source)
    monkeypatch.setattr(native_policy, "SCAN_POLICY", scan)
    monkeypatch.setattr(native_policy, "_trivy_binary", lambda: "/usr/bin/trivy")
    monkeypatch.setattr(native_policy, "_require_version", lambda _binary, _private: None)
    observed: dict[str, int | None] = {}

    def capture(
        _binary: str,
        policy: Path,
        _private: Path,
        cases: list[tuple[str, dict[str, object], int | None]],
    ) -> int:
        assert policy.read_bytes() == retired
        for label, _, expected in cases:
            assert label not in observed
            observed[label] = expected
        return len(cases)

    monkeypatch.setattr(native_policy, "_run_cases", capture)
    assert native_policy.main() == 0
    assert len(observed) == 122 + 24
    assert list(observed.values()).count(None) == 15 + 5
    assert set(observed.values()) == {1, None}
    for kind in ("missing", "empty", "null"):
        assert observed[f"dpkg/{kind}-fix"] == 1
    assert scan.read_bytes() == retired
    assert source.exists() == (not cache_miss)


def test_native_retired_policy_rejects_arbitrary_bytes_and_substitution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    retired = native_policy.RETIRED_POLICY
    source = tmp_path / "tracked.rego"
    monkeypatch.setattr(native_policy, "SOURCE_POLICY", source)
    for wrong in (b"", retired.rstrip(), retired + b"\n", retired + b"ignore if { true }\n"):
        with pytest.raises(ValueError, match="differs from canonical source"):
            native_policy.verify_retired_policy(wrong)
    source.symlink_to(tmp_path / "missing.rego")
    with pytest.raises(ValueError, match="real single-link file"):
        native_policy.verify_retired_policy(retired)
    source.unlink()
    source.write_bytes(retired + b"\n")
    with pytest.raises(ValueError, match="differs from reviewed source"):
        native_policy.verify_retired_policy(retired)


@pytest.mark.parametrize("standalone", [False, True])
def test_dpkg_native_control_policy_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, standalone: bool
) -> None:
    shared = POLICY_PATH.read_bytes()
    scan = tmp_path / "copy.rego"
    image_id = "sha256:" + ("0" if standalone else "a") * 64
    active = native_policy.backend_policy_bytes(shared, image_id)
    scan.write_bytes(shared if standalone else active)
    observed: dict[str, tuple[bytes, dict[str, object], int | None]] = {}

    def capture(
        _binary: str,
        policy: Path,
        _private: Path,
        cases: list[tuple[str, dict[str, object], int | None]],
    ) -> int:
        for label, finding, expected in cases:
            assert label not in observed
            observed[label] = (policy.read_bytes(), finding, expected)
        return len(cases)

    async def retired(
        _binary: str,
        policy: Path,
        _private: Path,
        label: str,
        _finding: dict[str, object],
        expected: int | None,
    ) -> None:
        assert policy == scan and label == "retired" and expected == 1

    monkeypatch.setattr(native_policy, "_run_cases", capture)
    if standalone:
        monkeypatch.setattr(backport_policy, "_check_case", retired)
        glibc_calls: list[bytes] = []

        def glibc_contract(binary: str, control: Path, private: Path) -> int:
            assert binary == "trivy" and private == tmp_path
            glibc_calls.append(control.read_bytes())
            return 74

        monkeypatch.setattr(native_policy, "_run_glibc_contract", glibc_contract)
        assert asyncio.run(backport_policy._run_backport_contract("trivy", scan, tmp_path)) == 225
        assert glibc_calls == [active]
        assert len(observed) == 150
    else:
        removed = tmp_path / "trivy" / "ignore-policy.rego"
        monkeypatch.setattr(native_policy, "SOURCE_POLICY", removed)
        control = native_policy._active_control_policy(scan, tmp_path)
        assert not removed.parent.exists()
        assert native_policy._run_dpkg_contract("trivy", control, tmp_path) == 28
        assert len(observed) == 28
    exact = observed["dpkg/missing-fix"][1]
    before = b"1800057599999999999"
    clock = b"time.now_ns()"
    assert observed["dpkg/shared-visible"] == (shared.replace(clock, before), exact, 1)
    for label, (policy_bytes, _, _) in observed.items():
        if not label.startswith("dpkg/"):
            assert policy_bytes == active
        elif label != "dpkg/shared-visible" and not label.startswith("dpkg/clock-"):
            assert policy_bytes == active.replace(clock, before)
    for kind in ("missing", "empty", "null"):
        assert observed[f"dpkg/{kind}-fix"][2] == 0
    for offset, expected in ((-1, 0), (0, 1), (1, 1)):
        clock_policy, finding, count = observed[f"dpkg/clock-{offset}"]
        assert (finding, count) == (exact, expected)
        assert clock_policy == active.replace(clock, str(1800057600000000000 + offset).encode())
    assert scan.read_bytes() == (shared if standalone else active)


@pytest.mark.parametrize("now_ns,visible", [(1798329599999999999, 0), (1798329600000000000, 1)])
def test_native_backport_checks_real_and_fixed_clock_policies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, now_ns: int, visible: int
) -> None:
    source = tmp_path / "scan.rego"
    policy = b'time.now_ns() < time.parse_rfc3339_ns("2026-12-27T00:00:00Z")\n'
    source.write_bytes(policy)
    observed: dict[str, tuple[bytes, int | None]] = {}

    async def check_case(
        _binary: str,
        scan_copy: Path,
        _private: Path,
        label: str,
        _finding: dict[str, object],
        expected: int | None,
    ) -> None:
        assert label not in observed
        observed[label] = (scan_copy.read_bytes(), expected)

    async def check_mixed(_binary: str, scan_copy: Path, _private: Path, *, active: bool) -> None:
        assert scan_copy == source
        observed["mixed"] = (scan_copy.read_bytes(), int(not active))

    monkeypatch.setattr(backport_policy.time, "time_ns", lambda: now_ns)
    monkeypatch.setattr(backport_policy, "_check_case", check_case)
    monkeypatch.setattr(backport_policy, "_check_backport_mixed_report", check_mixed)
    assert (
        asyncio.run(backport_policy._run_backport_contract("/usr/bin/trivy", source, tmp_path))
        == 33
    )
    assert len(observed) == 33
    for key in (
        "native-current-missing-fix",
        "native-current-empty-fix",
        "native-current-null-fix",
        "mixed",
    ):
        assert observed[key] == (policy, visible)
    for key, ns, count in (
        ("cutoff-minus-one-ns", b"1798329599999999999", 0),
        ("cutoff-exact", b"1798329600000000000", 1),
        ("cutoff-plus-one-ns", b"1798329600000000001", 1),
    ):
        assert observed[key] == (policy.replace(b"time.now_ns()", ns), count)
    assert source.read_bytes() == policy


def test_openssl_native_cases_keep_distinct_members_and_adversarial_inputs() -> None:
    cases = native_policy._openssl_cases()
    assert native_policy.OPENSSL_TUPLES == (
        ("libssl3", "libssl3@3.0.22-1~deb12u1"),
        ("openssl", "openssl@3.0.22-1~deb12u1"),
    )
    assert len(cases) == len({case_id for case_id, _, _ in cases}) == 40
    kinds = {
        "missing",
        "empty",
        "null",
        "wrong-cve",
        "wrong-package",
        "wrong-version",
        "wrong-pkgid",
        "cross-pair",
        "pkgid-prefix",
        "pkgid-suffix",
        "pkgid-lookalike",
        "nonempty",
        "fixed-text",
        "fixed-whitespace",
        "critical",
        "integer",
        "float",
        "bool",
        "array",
        "object",
    }
    assert {case_id.rsplit("/", 1)[1] for case_id, _, _ in cases} == kinds
    for package, pkgid in native_policy.OPENSSL_TUPLES:
        group = {
            case_id.rsplit("/", 1)[1]: (finding, expected)
            for case_id, finding, expected in cases
            if case_id.split("/")[1] == package
        }
        assert set(group) == kinds
        baseline = group["missing"][0]
        assert baseline["PkgName"] == package
        assert baseline["PkgID"] == pkgid
        assert baseline["InstalledVersion"] == "3.0.22-1~deb12u1"
        assert baseline["Severity"] == "HIGH"
        assert "FixedVersion" not in baseline
        assert group["empty"][0]["FixedVersion"] == ""
        assert group["null"][0]["FixedVersion"] is None
        assert group["cross-pair"][0]["PkgID"] in {
            value for name, value in native_policy.OPENSSL_TUPLES if name != package
        }
        assert group["pkgid-prefix"][0]["PkgID"] == f"prefix/{pkgid}"
        assert group["pkgid-suffix"][0]["PkgID"] == f"{pkgid}:suffix"
        assert group["pkgid-lookalike"][0]["PkgID"] == f"{pkgid}0"
        assert group["critical"][0]["Severity"] == "CRITICAL"
        assert group["fixed-whitespace"][0]["FixedVersion"] == " "
        assert not {kind for kind, (_, expected) in group.items() if expected == 0}
        assert {kind for kind, (_, expected) in group.items() if expected is None} == {
            "integer",
            "float",
            "bool",
            "array",
            "object",
        }
        assert {
            type(group[kind][0]["FixedVersion"])
            for kind in ("integer", "float", "bool", "array", "object")
        } == {int, float, bool, list, dict}
        assert sum(expected == 1 for _, expected in group.values()) == 15


@pytest.mark.parametrize("kind", ("integer", "float", "bool", "array", "object"))
@pytest.mark.parametrize("fault", ("success", "stdout", "decoder", "field", "type"))
def test_openssl_native_type_controls_require_actual_decode_rejection(
    kind: str, fault: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cases = (
        native_policy._cases()
        + native_policy._openssl_cases()
        + native_policy._identity_cases()
        + native_policy._retired_util_linux_cases()
        + native_policy._visible_source_cases()
    )
    target = f"CVE-2026-84782/libssl3/{kind}"
    calls = 0

    def convert(
        argv: list[str], private: Path, *, payload: bytes | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        nonlocal calls
        assert private == tmp_path
        case_id, finding, expected = cases[calls]
        calls += 1
        assert json.loads(payload or b"")["Results"][0]["Vulnerabilities"] == [finding]
        if case_id == target:
            result = {
                "success": (0, b"", b"json decode error FixedVersion of type string"),
                "stdout": (1, b"{}", b"json decode error FixedVersion of type string"),
                "decoder": (1, b"", b"unrelated error FixedVersion of type string"),
                "field": (1, b"", b"json decode error OtherField of type string"),
                "type": (1, b"", b"json decode error FixedVersion of type number"),
            }[fault]
            return subprocess.CompletedProcess(argv, *result)
        if expected is None:
            return subprocess.CompletedProcess(
                argv, 1, b"", b"json decode error FixedVersion of type string"
            )
        return subprocess.CompletedProcess(argv, 0, _native_report_output(finding, expected), b"")

    monkeypatch.setattr(native_policy, "_invoke", convert)
    with pytest.raises(ValueError, match="expected native FixedVersion type rejection"):
        native_policy._run_contract("/usr/bin/trivy", Path("/tmp/policy.rego"), tmp_path)
    assert cases[calls - 1][0] == target


@pytest.mark.parametrize("package", ("libssl3", "openssl"))
@pytest.mark.parametrize(
    "kind",
    (
        "cross-pair",
        "pkgid-prefix",
        "pkgid-suffix",
        "critical",
        "nonempty",
        "fixed-text",
        "fixed-whitespace",
    ),
)
def test_openssl_native_negatives_require_retained_finding_identity(
    package: str, kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cases = (
        native_policy._cases()
        + native_policy._openssl_cases()
        + native_policy._identity_cases()
        + native_policy._retired_util_linux_cases()
        + native_policy._visible_source_cases()
    )
    target = f"CVE-2026-84782/{package}/{kind}"
    calls = 0

    def convert(
        argv: list[str], private: Path, *, payload: bytes | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        nonlocal calls
        assert private == tmp_path
        case_id, finding, expected = cases[calls]
        calls += 1
        if case_id == target:
            assert expected == 1
            changed = {**finding, "PkgID": "other@0"}
            return subprocess.CompletedProcess(argv, 0, _native_report_output(changed, 1), b"")
        if expected is None:
            return subprocess.CompletedProcess(
                argv, 1, b"", b"json decode error FixedVersion of type string"
            )
        return subprocess.CompletedProcess(argv, 0, _native_report_output(finding, expected), b"")

    monkeypatch.setattr(native_policy, "_invoke", convert)
    with pytest.raises(ValueError, match="different finding identity"):
        native_policy._run_contract("/usr/bin/trivy", Path("/tmp/policy.rego"), tmp_path)
    assert cases[calls - 1][0] == target


def test_native_identity_and_retirement_inventory_is_complete() -> None:
    identity = native_policy._identity_cases()
    retired = native_policy._retired_util_linux_cases()
    all_cases = (
        native_policy._cases()
        + native_policy._openssl_cases()
        + identity
        + retired
        + native_policy._visible_source_cases()
    )
    assert len(all_cases) == len({case_id for case_id, _, _ in all_cases}) == 122
    assert len(identity) == 28
    assert len(retired) == 8
    assert all(
        expected == 1 and "FixedVersion" not in finding
        for _, finding, expected in identity + retired
    )
    for cve, package, version, _ in native_policy.TUPLES:
        group = {
            case_id.rsplit("/", 1)[1]: finding
            for case_id, finding, _ in identity
            if case_id.split("/")[1] == package
        }
        pkgid = f"{package}@{version}"
        assert group["pkgid-prefix"]["PkgID"] == f"prefix/{pkgid}"
        assert group["pkgid-suffix"]["PkgID"] == f"{pkgid}:suffix"
        assert group["pkgid-lookalike"]["PkgID"] == f"{pkgid}0"
        if cve == "CVE-2025-69720":
            assert {
                finding["PkgID"]
                for kind, finding in group.items()
                if kind.startswith("cross-pair-")
            } == {
                f"{other}@6.4-4"
                for other in ("libncursesw6", "libtinfo6", "ncurses-base", "ncurses-bin")
                if other != package
            }
        else:
            assert group["pkgid-combined-affix"]["PkgID"] == (
                "prefix/zlib1g@1:1.2.13.dfsg-1:suffix"
            )
    assert {finding["PkgName"] for _, finding, _ in retired} == {
        "bsdutils",
        "libblkid1",
        "libmount1",
        "libsmartcols1",
        "libuuid1",
        "mount",
        "util-linux",
        "util-linux-extra",
    }
    for _, finding, _ in retired:
        package = finding["PkgName"]
        version = "1:2.38.1-5+deb12u3" if package == "bsdutils" else "2.38.1-5+deb12u3"
        assert finding["VulnerabilityID"] == "CVE-2026-53615"
        assert finding["InstalledVersion"] == version
        assert finding["PkgID"] == f"{package}@{version}"


@pytest.mark.parametrize(
    "case",
    native_policy._identity_cases()
    + native_policy._retired_util_linux_cases()
    + native_policy._visible_source_cases(),
    ids=lambda case: case[0],
)
@pytest.mark.parametrize("fault", ["count", "identity", "absent-output", "execution"])
def test_new_native_negatives_fail_closed_on_output_or_execution_error(
    case: tuple[str, dict[str, object], int | None],
    fault: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = case[0]
    cases = (
        native_policy._cases()
        + native_policy._openssl_cases()
        + native_policy._identity_cases()
        + native_policy._retired_util_linux_cases()
        + native_policy._visible_source_cases()
    )
    calls = 0

    def convert(
        argv: list[str], private: Path, *, payload: bytes | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        nonlocal calls
        assert private == tmp_path
        case_id, finding, expected = cases[calls]
        calls += 1
        if case_id == target:
            assert expected == 1
            if fault == "execution":
                return subprocess.CompletedProcess(argv, 1, b"", b"unrelated native failure")
            if fault == "absent-output":
                return subprocess.CompletedProcess(argv, 0, b"", b"")
            if fault == "count":
                return subprocess.CompletedProcess(argv, 0, _native_report_output(finding, 0), b"")
            changed = {**finding, "PkgID": "other@0"}
            return subprocess.CompletedProcess(argv, 0, _native_report_output(changed, 1), b"")
        if expected is None:
            return subprocess.CompletedProcess(
                argv, 1, b"", b"json decode error FixedVersion of type string"
            )
        return subprocess.CompletedProcess(argv, 0, _native_report_output(finding, expected), b"")

    monkeypatch.setattr(native_policy, "_invoke", convert)
    message = {
        "count": "finding count",
        "identity": "different finding identity",
        "absent-output": "invalid JSON",
        "execution": "conversion failed",
    }[fault]
    with pytest.raises(ValueError, match=message):
        native_policy._run_contract("/usr/bin/trivy", Path("/tmp/policy.rego"), tmp_path)
    assert cases[calls - 1][0] == target


def test_retired_caddy_v3_policy_is_absent_without_weakening_strict_policy() -> None:
    assert not (REPO_ROOT / "trivy/ignore-policy-caddy-go-jose-v3.rego").exists()
    assert "CVE-2026-116587" not in _policy_text()
    assert "GHSA-mgcc-cww5-fp2q" not in _policy_text()


def test_glibc_controls_preserve_both_cutoffs_and_other_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = POLICY_PATH.read_bytes()
    image = "sha256:" + "a" * 64
    dpkg = native_policy.backend_policy_bytes(shared, image)
    qualified = native_policy.backend_policy_bytes(shared, image, glibc=True)
    (tmp_path / "shared-control.rego").write_bytes(shared)
    scan = tmp_path / "backend-control.rego"
    scan.write_bytes(qualified)
    jan16, jan22 = 1800057600000000000, 1800576000000000000
    expected = [
        (shared, jan16 - 1, True, True),
        (dpkg, jan16 - 1, False, True),
        (qualified, jan16 - 1, False, False),
        (qualified, jan16, True, False),
        (qualified, jan16 + 1, True, False),
        (qualified, jan22 - 1, True, False),
        (qualified, jan22, True, True),
        (qualified, jan22 + 1, True, True),
    ]
    observed: list[tuple[str, dict[str, object], int | None]] = []

    def capture(
        _binary: str,
        fixed: Path,
        _private: Path,
        cases: list[tuple[str, dict[str, object], int | None]],
    ) -> int:
        assert fixed.read_bytes() == qualified.replace(b"time.now_ns()", str(jan22 - 1).encode())
        observed.extend(cases)
        return len(cases)

    def convert(
        argv: list[str], private: Path, *, payload: bytes
    ) -> subprocess.CompletedProcess[bytes]:
        policy, tick, dpkg_visible, glibc_visible = expected.pop(0)
        fixed = Path(argv[argv.index("--ignore-policy") + 1])
        assert fixed.parent == private
        assert fixed.read_bytes() == policy.replace(b"time.now_ns()", str(tick).encode())
        report = json.loads(payload)
        row = report["Results"][0]
        assert len(row["Secrets"]) == 1 and row["Secrets"][0]["RuleID"] == "synthetic-fixture"
        dpkg_row, libc_bin, libc6, unrelated = row["Vulnerabilities"]
        assert dpkg_row["VulnerabilityID"] == "CVE-2026-91094"
        assert unrelated["VulnerabilityID"] == "CVE-2026-85091"
        for finding, name in ((libc_bin, "libc-bin"), (libc6, "libc6")):
            assert finding["VulnerabilityID"] == "CVE-2026-146838"
            assert finding["PkgName"] == name
            assert finding["PkgID"] == name + "@2.36-9+deb12u15"
            assert finding["PkgIdentifier"]["PURL"] == (
                f"pkg:deb/debian/{name}@2.36-9%2Bdeb12u15?arch=amd64&distro=debian-12.15"
            )
        retained = [dpkg_row] if dpkg_visible else []
        if glibc_visible:
            retained.extend((libc_bin, libc6))
        row["Vulnerabilities"] = [*retained, unrelated]
        return subprocess.CompletedProcess(argv, 0, json.dumps(report).encode(), b"")

    monkeypatch.setattr(native_policy, "_run_cases", capture)
    monkeypatch.setattr(native_policy, "_invoke", convert)
    assert native_policy._run_glibc_contract("trivy", scan, tmp_path) == 74
    assert not expected
    assert len({label for label, _, _ in observed}) == len(observed) == 66
    for name in ("libc6", "libc-bin"):
        group = {
            label.split("/", 2)[2]: count
            for label, _, count in observed
            if label.startswith(f"glibc/{name}/")
        }
        assert {key for key, count in group.items() if count == 0} == {
            "missing-fix",
            "empty-fix",
            "null-fix",
        }
        assert sum(count is None for count in group.values()) == 5
        assert sum(count == 1 for count in group.values()) == 25
        assert group["wrong-PkgID"] == group["wrong-PkgIdentifier"] == 1
    assert scan.read_bytes() == qualified


@pytest.mark.parametrize("fault", ["failure", "missing-secret", "missing-finding", "extra"])
def test_glibc_mixed_report_rejects_scanner_failure_or_inventory_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    def convert(
        argv: list[str], private: Path, *, payload: bytes
    ) -> subprocess.CompletedProcess[bytes]:
        report = json.loads(payload)
        row = report["Results"][0]
        if fault == "missing-secret":
            row.pop("Secrets")
        elif fault == "missing-finding":
            row["Vulnerabilities"].pop()
        elif fault == "extra":
            row["Vulnerabilities"].append(row["Vulnerabilities"][0])
        code = 1 if fault == "failure" else 0
        return subprocess.CompletedProcess(argv, code, json.dumps(report).encode(), b"")

    monkeypatch.setattr(native_policy, "_invoke", convert)
    diagnostic = "native Trivy conversion failed" if fault == "failure" else "unexpected finding"
    with pytest.raises(ValueError, match=diagnostic):
        native_policy._check_glibc_mixed(
            "trivy", tmp_path / "policy.rego", tmp_path, dpkg_visible=True, glibc_visible=True
        )
