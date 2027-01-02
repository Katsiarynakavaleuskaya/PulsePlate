"""Recoverable private CLI controls. No real records or external service."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

import pytest

from scripts import verify_food_catalog_identity as cli
from tests.edges.test_catalog_identity import REF, RICE, RULE, WITNESS
from core.food_sources.catalog_identity import FoodDB, Bindings, DishReview


def checksum(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def fixture(root: Path, utc: bool = True, difference: bool = False) -> list[str]:
    root.chmod(0o700)
    edition = root / "edition.txt"
    edition.write_text(("UTC " if utc else "") + "2026-12-28T17:58:19.003Z\n")
    files = [edition]
    sheets: list[list[list[object]]] = [
        [["A"], ["Recipe-1"]],
        [["Header"] * 20],
        [["Header"] * 4],
        [["Header"] * 4, ["9876", "MarkerNEVERPRINT", "Branded", "D1"], [], ["note"]],
        [["Header"] * 21],
        [["Header"] * 28],
    ]
    for size in "SML":
        key = "Case-" + size
        sheets[1].append(["Recipe-1", size, *([""] * 17), "9876=150;9876=150,0"])
        sheets[2].append(["Recipe-1", size, "Synthetic title", key])
        if size == "L":
            continue
        sheets[4].append([key, "p", "Recipe-1", "v1", "a", size])
        for index in range(2):
            grams = 151 if difference and size == "S" and index == 0 else 150
            sheets[5].append(
                [
                    key,
                    str(index),
                    "test",
                    "",
                    "included",
                    "",
                    100,
                    "g",
                    3,
                    grams,
                    grams,
                    "cooked",
                    "boiled",
                    "USDA",
                    "9876",
                    "v1",
                    "matched",
                ]
            )
    sheets[5].append(["Case-M", "ignore", "", "", "excluded"])
    for sheet, rows in enumerate(sheets):
        for start in range(0, len(rows), 3):
            file = root / f"s{sheet}-{start+1:06}.jsonl"
            file.write_bytes(b"".join(cli._json(r) for r in rows[start : start + 3]))
            files.append(file)
    manifest = root / "SHA256SUMS"
    manifest.write_text("".join(f"{checksum(p)}  {p.name}\n" for p in files))
    return [
        "--input-dir",
        str(root),
        "--manifest-sha256",
        checksum(manifest),
        "--output-dir",
        "report",
    ]


def lines(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_bytes().splitlines()]


@pytest.mark.parametrize("utc", [False, True])
def test_private_repeat(tmp_path: Path, capsys: pytest.CaptureFixture[str], utc: bool) -> None:
    args = fixture(tmp_path, utc)
    assert cli.main(args) == 2
    report = tmp_path / "report"
    summary = report / "summary.json"
    data = json.loads(summary.read_text())
    counts = data["counts"]
    assert counts["included"] == counts["HOLD"] == 6
    assert counts["excluded"] == 1 and counts["dish_components"] == 4
    assert counts["candidate_components"] == 2 and counts["exact_multisets"] == 2
    assert counts["profile_blanks"] == counts["profile_notes"] == 1
    for name, digest in data["sha256"].items():
        assert checksum(report / name) == digest
    assert all(
        item["grams"] == "300" or item["grams"] == "300.0"
        for item in lines(report / "portions.jsonl")
    )
    assert all(item["publication"] == "HOLD" for item in lines(report / "occurrences.jsonl"))
    assert (report / "questions.jsonl").stat().st_size > 0
    repeat = args[:-1] + ["repeat", "--previous", "report", "--previous-sha256", checksum(summary)]
    assert cli.main(repeat) == 2
    second = tmp_path / "repeat"
    assert (second / "questions.jsonl").read_bytes() == b""
    assert checksum(second / "occurrences.jsonl") == checksum(report / "occurrences.jsonl")
    assert cli.main(args) == 1
    assert cli.main(repeat[:-4] + ["--previous", "report"]) == 1
    assert "MarkerNEVERPRINT" not in str(capsys.readouterr())


def approved_args(
    tmp_path: Path,
    *,
    version: str = "v1",
    variant: str = "a",
    two_profiles: bool = False,
    converted: bool = False,
) -> list[str]:
    args = fixture(tmp_path)
    if two_profiles:
        path = tmp_path / "s1-000001.jsonl"
        data = path.read_bytes().splitlines(keepends=True)
        data[1] = data[1].replace(b"9876", b"9877")
        path.write_bytes(b"".join(data))
        path = tmp_path / "s5-000001.jsonl"
        path.write_bytes(path.read_bytes().replace(b"9876", b"9877"))
        with (tmp_path / "s3-000004.jsonl").open("ab") as stream:
            stream.write(cli._json(["9877", "MarkerNEVERPRINT", "Branded", "D1"]))
    if converted:
        path = tmp_path / "s5-000001.jsonl"
        rows = [json.loads(line) for line in path.read_bytes().splitlines()]
        for row in rows[1:]:
            row[7] = "ml"
            row.extend([""] * 4 + ["conversion-1"])
        path.write_bytes(b"".join(map(cli._json, rows)))
    args = repin(tmp_path, args)
    assert cli.main(args) == 2
    cases = lines(tmp_path / "report" / "occurrences.jsonl")
    refs = {
        pid: REF.model_copy(
            update={
                "external": pid,
                "checksum": sha256(
                    cli._json([pid, "MarkerNEVERPRINT", "Branded", "D1"])
                ).hexdigest(),
            }
        )
        for pid in sorted({str(c["external"]) for c in cases})
    }
    rules = Bindings(
        version="v1",
        fooddb_version="f1",
        bindings=tuple(RULE.model_copy(update={"ref": ref}) for ref in refs.values()),
        occurrences={
            str(c["token"]): WITNESS.model_copy(
                update={
                    "ref": refs[str(c["external"])],
                    "dish": DishReview.model_validate(
                        {
                            "composition": c["composition"],
                            "size": c["size"],
                            "recipe": c["recipe"],
                            "version": version,
                            "variant": variant,
                            "evidence": "d" * 64,
                        }
                    ),
                }
            )
            for c in cases
        },
    )
    catalog = FoodDB(version="f1", foods={"X-1": RICE})
    food = tmp_path / "food"
    bindings = tmp_path / "bindings"
    food.write_text(catalog.model_dump_json())
    bindings.write_text(rules.model_dump_json())
    new = args[:-1] + ["resolved", "--fooddb", "food", "--bindings", "bindings"]
    assert cli.main(new) == 1
    new += ["--fooddb-sha256", checksum(food), "--bindings-sha256", checksum(bindings)]
    return new


def test_independent_catalog_and_exact_rule(tmp_path: Path) -> None:
    new = approved_args(tmp_path)
    bindings = tmp_path / "bindings"
    assert cli.main(new) == 0
    assert all(
        item["food_id"] == "X-1" and item["publication"] == "HOLD"
        for item in lines(tmp_path / "resolved" / "occurrences.jsonl")
    )
    bindings.write_text("{}")
    assert cli.main([*new, "--output-dir", "tamper"]) == 1
    assert not (tmp_path / "tamper").exists()


def test_mismatch(tmp_path: Path) -> None:
    assert cli.main(fixture(tmp_path, difference=True)) == 2
    items = lines(tmp_path / "report" / "portions.jsonl")
    assert items[0]["reasons"] == ["composition_conflict"]
    assert items[0]["mismatch_sml"] and items[1]["reasons"] == []


def test_limits_and_input_boundaries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    args = fixture(tmp_path)
    assert cli.main([*args, "--recipes", "../s0"]) == 1
    assert cli.main([*args, "--output-dir", "../out"]) == 1
    source = tmp_path / "s0-000001.jsonl"
    with monkeypatch.context() as scoped:
        scoped.setattr(cli, "MAX_ROWS", 1)
        assert cli.main(args) == 1
    with monkeypatch.context() as scoped:
        scoped.setattr(cli, "MAX_FILE", 1)
        assert cli.main(args) == 1
    source.write_bytes(source.read_bytes() + b"\n")
    assert cli.main(args) == 1
    source.unlink()
    source.symlink_to(tmp_path / "edition.txt")
    assert cli.main(args) == 1
    assert not (tmp_path / "report").exists()
    with pytest.raises(ValueError, match="offline_budget"):
        cli._budget(cli.time.monotonic() - 1900)
    with pytest.raises(ValueError, match="invalid_size"):
        cli._pair(("a", "Q"))
    with pytest.raises(ValueError, match="invalid_key"):
        cli._key(" off")
    for raw in ("-1", "0", "NaN", "1e3"):
        with pytest.raises(ValueError, match="invalid_mass"):
            cli._mass(raw)


def repin(root: Path, args: list[str]) -> list[str]:
    names = sorted(root.glob("s?-*.jsonl")) + [root / "edition.txt"]
    manifest = root / "SHA256SUMS"
    manifest.write_text("".join(f"{checksum(p)}  {p.name}\n" for p in names))
    return args[:3] + [checksum(manifest)] + args[4:]


@pytest.mark.parametrize(
    ("sheet", "row", "field", "value"),
    [
        (0, 0, 0, ""),
        (1, 1, 1, "XL"),
        (1, 1, 19, "wrong"),
        (2, 0, 3, ""),
        (3, 1, 0, "bad"),
        (4, 2, 0, "Case-S"),
        (5, 1, 0, "orphan"),
        (5, 1, 4, "uncertain"),
        (5, 1, 10, "NaN"),
    ],
)
def test_rejects_invalid_edition_data(
    tmp_path: Path,
    sheet: int,
    row: int,
    field: int,
    value: str,
) -> None:
    args = fixture(tmp_path)
    path = tmp_path / f"s{sheet}-000001.jsonl"
    data = [json.loads(raw) for raw in path.read_bytes().splitlines()]
    data[row][field] = value
    path.write_bytes(b"".join(map(cli._json, data)))
    assert cli.main(repin(tmp_path, args)) == 1
    assert not (tmp_path / "report").exists()


def test_source_manifest_and_onboarding(tmp_path: Path) -> None:
    fixtures = Path(__file__).parent / "fixtures" / "food_source_preflight"
    args = fixture(tmp_path)
    pair = ["--source-pair"]
    for phase in ("current", "incoming"):
        file = tmp_path / f"{phase}_usda_branded_manifest.json"
        file.write_bytes((fixtures / file.name).read_bytes())
        pair.extend([file.name, checksum(file)])
    assert cli.main(args + pair) == 2
    summary = json.loads((tmp_path / "report" / "summary.json").read_bytes())
    assert "usda_branded" in summary["source_preflight"]
    assert summary["publication"] == "HOLD"
    next_args = args[:-1] + ["next"]
    assert cli.main(next_args + pair + pair) == 1
    file = tmp_path / pair[3]
    file.write_bytes(b"{}")
    assert cli.main(next_args + pair[:-1] + [checksum(file)]) == 1


def test_unsafe_paths_diagnostics_and_truncation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = fixture(tmp_path)
    assert cli.main(args + ["--MarkerNEVERPRINT"]) == 1
    assert "MarkerNEVERPRINT" not in str(capsys.readouterr())
    with pytest.raises(ValueError, match="duplicate_approval_field"):
        cli._unique([("a", "one"), ("a", "two")])
    with pytest.raises(ValueError, match="bad_schema"):
        cli._cells(b'[{"a":1}]', 1)
    tmp_path.chmod(0o755)
    assert cli.main(args) == 1
    tmp_path.chmod(0o700)
    path = tmp_path / "s1-000004.jsonl"
    path.rename(tmp_path / "s1-000005.jsonl")
    assert cli.main(args) == 1
    assert cli.main(repin(tmp_path, args)) == 1
    path = tmp_path / "edition.txt"
    path.write_bytes(b"unverified")
    assert cli.main(repin(tmp_path, args)) == 1
    manifest = tmp_path / "SHA256SUMS"
    manifest.write_bytes(manifest.read_bytes() * 2)
    assert cli.main(args[:3] + [checksum(manifest)] + args[4:]) == 1


def test_previous_changes_require_new_revision(tmp_path: Path) -> None:
    args = fixture(tmp_path)
    assert cli.main(args) == 2
    previous = tmp_path / "report" / "summary.json"
    more = ["--previous", "report", "--previous-sha256", checksum(previous)]
    args = fixture(tmp_path, difference=True)
    assert cli.main(args[:-1] + ["unexpected"] + more) == 1
    (tmp_path / "edition.txt").write_text("UTC 2026-12-29T12:00:00Z")
    revised = repin(tmp_path, args)
    assert cli.main(revised[:-1] + ["delta"] + more) == 2
    assert cli.main(revised[:-1] + ["full"]) == 2
    assert checksum(tmp_path / "delta" / "occurrences.jsonl") == checksum(
        tmp_path / "full" / "occurrences.jsonl"
    )
    assert json.loads((tmp_path / "delta" / "summary.json").read_bytes())["changed"] == ["Case-S"]


@pytest.mark.parametrize(
    ("field", "value"),
    [(3, "v2"), (3, ""), (4, "other"), (4, ""), (3, "unknown"), (4, "absent"), (3, "N/A")],
)
def test_only_affected_approval_expires(tmp_path: Path, field: int, value: str) -> None:
    args = approved_args(tmp_path)
    assert cli.main(args) == 0
    file = tmp_path / "s4-000001.jsonl"
    data = [json.loads(line) for line in file.read_bytes().splitlines()]
    data[1][field] = value
    file.write_bytes(b"".join(map(cli._json, data)))
    (tmp_path / "edition.txt").write_text("UTC 2026-12-30T12:00:00Z")
    old = tmp_path / "resolved" / "summary.json"
    changed = repin(tmp_path, args)
    changed += [
        "--output-dir",
        "revised",
        "--previous",
        "resolved",
        "--previous-sha256",
        checksum(old),
    ]
    assert cli.main(changed) == 2
    result = tmp_path / "revised"
    assert json.loads((result / "summary.json").read_bytes())["changed"] == ["Case-S"]
    records = lines(result / "occurrences.jsonl")
    held = [row for row in records if row["identity"] == "HOLD"]
    assert len(held) == 2 and all(row["size"] == "S" for row in held)
    assert all("missing_dish_review" in str(row["reasons"]) for row in held)
    if value in ("", "unknown", "absent", "N/A"):
        assert all("missing_dish_revision" in str(row["reasons"]) for row in held)
    assert sum(row["identity"] == "RESOLVED" for row in records) == 4


def test_exact_component_token_does_not_override_dish_counterpart(tmp_path: Path) -> None:
    args = approved_args(tmp_path, version="v2")
    assert cli.main(args) == 2
    observed = lines(tmp_path / "resolved" / "occurrences.jsonl")
    assert all(
        "dish_review_conflict" in str(item["reasons"]) for item in observed if not item["temporary"]
    )
    assert all(item["identity"] == "RESOLVED" for item in observed if item["temporary"])


def test_questions_cover_mass_yield_and_partial_salt_evidence(tmp_path: Path) -> None:
    args = fixture(tmp_path)
    path = tmp_path / "s5-000001.jsonl"
    data = [json.loads(line) for line in path.read_bytes().splitlines()]
    for line in data[1:]:
        line[7] = "ml"
        line.extend([""] * 6 + ["yes", 1, 20, "salt source"])
    path.write_bytes(b"".join(map(cli._json, data)))
    assert cli.main(repin(tmp_path, args)) == 2
    report = tmp_path / "report"
    questions = lines(report / "questions.jsonl")
    reasons = {q["reason"] for q in questions}
    assert {"mass_basis_unverified", "unknown_yield", "iodine_incomplete"} <= reasons
    assert reasons.isdisjoint({"sheet_source_not_registered", "publication_not_authorized"})
    assert [q["affected"] for q in questions if q["reason"] == "mass_basis_unverified"] == [2]
    assert len([q for q in questions if q["reason"] == "unknown_yield"]) == 3
    assert all(
        "iodine_incomplete" in str(row["restrictions"])
        for row in lines(report / "occurrences.jsonl")
    )


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("version", "v2", "dish_review_conflict"),
        ("variant", "b", "dish_review_conflict"),
        ("recipe", "Other", "dish_review_conflict"),
        ("version", "unknown", "missing_dish_review"),
        ("dish", None, "missing_dish_review"),
        ("checked_binding", 2, "missing_dish_review"),
    ],
)
def test_sml_approvals_must_agree_before_emitting_any_component(
    tmp_path: Path, field: str, value: str | int | None, reason: str
) -> None:
    args = approved_args(tmp_path)
    original = lines(tmp_path / "report" / "occurrences.jsonl")
    candidates = [row for row in original if row["temporary"]]
    assert len(candidates) == 2 and candidates[0]["token"] != candidates[1]["token"]
    bindings = tmp_path / "bindings"
    rules = json.loads(bindings.read_bytes())
    # Only change the last occurrence. The first one must also be held.
    second = rules["occurrences"][candidates[1]["token"]]
    if field in {"dish", "checked_binding"}:
        second[field] = value
    else:
        second["dish"][field] = value
    bindings.write_bytes(cli._json(rules))
    assert cli.main([*args[:-1], checksum(bindings)]) == 2
    output = tmp_path / "resolved"
    rows = lines(output / "occurrences.jsonl")
    assert all(row["identity"] == "RESOLVED" for row in rows if not row["temporary"])
    held = [row for row in rows if row["temporary"]]
    assert len(held) == 2
    for row in held:
        assert row["identity"] == "HOLD" and row["food_id"] is None
        assert row["dish_revision"] is None and reason in str(row["reasons"])
    portions = {row["size"]: row for row in lines(output / "portions.jsonl")}
    assert portions["L"]["identity_complete"] is False
    assert portions["L"]["reasons"] == [reason]
    assert portions["S"]["identity_complete"] and portions["M"]["identity_complete"]


@pytest.mark.parametrize("count", [4095, 4096, 4097])
def test_sml_only_component_ceiling(tmp_path: Path, count: int) -> None:
    args = fixture(tmp_path)
    file = tmp_path / "s1-000004.jsonl"
    row = json.loads(file.read_bytes())
    row[19] = ";".join(["9876=1"] * count)
    file.write_bytes(cli._json(row))
    code = cli.main(repin(tmp_path, args))
    if count > 4096:
        assert code == 1 and not (tmp_path / "report").exists()
    else:
        assert code == 2
        assert len(lines(tmp_path / "report" / "occurrences.jsonl")) == 4 + count


def test_selective_revocation_and_repair(tmp_path: Path) -> None:
    args = approved_args(tmp_path, two_profiles=True)
    assert cli.main(args) == 0
    file = tmp_path / "bindings"
    rules = json.loads(file.read_bytes())
    affected = rules["bindings"][1]
    assert affected["ref"]["external"] == "9877"
    previous = "resolved"
    for name, version, revoked in (
        ("revoked", 2, True),
        ("repaired", 3, False),
        ("checked", 3, False),
    ):
        rules["version"] = name
        affected.update(version=version, revoked=revoked)
        if name == "checked":
            for occurrence in rules["occurrences"].values():
                if occurrence["ref"]["external"] == "9877":
                    occurrence["checked_binding"] = 3
        file.write_bytes(cli._json(rules))
        current = [*args[:-1], checksum(file), "--output-dir", name]
        old = tmp_path / previous / "summary.json"
        assert cli.main([*current, "--previous", previous, "--previous-sha256", checksum(old)]) == (
            0 if name == "checked" else 2
        )
        result = tmp_path / name
        summary = json.loads((result / "summary.json").read_bytes())
        assert summary["changed"] == ["Case-S"]
        observations = lines(result / "occurrences.jsonl")
        others = [r for r in observations if r["size"] != "S"]
        assert len(others) == 4 and all(r["identity"] == "RESOLVED" for r in others)
        for question in lines(result / "questions.jsonl"):
            assert question["compositions"] == ["Case-S"]
        for obs in observations:
            if obs["size"] == "S":
                if name == "checked":
                    assert obs["identity"] == "RESOLVED"
                else:
                    reason = "revoked" if revoked else "recheck_required"
                    assert obs["identity"] == "HOLD" and reason in str(obs["reasons"])
        assert cli.main([*current, "--output-dir", name + "-full"]) == (
            0 if name == "checked" else 2
        )
        assert checksum(result / "occurrences.jsonl") == checksum(
            tmp_path / (name + "-full") / "occurrences.jsonl"
        )
        previous = name


@pytest.mark.parametrize("shortened", [False, True])
def test_group_membership_is_order_independent_but_cannot_shrink(
    tmp_path: Path,
    shortened: bool,
) -> None:
    args = approved_args(tmp_path)
    assert cli.main(args) == 0
    path = tmp_path / "s5-000001.jsonl"
    data = path.read_bytes().splitlines(keepends=True)
    if shortened:
        path.write_bytes(b"".join(data[:2]))
        (tmp_path / "s5-000004.jsonl").rename(tmp_path / "s5-000003.jsonl")
        path = tmp_path / "s1-000001.jsonl"
        sml = path.read_bytes().splitlines(keepends=True)
        sml[1] = sml[1].replace(b";9876=150,0", b"")
        path.write_bytes(b"".join(sml))
    else:
        path.write_bytes(data[0] + data[2] + data[1])
    args = repin(tmp_path, args)
    assert cli.main([*args, "--output-dir", "changed"]) == (2 if shortened else 0)
    rows = lines(tmp_path / "changed" / "occurrences.jsonl")
    assert [r["size"] for r in rows if r["identity"] == "HOLD"] == (["S"] if shortened else [])


def test_original_dish_replaces_temporary_candidate_once(tmp_path: Path) -> None:
    args = approved_args(tmp_path)
    assert cli.main(args) == 0
    (tmp_path / "s4-000004.jsonl").write_bytes(
        cli._json(["Case-L", "original", "Recipe-1", "v1", "a", "L"])
    )
    original = (tmp_path / "s5-000001.jsonl").read_bytes().splitlines(keepends=True)
    (tmp_path / "s5-000007.jsonl").write_bytes(b"".join(original[1:]).replace(b"Case-S", b"Case-L"))
    (tmp_path / "edition.txt").write_text("UTC 2026-12-30T00:00:00Z")
    current = repin(tmp_path, args)
    assert (
        cli.main(
            [
                *current,
                "--output-dir",
                "original",
                "--previous",
                "resolved",
                "--previous-sha256",
                checksum(tmp_path / "resolved" / "summary.json"),
            ]
        )
        == 2
    )
    result = tmp_path / "original"
    assert json.loads((result / "summary.json").read_bytes())["changed"] == ["Case-L"]
    rows = lines(result / "occurrences.jsonl")
    assert len(rows) == 6 and all(not r["temporary"] for r in rows)
    assert [row["size"] for row in rows if row["identity"] == "HOLD"] == ["L", "L"]
    assert (result / "candidates.jsonl").read_bytes() == b""
    assert cli.main([*current, "--output-dir", "full"]) == 2
    assert checksum(result / "occurrences.jsonl") == checksum(
        tmp_path / "full" / "occurrences.jsonl"
    )


def test_conversion_needs_exact_independent_evidence(tmp_path: Path) -> None:
    args = approved_args(tmp_path, converted=True)
    assert cli.main(args) == 0
    cases = lines(tmp_path / "resolved" / "occurrences.jsonl")
    selected = [r for r in cases if r["size"] == "S"]
    assert all("mass_basis_unverified" in str(r["restrictions"]) for r in selected)
    file = tmp_path / "bindings"
    approvals = json.loads(file.read_bytes())
    for row, grams in zip(selected, ("150", "149"), strict=True):
        approvals["occurrences"][row["token"]]["conversion"] = {
            "unit": "ml",
            "reference": "conversion-1",
            "edible_g": grams,
            "evidence": "e" * 64,
        }
    file.write_bytes(cli._json(approvals))
    assert cli.main([*args[:-1], checksum(file), "--output-dir", "converted"]) == 0
    verified = lines(tmp_path / "converted" / "occurrences.jsonl")
    assert [
        r["component"] for r in verified if "mass_basis_unverified" in str(r["restrictions"])
    ] == ["1"]


@pytest.mark.parametrize("value", ["0", "unknown", "-2", "1.25"])
def test_only_positive_yield_is_known(tmp_path: Path, value: str) -> None:
    args = fixture(tmp_path)
    path = tmp_path / "s4-000001.jsonl"
    rows = [json.loads(line) for line in path.read_bytes().splitlines()]
    rows[1].extend([""] * 4 + [value])
    path.write_bytes(b"".join(map(cli._json, rows)))
    assert cli.main(repin(tmp_path, args)) == 2
    for row in lines(tmp_path / "report" / "occurrences.jsonl"):
        if row["size"] == "S":
            assert ("unknown_yield" in str(row["restrictions"])) == (value != "1.25")


def test_large_predecessor_retains_revocation_and_retired_versions(tmp_path: Path) -> None:
    args = approved_args(tmp_path)
    bindings = tmp_path / "bindings"
    original = bindings.read_bytes()
    rules = json.loads(original)
    rules["version"] = "revoked"
    rules["bindings"][0].update(version=2, revoked=True)
    bindings.write_bytes(cli._json(rules))
    revoked = [*args[:-1], checksum(bindings)]
    assert cli.main(revoked) == 2
    first = tmp_path / "resolved" / "summary.json"
    summary = json.loads(first.read_bytes())
    active = next(iter(summary["binding_history"]))
    assert summary["binding_history"][active][0] == 2
    # A long-lived predecessor can exceed the old metadata cap even with empty digests.
    retired = 210_000
    summary["binding_history"].update((f"{idx:064x}", [2147483647, ""]) for idx in range(retired))
    first.write_bytes(cli._json(summary))
    del summary
    prior = "resolved"
    for name in ("replay", "duplicate"):
        predecessor = tmp_path / prior / "summary.json"
        assert predecessor.stat().st_size > 16 << 20
        previous = ["--previous", prior, "--previous-sha256", checksum(predecessor)]
        assert cli.main([*revoked, "--output-dir", name, *previous]) == 2
        result = tmp_path / name
        assert (result / "questions.jsonl").read_bytes() == b""
        repeated = json.loads((result / "summary.json").read_bytes())
        assert repeated["changed"] == []
        history = repeated["binding_history"]
        assert len(history) == retired + 1 and history[active][0] == 2
        assert history[f"{retired - 1:064x}"] == [2147483647, ""]
        del history, repeated
        prior = name
    bindings.write_bytes(original)
    last = tmp_path / prior / "summary.json"
    rollback = [*args, "--output-dir", "rollback", "--previous", prior]
    assert cli.main([*rollback, "--previous-sha256", checksum(last)]) == 1
    assert not (tmp_path / "rollback").exists()


@pytest.mark.parametrize(
    "budget", ["MAX_SUMMARY_BYTES", "MAX_SUMMARY_REMAINDER", "MAX_HISTORY_REFS"]
)
def test_summary_limits_both_directions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, budget: str
) -> None:
    args = approved_args(tmp_path, two_profiles=True)
    assert cli.main(args) == 0
    file = tmp_path / "resolved" / "summary.json"
    expected = file.read_bytes()
    summary = json.loads(expected)
    history = summary.pop("binding_history")
    required = {
        "MAX_SUMMARY_BYTES": len(expected),
        "MAX_SUMMARY_REMAINDER": len(cli._json(summary)),
        "MAX_HISTORY_REFS": len(history),
    }[budget]
    previous = ["--previous", "resolved", "--previous-sha256", checksum(file)]
    for delta in (1, 0, -1):
        monkeypatch.setattr(cli, budget, required + delta)
        for mode, proof in (("write", []), ("read", previous)):
            output = tmp_path / f"{mode}_{delta}"
            result = cli.main([*args, "--output-dir", output.name, *proof])
            if delta < 0:
                assert result == 1 and not output.exists()
            else:
                assert result == 0
                if mode == "write":
                    assert (output / "summary.json").read_bytes() == expected
            assert file.read_bytes() == expected


def test_history_union_cannot_evict_a_retired_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = approved_args(tmp_path)
    old = tmp_path / "report" / "summary.json"
    summary = json.loads(old.read_bytes())
    summary["binding_history"] = {"a" * 64: [42, ""]}
    previous = cli._json(summary)
    old.write_bytes(previous)
    monkeypatch.setattr(cli, "MAX_HISTORY_REFS", 1)
    assert cli.main([*args, "--previous", "report", "--previous-sha256", checksum(old)]) == 1
    assert old.read_bytes() == previous
    assert not (tmp_path / "resolved").exists()


@pytest.mark.parametrize("invalid", [[True, ""], [0, ""], [2147483648, ""], [3, "truncated"]])
def test_malformed_prior_cannot_hide_retired_version(invalid: list[object]) -> None:
    with pytest.raises(ValueError, match="invalid_binding_history"):
        cli._summary_limits({"binding_history": {"a" * 64: invalid}})
