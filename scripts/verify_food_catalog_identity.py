"""Private offline six-sheet export auditor. No database or provider adapters."""

from __future__ import annotations

import argparse
import json
import os
import re
import resource
import stat
import tempfile
import time
from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping
from contextlib import ExitStack, contextmanager
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import BinaryIO, NoReturn

from core.food_sources.catalog_identity import (
    MAX_COMPONENTS,
    Bindings,
    FoodDB,
    Registry,
    parse_pairs,
)

from core.food_sources.source_preflight import build_source_preflight_report

MAX_FILE = 512 << 20
MAX_ROWS = 1_000_000
MAX_LINE = 1 << 20
MAX_SUMMARY_BYTES = 128 << 20
MAX_SUMMARY_REMAINDER = 48 << 20
MAX_HISTORY_REFS = 500_000
_HISTORY_DIGEST = re.compile(r"[0-9a-f]{64}")
WIDTHS = (1, 20, 4, 4, 21, 28)
FILES = ("recipes", "sml", "variants", "profiles", "portions", "components")
OUTPUTS = (
    "profiles",
    "occurrences",
    "candidates",
    "portions",
    "questions",
    "decisions",
    "excluded",
)
CHUNK = re.compile(r"s([0-5])-([0-9]{6})\.jsonl")
Cells = tuple[str, ...]


def _json(data: object) -> bytes:
    return (
        json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()


def _name(value: str) -> str:
    if not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", value):
        raise ValueError("bad_filename")
    return value


def _budget(start: float) -> None:
    if (
        time.monotonic() - start > 1800
        or resource.getrusage(resource.RUSAGE_SELF).ru_maxrss > 1900 * 1024
    ):
        raise ValueError("offline_budget")


@contextmanager
def _open(path: Path) -> Iterator[BinaryIO]:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_FILE:
            raise ValueError("bad_input")
        yield stream


def _small(path: Path, expected: str, limit: int = 16 * MAX_LINE) -> bytes:
    with _open(path) as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit or sha256(raw).hexdigest() != expected:
        raise ValueError("checksum")
    return raw


def _cells(line: bytes, width: int) -> Cells:
    values = json.loads(line, parse_float=Decimal)
    if (
        not isinstance(values, list)
        or len(values) > width
        or any(type(v) not in (str, int, Decimal, bool, type(None)) for v in values)
    ):
        raise ValueError("bad_schema")
    return tuple("" if v is None else str(v) for v in values) + ("",) * (width - len(values))


class Export:
    def __init__(self, root: Path, digest: str) -> None:
        self.root = root
        self.digest = digest
        self.start = time.monotonic()
        self.hashes: dict[str, str] = {}
        self.sizes: dict[str, int] = {}
        for line in _small(root / "SHA256SUMS", digest).decode().splitlines():
            checksum, name = line.split("  ", 1)
            if (
                not re.fullmatch("[0-9a-f]{64}", checksum)
                or name in self.hashes
                or (name != "edition.txt" and not CHUNK.fullmatch(name))
            ):
                raise ValueError("manifest")
            self.hashes[name] = checksum
        if {p.name for p in root.iterdir() if CHUNK.fullmatch(p.name)} != self.hashes.keys() - {
            "edition.txt"
        }:
            raise ValueError("unexpected_chunk")
        self.edition = (
            _small(root / "edition.txt", self.hashes["edition.txt"])
            .decode()
            .splitlines()[0]
            .removeprefix("UTC ")
        )
        if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z", self.edition):
            raise ValueError("edition")
        self.instant = datetime.fromisoformat(self.edition)

    def rows(self, i: int) -> Iterator[tuple[int, Cells]]:
        number = 0
        for name in sorted(n for n in self.hashes if n.startswith(f"s{i}-")):
            if int(name[3:9]) != number + 1:
                raise ValueError("chunk_gap")
            digest = sha256()
            size = 0
            with _open(self.root / name) as stream:
                while line := stream.readline(MAX_LINE + 1):
                    size += len(line)
                    number += 1
                    if len(line) > MAX_LINE or number > MAX_ROWS or size > MAX_FILE:
                        raise ValueError("file_limit")
                    if number % 256 == 0:
                        _budget(self.start)
                    digest.update(line)
                    cells = _cells(line, WIDTHS[i])
                    if number == 1:
                        if not cells[0] or not cells[-1]:
                            raise ValueError("missing_header")
                    else:
                        yield number, cells
            if not size or digest.hexdigest() != self.hashes[name]:
                raise ValueError("chunk_checksum")
            self.sizes[name] = size
        if number < 2:
            raise ValueError("missing_sheet")


def _key(value: str) -> str:
    if not value or value.strip() != value or len(value) > 255:
        raise ValueError("invalid_key")
    return value


def _pair(cells: Cells) -> tuple[str, str]:
    if cells[1] not in ("S", "M", "L"):
        raise ValueError("invalid_size")
    return _key(cells[0]), cells[1]


def _mass(value: str) -> Decimal:
    if not re.fullmatch(r"[0-9]{1,7}(?:[.,][0-9]{1,8})?", value):
        raise ValueError("invalid_mass")
    grams = Decimal(value.replace(",", "."))
    if grams <= 0:
        raise ValueError("invalid_mass")
    return grams


def _known(value: str) -> bool:
    return (
        bool(value)
        and value.strip() == value
        and value.casefold() not in {"unknown", "absent", "n/a"}
    )


def _valid_yield(value: str) -> bool:
    try:
        _mass(value)
    except ValueError:
        return False
    return True


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("duplicate_approval_field")
    return values


def _summary_limits(summary: Mapping[str, object]) -> None:
    """Account for live and retired references without pruning either on overflow."""
    history = summary.get("binding_history", {})
    if not isinstance(history, dict) or len(history) > MAX_HISTORY_REFS:
        raise ValueError("history_limit")
    for ref, entry in history.items():
        if (
            not isinstance(ref, str)
            or not _HISTORY_DIGEST.fullmatch(ref)
            or not isinstance(entry, (list, tuple))
            or len(entry) != 2
            or type(entry[0]) is not int
            or not 1 <= entry[0] <= 2147483647
            or not isinstance(entry[1], str)
            or (entry[1] and not _HISTORY_DIGEST.fullmatch(entry[1]))
        ):
            raise ValueError("invalid_binding_history")
    remainder = {key: value for key, value in summary.items() if key != "binding_history"}
    size = 1  # trailing newline
    encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    for fragment in encoder.iterencode(remainder):
        size += len(fragment.encode())
        if size > MAX_SUMMARY_REMAINDER:
            raise ValueError("summary_remainder_limit")


def _write_summary(path: Path, summary: Mapping[str, object]) -> None:
    _summary_limits(summary)
    # Stream UTF-8 to the private work directory. Do not build a second history-sized string.
    with path.open("x", encoding="utf-8", newline="\n") as output:
        json.dump(summary, output, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        output.write("\n")
    if path.stat().st_size > MAX_SUMMARY_BYTES:
        raise ValueError("summary_limit")


def _approved(path: Path, checksum: str) -> bytes:
    # Strict JSON models also need a duplicate-key check before materialization.
    data = _small(path, checksum, 64 * MAX_LINE)
    json.loads(data, object_pairs_hook=_unique)
    return data


def _registry(root: Path, args: argparse.Namespace) -> Registry:
    options = (args.fooddb, args.bindings, args.fooddb_sha256, args.bindings_sha256)
    if not any(options):
        return Registry(
            FoodDB(version="unavailable", foods={}),
            Bindings(
                version="unavailable", fooddb_version="unavailable", bindings=(), occurrences={}
            ),
        )
    if not all(options):
        raise ValueError("missing_independent_approval")
    return Registry(
        FoodDB.model_validate_json(_approved(root / _name(args.fooddb), args.fooddb_sha256)),
        Bindings.model_validate_json(_approved(root / _name(args.bindings), args.bindings_sha256)),
    )


def _preflight(root: Path, args: argparse.Namespace) -> dict[str, str]:
    """Only dry-run file checks. Registered-source evidence cannot grant any operation."""
    verified: dict[str, str] = {}
    policies = Path(__file__).resolve().parents[1] / "docs" / "architecture"
    for current, current_pin, incoming, incoming_pin in args.source_pair:
        with tempfile.TemporaryDirectory(dir=root) as temporary:
            old, new = Path(temporary) / "current.json", Path(temporary) / "incoming.json"
            old.write_bytes(_approved(root / _name(current), current_pin))
            new.write_bytes(_approved(root / _name(incoming), incoming_pin))
            result = build_source_preflight_report(
                old,
                new,
                catalog_path=policies / "FOOD_DATA_SOURCE_CATALOG_PR3_2026-04-24.json",
                onboarding_path=policies / "FOOD_DATA_SOURCE_ONBOARDING_PR5_2026-04-28.json",
            )
            if result["success"] is not True:
                raise ValueError("source_preflight")
            data = json.loads(new.read_bytes())
            if data["source"] in verified:
                raise ValueError("duplicate_source")
            verified[data["source"]] = data["source_version"]
    return verified


class Report:
    def __init__(self, work: Path, stack: ExitStack) -> None:
        self.work = work
        self.outputs = {
            key: stack.enter_context((work / (key + ".jsonl")).open("xb")) for key in OUTPUTS
        }
        self.hashes = {key: sha256() for key in OUTPUTS}
        self.counts: Counter[str] = Counter()
        self.questions: dict[tuple[str, ...], Counter[str]] = defaultdict(Counter)
        self.dependency: dict[str, str] = {}

    def emit(self, key: str, **values: object) -> None:
        line = _json(values)
        self.outputs[key].write(line)
        self.hashes[key].update(line)

    def close_questions(self, previous: dict[str, str]) -> dict[str, str]:
        result = {}
        for key, impact in sorted(self.questions.items()):
            ref = sha256(_json(key)).hexdigest()
            digest = sha256(
                _json(
                    [(name, count, self.dependency[name]) for name, count in sorted(impact.items())]
                )
            ).hexdigest()
            result[ref] = digest
            if previous.get(ref) != digest:
                owner = (
                    "FoodDB"
                    if key[0] == "missing_food_id"
                    else (
                        "Nutrition"
                        if key[0]
                        in {
                            "iodine_incomplete",
                            "mass_basis_unverified",
                            "missing_profile_evidence",
                            "profile_conflict",
                            "unknown_profile",
                            "revoked",
                        }
                        else "Hermes"
                    )
                )
                self.emit(
                    "questions",
                    reason=key[0],
                    external=key[1],
                    revision=key[2],
                    scope=key[3],
                    owner=owner,
                    action="review_" + key[0],
                    affected=impact.total(),
                    compositions=sorted(impact),
                )
        return result


def reconcile(source: Export, registry: Registry, report: Report, spool: BinaryIO) -> None:
    counts = report.counts
    recipes: dict[str, int] = {}
    for n, row in source.rows(0):
        if _key(row[0]) in recipes:
            raise ValueError("duplicate_recipe")
        recipes[row[0]] = n
    variants: dict[tuple[str, str], list[tuple[int, str]]] = defaultdict(list)
    owners: Counter[str] = Counter()
    for n, row in source.rows(2):
        variants[_pair(row)].append((n, row[3]))
        owners[row[3]] += 1
    profiles: dict[str, tuple[int, Cells]] = {}
    for n, row in source.rows(3):
        if not re.fullmatch(r"[0-9]+", row[0]):
            if row[3]:
                raise ValueError("profile_key")
            counts["profile_notes" if any(row) else "profile_blanks"] += 1
            continue
        if row[0] in profiles:
            raise ValueError("duplicate_profile")
        profiles[row[0]] = n, row
        report.emit("profiles", row=n, external=row[0], profile=row, edition=source.edition)
    portions: dict[str, tuple[int, Cells]] = {}
    for n, row in source.rows(4):
        if _key(row[0]) in portions:
            raise ValueError("duplicate_portion")
        portions[row[0]] = n, row
    # Unlinked private spool. Only offsets cross component chunk boundaries.
    offsets: dict[str, list[int]] = defaultdict(list)
    for n, row in source.rows(5):
        if row[0] not in portions or row[4] not in {"included", "excluded"}:
            raise ValueError("orphan_or_inclusion")
        if row[4] == "excluded":
            report.emit("excluded", row=n, component=row)
            counts["excluded"] += 1
            continue
        if len(offsets[row[0]]) >= MAX_COMPONENTS:
            raise ValueError("component_limit")
        offsets[row[0]].append(spool.tell())
        spool.write(_json((n, row)))
    seen: set[tuple[str, str]] = set()
    used: set[str] = set()
    external: set[str] = set()
    versions: set[tuple[str, str, str]] = set()
    resolved_ids: set[str] = set()
    dish: set[str] = set()
    supplement: set[str] = set()
    for sml_number, row in source.rows(1):
        match = _pair(row)
        recipe, size = match
        if match in seen or recipe not in recipes:
            raise ValueError("ambiguous_sml")
        seen.add(match)
        problems = []
        choices = variants.get(match, [])
        if len(choices) != 1 or not choices[0][1] or owners[choices[0][1]] != 1:
            problems.append("ambiguous_composition")
            composition = "temporary-" + sha256(_json(match)).hexdigest()
        else:
            composition = _key(choices[0][1])
        pairs = parse_pairs(row[19])
        actual: list[tuple[int, Cells]] = []
        portion = portions.get(composition)
        dish_revision = (portion[1][3], portion[1][4]) if portion else None
        if portion:
            used.add(composition)
            if not _known(portion[1][3]) or not _known(portion[1][4]):
                problems.append("missing_dish_revision")
            if (portion[1][2], portion[1][5]) != match:
                problems.append("portion_conflict")
            for offset in offsets[composition]:
                spool.seek(offset)
                line, component = json.loads(spool.readline())
                actual.append((line, tuple(component)))
            actual.sort(key=lambda item: item[1][1])
            compared = Counter((r[14], _mass(r[10])) for _, r in actual)
            if compared != Counter(pairs):
                problems.append("composition_conflict")
            if len({r[1] for _, r in actual}) != len(actual):
                problems.append("duplicate_component")
            counts["dish_portions"] += 1
            counts["dish_components"] += len(actual)
            counts["exact_multisets"] += int(compared == Counter(pairs))
        else:
            counts["candidate_portions"] += 1
            counts["candidate_components"] += len(pairs)
            report.emit(
                "candidates",
                composition=composition,
                recipe=recipe,
                size=size,
                pairs=[(p, str(g)) for p, g in pairs],
                sml_row=sml_number,
                variants=choices,
            )
        source_rows = (
            actual
            if portion
            else [
                (
                    sml_number,
                    (
                        "",
                        f"temporary-{position}",
                        *(("",) * 8),
                        str(grams),
                        "",
                        "",
                        "",
                        profile_id,
                        *(("",) * 13),
                    ),
                )
                for position, (profile_id, grams) in enumerate(sorted(pairs), 1)
            ]
        )
        if not source_rows:
            raise ValueError("empty_composition")
        # Keep the input token independent of the candidate's later approvals.
        # A partial or contradictory set of reviews holds the whole candidate.
        # Bind every approval to the entire composition, without source row positions.
        membership = sha256(
            _json(
                (
                    sorted((p, str(g.normalize())) for p, g in pairs),
                    sorted(sha256(_json(component)).hexdigest() for _, component in source_rows),
                )
            )
        ).hexdigest()
        tokens = []
        revisions: set[tuple[str, str]] = set()
        missing_review = conflicting_review = False
        for _, component in source_rows:
            profile = profiles.get(component[14])
            token = sha256(
                _json(
                    (
                        composition,
                        match,
                        dish_revision,
                        membership,
                        component,
                        profile[1] if profile else None,
                    )
                )
            ).hexdigest()
            tokens.append(token)
            if not portion:
                witness = registry.witnesses.get(token)
                if not witness or not witness.dish or not registry.current(witness):
                    missing_review = True
                    continue
                review = witness.dish
                if not _known(review.version) or not _known(review.variant):
                    missing_review = True
                    continue
                if (review.composition, review.recipe, review.size) != (composition, recipe, size):
                    conflicting_review = True
                revisions.add((review.version, review.variant))
        if missing_review:
            problems.append("missing_dish_review")
        if conflicting_review or len(revisions) > 1:
            problems.append("dish_review_conflict")

        ready = True
        decisions = []
        grams = Decimal(0)

        for position, ((line, component), token) in enumerate(
            zip(source_rows, tokens, strict=True), 1
        ):
            pid = _key(component[14])
            amount = _mass(component[10])
            grams += amount
            external.add(pid)
            (dish if portion else supplement).add(pid)
            profile = profiles.get(pid)
            if component[15]:
                versions.add((pid, component[13], component[15]))
            component_key = component[1]
            witness = registry.witnesses.get(token)
            errors = list(problems)
            restrictions = ["publication_not_authorized", "sheet_source_not_registered"]
            reviewed = witness.dish if witness else None
            if reviewed is None:
                errors.append("missing_dish_review")
            elif (reviewed.composition, reviewed.recipe, reviewed.size) != (
                composition,
                recipe,
                size,
            ) or (
                dish_revision is not None and dish_revision != (reviewed.version, reviewed.variant)
            ):
                errors.append("dish_review_conflict")
            if not profile:
                errors.append("unknown_profile")
            if not component_key:
                errors.append("missing_component")
            if witness and (
                not profile
                or witness.ref.external != pid
                or witness.ref.dataset != profile[1][2]
                or witness.ref.source != "USDA"
                or witness.ref.checksum != sha256(_json(profile[1])).hexdigest()
                or (component[15] and witness.ref.revision != component[15])
            ):
                errors.append("profile_conflict")
            if witness and (
                component[13]
                and component[13] != witness.ref.source
                or component[11]
                and component[11] != witness.attributes.state
                or component[12]
                and component[12] != witness.attributes.method
            ):
                errors.append("source_variant_conflict")
            conversion = witness.conversion if witness else None
            if (
                portion
                and component[7] != "g"
                and (
                    not _known(component[7])
                    or not _known(component[21])
                    or not conversion
                    or conversion.unit != component[7]
                    or conversion.reference != component[21]
                    or conversion.edible_g != amount
                )
            ):
                restrictions.append("mass_basis_unverified")
            if not portion or not _valid_yield(portion[1][10]):
                restrictions.append("unknown_yield")
            # Salt iodine concentration is not a complete ingredient iodine review.
            if not witness or not witness.iodine_evidence:
                restrictions.append("iodine_incomplete")
            decision = registry.decide(
                witness, component[27], conflict=tuple(errors), restricted=tuple(restrictions)
            )
            if decision.food_id:
                resolved_ids.add(decision.food_id)
            counts[decision.identity] += 1
            counts["included"] += 1
            ready &= decision.identity == "RESOLVED"
            for reason in (*decision.reasons, *decision.restrictions):
                if reason in {"publication_not_authorized", "sheet_source_not_registered"}:
                    continue
                if reason in {
                    "unknown_yield",
                    "missing_dish_review",
                    "missing_dish_revision",
                    "dish_review_conflict",
                }:
                    group = (reason, "", "", composition)
                elif reason in {
                    "missing_food_id",
                    "missing_profile_evidence",
                    "revoked",
                    "iodine_incomplete",
                }:
                    group = (reason, pid, component[15], "")
                else:
                    group = (reason, pid, component[15], composition)
                report.questions[group][composition] += 1
            report.emit(
                "occurrences",
                composition=composition,
                position=position,
                component=component_key,
                recipe=recipe,
                size=size,
                external=pid,
                profile_row=profile[0] if profile else None,
                sml_row=sml_number,
                dish_row=line if portion else None,
                temporary=not portion,
                edible_g=str(amount),
                input_unit=component[7] if portion else "g",
                basis=component[20] if portion else "sml_edible_g",
                conversion=conversion.model_dump(mode="json") if conversion else None,
                dish_revision=dish_revision,
                dish_review=reviewed.model_dump() if reviewed else None,
                iodine_evidence=witness.iodine_evidence if witness else None,
                source_ref=component[17],
                profile_version=component[15],
                proposed=component[27],
                token=token,
                identity=decision.identity,
                reasons=decision.reasons,
                profile_ref=witness.ref.model_dump() if witness else None,
                primary=decision.reasons[0] if decision.reasons else None,
                food_id=decision.food_id,
                evidence=decision.evidence,
                restrictions=decision.restrictions,
                publication="HOLD",
            )
            decisions.append(
                (
                    token,
                    decision.reasons,
                    decision.restrictions,
                    decision.food_id,
                    decision.evidence,
                    witness.model_dump(mode="json") if witness else None,
                )
            )
        report.dependency[composition] = sha256(
            _json(
                (
                    match,
                    portion[1] if portion else None,
                    sorted((p, str(g)) for p, g in pairs),
                    decisions,
                )
            )
        ).hexdigest()
        report.emit(
            "portions",
            recipe=recipe,
            recipe_row=recipes[recipe],
            size=size,
            composition=composition,
            variant_rows=choices,
            sml_row=sml_number,
            portion_row=portion[0] if portion else None,
            grams=str(grams),
            components=len(source_rows),
            reasons=problems,
            identity_complete=ready,
            publication="HOLD",
            mismatch_sml=[(p, str(g)) for p, g in pairs] if problems else [],
        )
        counts["complete_compositions"] += int(ready)
    if (
        set(portions) != used
        or variants.keys() - seen
        or seen != {(r, s) for r in recipes for s in "SML"}
        or not profiles
        or counts["included"] != sum(counts[k] for k in ("HOLD", "RESOLVED", "REJECT"))
    ):
        raise ValueError("incomplete_export")
    for bindings in registry.index.values():
        for rule in bindings:
            report.emit("decisions", binding=rule.model_dump(), registry=registry.version)
    counts.update(
        recipes=len(recipes),
        portions=len(seen),
        profiles=len(profiles),
        external_ids=len(external),
        dish_ids=len(dish),
        candidate_ids=len(supplement),
        shared_ids=len(dish & supplement),
        profile_versions=len(versions),
        food_ids=len(resolved_ids),
    )


def run(args: argparse.Namespace) -> int:
    root = Path(args.input_dir)
    mode = root.lstat().st_mode
    if not stat.S_ISDIR(mode) or mode & 0o077:
        raise ValueError("private_directory_required")
    output = root / _name(args.output_dir)
    if output.exists() or output.is_symlink():
        raise ValueError("output_collision")
    source = Export(root, args.manifest_sha256)
    for i, file in enumerate(FILES):
        if getattr(args, file) != f"s{i}":
            raise ValueError("wrong_sheet")
    registry = _registry(root, args)
    preflight = _preflight(root, args)
    prior = {}
    if args.previous:
        old = root / _name(args.previous)
        if not stat.S_ISDIR(old.lstat().st_mode) or not args.previous_sha256:
            raise ValueError("missing_previous_proof")
        prior = json.loads(
            _small(old / "summary.json", args.previous_sha256, MAX_SUMMARY_BYTES),
            object_pairs_hook=_unique,
        )
        if not isinstance(prior, dict):
            raise ValueError("invalid_summary")
        _summary_limits(prior)
        _budget(source.start)
        instant = datetime.fromisoformat(prior["edition"])
        if (
            prior["schema"] != "private.food.v2"
            or instant > source.instant
            or (instant == source.instant and prior["manifest"] != source.digest)
            or (
                prior["registry"] == registry.version
                and (
                    prior["fooddb_sha256"] != args.fooddb_sha256
                    or prior["bindings_sha256"] != args.bindings_sha256
                )
            )
        ):
            raise ValueError("revision_conflict")
    binding_history = registry.history(prior.pop("binding_history", {}))
    if len(binding_history) > MAX_HISTORY_REFS:
        raise ValueError("history_limit")
    _budget(source.start)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp) / "report"
        work.mkdir(mode=0o700)
        with ExitStack() as stack, tempfile.TemporaryFile(dir=tmp) as spool:
            report = Report(work, stack)
            reconcile(source, registry, report, spool)
            questions = report.close_questions(prior.get("questions", {}))
        previous = prior.get("dependencies", {})
        if previous.keys() - report.dependency.keys() and not args.complete_replacement:
            raise ValueError("unconfirmed_removal")
        changed = sorted(
            k
            for k in report.dependency.keys() | previous.keys()
            if previous.get(k) != report.dependency.get(k)
        )
        counts = report.counts
        counts["changed"] = len(changed)
        counts["questions"] = len(questions)
        for outcome in ("RESOLVED", "REJECT", "HOLD"):
            counts[outcome] += 0
        summary = {
            "schema": "private.food.v2",
            "edition": source.edition,
            "manifest": source.digest,
            "source_preflight": preflight,
            "analysis_only": True,
            "inputs": source.hashes,
            "bytes": source.sizes,
            "registry": registry.version,
            "binding_history": binding_history,
            "fooddb_sha256": args.fooddb_sha256,
            "bindings_sha256": args.bindings_sha256,
            "counts": counts,
            "questions": questions,
            "dependencies": report.dependency,
            "changed": changed,
            "capacity": "unmeasured",
            "publication": "HOLD",
            "sha256": {k + ".jsonl": h.hexdigest() for k, h in report.hashes.items()},
        }
        _write_summary(work / "summary.json", summary)
        _budget(source.start)
        work.rename(output)
    print(_json({"counts": counts, "capacity": "unmeasured"}).decode().strip())
    return 1 if counts["REJECT"] else 2 if counts["HOLD"] else 0


class PrivateArguments(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise ValueError("invalid_arguments")


def main(argv: list[str] | None = None) -> int:
    parser = PrivateArguments(allow_abbrev=False)
    for name in ("input-dir", "manifest-sha256", "output-dir"):
        parser.add_argument("--" + name, required=True)
    for i, file in enumerate(FILES):
        parser.add_argument("--" + file, default=f"s{i}")
    for name in (
        "fooddb",
        "fooddb-sha256",
        "bindings",
        "bindings-sha256",
        "previous",
        "previous-sha256",
    ):
        parser.add_argument("--" + name)
    parser.add_argument("--source-pair", nargs=4, action="append", default=[])
    parser.add_argument("--complete-replacement", action="store_true")
    try:
        return run(parser.parse_args(argv))
    except (ValueError, OSError, ArithmeticError, KeyError, IndexError, TypeError, RecursionError):
        print('{"status":"REJECT","capacity":"unmeasured"}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
