"""PostgreSQL 18 rehearsal only. No application engine, metadata or external DSN."""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from core.food_apis.scheduler_runtime import FOOD_UPDATE_ADVISORY_LOCK_KEY

from .catalog_batch import (
    Batch,
    Catalog,
    Entry,
    MenuItem,
    Portion,
    Recipe,
    candidate,
    controls,
    digest,
    validate_catalog,
)

_OWNER = "foodpg01_owner"
_WRITER = "foodpg01_writer"
_READER = "foodpg01_reader"
_TARGET = """
SELECT current_database() = 'foodpg01' AND session_user = :role AND current_user = session_user
   AND inet_server_addr() IS NULL AND current_setting('port') = '5432'
   AND current_setting('server_version_num')::integer / 10000 = 18
   AND to_regclass('public.sentinel') IS NOT NULL
   AND NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls OR rolinherit)
   AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member = pg_roles.oid)
   AND has_database_privilege(current_database(), 'CREATE') = (current_user = 'foodpg01_owner')
FROM pg_roles WHERE rolname = current_user
"""
_INSTALLATION = """
SELECT n.oid, n.nspowner, g.oid, e.oid, l.oid
  FROM pg_namespace n
  JOIN pg_class g ON g.relnamespace=n.oid AND g.relname='generations'
  JOIN pg_class e ON e.relnamespace=n.oid AND e.relname='entries'
  JOIN pg_class l ON l.relnamespace=n.oid AND l.relname='links'
 WHERE n.nspname='foodpg01_catalog' AND n.nspowner='foodpg01_owner'::regrole
   AND g.relowner=n.nspowner AND e.relowner=n.nspowner AND l.relowner=n.nspowner
   AND g.relkind='r' AND e.relkind='r' AND l.relkind='r'
"""
_LOCK = (
    "LOCK TABLE ONLY foodpg01_catalog.generations, ONLY foodpg01_catalog.entries, "
    "ONLY foodpg01_catalog.links"
)
_DDL = (
    "CREATE SCHEMA foodpg01_catalog",
    """CREATE TABLE foodpg01_catalog.generations (
        generation integer PRIMARY KEY CHECK(generation>0), source text NOT NULL,
        version integer NOT NULL CHECK(version>0),
        receipt text NOT NULL, fingerprint text NOT NULL, UNIQUE(source,version))""",
    """CREATE TABLE foodpg01_catalog.entries (
        generation integer NOT NULL CHECK(generation>0) REFERENCES foodpg01_catalog.generations,
        position integer NOT NULL, source text, kind text, key text,
        version integer NOT NULL CHECK(version>0), payload text NOT NULL,
        PRIMARY KEY(generation,source,kind,key), UNIQUE(generation,position))""",
    """CREATE TABLE foodpg01_catalog.links (
        generation integer NOT NULL CHECK(generation>0), source text, kind text, key text,
        position integer,
        target_kind text NOT NULL, target_key text NOT NULL, grams numeric NOT NULL CHECK(grams>0),
        PRIMARY KEY(generation,source,kind,key,position),
        FOREIGN KEY(generation,source,kind,key)
          REFERENCES foodpg01_catalog.entries(generation,source,kind,key),
        FOREIGN KEY(generation,source,target_kind,target_key)
          REFERENCES foodpg01_catalog.entries(generation,source,kind,key))""",
    "GRANT USAGE ON SCHEMA foodpg01_catalog TO foodpg01_writer, foodpg01_reader",
    "GRANT SELECT ON ALL TABLES IN SCHEMA foodpg01_catalog TO foodpg01_writer, foodpg01_reader",
    "GRANT INSERT ON ALL TABLES IN SCHEMA foodpg01_catalog TO foodpg01_writer",
)
_DROP = (
    "DROP TABLE foodpg01_catalog.links",
    "DROP TABLE foodpg01_catalog.entries",
    "DROP TABLE foodpg01_catalog.generations",
    "DROP SCHEMA foodpg01_catalog RESTRICT",
)


class RehearsalError(RuntimeError):
    """Only stable codes are safe for the scheduler."""


@dataclass(frozen=True)
class Installation:
    """PostgreSQL identities captured inside the transaction that created the schema."""

    schema: int
    owner: int
    generations: int
    entries: int
    links: int

    def __post_init__(self) -> None:
        ids = (self.schema, self.owner, self.generations, self.entries, self.links)
        if any(type(value) is not int or value <= 0 for value in ids):
            raise RehearsalError("wrong_schema")


def _installation(conn: Connection) -> Installation:
    observed = conn.execute(text(_INSTALLATION)).one_or_none()
    if observed is None:
        raise RehearsalError("wrong_schema")
    return Installation(*observed)


def rehearsal_url(role: str) -> URL:
    if (
        os.environ.get("FOODPG01_TEST") != "1"
        or role not in (_OWNER, _WRITER, _READER, "foodpg01")
        or any(os.environ.get(k) for k in ("PGHOSTADDR", "PGSERVICE", "PGOPTIONS"))
    ):
        raise RehearsalError("sandbox_required")
    return URL.create(
        "postgresql+psycopg",
        username=role,
        database="foodpg01",
        query={"host": "/foodpg01", "port": "5432", "connect_timeout": "5"},
    )


@contextmanager
def _transaction(role: str, schema: Installation | None) -> Iterator[Connection]:
    engine = create_engine(rehearsal_url(role), poolclass=NullPool, hide_parameters=True)
    try:
        with engine.begin() as conn:
            if role == _READER:
                conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            conn.execute(text("SET LOCAL search_path = pg_catalog"))
            conn.execute(text("SET LOCAL statement_timeout = '15s'"))
            # Take read locks before the first repeatable-read snapshot of pg_class.
            if role == _READER:
                conn.execute(text(_LOCK + " IN ACCESS SHARE MODE"))
            if conn.scalar(text(_TARGET), {"role": role}) is not True:
                raise RehearsalError("wrong_target")
            if role != _READER:
                acquired = conn.scalar(
                    text("SELECT pg_try_advisory_xact_lock(:key)"),
                    {"key": FOOD_UPDATE_ADVISORY_LOCK_KEY},
                )
                if acquired is not True:
                    raise RehearsalError("busy" if acquired is False else "lease_unknown")
            if schema is not None:
                # Keep the relation locks through the final operation. Never drop by name alone.
                if role == _OWNER:
                    conn.execute(text(_LOCK + " IN ACCESS EXCLUSIVE MODE"))
                elif role == _WRITER:
                    conn.execute(text(_LOCK + " IN ACCESS SHARE MODE"))
                if _installation(conn) != schema:
                    raise RehearsalError("wrong_schema")
            yield conn
    finally:
        engine.dispose()


def install() -> Installation:
    """Own a freshly created schema only. A collision aborts the whole transaction."""
    with _transaction(_OWNER, None) as conn:
        for sql in _DDL:
            conn.execute(text(sql))
        return _installation(conn)


def uninstall(schema: Installation) -> None:
    """Only for the disposable fixture with its original installation receipt."""
    if type(schema) is not Installation:
        raise RehearsalError("wrong_schema")
    with _transaction(_OWNER, schema) as conn:
        for sql in _DROP:
            conn.execute(text(sql))


def _links(catalog: Catalog) -> Iterator[dict[str, object]]:
    for entry in catalog.entries:
        row = entry.row
        targets: list[tuple[str, str, object]] = []
        if isinstance(row, Recipe):
            targets = [("food", i.food, i.grams) for i in row.ingredients]
        elif isinstance(row, Portion):
            targets = [("recipe", row.recipe, row.grams)]
        elif isinstance(row, MenuItem):
            targets = [("food", row.food, row.serving_size_g)]
        for position, (kind, key, grams) in enumerate(targets):
            yield {
                "g": catalog.generation,
                "source": entry.source,
                "kind": row.kind,
                "key": row.key,
                "position": position,
                "target_kind": kind,
                "target_key": key,
                "grams": grams,
            }


def _save(conn: Connection, catalog: Catalog) -> None:
    conn.execute(
        text("INSERT INTO foodpg01_catalog.generations VALUES (:g,:s,:v,:receipt,:fingerprint)"),
        {
            "g": catalog.generation,
            "s": catalog.source,
            "v": catalog.version,
            "receipt": catalog.model_copy(update={"entries": ()}).model_dump_json(),
            "fingerprint": digest(catalog),
        },
    )
    if catalog.entries:
        conn.execute(
            text("INSERT INTO foodpg01_catalog.entries VALUES (:g,:i,:s,:kind,:key,:v,:row)"),
            [
                {
                    "g": catalog.generation,
                    "i": index,
                    "s": entry.source,
                    "kind": entry.row.kind,
                    "key": entry.row.key,
                    "v": entry.version,
                    "row": entry.model_dump_json(),
                }
                for index, entry in enumerate(catalog.entries)
            ],
        )
    links = list(_links(catalog))
    if links:
        conn.execute(
            text(
                "INSERT INTO foodpg01_catalog.links VALUES "
                "(:g,:source,:kind,:key,:position,:target_kind,:target_key,:grams)"
            ),
            links,
        )


def _link_identity(values: tuple[object, ...]) -> tuple[object, ...]:
    # NUMERIC preserves fractional scale. Decimal equality alone loses this distinction.
    grams = values[-1]
    return (*values[:-1], format(grams, "f") if isinstance(grams, Decimal) else str(grams))


def _load(conn: Connection, generation: int) -> Catalog:
    if type(generation) is not int or generation <= 0:
        raise RehearsalError("invalid_generation")
    try:
        return _load_stored(conn, generation)
    except ValueError:
        # Persisted JSON and graph failures concern the target, not the new delivery.
        raise RehearsalError("storage_invalid") from None


def _load_stored(conn: Connection, generation: int) -> Catalog:
    row = conn.execute(
        text(
            "SELECT source,version,receipt,fingerprint FROM foodpg01_catalog.generations "
            "WHERE generation=:g"
        ),
        {"g": generation},
    ).one_or_none()
    if row is None:
        raise RehearsalError("version_absent")
    receipt = Catalog.model_validate_json(row.receipt)
    if receipt.entries or receipt.model_dump_json() != row.receipt:
        raise RehearsalError("receipt_mismatch")
    if (generation, row.source, row.version) != (
        receipt.generation,
        receipt.source,
        receipt.version,
    ):
        raise RehearsalError("receipt_mismatch")
    rows = conn.execute(
        text(
            "SELECT position,source,kind,key,version,payload FROM foodpg01_catalog.entries "
            "WHERE generation=:g ORDER BY position"
        ),
        {"g": generation},
    )
    entries: list[Entry] = []
    for index, (position, source, kind, key, version, payload) in enumerate(rows):
        entry = Entry.model_validate_json(payload)
        if entry.model_dump_json() != payload:
            raise RehearsalError("payload_mismatch")
        if (position, source, kind, key, version) != (index, *entry.identity, entry.version):
            raise RehearsalError("key_mismatch")
        entries.append(entry)
    catalog: Catalog = receipt.model_copy(update={"entries": tuple(entries)})
    validate_catalog(catalog)
    if digest(catalog) != row.fingerprint:
        raise RehearsalError("value_mismatch")
    links = conn.execute(
        text(
            "SELECT generation AS g,source,kind,key,position,target_kind,target_key,grams "
            "FROM foodpg01_catalog.links WHERE generation=:g"
        ),
        {"g": generation},
    )
    if Counter(_link_identity(tuple(r)) for r in links) != Counter(
        _link_identity(tuple(link.values())) for link in _links(catalog)
    ):
        raise RehearsalError("link_mismatch")
    return catalog


@dataclass(frozen=True)
class Store:
    schema: Installation

    def __post_init__(self) -> None:
        if type(self.schema) is not Installation:
            raise RehearsalError("wrong_schema")

    def read(self, generation: int) -> Catalog:
        with _transaction(_READER, self.schema) as conn:
            return _load(conn, generation)

    def latest_synthetic(self) -> Catalog | None:
        with _transaction(_READER, self.schema) as conn:
            generation = conn.scalar(
                text(
                    "SELECT max(generation) FROM foodpg01_catalog.generations "
                    "WHERE source='synthetic'"
                )
            )
            return _load(conn, generation) if generation is not None else None

    def apply(self, batch: Batch) -> Catalog:
        """Trusted sandbox harness for controls and synthetic data. No external admission."""
        batch = Batch.model_validate_json(batch.model_dump_json())
        if batch.source == "pro_control":
            fixed = controls(Path(__file__).parents[2] / "data")
            if batch.model_dump_json() != fixed.model_dump_json():
                raise RehearsalError("control_drift")
        staged: Catalog | None = None
        try:
            with _transaction(_WRITER, self.schema) as conn:
                seen = conn.scalar(
                    text(
                        "SELECT generation FROM foodpg01_catalog.generations "
                        "WHERE source=:s AND version=:v"
                    ),
                    {"s": batch.source, "v": batch.version},
                )
                if seen is not None:
                    expected = _load(conn, seen)
                    if expected.batch_digest != digest(batch):
                        raise RehearsalError("version_conflict")
                else:
                    previous_version = conn.scalar(
                        text(
                            "SELECT max(version) FROM foodpg01_catalog.generations WHERE source=:s"
                        ),
                        {"s": batch.source},
                    )
                    if previous_version is not None and (
                        type(previous_version) is not int or previous_version <= 0
                    ):
                        raise RehearsalError("invalid_version")
                    if batch.version != (1 if previous_version is None else previous_version + 1):
                        raise RehearsalError("version_gap")
                    latest = conn.scalar(
                        text("SELECT max(generation) FROM foodpg01_catalog.generations")
                    )
                    expected = candidate(batch, _load(conn, latest) if latest is not None else None)
                    _save(conn, expected)
                    stored = _load(conn, expected.generation)
                    if stored.model_dump_json() != expected.model_dump_json():
                        raise RehearsalError("staging_mismatch")
                staged = expected
        except SQLAlchemyError:
            if staged is None:
                raise RehearsalError("database_unavailable") from None

        try:
            confirmed = self.read(expected.generation)
        except (SQLAlchemyError, RehearsalError, ValueError):
            raise RehearsalError("commit_unknown") from None
        if confirmed.model_dump_json() != expected.model_dump_json():
            raise RehearsalError("readback_mismatch")
        return confirmed
