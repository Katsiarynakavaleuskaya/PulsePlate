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


def approved_args(tmp_path: Path, *, version: str = "v1", variant: str = "a") -> list[str]:
    args = fixture(tmp_path)
    assert cli.main(args) == 2
    cases = lines(tmp_path / "report" / "occurrences.jsonl")
    ref = REF.model_copy(
        update={
            "checksum": sha256(cli._json(["9876", "MarkerNEVERPRINT", "Branded", "D1"])).hexdigest()
        }
    )

    rules = Bindings(
        version="v1",
        fooddb_version="f1",
        bindings=(RULE.model_copy(update={"ref": ref}),),
        occurrences={
            str(c["token"]): WITNESS.model_copy(
                update={
                    "ref": ref,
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


@pytest.mark.parametrize(("field", "value"), [(3, "v2"), (3, ""), (4, "other"), (4, "")])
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
    if not value:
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
        ("checked_registry", "old", "missing_dish_review"),
    ],
)
def test_sml_approvals_must_agree_before_emitting_any_component(
    tmp_path: Path, field: str, value: str | None, reason: str
) -> None:
    args = approved_args(tmp_path)
    original = lines(tmp_path / "report" / "occurrences.jsonl")
    candidates = [row for row in original if row["temporary"]]
    assert len(candidates) == 2 and candidates[0]["token"] != candidates[1]["token"]
    bindings = tmp_path / "bindings"
    rules = json.loads(bindings.read_bytes())
    # Only change the last occurrence. The first one must also be held.
    second = rules["occurrences"][candidates[1]["token"]]
    if field in {"dish", "checked_registry"}:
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
