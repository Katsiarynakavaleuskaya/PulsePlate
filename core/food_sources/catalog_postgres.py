"""PostgreSQL 18 rehearsal only. No application engine, metadata or external DSN."""

from __future__ import annotations

import hashlib
import os
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from core.food_apis.scheduler_runtime import FOOD_UPDATE_ADVISORY_LOCK_KEY

from . import catalog_connection as tls
from .catalog_connection import RehearsalError as RehearsalError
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

_OWNER = tls.OWNER
_WRITER = tls.WRITER
_READER = tls.READER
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
                _lease(conn)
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


# Compare the complete set of non-owner grants, including PUBLIC, delegation
# and column ACLs. Reject relations that can redirect writes or filter reads.
_GRANTS = """
WITH ns AS (SELECT oid,nspowner,nspacl FROM pg_namespace WHERE nspname='foodpg01_catalog'),
rels AS (SELECT c.* FROM pg_class c JOIN ns ON c.relnamespace=ns.oid WHERE c.relkind<>'i'),
grants AS (
    SELECT 'schema' AS object, a.*
    FROM ns, LATERAL aclexplode(nspacl) a WHERE a.grantee<>nspowner
    UNION ALL
    SELECT r.relname::text, a.*
    FROM rels r, LATERAL aclexplode(r.relacl) a WHERE a.grantee<>r.relowner
)
SELECT (SELECT count(*)=3 AND bool_and(
    relkind='r' AND relpersistence='p' AND NOT relrowsecurity AND NOT relhassubclass
    AND NOT relispartition AND NOT relhasrules
    AND NOT EXISTS (SELECT FROM pg_attribute WHERE attrelid=rels.oid
                    AND (attacl IS NOT NULL OR attisdropped OR atthasdef))
    AND NOT EXISTS (SELECT FROM pg_trigger WHERE tgrelid=rels.oid AND NOT tgisinternal)
    ) FROM rels)
  AND (SELECT count(*)=11 AND bool_and(
    grantor='foodpg01_owner'::regrole AND NOT is_grantable AND
    grantee IN ('foodpg01_writer'::regrole,'foodpg01_reader'::regrole) AND
    CASE WHEN object='schema' THEN privilege_type='USAGE'
         ELSE privilege_type='SELECT' OR
              (privilege_type='INSERT' AND grantee='foodpg01_writer'::regrole) END)
    FROM grants)
"""
_STRUCTURE = """
SELECT jsonb_agg(part ORDER BY part)::text FROM (
  SELECT jsonb_build_array('column',r.relname,a.attnum,a.attname,
                format_type(a.atttypid,a.atttypmod),a.attnotnull,a.attidentity,a.attgenerated) part
    FROM pg_attribute a JOIN pg_class r ON a.attrelid=r.oid
   WHERE r.relnamespace='foodpg01_catalog'::regnamespace AND r.relkind='r' AND a.attnum>0
  UNION ALL
  SELECT jsonb_build_array('constraint',conrelid::regclass::text,conname,pg_get_constraintdef(oid))
    FROM pg_constraint WHERE connamespace='foodpg01_catalog'::regnamespace
  UNION ALL
  SELECT jsonb_build_array('index',pg_get_indexdef(oid))
    FROM pg_class WHERE relnamespace='foodpg01_catalog'::regnamespace AND relkind='i'
) definitions
"""


def _inspect(conn: Connection, target: tls.Profile, identity: tuple[int, int]) -> tls.Receipt:
    observed = _installation(conn)
    if conn.scalar(text(_GRANTS)) is not True:
        raise RehearsalError("wrong_grants")
    structure = conn.scalar(text(_STRUCTURE))
    if not isinstance(structure, str) or not structure:
        raise RehearsalError("wrong_schema")
    return tls.Receipt(
        revision="foodpg01.v1",
        target=target,
        database_oid=identity[0],
        marker_oid=identity[1],
        schema_oid=observed.schema,
        owner_oid=observed.owner,
        generations=observed.generations,
        entries=observed.entries,
        links=observed.links,
        structure=hashlib.sha256(structure.encode()).hexdigest(),
    )


def _lease(conn: Connection) -> None:
    acquired = conn.scalar(
        text("SELECT pg_try_advisory_xact_lock(:key)"),
        {"key": FOOD_UPDATE_ADVISORY_LOCK_KEY},
    )
    if acquired is not True:
        raise RehearsalError("busy" if acquired is False else "lease_unknown")


def probe() -> tls.Profile:
    """Read-only connection admission. This never authorizes DDL or a batch."""
    target = tls.profile()
    identities = set()
    for role in (_OWNER, _WRITER, _READER):
        with tls.connect(target, role) as conn:
            identities.add(tls.identify(conn, target, role))
    if len(identities) != 1:
        raise RehearsalError("wrong_target")
    return target


def prepare_tls(*, restored: bool) -> tls.Receipt:
    """First install, or admit exactly one externally restored, verified control."""
    if any(
        (tls.directory() / name).exists() or (tls.ROOT / name).is_symlink()
        for name in ("receipt.json", "checkpoint.json")
    ):
        raise RehearsalError("already_initialized")
    target = probe()
    role = _READER if restored else _OWNER
    with tls.connect(target, role) as conn:
        if restored:
            conn.execute(text(_LOCK + " IN ACCESS SHARE MODE"))
        identity = tls.identify(conn, target, role)
        if not restored:
            _lease(conn)
            if conn.scalar(text("SELECT to_regnamespace('foodpg01_catalog')")) is not None:
                raise RehearsalError("schema_collision")
            for sql in _DDL:
                conn.execute(text(sql))
        saved = _inspect(conn, target, identity)
        if restored:
            fixed = candidate(controls(Path(__file__).parents[2] / "data"), None)
            if (
                saved.structure != tls.expected("structure.sha256")
                or digest(fixed) != tls.expected("restore.sha256")
                or conn.scalar(text("SELECT count(*) FROM foodpg01_catalog.generations")) != 1
                or digest(_load(conn, 1)) != digest(fixed)
            ):
                raise RehearsalError("restore_mismatch")
            _record(saved, fixed)
    tls.save_receipt(saved)
    return saved


def _record(saved: tls.Receipt, catalog: Catalog) -> None:
    tls.remember(
        tls.Checkpoint(
            installation=digest(saved), generation=catalog.generation, fingerprint=digest(catalog)
        )
    )


def _reconcile(conn: Connection, saved: tls.Receipt) -> None:
    """A missing acknowledgement survives process death. A maximum is not proof."""
    pending = tls.checkpoint()
    latest = conn.scalar(text("SELECT max(generation) FROM foodpg01_catalog.generations"))
    if pending is None and latest is None:
        return
    if (
        pending is None
        or digest(saved) != pending.installation
        or pending.generation != latest
        or digest(_load(conn, pending.generation)) != pending.fingerprint
    ):
        raise RehearsalError("commit_unknown")


@contextmanager
def _session(
    role: str, schema: Installation | tls.Receipt, *, shared: bool = False
) -> Iterator[Connection]:
    if isinstance(schema, Installation):
        with _transaction(role, schema) as conn:
            yield conn
        return
    if schema != tls.receipt() or role not in (_WRITER, _READER):
        raise RehearsalError("wrong_schema")
    with tls.connect(schema.target, role, shared=shared) as conn:
        # In REPEATABLE READ these locks must precede the first snapshot.
        conn.execute(text(_LOCK + " IN ACCESS SHARE MODE"))
        identity = tls.identify(conn, schema.target, role)
        if _inspect(conn, schema.target, identity) != schema:
            raise RehearsalError("wrong_schema")
        if role == _WRITER:
            _lease(conn)
            _reconcile(conn, schema)
        yield conn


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
    schema: Installation | tls.Receipt

    def __post_init__(self) -> None:
        if type(self.schema) not in (Installation, tls.Receipt):
            raise RehearsalError("wrong_schema")

    def read(self, generation: int) -> Catalog:
        with _session(_READER, self.schema) as conn:
            return _load(conn, generation)

    @contextmanager
    def _consistent_reader(self) -> Iterator[Connection]:
        with _session(_READER, self.schema, shared=True) as conn:
            if isinstance(self.schema, tls.Receipt):
                _reconcile(conn, self.schema)
            yield conn

    @contextmanager
    def publication(self, generation: int) -> Iterator[Callable[[], Catalog]]:
        """Keep TLS reconciliation and pointer replacement under one shared lease."""
        if isinstance(self.schema, Installation):
            yield lambda: self.read(generation)
        else:
            # Keep the checkpoint immutable even if the server releases its lock
            # before the client observes the disconnect on transaction exit.
            with tls.directory_lease(tls.directory()), self._consistent_reader() as conn:
                yield lambda: _load(conn, generation)

    def latest_synthetic(self) -> Catalog | None:
        with self._consistent_reader() as conn:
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
            with _session(_WRITER, self.schema) as conn:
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
                    if isinstance(self.schema, tls.Receipt):
                        _record(self.schema, expected)
                staged = expected
        except tls.DeadlineExceeded:
            raise
        except (SQLAlchemyError, RehearsalError) as exc:
            if staged is None:
                if isinstance(exc, RehearsalError):
                    raise
                raise RehearsalError("database_unavailable") from None

        try:
            confirmed = self.read(expected.generation)
        except tls.DeadlineExceeded:
            raise
        except (SQLAlchemyError, RehearsalError, ValueError):
            raise RehearsalError("commit_unknown") from None
        if confirmed.model_dump_json() != expected.model_dump_json():
            raise RehearsalError("readback_mismatch")
        return confirmed
