"""The opt-in case has its own PostgreSQL 18 socket, roles and database."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.pool import NullPool
from unittest.mock import MagicMock

from core.food_apis.scheduler import DatabaseUpdateScheduler
from core.food_sources import catalog_postgres as pg
from core.food_sources.catalog_batch import (
    Batch,
    Catalog,
    Food,
    MenuItem,
    Portion,
    Recipe,
    candidate,
    controls,
    digest,
)
from core.food_sources.catalog_refresh import Approved, Refresh
from core.food_sources.catalog_snapshot import Snapshots, Unavailable

DATA = Path(__file__).parents[1] / "data"
OFFLINE = pg.Installation(7, 8, 9, 10, 11)


def test_rehearsal_refuses_ambient_target(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FOODPG01_TEST", raising=False)
    with pytest.raises(pg.RehearsalError, match="sandbox_required"):
        pg.install()
    monkeypatch.setenv("FOODPG01_TEST", "1")
    for name in ("PGSERVICE", "PGHOSTADDR", "PGOPTIONS"):
        monkeypatch.setenv(name, "untrusted")
        with pytest.raises(pg.RehearsalError, match="sandbox_required"):
            pg.rehearsal_url("foodpg01_owner")
        monkeypatch.delenv(name)
    with pytest.raises(pg.RehearsalError, match="sandbox_required"):
        pg.rehearsal_url("other")
    target = pg.rehearsal_url("foodpg01_reader")
    assert target.query["host"] == "/foodpg01"
    assert target.database == "foodpg01"
    with pytest.raises(pg.RehearsalError, match="wrong_schema"):
        pg.Store(replace(OFFLINE, schema=0))


def test_connection_lease_and_role_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FOODPG01_TEST", "1")
    for name in ("PGSERVICE", "PGHOSTADDR", "PGOPTIONS"):
        monkeypatch.delenv(name, raising=False)
    engine = MagicMock()
    monkeypatch.setattr(pg, "create_engine", lambda *args, **kwargs: engine)
    connection = engine.begin.return_value.__enter__.return_value
    connection.scalar.side_effect = [True, True]
    observed = connection.execute.return_value.one_or_none
    observed.return_value = (7, 8, 9, 10, 11)
    assert pg.install() == OFFLINE
    connection.scalar.side_effect = [True, True]
    pg.uninstall(OFFLINE)
    statements = [str(call.args[0]) for call in connection.execute.call_args_list]
    assert "CREATE SCHEMA foodpg01_catalog" in statements
    assert "DROP SCHEMA foodpg01_catalog RESTRICT" in statements
    assert statements.index(pg._LOCK + " IN ACCESS EXCLUSIVE MODE") < statements.index(
        "DROP TABLE foodpg01_catalog.links"
    )
    assert not any("CASCADE" in query or "public.foods" in query for query in statements)
    for values, reason in (
        ([False], "wrong_target"),
        ([True, False], "busy"),
        ([True, None], "lease_unknown"),
    ):
        connection.scalar.side_effect = values
        with pytest.raises(pg.RehearsalError, match=reason):
            pg.uninstall(OFFLINE)
    observed.return_value = None
    connection.scalar.side_effect = [True]
    with pytest.raises(pg.RehearsalError, match="wrong_schema"):
        pg.Store(OFFLINE).read(1)
    observed.return_value = (7, 8, 9, 10, 12)
    for role in ("foodpg01_owner", "foodpg01_writer", "foodpg01_reader"):
        connection.scalar.side_effect = [True, True]
        with pytest.raises(pg.RehearsalError, match="wrong_schema"):
            with pg._transaction(role, OFFLINE):
                pytest.fail("replaced relation admitted")
    assert engine.dispose.call_count == 9


@pytest.fixture
def offline_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[pg.Store]:
    """Execute the real persistence DML on file SQLite, never claim PostgreSQL parity."""
    database = tmp_path / f"catalog-{os.getenv('PYTEST_XDIST_WORKER', 'single')}.sqlite"
    engine = create_engine(
        f"sqlite:///{tmp_path / 'host.sqlite'}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "before_cursor_execute", retval=True)
    def adapt_grams(
        conn: object,
        cursor: object,
        statement: str,
        parameters: tuple[object, ...],
        context: object,
        executemany: bool,
    ) -> tuple[str, object]:
        if statement.startswith("INSERT INTO foodpg01_catalog.links"):

            def adapt(values: tuple[object, ...]) -> tuple[object, ...]:
                return (*values[:-1], str(values[-1]))

            if executemany:
                return statement, [adapt(row) for row in parameters if isinstance(row, tuple)]
            return statement, adapt(parameters)
        return statement, parameters

    @contextmanager
    def local(role: str, schema: pg.Installation | None) -> Iterator[Connection]:
        assert schema == OFFLINE
        with engine.begin() as connection:
            connection.execute(
                text("ATTACH DATABASE :file AS foodpg01_catalog"), {"file": str(database)}
            )
            connection.execute(text("PRAGMA foreign_keys=ON"))
            yield connection

    monkeypatch.setattr(pg, "_transaction", local)
    try:
        with local("foodpg01_owner", OFFLINE) as connection:
            for statement in pg._DDL:
                if statement.startswith("CREATE TABLE"):
                    connection.execute(
                        text(statement.replace("REFERENCES foodpg01_catalog.", "REFERENCES "))
                    )
        yield pg.Store(OFFLINE)
    finally:
        engine.dispose()


def test_offline_sql_readback_and_idempotence(offline_store: pg.Store) -> None:
    store = offline_store
    fixed = controls(DATA)
    assert store.latest_synthetic() is None
    with pytest.raises(pg.RehearsalError, match="control_drift"):
        store.apply(Batch(source="pro_control", version=1, rows=(fixed.rows[0],)))
    first = store.apply(fixed)
    assert store.apply(fixed) == store.read(1) == candidate(fixed, None)
    with pytest.raises(pg.RehearsalError, match="version_gap"):
        store.apply(Batch(source="synthetic", version=3, rows=fixed.rows))
    size = Portion(
        name="size", key="small", recipe="oatmeal_breakfast", size="S", grams=Decimal(200)
    )
    menu = MenuItem(
        name="dish", key="dish", chain="sandbox_chain", food="oats", serving_size_g=Decimal(10)
    )
    batch = Batch(source="synthetic", version=1, rows=(size, menu, *fixed.rows))
    assert store.apply(batch) == candidate(batch, first) == store.latest_synthetic()
    with pytest.raises(pg.RehearsalError, match="version_conflict"):
        store.apply(Batch(source="synthetic", version=1, rows=fixed.rows))
    with pytest.raises(pg.RehearsalError, match="version_absent"):
        store.read(3)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("UPDATE foodpg01_catalog.links SET grams=grams+1", "link_mismatch"),
        ("UPDATE foodpg01_catalog.entries SET version=9", "key_mismatch"),
        ("UPDATE foodpg01_catalog.generations SET version=9", "receipt_mismatch"),
        ("UPDATE foodpg01_catalog.generations SET fingerprint='other'", "value_mismatch"),
    ],
)
def test_readback_rejects_same_count_substitutions(
    offline_store: pg.Store, change: str, reason: str
) -> None:
    offline_store.apply(controls(DATA))
    with pg._transaction("foodpg01_owner", OFFLINE) as connection:
        connection.execute(text(change))
    with pytest.raises(pg.RehearsalError, match=reason):
        offline_store.read(1)


@pytest.mark.parametrize("column", ["receipt", "payload"])
@pytest.mark.parametrize("mutation", ["extra", "duplicate", "whitespace"])
def test_noncanonical_storage_is_rejected(
    offline_store: pg.Store, column: str, mutation: str
) -> None:
    catalog = offline_store.apply(controls(DATA))
    receipt = column == "receipt"
    model = catalog.model_copy(update={"entries": ()}) if receipt else catalog.entries[0]
    raw = model.model_dump_json()
    changed = {
        "extra": '{"unexpected":true,' + raw[1:],
        "duplicate": '{"version":999,' + raw[1:],
        "whitespace": raw + " ",
    }[mutation]
    with pg._transaction("foodpg01_owner", OFFLINE) as connection:
        sql = (
            "UPDATE foodpg01_catalog.generations SET receipt=:raw"
            if receipt
            else "UPDATE foodpg01_catalog.entries SET payload=:raw WHERE position=0"
        )
        connection.execute(text(sql), {"raw": changed})
    reason = "storage_invalid" if mutation == "extra" else f"{column}_mismatch"
    with pytest.raises(pg.RehearsalError, match=reason):
        offline_store.read(1)


@pytest.mark.parametrize("fault", ["json", "graph"])
def test_stored_corruption_is_a_target_failure(
    offline_store: pg.Store, tmp_path: Path, fault: str
) -> None:
    batch = Batch(source="synthetic", version=1, rows=controls(DATA).rows)
    catalog = offline_store.apply(batch)
    broken = catalog.model_copy(update={"entries": (), "revisions": ()})
    with pg._transaction("foodpg01_owner", OFFLINE) as conn:
        conn.execute(
            text("UPDATE foodpg01_catalog.generations SET receipt=:bad"),
            {"bad": "secret_data" if fault == "json" else broken.model_dump_json()},
        )
    refresh = Refresh(tmp_path / "inbox", tmp_path / "approval", offline_store)
    assert not refresh()
    assert refresh.notice is not None
    assert (refresh.notice.reason, refresh.notice.action) == ("catalog_rejected", "review_target")
    assert refresh.notice.received is None
    assert "secret_data" not in repr(refresh.notice)


@pytest.mark.parametrize("invalid", [0, -1])
def test_nonpositive_counters_fail_closed(
    offline_store: pg.Store, invalid: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    batch = Batch(source="synthetic", version=1, rows=controls(DATA).rows)
    with pytest.raises(IntegrityError):
        with pg._transaction("foodpg01_writer", OFFLINE) as conn:
            conn.execute(
                text("INSERT INTO foodpg01_catalog.generations VALUES (:bad,'synthetic',1,'','')"),
                {"bad": invalid},
            )
    with pytest.raises(IntegrityError):
        with pg._transaction("foodpg01_writer", OFFLINE) as conn:
            conn.execute(
                text("INSERT INTO foodpg01_catalog.generations VALUES (1,'synthetic',:bad,'','')"),
                {"bad": invalid},
            )
    # Model corrupt counters from a prior schema independently of the new CHECKs.
    connection = MagicMock()

    @contextmanager
    def corrupted(role: str, schema: pg.Installation | None) -> Iterator[Connection]:
        yield connection

    monkeypatch.setattr(pg, "_transaction", corrupted)
    connection.scalar.side_effect = [invalid, None, invalid, None, None, invalid]
    with pytest.raises(pg.RehearsalError, match="invalid_generation"):
        offline_store.latest_synthetic()
    with pytest.raises(pg.RehearsalError, match="invalid_version"):
        offline_store.apply(batch)
    with pytest.raises(pg.RehearsalError, match="invalid_generation"):
        offline_store.apply(batch)
    connection.execute.assert_not_called()


def test_control_compares_canonical_precision(offline_store: pg.Store) -> None:
    fixed = controls(DATA)
    altered = fixed.rows[0].model_copy(update={"price": Decimal("8.50")})
    batch = Batch(source="pro_control", version=1, rows=(altered, *fixed.rows[1:]))
    assert batch == fixed and digest(batch) != digest(fixed)
    with pytest.raises(pg.RehearsalError, match="control_drift"):
        offline_store.apply(batch)


def test_receipt_cannot_supply_entry_data(offline_store: pg.Store) -> None:
    catalog = offline_store.apply(controls(DATA))
    with pg._transaction("foodpg01_owner", OFFLINE) as connection:
        connection.execute(
            text("UPDATE foodpg01_catalog.generations SET receipt=:raw"),
            {"raw": catalog.model_dump_json()},
        )
    with pytest.raises(pg.RehearsalError, match="receipt_mismatch"):
        offline_store.read(1)


def test_interrupted_sql_and_lost_ack(
    offline_store: pg.Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = pg._transaction
    failure = "interrupt"

    @contextmanager
    def transaction(role: str, schema: pg.Installation | None) -> Iterator[Connection]:
        with original(role, schema) as connection:
            if failure == "interrupt" or (failure == "unknown" and role == "foodpg01_reader"):
                raise SQLAlchemyError("offline failure")
            yield connection
        if role == "foodpg01_writer":
            raise SQLAlchemyError("commit acknowledgement lost")

    fixed = controls(DATA)
    monkeypatch.setattr(pg, "_transaction", transaction)
    with pytest.raises(pg.RehearsalError, match="database_unavailable"):
        offline_store.apply(fixed)
    failure = "unknown"
    with pytest.raises(pg.RehearsalError, match="commit_unknown"):
        offline_store.apply(fixed)
    failure = "ack"
    assert offline_store.apply(fixed) == candidate(fixed, None)


@pytest.mark.parametrize("after_commit", [False, True])
@pytest.mark.parametrize("precision_only", [False, True])
def test_same_size_mismatch_at_each_boundary(
    offline_store: pg.Store,
    monkeypatch: pytest.MonkeyPatch,
    after_commit: bool,
    precision_only: bool,
) -> None:
    fixed = controls(DATA)
    load = pg._load
    observations = 0

    def substitute(conn: Connection, generation: int) -> Catalog:
        nonlocal observations
        observed = load(conn, generation)
        observations += 1
        if observations == (2 if after_commit else 1):
            if precision_only:
                first = observed.entries[0]
                altered = first.row.model_copy(update={"price": Decimal("8.50")})
                changed = first.model_copy(update={"row": altered})
                assert first == changed and digest(first) != digest(changed)
                return observed.model_copy(update={"entries": (changed, *observed.entries[1:])})
            return observed.model_copy(update={"entries": tuple(reversed(observed.entries))})
        return observed

    with monkeypatch.context() as patch:
        patch.setattr(pg, "_load", substitute)
        reason = "readback_mismatch" if after_commit else "staging_mismatch"
        with pytest.raises(pg.RehearsalError, match=reason):
            offline_store.apply(fixed)
    if after_commit:
        assert offline_store.read(1) == candidate(fixed, None)
    else:
        with pytest.raises(pg.RehearsalError, match="version_absent"):
            offline_store.read(1)


async def _scheduled_cycle(refresh: Refresh) -> None:
    loop = asyncio.get_running_loop()
    observed = asyncio.Event()

    def event() -> bool:
        try:
            return refresh()
        finally:
            loop.call_soon_threadsafe(observed.set)

    worker = DatabaseUpdateScheduler(install_signal_handlers=False, catalog_refresh=event)
    await worker.start()
    try:
        await asyncio.wait_for(observed.wait(), timeout=30)
    finally:
        await worker.stop()


def _deliver(refresh: Refresh, batch: Batch) -> None:
    name = f"synthetic-{batch.version}.json"
    approval = Approved(
        policy="foodpg01.synthetic.v1",
        version=batch.version,
        fingerprint=digest(batch),
        counts=(("food", 1),),
    )
    (refresh.directory / name).write_text(batch.model_dump_json(), encoding="utf-8")
    (refresh.approvals / name).write_text(approval.model_dump_json(), encoding="utf-8")


def require_feature(key: str) -> None:
    assert key == "foodpg01_socket"
    if os.getenv("FOODPG01_TEST") != "1":
        raise pytest.skip.Exception(f"feature_disabled:{key} needs disposable PostgreSQL 18")


@pytest.mark.integration
def test_pg18_catalog_roundtrip_and_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    require_feature("foodpg01_socket")
    schema = pg.install()
    try:
        store = pg.Store(schema)
        fixed = controls(DATA)
        with pytest.raises(SQLAlchemyError):
            pg.install()
        with pytest.raises(pg.RehearsalError, match="wrong_schema"):
            pg.uninstall(replace(schema, schema=schema.schema + 1))
        with pg._transaction("foodpg01_writer", schema):
            with pytest.raises(pg.RehearsalError, match="busy"):
                store.apply(fixed)
        first = store.apply(fixed)
        assert first == candidate(fixed, None) == store.apply(fixed) == store.read(1)
        assert len(first.entries) == 16
        with pg._transaction("foodpg01_reader", schema) as conn:
            assert conn.scalar(text("SELECT count(*) FROM foodpg01_catalog.links")) == 20
            assert conn.scalar(text("SHOW transaction_read_only")) == "on"
        snapshots = Snapshots(tmp_path / "local")
        one = snapshots.publish(store, 1, "pro_control")
        pinned = snapshots.pin()
        assert pinned.contribution("pro_control", ("oatmeal_breakfast",), "protein_g") == (
            "complete",
            Decimal("23.9"),
        )
        assert pinned.contribution("pro_control", ("oatmeal_breakfast",), "VitD_IU") == (
            "complete",
            Decimal("7.5"),
        )
        refresh = Refresh(tmp_path / "drop", tmp_path / "admissions", store)
        refresh.directory.mkdir()
        refresh.approvals.mkdir()
        assert store.latest_synthetic() is None
        food = fixed.rows[0]
        assert isinstance(food, Food)
        version_one = Batch(source="synthetic", version=1, rows=(food,))
        _deliver(refresh, version_one)
        asyncio.run(_scheduled_cycle(refresh))
        assert refresh.notice is None
        second = store.read(2)
        assert second == store.latest_synthetic()
        assert refresh() and store.apply(version_one) == second
        assert len(second.entries) == 17
        updated = food.model_copy(update={"gtin": "012345678901"})
        version_two = Batch(source="synthetic", version=2, rows=(updated,))
        _deliver(refresh, version_two)
        asyncio.run(_scheduled_cycle(refresh))
        assert refresh.last_verified == 2
        assert Refresh(refresh.directory, refresh.approvals, store)()
        third = store.read(3)
        assert third.outcomes[0].result == "updated"
        snapshots.publish(store, 3, "pro_control")
        assert snapshots.pin().barcode("012345678901") == updated
        assert pinned.catalog == first
        with pytest.raises(Unavailable, match="missing_or_ambiguous"):
            pinned.barcode("012345678901")
        snapshots.activate(store, 1, "pro_control")
        assert snapshots.pin().catalog == first
        assert (snapshots.root / "current").read_text() == one
        with pytest.raises(pg.RehearsalError, match="version_conflict"):
            store.apply(Batch(source="synthetic", version=2, rows=(food,)))
        with pytest.raises(pg.RehearsalError, match="version_gap"):
            store.apply(Batch(source="synthetic", version=4, rows=(food,)))
        recipe = fixed.rows[10]
        assert isinstance(recipe, Recipe)
        portion = Portion(
            recipe=recipe.key, key="medium", name="oatmeal", grams=Decimal(310), size="M"
        )
        menu = MenuItem(
            chain="sandbox_chain",
            key="menu_item",
            name="oatmeal",
            food="oats",
            serving_size_g=Decimal(60),
        )
        batch = Batch(source="synthetic", version=3, rows=(recipe, portion, menu))
        fourth = store.apply(batch)
        assert [o.reason for o in fourth.outcomes] == ["missing_dependency"] * 3
        assert len(fourth.visible) == 17
        repaired = Batch(
            source="synthetic",
            version=4,
            rows=(portion, menu, recipe, fixed.rows[6], fixed.rows[2], fixed.rows[9]),
        )
        transaction = pg._transaction

        @contextmanager
        def lost_ack(role: str, oid: pg.Installation | None) -> Iterator[Connection]:
            with transaction(role, oid) as connection:
                yield connection
            if role == "foodpg01_writer":
                raise SQLAlchemyError("lost commit acknowledgement")

        with monkeypatch.context() as patch:
            patch.setattr(pg, "_transaction", lost_ack)
            fifth = store.apply(repaired)
        assert store.read(5) == fifth == candidate(repaired, fourth)
        assert not fifth.holds
        assert len(fifth.visible) == 23
        with pytest.raises(RuntimeError, match="interrupt"):
            with transaction("foodpg01_writer", schema) as conn:
                pg._save(conn, candidate(Batch(source="synthetic", version=5, rows=(food,)), fifth))
                raise RuntimeError("interrupt")
        with pytest.raises(pg.RehearsalError, match="version_absent"):
            store.read(6)
        assert store.latest_synthetic() == fifth
        for g, v in ((0, 6), (6, 0)):
            with pytest.raises(IntegrityError) as rejected:
                with transaction("foodpg01_writer", schema) as conn:
                    conn.execute(
                        text(
                            "INSERT INTO foodpg01_catalog.generations VALUES (:g,'synthetic',:v,'','')"
                        ),
                        {"g": g, "v": v},
                    )
            assert getattr(rejected.value.orig, "sqlstate", None) == "23514"
        with transaction("foodpg01_owner", schema) as conn:
            conn.execute(
                text("UPDATE foodpg01_catalog.links SET grams=grams*1.00 WHERE generation=1")
            )
        with pytest.raises(pg.RehearsalError, match="link_mismatch"):
            store.read(1)
        with transaction("foodpg01_owner", schema) as conn:
            conn.execute(text("UPDATE foodpg01_catalog.links SET grams=grams+1 WHERE generation=5"))
        with pytest.raises(pg.RehearsalError, match="link_mismatch"):
            store.read(5)
        # Replace the table with one of the same name, owner and namespace.
        with transaction("foodpg01_owner", schema) as conn:
            conn.execute(text("ALTER TABLE foodpg01_catalog.links RENAME TO saved_links"))
            conn.execute(text("CREATE TABLE foodpg01_catalog.links (marker integer)"))
            conn.execute(text("INSERT INTO foodpg01_catalog.links VALUES (791)"))
        with pytest.raises(pg.RehearsalError, match="wrong_schema"):
            pg.uninstall(schema)
        with transaction("foodpg01_owner", None) as conn:
            assert conn.scalar(text("SELECT marker FROM foodpg01_catalog.links")) == 791
            assert conn.scalar(text("SELECT to_regclass('public.sentinel') IS NOT NULL"))
            conn.execute(text("DROP TABLE foodpg01_catalog.links"))
            conn.execute(text("ALTER TABLE foodpg01_catalog.saved_links RENAME TO links"))
    finally:
        pg.uninstall(schema)


def _synthetic_batches() -> Iterator[Batch]:
    """Match the inventory shape only, without any external content."""
    from core.food_sources.catalog_batch import Ingredient

    seed = controls(DATA).rows[0]
    assert isinstance(seed, Food)
    foods = tuple(seed.model_copy(update={"key": f"food_{idx}"}) for idx in range(240))
    yield Batch(source="synthetic", version=1, rows=foods)
    for start in range(0, 1272, 128):
        recipes: list[Recipe] = []
        portions: list[Portion] = []
        for index in range(start, min(start + 128, 1272)):
            name = f"dish_{index // 3}"
            size = ("S", "M", "L")[index % 3]
            key = f"recipe_{index}"
            grams = Decimal(50 + index % 3)
            parts = tuple(
                Ingredient(food=foods[(index + j) % 240].key, grams=grams)
                for j in range(6 if index < 39 else 7)
            )
            recipes.append(
                Recipe(
                    name=name,
                    key=key,
                    meal="breakfast",
                    ingredients=parts,
                    yield_g=grams * len(parts),
                )
            )
            portions.append(
                Portion(
                    name=name, key=f"size_{index}", size=size, grams=grams * len(parts), recipe=key
                )
            )
        yield Batch(source="synthetic", version=2 + start // 128, rows=(*recipes, *portions))


@pytest.mark.parametrize("native", [False, pytest.param(True, marks=pytest.mark.integration)])
def test_bounded_catalog_stream(native: bool) -> None:
    if native:
        require_feature("foodpg01_socket")
    store = pg.Store(pg.install()) if native else None
    state = None
    try:
        for batch in _synthetic_batches():
            state = candidate(batch, state)
            assert not state.holds
            assert len(state.outcomes) == len(batch.rows)
            if store:
                assert store.apply(batch) == state
        assert state is not None and state.generation == 11
        assert len(state.visible) == 2784
        recipes = [e.row for e in state.visible if isinstance(e.row, Recipe)]
        assert len({r.name for r in recipes}) == 424
        assert len(recipes) == 1272
        assert sum(len(r.ingredients) for r in recipes) == 8865
        if store:
            assert store.read(11) == state
            with pg._transaction("foodpg01_reader", store.schema) as conn:
                assert (
                    conn.scalar(
                        text("SELECT count(*) FROM foodpg01_catalog.links WHERE generation=11")
                    )
                    == 8865 + 1272
                )
    finally:
        if store:
            pg.uninstall(store.schema)
