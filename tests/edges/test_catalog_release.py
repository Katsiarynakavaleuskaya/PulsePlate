"""Offline DML controls plus independent socket-only integrity and race probes."""

from __future__ import annotations

import os
import sqlite3
import stat
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError, IntegrityError

from core.food_sources import catalog_release as v2
from core.food_sources import catalog_release_postgres as pg
from core.food_sources import catalog_release_snapshot as snapshots
from core.food_sources.catalog_batch import Batch, controls
from tests.edges.test_catalog_postgres import require_feature

REGISTRY = "b" * 64
OFFLINE = pg.Installation((1, 2), "shape", "a" * 64)
DATA = Path(__file__).parents[2] / "data"


def graph() -> tuple[v2.Profile, v2.Profile, v2.Composition, v2.Portion]:
    x = v2.Profile(
        id="Shared",
        revision=1,
        food_id="X-1",
        dataset="fiction",
        release="one",
        variant="cooked",
        registry=REGISTRY,
        evidence="c" * 64,
        name="Rice",
        per_g=Decimal(100),
        nutrient=v2.Nutrient(field="protein_g", unit="g", value=Decimal(8)),
    )
    y = x.model_copy(
        update={
            "id": "shared",
            "variant": "raw",
            "food_id": "Y-2",
            "nutrient": x.nutrient.model_copy(update={"value": Decimal(20)}),
        }
    )
    ingredient = v2.Ingredient(
        component_id="I-1",
        profile_id=x.id,
        revision=1,
        checksum=x.checksum,
        food_id=x.food_id,
        evidence=x.evidence,
        grams=Decimal(150),
        origin="test",
    )
    recipe = v2.Composition(
        id=x.id,
        revision=1,
        name="Rice",
        recipe="R",
        size="M",
        ingredients=(ingredient,),
    )
    portion = v2.Portion(
        id="P-1",
        revision=1,
        name="Rice",
        composition=recipe.id,
        composition_revision=1,
        composition_checksum=recipe.checksum,
        size="M",
        grams=Decimal(150),
    )
    return x, y, recipe, portion


def release(schema: pg.Installation, m: v2.Manifest) -> pg.Release:
    return pg.Release(
        schema, m, v2.Permit(operation="isolated.synthetic.v2", manifest_sha256=m.digest)
    )


def test_boundaries() -> None:
    for index, limit in enumerate((v2.MAX_RECORDS, v2.MAX_EDGES, v2.MAX_SIZE)):
        sizes = [0, 0, 0]
        for delta in (-1, 0):
            sizes[index] = limit + delta
            v2.bounded(*sizes)
        sizes[index] = limit + 1
        with pytest.raises(ValueError, match="release_limit"):
            v2.bounded(*sizes)
    for field, limit in (("size", v2.MAX_BYTES), ("count", 256)):
        for delta in (-1, 0, 1):
            raw = {"size": 1, "count": 1, "digest": "a" * 64, field: limit + delta}
            if delta == 1:
                with pytest.raises(ValidationError):
                    v2.Part.model_validate(raw)
            else:
                v2.Part.model_validate(raw)
    m = v2.describe(graph(), REGISTRY)
    for raw_data in (m.model_dump_json(), graph()[0].model_dump_json()):
        with pytest.raises(ValidationError):
            Batch.model_validate_json(raw_data)
    control = controls(DATA)
    with pytest.raises(ValidationError):
        v2.Manifest.model_validate_json(control.model_dump_json())
    with pytest.raises(ValidationError):
        Batch.model_validate({**control.model_dump(), "rows": control.rows * 17})
    with pytest.raises(ValueError, match="part_limit"):
        list(v2.chunks(graph(), 257))
    long = graph()[2]
    part = long.ingredients[0].model_copy(update={"origin": "🌟" * 2048})
    with pytest.raises(ValueError, match="record_limit"):
        list(v2.chunks([long.model_copy(update={"ingredients": (part,) * 256})]))
    with pytest.raises(ValueError, match="noncanonical"):
        v2.decode(b" " + v2.encode(graph()[0]))
    with pytest.raises(ValueError, match="unapproved_release"):
        pg.Release(
            OFFLINE, m, v2.Permit(operation="isolated.synthetic.v2", manifest_sha256="a" * 64)
        )
    with pytest.raises(pg.RehearsalError, match="wrong_schema"):
        release(MagicMock(), m)
    with pytest.raises(ValidationError):
        v2.decode(v2.encode(graph()[0]).replace(b"fixture_profiles", b"USDA"))
    assert v2.describe(graph(), REGISTRY, limit=1).fingerprint == m.fingerprint
    assert v2.describe(graph(), REGISTRY, limit=1).digest != m.digest


def test_conflicts() -> None:
    x, y, r, p = graph()
    a = r.ingredients[0]
    for rows, reason in (
        ((x, x), "order_or_duplicate"),
        ((x, y, r), "incomplete_graph"),
        ((y, r), "missing_profile"),
        ((x, y.model_copy(update={"registry": "a" * 64})), "profile_conflict"),
        ((x, y, r.model_copy(update={"ingredients": (a, a)})), "duplicate_component"),
        (
            (
                x,
                y,
                r.model_copy(
                    update={"ingredients": (a, a.model_copy(update={"component_id": "B"}))}
                ),
            ),
            "duplicate_component",
        ),
        ((x, y, r, p.model_copy(update={"size": "S"})), "composition_changed"),
        ((x.model_copy(update={"name": "New"}), y, r), "profile_changed"),
    ):
        with pytest.raises(ValueError, match=reason):
            v2.describe(rows, REGISTRY)
    with pytest.raises(ValueError, match="wrong_content"):
        v2.Audit(REGISTRY).match(v2.describe(graph(), REGISTRY))


@pytest.mark.parametrize(
    ("amount", "status", "total"),
    [
        (Decimal(0), "complete", Decimal(12)),
        (None, "partial", Decimal(12)),
        (Decimal(20), "complete", Decimal(42)),
    ],
)
def test_contributions(amount: Decimal | None, status: str, total: Decimal) -> None:
    x, y, r, p = graph()
    b = y.model_copy(
        update={
            "nutrient": y.nutrient.model_copy(
                update={
                    "value": amount,
                    "status": "missing" if amount is None else "measured",
                    "method": None if amount is None else "weighed",
                }
            )
        }
    )
    a = r.ingredients[0]
    other = a.model_copy(
        update={
            "component_id": "I-2",
            "profile_id": b.id,
            "checksum": b.checksum,
            "food_id": b.food_id,
        }
    )
    recipe = r.model_copy(update={"ingredients": (a, other)})
    audit = v2.Audit(REGISTRY)
    for row in (x, b, recipe, p.model_copy(update={"composition_checksum": recipe.checksum})):
        audit.add(row, v2.encode(row))
    assert audit.finish() == v2.Totals(2, 1, 1, Decimal(300), total, status)


@pytest.fixture
def offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[pg.Installation]:
    engine = create_engine("sqlite://")
    database = str(tmp_path / "private.db")

    @event.listens_for(engine, "connect")
    def attach(connection: object, record: object) -> None:
        assert isinstance(connection, sqlite3.Connection)
        connection.execute("ATTACH DATABASE ? AS foodpg02d", (database,))
        connection.execute("PRAGMA foreign_keys=ON")

    with engine.begin() as conn:
        for stmt in pg._DDL:
            raw = stmt.replace("REFERENCES foodpg02d.", "REFERENCES ")
            conn.execute(text(raw))

    @contextmanager
    def local(role: str, schema: pg.Installation) -> Iterator[Connection]:
        assert schema == OFFLINE
        with engine.begin() as conn:
            yield conn

    def insert(conn: Connection, table: str, rows: list[tuple[object, ...]]) -> None:
        sql = "INSERT INTO foodpg02d." + table + " VALUES (" + ",".join("?" for _ in rows[0]) + ")"
        conn.exec_driver_sql(
            sql, [tuple(str(v) if isinstance(v, Decimal) else v for v in r) for r in rows]
        )

    @event.listens_for(engine, "before_cursor_execute", retval=True)
    def locks(
        conn: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        many: bool,
    ) -> tuple[str, object]:
        if statement.startswith("LOCK TABLE"):
            return "SELECT 1", ()
        return statement, parameters

    monkeypatch.setattr(pg, "session", local)
    monkeypatch.setattr(pg, "_bulk", insert)
    try:
        yield OFFLINE
    finally:
        engine.dispose()


def exercise(schema: pg.Installation, tmp_path: Path) -> pg.Release:
    rows = graph()
    m = v2.describe(rows, REGISTRY, limit=2)
    candidate = release(schema, m)
    a, b = v2.chunks(rows, 2)
    with pytest.raises(ValueError, match="unexpected_part"):
        candidate.stage(2, b)
    with pytest.raises(ValueError, match="wrong_part"):
        candidate.stage(0, a + b)
    with pytest.raises(ValueError, match="part_gap"):
        candidate.stage(1, b)
    with pytest.raises(ValueError, match="wrong_predecessor"):
        release(schema, v2.describe(rows, REGISTRY, 2, "f" * 64, 2)).stage(0, a)
    assert candidate.stage(0, a)
    with pytest.raises(ValueError, match="incomplete_delivery"):
        candidate.finalize()
    with pytest.raises(ValueError, match="unpublished"):
        candidate.read()
    resumed = release(schema, m)
    assert not resumed.stage(0, a)
    assert resumed.stage(1, b)
    changed = release(schema, v2.describe(rows, REGISTRY))
    with pytest.raises(ValueError, match="version_conflict"):
        changed.stage(0, a + b)
    with pytest.raises(ValueError, match="unpublished"):
        candidate.read()
    expected = v2.Totals(2, 1, 1, Decimal(150), Decimal(12), "complete")
    assert resumed.finalize() == expected
    assert resumed.read() == expected
    assert candidate.finalize() == expected
    with pytest.raises(ValueError, match="version_conflict"):
        changed.read()
    pointer = tmp_path / "current"
    pointer.write_bytes(b"unchanged")
    assert snapshots.export_snapshot(tmp_path, candidate) == expected
    assert snapshots.export_snapshot(tmp_path, candidate) == expected
    assert snapshots.inspect_snapshot(tmp_path, m, frozenset({"Shared"})) == expected
    with pytest.raises(ValueError, match="unknown_composition"):
        snapshots.inspect_snapshot(tmp_path, m, frozenset({"shared"}))
    assert pointer.read_bytes() == b"unchanged"
    with pytest.raises(ValueError, match="private_directory"):
        snapshots._path(tmp_path, "../escape")
    path = snapshots._path(tmp_path, m.fingerprint)
    original = path.read_bytes()
    path.write_bytes(original.replace(b"150", b"151"))
    with pytest.raises(ValueError, match="composition_changed|wrong_content"):
        snapshots.inspect_snapshot(tmp_path, m)
    path.write_bytes(b"short")
    with pytest.raises(ValueError, match="wrong_snapshot"):
        snapshots.inspect_snapshot(tmp_path, m)
    path.write_bytes(original)
    return candidate


def test_resume_and_pin(offline: pg.Installation, tmp_path: Path) -> None:
    exercise(offline, tmp_path)


def test_snapshot_retry_syncs_existing_link_and_preserves_invalid_file(
    offline: pg.Installation, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = graph()
    manifest = v2.describe(rows, REGISTRY)
    candidate = release(offline, manifest)
    assert candidate.stage(0, next(v2.chunks(rows)))
    expected = candidate.finalize()
    path = snapshots._path(tmp_path, manifest.fingerprint)
    real_sync = os.fsync
    attempts: list[int] = []

    def sync(fd: int) -> None:
        info = os.fstat(fd)
        if stat.S_ISDIR(info.st_mode) and info.st_ino == tmp_path.stat().st_ino:
            attempts.append(info.st_ino)
            if len(attempts) == 1:
                raise OSError("directory_sync_failed")
        real_sync(fd)

    monkeypatch.setattr(snapshots.os, "fsync", sync)
    with pytest.raises(OSError, match="directory_sync_failed"):
        snapshots.export_snapshot(tmp_path, candidate)
    inode = path.stat().st_ino
    assert snapshots.export_snapshot(tmp_path, candidate) == expected
    assert attempts == [tmp_path.stat().st_ino] * 2
    assert path.stat().st_ino == inode
    path.write_bytes(b"damaged")
    with pytest.raises(ValueError, match="wrong_snapshot"):
        snapshots.export_snapshot(tmp_path, candidate)
    assert path.stat().st_ino == inode and path.read_bytes() == b"damaged"


def check_corruption(candidate: pg.Release) -> None:
    with pytest.raises(IntegrityError), pg.session(pg._OWNER, candidate.schema) as conn:
        conn.execute(text("UPDATE foodpg02d.links SET target_key='absent'"))
    for mutation, reason in (
        ("UPDATE foodpg02d.links SET grams=grams+1", "link_mismatch"),
        ("UPDATE foodpg02d.entries SET original='replace' WHERE kind='portion'", "entry_mismatch"),
        ("UPDATE foodpg02d.links SET position=2", "link_mismatch"),
        (
            """UPDATE foodpg02d.links SET (target_key,checksum,food_id)=
          (SELECT key,checksum,'Y-2' FROM foodpg02d.entries WHERE original='shared')
          WHERE kind='composition'""",
            "link_mismatch",
        ),
    ):
        with (
            pytest.raises(ValueError, match=reason),
            pg.session(pg._OWNER, candidate.schema) as conn,
        ):
            conn.execute(text(mutation))
            pg._verify(conn, candidate.manifest, True)


def test_sql_corruption(offline: pg.Installation, tmp_path: Path) -> None:
    candidate = exercise(offline, tmp_path)
    check_corruption(candidate)


@pytest.mark.integration
def test_socket_visibility_atomicity_and_race(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    require_feature("foodpg01_socket")
    schema = pg.install()
    try:
        changed_marker = "a" * 64 if schema.marker != "a" * 64 else "b" * 64
        with pytest.raises(pg.RehearsalError, match="wrong_instance"):
            pg.uninstall(replace(schema, marker=changed_marker))
        with monkeypatch.context() as scoped:
            scoped.setenv("FOODPG02D_MARKER", changed_marker)
            with pytest.raises(pg.RehearsalError, match="wrong_instance"), pg.session(pg._OWNER):
                pytest.fail("wrong fixture admitted")
        candidate = exercise(schema, tmp_path)
        check_corruption(candidate)
        for ddl in (
            "GRANT USAGE ON SCHEMA foodpg02d TO PUBLIC",
            "GRANT SELECT ON foodpg02d.entries TO PUBLIC",
            "GRANT SELECT (payload) ON foodpg02d.entries TO foodpg01_reader",
            "GRANT INSERT ON foodpg02d.receipts TO foodpg01_writer",
            "CREATE OR REPLACE VIEW foodpg02d.published_entries AS SELECT * FROM foodpg02d.entries",
            "ALTER TABLE foodpg02d.links DISABLE TRIGGER prevent_append",
            "ALTER TABLE foodpg02d.parts DROP CONSTRAINT parts_edge_count_check",
            pg._GUARD.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION").replace(
                "IF current_setting", "IF false AND current_setting"
            ),
        ):
            for expected in (schema, None):
                with (
                    pytest.raises(pg.RehearsalError, match="wrong_protections"),
                    pg.session(pg._OWNER, schema) as conn,
                ):
                    conn.execute(text(ddl))
                    pg._identity(conn, expected)
        with pytest.raises(DBAPIError), pg.session(pg._WRITER, schema) as conn:
            conn.execute(text("INSERT INTO foodpg02d.parts VALUES (1,7,'fake',0)"))
        with pytest.raises(DBAPIError), pg.session(pg._READER, schema) as conn:
            conn.execute(text("SELECT * FROM foodpg02d.parts"))
        second = release(schema, v2.describe(graph(), REGISTRY, 2, candidate.manifest.fingerprint))
        assert second.stage(0, next(v2.chunks(graph())))
        with pg.session(pg._READER, schema) as conn:
            assert conn.scalar(text("SELECT count(*) FROM foodpg02d.published_entries")) == 4
        barrier = Barrier(2)

        def finish() -> v2.Totals:
            barrier.wait(timeout=10)
            return second.finalize()

        with ThreadPoolExecutor(2) as pool:
            results = [pool.submit(finish) for _ in range(2)]
            assert [r.result() for r in results] == [candidate.read()] * 2
        with pg.session(pg._READER, schema) as conn:
            assert conn.scalar(text("SELECT count(*) FROM foodpg02d.receipts")) == 2
        third = release(schema, v2.describe(graph(), REGISTRY, 3, second.manifest.fingerprint))
        third.stage(0, next(v2.chunks(graph())))
        original = pg.session

        @contextmanager
        def abort_before_commit(role: str, receipt: pg.Installation) -> Iterator[Connection]:
            with original(role, receipt) as connection:
                yield connection
                if role == pg._OWNER and pg._receipt(connection, third.manifest):
                    raise ConnectionError("before_commit")

        with monkeypatch.context() as scoped:
            scoped.setattr(pg, "session", abort_before_commit)
            with pytest.raises(ConnectionError, match="before_commit"):
                third.finalize()
        with pytest.raises(ValueError, match="unpublished"):
            third.read()
        assert second.read() == candidate.read()
        third = release(schema, third.manifest)

        @contextmanager
        def lost(role: str, receipt: pg.Installation) -> Iterator[Connection]:
            with original(role, receipt) as connection:
                yield connection
                committed = role == pg._OWNER and pg._receipt(connection, third.manifest)
            if committed:
                raise ConnectionError("lost_ack")

        with monkeypatch.context() as scoped:
            scoped.setattr(pg, "session", lost)
            with pytest.raises(ConnectionError, match="lost_ack"):
                third.finalize()
        assert third.read() == second.read() == candidate.read()
    finally:
        pg.uninstall(schema)


def test_schema_identity_and_admission(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FOODPG01_TEST", "1")
    for key in ("PGHOSTADDR", "PGOPTIONS", "PGSERVICE"):
        monkeypatch.delenv(key, raising=False)
    engine = MagicMock()
    monkeypatch.setattr(pg, "create_engine", lambda *args, **kwargs: engine)
    conn = engine.begin.return_value.__enter__.return_value
    conn.info = {}
    monkeypatch.setenv("FOODPG02D_MARKER", "a" * 64)

    def prepare(*, installing: bool = False) -> None:
        conn.scalar.side_effect = [True, None, True, True]
        conn.execute.return_value.scalar_one.side_effect = (
            [17, "shape", True, "shape"] if installing else [17, True, "shape"]
        )
        rows = []
        for i, name in enumerate(pg._TABLES + pg._VIEWS):
            row = MagicMock(relname=name, relkind="r" if name in pg._TABLES else "v")
            row.__getitem__.side_effect = (1, 2, i + 3).__getitem__
            rows.append(row)
        conn.execute.return_value.__iter__.return_value = rows

    for result in ([True, None, False], [True, None, True, False]):
        prepare()
        conn.scalar.side_effect = result
        with pytest.raises(pg.RehearsalError, match="wrong_instance"):
            pg.install()
    with monkeypatch.context() as scoped:
        for marker in ("", "A" * 64, "a" * 63, "0" * 65):
            scoped.setenv("FOODPG02D_MARKER", marker)
            with pytest.raises(pg.RehearsalError, match="wrong_instance"):
                pg.install()
    prepare(installing=True)
    schema = pg.install()
    with pytest.raises(pg.RehearsalError, match="wrong_instance"):
        pg.uninstall(replace(schema, marker="b" * 64))
    prepare()
    pg.uninstall(schema)
    prepare()
    with pg.session(pg._READER, schema):
        pass
    prepare()
    with pytest.raises(pg.RehearsalError, match="wrong_schema"), pg.session(pg._WRITER, OFFLINE):
        pytest.fail("replaced object")
    prepare()
    conn.execute.return_value.__iter__.return_value = []
    with pytest.raises(pg.RehearsalError, match="wrong_schema"):
        pg._identity(conn)
    prepare()
    for protections in ([17, False], [17, True, "different_views"]):
        conn.execute.return_value.scalar_one.side_effect = protections
        with (
            pytest.raises(pg.RehearsalError, match="wrong_protections"),
            pg.session(pg._READER, schema),
        ):
            pytest.fail("untrusted schema")
        prepare()
    conn.execute.return_value.scalar_one.side_effect = [18]
    with pytest.raises(pg.RehearsalError, match="wrong_target"):
        pg.install()
    with pytest.raises(pg.RehearsalError, match="wrong_schema"):
        pg.uninstall(MagicMock())
    pg._bulk(conn, "entries", [("item",)])
    copy = conn.connection.driver_connection.cursor.return_value.__enter__.return_value.copy
    copy.return_value.__enter__.return_value.write_row.assert_called_once_with(("item",))


@pytest.mark.parametrize("limit", [1, 4])
def test_underdeclared_link_count_before_copy(
    offline: pg.Installation,
    monkeypatch: pytest.MonkeyPatch,
    limit: int,
) -> None:
    rows = graph()
    m = v2.describe(rows, REGISTRY, limit=limit).model_copy(update={"links": 1})
    controller = release(offline, m)
    parts = list(v2.chunks(rows, limit))
    for index, block in enumerate(parts[:-1]):
        assert controller.stage(index, block)
    copy = MagicMock()
    monkeypatch.setattr(pg, "_bulk", copy)
    with pytest.raises(ValueError, match="edge_limit"):
        controller.stage(len(parts) - 1, parts[-1])
    copy.assert_not_called()
    with pg.session(pg._WRITER, offline) as conn:
        assert conn.scalar(text("SELECT count(*) FROM foodpg02d.parts")) == len(parts) - 1
        assert conn.scalar(text("SELECT count(*) FROM foodpg02d.links")) == int(limit == 1)
    with pytest.raises(ValueError, match="unpublished"):
        controller.read()


@pytest.mark.parametrize(
    "update",
    [
        {"unit": "mg"},
        {"field": "unknown_field"},
        {"status": "measured"},
        {"method": "estimated"},
    ],
)
def test_nutrient_contract_at_ingress_and_offline(
    tmp_path: Path,
    update: dict[str, str],
) -> None:
    x, y, recipe, portion = graph()
    bad = x.model_copy(update={"nutrient": x.nutrient.model_copy(update=update)})
    rows: tuple[v2.Row, ...] = (bad, y, recipe, portion)
    with pytest.raises(ValueError, match="profile_conflict"):
        v2.describe(rows, REGISTRY)
    # A same-size admission alone cannot substitute for validating the nutrient.
    raw = b"".join(map(v2.encode, rows))
    m = v2.describe(graph(), REGISTRY).model_copy(update={"size": len(raw)})
    path = snapshots._path(tmp_path, m.fingerprint)
    path.write_bytes(raw)
    path.chmod(0o600)
    with pytest.raises(ValueError, match="profile_conflict"):
        snapshots.inspect_snapshot(tmp_path, m)
