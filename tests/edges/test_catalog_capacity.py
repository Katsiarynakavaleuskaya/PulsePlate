"""DB02D-G2 seed 19. Aggregate histograms only, no source keys or values."""

from __future__ import annotations

import json
import os
import resource
import time
from collections.abc import Iterator
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from statistics import quantiles

import pytest
from sqlalchemy import text

from core.food_sources import catalog_release as v2
from core.food_sources import catalog_release_postgres as store
from core.food_sources.catalog_release_snapshot import export_snapshot, inspect_snapshot
from tests.edges.test_catalog_postgres import require_feature

# Frozen anonymous (frequency:count) and (ingredient count:count) distributions.
_DISH = (
    "3:8 6:5 9:5 12:5 15:5 18:5 21:6 24:3 27:3 30:5 33:2 36:10 39:4 42:3 45:2 "
    "48:1 51:2 54:3 57:2 60:1 63:3 66:2 69:1 72:4 75:2 81:1 84:1 87:1 90:1 93:7 "
    "96:2 102:2 105:1 108:1 111:2 117:2 120:1 135:1 138:1 141:2 144:4 153:1 "
    "168:1 171:1 186:1 189:1 198:3 201:1 204:1 216:2 219:3 222:1 225:1 228:1 "
    "255:1 264:1 267:1 276:1 282:1 285:1 300:1 324:1 333:1 348:1 384:1 402:1 "
    "417:1 420:1 450:1 543:1 555:1 579:1 609:1 699:1 750:1 810:1 957:1 990:1 "
    "1071:1 1083:1 1236:1 1341:1 1689:1 1752:1 1926:1 2931:1 "
)
_EXTRA = (
    "3:63 6:42 9:24 12:10 15:14 18:11 21:7 24:5 27:4 30:7 33:3 36:2 39:5 42:5 "
    "48:1 51:1 54:2 63:3 66:1 75:1 84:1 87:1 90:3 93:1 96:2 99:1 102:1 105:1 "
    "111:1 117:1 138:1 150:1 156:1 165:1 174:1 192:1 240:1 243:1 285:1 306:1 "
    "312:1 324:1 381:1 384:1 504:1 750:1 "
)
_DISH_SIZES = (
    "3:9 4:48 5:81 6:168 7:276 8:474 9:576 10:597 11:483 12:429 13:210 14:99 " "15:51 16:30 "
)
_EXTRA_SIZES = "2:12 3:36 4:96 5:183 6:222 7:249 8:180 9:132 10:93 11:30 12:18 13:15 14:3 "
_WIDTHS = "384:12111 512:17965 640:2212 768:871 896:1173 "
_PORTIONS = "768:57 896:247 1024:830 1152:1151 1280:883 1408:309 1536:51 1664:3 "
_SML = "128:4 256:1934 384:2858 512:4 "
_EXPECTED = {
    1: (185980035, 57126828465),
    5: (931408185, 287317952745),
    10: (1866307395, 578618429790),
}


def expand(histogram: str, divisor: int = 1) -> list[int]:
    values = []
    for pair in histogram.split():
        key, count = map(int, pair.split(":"))
        assert count % divisor == 0
        values.extend([key] * (count // divisor))
    return sorted(values, reverse=True)


def recipes() -> Iterator[list[int]]:
    for distribution, sizes, gap in ((_DISH, _DISH_SIZES, 0), (_EXTRA, _EXTRA_SIZES, 54)):
        remaining = {
            rank if rank < 118 else rank + gap: frequency // 3
            for rank, frequency in enumerate(expand(distribution))
        }
        for width in expand(sizes, 3):
            chosen = sorted(remaining, key=lambda p: (-remaining[p], p))[:width]
            for p in chosen:
                remaining[p] -= 1
            yield chosen
        assert not any(remaining.values())


def mass(c: int, j: int, s: int, k: int, p: int) -> Decimal:
    return Decimal(101 + (31 * j + 17 * p + 7 * k + 13 * s + 19 * c) % 9000) / 100


def test_g2_independent_totals() -> None:
    groups = tuple(recipes())
    assert len(groups) == 1600
    assert sum(map(len, groups[:1177])) * 3 == 34332
    assert sum(map(len, groups[1177:])) * 3 == 8847
    assert len({p for group in groups for p in group}) == 294
    grams = contribution = 0
    for c in range(10):
        for j, group in enumerate(groups):
            for s in range(3):
                for k, p in enumerate(group):
                    amount = int(100 * mass(c, j, s, k, p))
                    grams += amount
                    contribution += amount * (13 + (11 * p + c) % 1900)
        if c + 1 in _EXPECTED:
            assert (grams, contribution) == _EXPECTED[c + 1]


SIZES: tuple[v2.Size, ...] = ("S", "M", "L")
REGISTRY = sha256(b"DB02D-G2:19:approved").hexdigest()


def profile(c: int, p: int) -> v2.Profile:
    ref = f"{c:02}-{p:03}"
    return v2.Profile(
        id="F" + ref,
        food_id="Food" + ref,
        revision=1,
        name="Fixture",
        dataset="demo",
        release="r1",
        variant="cooked",
        registry=REGISTRY,
        evidence=sha256(ref.encode()).hexdigest(),
        per_g=Decimal(100),
        nutrient=v2.Nutrient(
            field="protein_g", unit="g", value=Decimal(13 + (11 * p + c) % 1900) / 100
        ),
    )


def generate(scale: int) -> Iterator[v2.Row]:
    for c in range(scale):
        for p in range(294):
            yield profile(c, p)
    references: dict[tuple[int, int], tuple[str, Decimal]] = {}
    widths = expand(_WIDTHS)
    sml = expand(_SML)
    portions = expand(_PORTIONS)
    for c in range(scale):
        profiles = [profile(c, p) for p in range(294)]
        occurrence = 0
        for j, chosen in enumerate(recipes()):
            recipe = f"Recipe{c:02}-{j:04}"
            for s, size in enumerate(SIZES):
                ingredients = []
                for k, p in enumerate(chosen):
                    food = profiles[p]
                    ingredients.append(
                        v2.Ingredient(
                            component_id=f"C{k:02}",
                            profile_id=food.id,
                            revision=1,
                            checksum=food.checksum,
                            food_id=food.food_id,
                            evidence=food.evidence,
                            grams=mass(c, j, s, k, p),
                            origin="G" * widths[occurrence % len(widths)],
                        )
                    )
                    occurrence += 1
                composition = v2.Composition(
                    id=recipe + f"-v1-{s}",
                    revision=1,
                    recipe=recipe,
                    size=size,
                    name="R" * sml[3 * j + s],
                    ingredients=tuple(ingredients),
                )
                references[c, 3 * j + s] = (
                    composition.checksum,
                    sum((i.grams for i in ingredients), Decimal(0)),
                )
                yield composition
    # Construct portions from a second deterministic pass without retaining recipe payloads.
    for c in range(scale):
        for j, chosen in enumerate(recipes()):
            recipe = f"Recipe{c:02}-{j:04}"
            for s, size in enumerate(SIZES):
                index = 3 * j + s
                checksum, grams = references[(c, index)]
                yield v2.Portion(
                    id=f"Portion{c:02}-{index:04}",
                    revision=1,
                    composition=recipe + f"-v1-{s}",
                    name="P" * portions[index % len(portions)],
                    composition_revision=1,
                    size=size,
                    composition_checksum=checksum,
                    grams=grams,
                )


def expected(scale: int) -> v2.Totals:
    grams, value = _EXPECTED[scale]
    return v2.Totals(
        294 * scale,
        4800 * scale,
        4800 * scale,
        Decimal(grams) / 100,
        Decimal(value) / 1000000,
        "complete",
    )


def test_full_auto_binding() -> None:
    summary = v2.Audit(REGISTRY)
    for row in generate(1):
        summary.add(row, v2.encode(row))
    assert summary.finish() == expected(1)
    assert (summary.records, summary.links) == (9894, 47979)


# Frozen separately from the generator after independent aggregate verification.
# Public synthetic G2 manifest SHA-256 hashes from metrics.json in Drive archive
# 1scdXlv2ZStKWKCulUXTgeWWb16aGKUWe.
_APPROVED = {
    (
        1,
        256,
    ): "16814fd30bb9191ee601e85e8ed1d95c582555d7f2b077529941530f3776bb2a",  # pragma: allowlist secret
    (
        5,
        256,
    ): "32bd896422f3991e641f8e63745dec95f2f327cd1534943898a6a5fafd805e4e",  # pragma: allowlist secret
    (
        10,
        256,
    ): "4843fab27e8f5b66386ed7e8bf18c7129186c1f38c39cbbc8a6fdea9b53422d0",  # pragma: allowlist secret
    (
        5,
        128,
    ): "71ce541c00885d0442708d7f13df939556be28609af4dd8824d94d9934f2343d",  # pragma: allowlist secret
}


def capacity(scale: int, tmp_path: Path) -> None:
    require_feature("foodpg01_socket")
    started = time.monotonic()
    restored = os.getenv("FOODPG02D_RESTORED") == "1"
    limit = 128 if os.getenv("FOODPG02D_HALF") == "1" else 256
    manifest = v2.describe(generate(scale), REGISTRY, limit=limit)
    assert (manifest.records, manifest.links) == (9894 * scale, 47979 * scale)
    permit = v2.Permit(operation="isolated.synthetic.v2", manifest_sha256=_APPROVED[scale, limit])
    permit.admit(manifest)
    if restored:
        with store.session(store._OWNER) as conn:
            schema = store._identity(conn)
    else:
        schema = store.install()
    release = store.Release(schema, manifest, permit)
    staged = time.monotonic()
    durations = []
    written = 0
    if not restored:
        with store.session(store._OWNER, schema) as conn:
            wal = conn.scalar(text("SELECT pg_current_wal_lsn()::text"))
        for index, block in enumerate(v2.chunks(generate(scale), limit)):
            before = time.monotonic()
            assert release.stage(index, block)
            written += manifest.parts[index].count
            durations.append(time.monotonic() - before)
            if index == len(manifest.parts) // 2:
                with pytest.raises(ValueError, match="unpublished"):
                    release.read()
                release = store.Release(schema, manifest, permit)
                assert not release.stage(index, block)
            if index % 50 == 0:
                print(
                    json.dumps({"accepted_records": written, "elapsed_s": before - started}),
                    flush=True,
                )
            assert (
                time.monotonic() - started < 1800
                and resource.getrusage(resource.RUSAGE_SELF).ru_maxrss < 2 * 1024 * 1024
            )
        assert written == manifest.records
    finishing = time.monotonic()
    if not restored:
        assert release.finalize() == expected(scale)
    reading = time.monotonic()
    assert release.read() == expected(scale)
    exporting = time.monotonic()
    assert export_snapshot(tmp_path, release) == expected(scale)
    offline = time.monotonic()
    assert inspect_snapshot(tmp_path, manifest) == expected(scale)
    with store.session(store._OWNER, schema) as conn:
        sizes = conn.execute(text("""
            SELECT sum(pg_table_size(oid)),sum(pg_indexes_size(oid)) FROM pg_class
            WHERE relnamespace='foodpg02d'::regnamespace AND relkind='r'
        """)).one()
        counts = conn.execute(text("""
            SELECT (SELECT count(*) FROM foodpg02d.entries),
            (SELECT count(*) FROM foodpg02d.links),(SELECT count(*) FROM foodpg02d.receipts),
            (SELECT count(*) FROM foodpg02d.parts)
        """)).one()
        assert tuple(counts) == (manifest.records, manifest.links, 1, len(manifest.parts))
        wal_bytes = (
            None
            if restored
            else int(
                conn.scalar(
                    text("SELECT pg_wal_lsn_diff(pg_current_wal_lsn(),CAST(:start AS pg_lsn))"),
                    {"start": wal},
                )
            )
        )
        temp_bytes = conn.scalar(
            text("SELECT temp_bytes FROM pg_stat_database WHERE datname=current_database()")
        )
    elapsed = time.monotonic() - started
    print(
        json.dumps(
            {
                "scale": scale,
                "generator": "DB02D-G2",
                "seed": 19,
                "restored": restored,
                "records": counts[0],
                "links": counts[1],
                "generations": counts[2],
                "parts": counts[3],
                "snapshot_bytes": manifest.size,
                "manifest": manifest.digest,
                "fingerprint": manifest.fingerprint,
                "table_bytes": int(sizes[0]),
                "index_bytes": int(sizes[1]),
                "wal_bytes": wal_bytes,
                "temp_bytes": temp_bytes,
                "elapsed_s": elapsed,
                "prepare_s": staged - started,
                "stage_s": finishing - staged,
                "finalize_s": reading - finishing,
                "read_s": exporting - reading,
                "export_s": offline - exporting,
                "client_peak_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                "records_s": written / (finishing - staged) if written else None,
                "p95_s": quantiles(durations, n=100)[94] if durations else None,
            }
        ),
        flush=True,
    )
    assert elapsed < 1800
    if not restored and os.getenv("FOODPG02D_RETAIN") != "1":
        store.uninstall(schema)


@pytest.mark.integration
def test_scale_1x(tmp_path: Path) -> None:
    capacity(1, tmp_path)


@pytest.mark.integration
def test_scale_5x(tmp_path: Path) -> None:
    capacity(5, tmp_path)


@pytest.mark.integration
def test_stress_10x(tmp_path: Path) -> None:
    capacity(10, tmp_path)


def test_changed_manifest_stops_before_install(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("FOODPG01_TEST", "1")
    monkeypatch.delenv("FOODPG02D_RESTORED", raising=False)
    monkeypatch.delenv("FOODPG02D_HALF", raising=False)
    monkeypatch.setattr(store, "install", lambda: pytest.fail("install before approval"))
    # Preserve all graph counts and vary only one portion's untrusted bytes.
    generate_original = generate

    def changed(scale: int) -> Iterator[v2.Row]:
        altered = False
        for row in generate_original(scale):
            if not altered and isinstance(row, v2.Portion):
                row = row.model_copy(update={"name": "changed"})
                altered = True
            yield row

    monkeypatch.setattr(f"{__name__}.generate", changed)
    with pytest.raises(ValueError, match="unapproved_release"):
        capacity(1, tmp_path)
