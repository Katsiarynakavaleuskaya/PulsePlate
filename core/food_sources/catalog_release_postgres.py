"""Socket-only PostgreSQL 18 rehearsal. Writer relations are never reader-visible."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import astuple, dataclass, field
from hashlib import sha256

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection
from sqlalchemy.pool import NullPool

from .catalog_postgres import _OWNER, _READER, _TARGET, _WRITER, RehearsalError, rehearsal_url
from .catalog_release import (
    MAX_EDGES,
    Audit,
    Manifest,
    Permit,
    Totals,
    decode,
    edges,
    encode,
    key,
    parse_part,
)

_INSTANCE = """
SELECT current_setting('session_replication_role')='origin'
 AND c.relkind='r' AND c.relpersistence='p' AND NOT c.relrowsecurity
 AND c.relowner='postgres'::regrole AND NOT c.relispartition
 AND EXISTS (SELECT FROM pg_constraint k JOIN pg_attribute a
             ON a.attrelid=c.oid AND a.attname='marker'
             WHERE k.conrelid=c.oid AND k.contype='p' AND k.conkey=ARRAY[a.attnum]
               AND a.atttypid='text'::regtype AND a.attnotnull)
 AND NOT EXISTS (SELECT FROM pg_attribute a WHERE a.attrelid=c.oid AND a.attacl IS NOT NULL)
 AND NOT EXISTS (
    SELECT FROM aclexplode(c.relacl) acl
    WHERE acl.grantee<>c.relowner AND (
        acl.grantee NOT IN ('foodpg01_owner'::regrole,'foodpg01_writer'::regrole,'foodpg01_reader'::regrole)
        OR acl.privilege_type<>'SELECT' OR acl.is_grantable))
 AND NOT EXISTS (
    SELECT FROM (VALUES ('foodpg01_owner'),('foodpg01_writer'),('foodpg01_reader')) AS p(name)
    WHERE NOT has_table_privilege(p.name::name,c.oid,'SELECT')
       OR has_table_privilege(p.name::name,c.oid,'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER,MAINTAIN'))
FROM pg_class c WHERE c.oid=to_regclass('public.db02d_identity')
"""

_TABLES = ("plans", "parts", "entries", "links", "frozen", "receipts")
_VIEWS = ("published_entries", "published_links")
_DDL = (
    """CREATE TABLE foodpg02d.plans (
      generation integer PRIMARY KEY CHECK(generation>0), approval text NOT NULL,
      manifest text NOT NULL)""",
    """CREATE TABLE foodpg02d.parts (
      generation integer REFERENCES foodpg02d.plans, part integer CHECK(part>=0),
      digest text NOT NULL, edge_count integer NOT NULL CHECK(edge_count>=0),
      PRIMARY KEY(generation,part))""",
    """CREATE TABLE foodpg02d.entries (
      generation integer NOT NULL, part integer NOT NULL, ordinal integer NOT NULL,
      source text NOT NULL, kind text NOT NULL, key text NOT NULL, original text NOT NULL,
      revision integer NOT NULL, checksum text NOT NULL, payload text NOT NULL,
      PRIMARY KEY(generation,source,kind,key), UNIQUE(generation,ordinal),
      UNIQUE(generation,kind,original), UNIQUE(generation,source,kind,key,revision,checksum),
      FOREIGN KEY(generation,part) REFERENCES foodpg02d.parts,
      CHECK((source='fixture_profiles' AND kind='profile') OR
            (source='fixture_recipes' AND kind IN ('composition','portion'))))""",
    """CREATE TABLE foodpg02d.links (
      generation integer NOT NULL, source text NOT NULL, kind text NOT NULL, key text NOT NULL,
      position integer NOT NULL CHECK(position>0), target_source text NOT NULL,
      target_kind text NOT NULL, target_key text NOT NULL, revision integer NOT NULL,
      checksum text NOT NULL, grams numeric NOT NULL CHECK(grams>0 AND grams<10000000),
      component text NOT NULL, food_id text NOT NULL, evidence text NOT NULL,
      PRIMARY KEY(generation,source,kind,key,position), UNIQUE(generation,source,kind,key,component),
      FOREIGN KEY(generation,source,kind,key)
        REFERENCES foodpg02d.entries(generation,source,kind,key),
      FOREIGN KEY(generation,target_source,target_kind,target_key,revision,checksum)
        REFERENCES foodpg02d.entries(generation,source,kind,key,revision,checksum),
      CHECK(source='fixture_recipes' AND
         ((kind='composition' AND target_source='fixture_profiles' AND target_kind='profile')
          OR (kind='portion' AND target_source='fixture_recipes' AND target_kind='composition'))))""",
    """CREATE TABLE foodpg02d.frozen (
      generation integer PRIMARY KEY REFERENCES foodpg02d.plans)""",
    """CREATE TABLE foodpg02d.receipts (
      generation integer PRIMARY KEY REFERENCES foodpg02d.frozen,
      fingerprint text NOT NULL, manifest text NOT NULL)""",
    """CREATE VIEW foodpg02d.published_entries AS SELECT e.* FROM foodpg02d.entries e
      JOIN foodpg02d.receipts r ON e.generation=r.generation""",
    """CREATE VIEW foodpg02d.published_links AS SELECT l.* FROM foodpg02d.links l
      JOIN foodpg02d.receipts r ON l.generation=r.generation""",
)
_GUARD = """
CREATE FUNCTION foodpg02d.prevent_append() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog AS $$
BEGIN
  IF current_setting('transaction_isolation') <> 'read committed' OR
      EXISTS(SELECT FROM appended a JOIN foodpg02d.frozen f USING (generation)) THEN
    RAISE EXCEPTION 'immutable_release';
  END IF;
  RETURN NULL;
END $$"""

# Check grants including PUBLIC, column grants, owner and role membership. The
# reader's views and the writer's guard triggers are part of admission on every
# session. Restored objects must satisfy the same independently authored rules.
_PROTECTIONS = """
WITH relations AS (
  SELECT c.* FROM pg_class c WHERE c.relnamespace='foodpg02d'::regnamespace
    AND c.relkind IN ('r','v')
), principals AS (
  SELECT oid,rolname FROM pg_roles WHERE rolname IN ('foodpg01_reader','foodpg01_writer')
    AND NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls OR rolinherit)
    AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member=pg_roles.oid)
), guards AS (
  SELECT t.*, c.relname, p.prosrc, p.proconfig, p.prosecdef, p.proowner, p.prolang,
         p.provolatile, p.prorettype
    FROM pg_trigger t JOIN relations c ON t.tgrelid=c.oid
    JOIN pg_proc p ON p.oid=t.tgfoid WHERE NOT t.tgisinternal
)
SELECT (SELECT count(*) FROM principals)=2
 AND NOT EXISTS (
   SELECT FROM principals p CROSS JOIN relations c
    WHERE c.relowner <> 'foodpg01_owner'::regrole OR c.relrowsecurity
      OR c.reloptions IS NOT NULL
      OR NOT has_schema_privilege(p.oid,'foodpg02d','USAGE')
      OR has_schema_privilege(p.oid,'foodpg02d','CREATE')
      OR has_table_privilege(p.oid,c.oid,'SELECT') <>
         (p.rolname='foodpg01_writer' OR c.relname IN ('published_entries','published_links','receipts'))
      OR has_table_privilege(p.oid,c.oid,'INSERT') <>
         (p.rolname='foodpg01_writer' AND c.relname IN ('plans','parts','entries','links'))
      OR has_table_privilege(p.oid,c.oid,'UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER,MAINTAIN')
      OR has_table_privilege(p.oid,c.oid,'SELECT WITH GRANT OPTION,INSERT WITH GRANT OPTION')
 )
 AND NOT EXISTS (
   SELECT FROM pg_namespace n CROSS JOIN LATERAL aclexplode(n.nspacl) acl
    WHERE n.nspname='foodpg02d'
      AND (acl.grantee NOT IN ('foodpg01_owner'::regrole,'foodpg01_writer'::regrole,'foodpg01_reader'::regrole)
           OR (acl.grantee <> n.nspowner AND acl.is_grantable))
 )
 AND NOT EXISTS (
   SELECT FROM relations c CROSS JOIN LATERAL aclexplode(c.relacl) acl
    WHERE acl.grantee NOT IN ('foodpg01_owner'::regrole,'foodpg01_writer'::regrole,'foodpg01_reader'::regrole)
 )
 AND NOT EXISTS (
   SELECT FROM pg_attribute a JOIN relations c ON c.oid=a.attrelid WHERE a.attacl IS NOT NULL
 )
 AND NOT EXISTS (
   SELECT FROM pg_trigger t JOIN relations c ON t.tgrelid=c.oid
     WHERE t.tgisinternal AND t.tgenabled<>'O'
 )
 AND (SELECT count(*) FROM guards)=3
 AND (SELECT count(DISTINCT relname) FROM guards
        WHERE relname IN ('parts','entries','links') AND tgname='prevent_append'
          AND tgenabled='O' AND tgtype=4 AND tgnewtable='appended' AND tgoldtable IS NULL
          AND tgnargs=0 AND tgqual IS NULL AND NOT prosecdef
          AND tgfoid='foodpg02d.prevent_append()'::regprocedure
          AND proowner='foodpg01_owner'::regrole AND prosrc=:body
          AND proconfig=ARRAY['search_path=pg_catalog']
          AND provolatile='v' AND prorettype='trigger'::regtype
          AND prolang=(SELECT oid FROM pg_language WHERE lanname='plpgsql'))=3
 AND NOT EXISTS (
   SELECT FROM pg_constraint k JOIN relations c ON k.conrelid=c.oid
    WHERE NOT k.convalidated OR NOT k.conenforced OR k.condeferrable
 )
"""

_SHAPE = """
SELECT jsonb_agg(jsonb_build_array(
    c.relname, c.relkind, c.relpersistence, c.relispartition,
    CASE WHEN c.relkind='v' THEN pg_get_viewdef(c.oid,false) END,
    (SELECT jsonb_agg(jsonb_build_array(a.attname,a.atttypid,a.atttypmod,
        a.attnotnull,a.attcollation,a.attidentity,a.attgenerated,a.atthasdef)
        ORDER BY a.attnum) FROM pg_attribute a WHERE a.attrelid=c.oid AND a.attnum>0),
    (SELECT jsonb_agg(pg_get_constraintdef(k.oid,false) ORDER BY pg_get_constraintdef(k.oid,false))
        FROM pg_constraint k WHERE k.conrelid=c.oid)
) ORDER BY c.relname)::text FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname=:namespace AND c.relkind IN ('r','v')
"""


def _trusted_shape(conn: Connection) -> str:
    """Deparse the checked-in DDL independently on this PostgreSQL version.

    Fresh owner sessions only. An existing schema is a collision, never reused
    or dropped. Roll the complete reference back before observing the target.
    """
    savepoint = conn.begin_nested()
    try:
        conn.execute(text("CREATE SCHEMA foodpg02d_reference"))
        for ddl in _DDL:
            conn.execute(text(ddl.replace("foodpg02d.", "foodpg02d_reference.")))
        expected = conn.execute(text(_SHAPE), {"namespace": "foodpg02d_reference"}).scalar_one()
        return str(expected).replace("foodpg02d_reference.", "foodpg02d.")
    finally:
        savepoint.rollback()


_OIDS = """
SELECT n.oid,n.nspowner,c.oid,c.relname,c.relkind
FROM pg_namespace n JOIN pg_class c ON n.oid=c.relnamespace
WHERE n.nspname='foodpg02d' AND n.nspowner='foodpg01_owner'::regrole
 AND c.relowner=n.nspowner AND c.relkind IN ('r','v') ORDER BY c.relname"""
_LOCK = "LOCK TABLE " + ",".join("foodpg02d." + t for t in _TABLES)


@dataclass(frozen=True)
class Installation:
    ids: tuple[int, ...]
    shape: str
    marker: str = field(repr=False)


def _identity(conn: Connection, expected: Installation | None = None) -> Installation:
    rows = list(conn.execute(text(_OIDS)))
    if {r.relname: r.relkind for r in rows} != {
        **dict.fromkeys(_TABLES, "r"),
        **dict.fromkeys(_VIEWS, "v"),
    }:
        raise RehearsalError("wrong_schema")
    shape = _trusted_shape(conn) if expected is None else expected.shape
    if (
        conn.execute(text(_PROTECTIONS), {"body": _GUARD.split("$$")[1]}).scalar_one() is not True
        or conn.execute(text(_SHAPE), {"namespace": "foodpg02d"}).scalar_one() != shape
    ):
        raise RehearsalError("wrong_protections")
    return Installation(
        (rows[0][0], rows[0][1], *(r[2] for r in rows)), shape, conn.info["db02d_marker"]
    )


@contextmanager
def session(role: str, schema: Installation | None = None) -> Iterator[Connection]:
    marker = os.getenv("FOODPG02D_MARKER", "")
    if not re.fullmatch("[a-f0-9]{64}", marker) or (schema is not None and schema.marker != marker):
        raise RehearsalError("wrong_instance")
    engine = create_engine(rehearsal_url(role), poolclass=NullPool, hide_parameters=True)
    try:
        with engine.begin() as conn:
            if role == _READER:
                conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            conn.execute(text("SET LOCAL search_path = pg_catalog"))
            conn.execute(text("SET LOCAL statement_timeout = '60s'"))
            if schema is not None:
                if role == _READER:
                    conn.execute(
                        text(
                            "LOCK TABLE foodpg02d.receipts, foodpg02d.published_entries,"
                            " foodpg02d.published_links IN ACCESS SHARE MODE"
                        )
                    )
                else:
                    conn.execute(text(_LOCK + " IN ACCESS SHARE MODE"))
            if (
                conn.scalar(text(_TARGET), {"role": role}) is not True
                or conn.execute(text("SELECT value FROM public.sentinel")).scalar_one() != 17
                or conn.scalar(text("SELECT to_regnamespace('foodpg01_catalog')")) is not None
            ):
                raise RehearsalError("wrong_target")
            conn.execute(text("LOCK TABLE public.db02d_identity IN ACCESS SHARE MODE"))
            if (
                conn.scalar(text(_INSTANCE)) is not True
                or conn.scalar(
                    text(
                        "SELECT count(*)=1 AND bool_and(marker=:expected) FROM ONLY public.db02d_identity"
                    ),
                    {"expected": marker},
                )
                is not True
            ):
                raise RehearsalError("wrong_instance")
            conn.info["db02d_marker"] = marker
            if role != _READER:
                conn.execute(text("SELECT pg_advisory_xact_lock(2002004)"))
            if schema is not None and _identity(conn, schema) != schema:
                raise RehearsalError("wrong_schema")
            yield conn
    finally:
        engine.dispose()


def install() -> Installation:
    with session(_OWNER) as conn:
        conn.execute(text("CREATE SCHEMA foodpg02d"))
        for statement in (*_DDL, _GUARD):
            conn.execute(text(statement))
        for relation in ("parts", "entries", "links"):
            conn.execute(
                text(
                    "CREATE TRIGGER prevent_append AFTER INSERT ON foodpg02d."
                    + relation
                    + " REFERENCING NEW TABLE AS appended FOR EACH STATEMENT "
                    "EXECUTE FUNCTION foodpg02d.prevent_append()"
                )
            )
        conn.execute(text("GRANT USAGE ON SCHEMA foodpg02d TO foodpg01_writer,foodpg01_reader"))
        conn.execute(text("GRANT SELECT ON ALL TABLES IN SCHEMA foodpg02d TO foodpg01_writer"))
        conn.execute(
            text(
                "GRANT INSERT ON foodpg02d.plans,foodpg02d.parts,foodpg02d.entries,foodpg02d.links "
                "TO foodpg01_writer"
            )
        )
        conn.execute(
            text(
                "GRANT SELECT ON foodpg02d.receipts,foodpg02d.published_entries,"
                "foodpg02d.published_links TO foodpg01_reader"
            )
        )
        return _identity(conn)


def uninstall(schema: Installation) -> None:
    if type(schema) is not Installation:
        raise RehearsalError("wrong_schema")
    with session(_OWNER, schema) as conn:
        conn.execute(text(_LOCK + " IN ACCESS EXCLUSIVE MODE"))
        for view in _VIEWS:
            conn.execute(text("DROP VIEW foodpg02d." + view))
        for table in reversed(_TABLES):
            conn.execute(text("DROP TABLE foodpg02d." + table))
        conn.execute(text("DROP FUNCTION foodpg02d.prevent_append()"))
        conn.execute(text("DROP SCHEMA foodpg02d RESTRICT"))


def _bulk(conn: Connection, table: str, values: list[tuple[object, ...]]) -> None:
    """One COPY per nonempty relation per part, with fixed SQL and typed values."""
    sql = {
        "entries": "COPY foodpg02d.entries FROM STDIN",
        "links": "COPY foodpg02d.links FROM STDIN",
    }
    raw = conn.connection.driver_connection
    if raw is None:
        raise RehearsalError("missing_driver")
    with raw.cursor() as cursor, cursor.copy(sql[table]) as copy:
        for row in values:
            copy.write_row(row)


def _predecessor(conn: Connection, manifest: Manifest) -> None:
    previous = conn.execute(
        text(
            "SELECT generation,fingerprint FROM foodpg02d.receipts ORDER BY generation DESC LIMIT 1"
        )
    ).first()
    if (tuple(previous) if previous else (0, None)) != (
        manifest.generation - 1,
        manifest.predecessor,
    ):
        raise ValueError("wrong_predecessor")


def _receipt(conn: Connection, manifest: Manifest) -> bool:
    result = conn.execute(
        text("SELECT fingerprint,manifest FROM foodpg02d.receipts WHERE generation=:g"),
        {"g": manifest.generation},
    ).first()
    if result is not None and tuple(result) != (manifest.fingerprint, manifest.model_dump_json()):
        raise ValueError("version_conflict")
    return result is not None


def _verify(
    conn: Connection,
    manifest: Manifest,
    published: bool,
    write: Callable[[bytes], object] | None = None,
) -> Totals:
    """Read actual rows and edges through distinct server cursors under one snapshot."""
    if published:
        entries_sql = (
            "SELECT part,ordinal,source,kind,key,original,revision,checksum,payload FROM "
            "foodpg02d.published_entries WHERE generation=:g ORDER BY ordinal"
        )
        links_sql = (
            "SELECT l.source,l.kind,l.key,l.position,l.target_source,l.target_kind,l.target_key,"
            "l.revision,l.checksum,l.grams,l.component,l.food_id,l.evidence FROM "
            "foodpg02d.published_links l JOIN "
            "foodpg02d.published_entries e USING(generation,source,kind,key)"
            " WHERE l.generation=:g ORDER BY e.ordinal,l.position"
        )
    else:
        entries_sql = (
            "SELECT part,ordinal,source,kind,key,original,revision,checksum,payload FROM "
            "foodpg02d.entries WHERE generation=:g ORDER BY ordinal"
        )
        links_sql = (
            "SELECT l.source,l.kind,l.key,l.position,l.target_source,l.target_kind,l.target_key,"
            "l.revision,l.checksum,l.grams,l.component,l.food_id,l.evidence FROM "
            "foodpg02d.links l JOIN "
            "foodpg02d.entries e USING(generation,source,kind,key)"
            " WHERE l.generation=:g ORDER BY e.ordinal,l.position"
        )
    params = {"g": manifest.generation}
    actual = conn.execution_options(yield_per=512)
    entries = iter(actual.execute(text(entries_sql), params))
    links = iter(actual.execute(text(links_sql), params))
    audit = Audit(manifest.registry)
    for index, part in enumerate(manifest.parts):
        digest = sha256()
        size = 0
        for _ in range(part.count):
            stored = next(entries, None)
            if stored is None:
                raise ValueError("missing_entry")
            line = stored[8].encode()
            digest.update(line)
            size += len(line)
            row = decode(line)
            technical = key(row.kind, row.id, row.revision)
            if tuple(stored)[:8] != (
                index,
                audit.records,
                row.source,
                row.kind,
                technical,
                row.id,
                row.revision,
                row.checksum,
            ):
                raise ValueError("entry_mismatch")
            audit.add(row, line)
            for edge in edges(row):
                link = next(links, None)
                if link is None or tuple(link) != (row.source, row.kind, technical, *astuple(edge)):
                    raise ValueError("link_mismatch")
            if write:
                write(line)
        if digest.hexdigest() != part.digest or size != part.size:
            raise ValueError("part_mismatch")
    if next(entries, None) is not None or next(links, None) is not None:
        raise ValueError("unexpected_data")
    return audit.match(manifest)


@dataclass(frozen=True)
class Release:
    schema: Installation
    manifest: Manifest
    permit: Permit

    def __post_init__(self) -> None:
        if type(self.schema) is not Installation or type(self.permit) is not Permit:
            raise RehearsalError("wrong_schema")
        self.permit.admit(self.manifest)

    def stage(self, index: int, block: bytes) -> bool:
        if not 0 <= index < len(self.manifest.parts):
            raise ValueError("unexpected_part")
        part = self.manifest.parts[index]
        rows = list(parse_part(block, part))
        g = self.manifest.generation
        args = {"g": g, "part": index, "digest": part.digest}
        with session(_WRITER, self.schema) as conn:
            approved = conn.scalar(
                text("SELECT approval FROM foodpg02d.plans WHERE generation=:g"), args
            )
            if approved is None:
                _predecessor(conn, self.manifest)
                conn.execute(
                    text("INSERT INTO foodpg02d.plans VALUES (:g,:approval,:manifest)"),
                    {
                        "g": g,
                        "approval": self.permit.manifest_sha256,
                        "manifest": self.manifest.model_dump_json(),
                    },
                )
            elif approved != self.permit.manifest_sha256:
                raise ValueError("version_conflict")
            previous = conn.scalar(
                text("SELECT digest FROM foodpg02d.parts WHERE generation=:g AND part=:part"), args
            )
            if previous == part.digest:
                return False
            count, prior_edges = conn.execute(
                text(
                    "SELECT count(*),coalesce(sum(edge_count),0) FROM foodpg02d.parts WHERE generation=:g"
                ),
                args,
            ).one()
            if count != index or previous is not None:
                raise ValueError("part_gap")
            base = sum(p.count for p in self.manifest.parts[:index])
            entries: list[tuple[object, ...]] = []
            links: list[tuple[object, ...]] = []
            for offset, row in enumerate(rows):
                technical = key(row.kind, row.id, row.revision)
                entries.append(
                    (
                        g,
                        index,
                        base + offset,
                        row.source,
                        row.kind,
                        technical,
                        row.id,
                        row.revision,
                        row.checksum,
                        encode(row).decode(),
                    )
                )
                links.extend(
                    (g, row.source, row.kind, technical, *astuple(edge)) for edge in edges(row)
                )
            if prior_edges + len(links) > min(self.manifest.links, MAX_EDGES):
                raise ValueError("edge_limit")
            conn.execute(
                text("INSERT INTO foodpg02d.parts VALUES (:g,:part,:digest,:edge_count)"),
                {**args, "edge_count": len(links)},
            )
            _bulk(conn, "entries", entries)
            if links:
                _bulk(conn, "links", links)
            return True

    def _freeze(self) -> None:
        m = self.manifest
        with session(_OWNER, self.schema) as conn:
            # Conflicts with all outstanding writes, including clients outside the harness.
            conn.execute(text(_LOCK + " IN SHARE MODE"))
            if _receipt(conn, m):
                return
            _predecessor(conn, m)
            params = {"g": m.generation}
            plan = conn.execute(
                text("SELECT approval,manifest FROM foodpg02d.plans WHERE generation=:g"), params
            ).first()
            observed = conn.execute(
                text(
                    "SELECT part,digest,edge_count FROM foodpg02d.parts WHERE generation=:g ORDER BY part"
                ),
                params,
            ).all()
            if (
                plan is None
                or tuple(plan) != (m.digest, m.model_dump_json())
                or [(r[0], r[1]) for r in observed]
                != [(i, p.digest) for i, p in enumerate(m.parts)]
                or sum(r[2] for r in observed) != m.links
            ):
                raise ValueError("incomplete_delivery")
            if m.generation > 1 and conn.scalar(
                text("""
                SELECT EXISTS(
                    SELECT 1 FROM foodpg02d.entries fresh
                    JOIN foodpg02d.entries old USING(source,kind,key)
                    WHERE fresh.generation=:g AND old.generation<:g
                      AND fresh.checksum<>old.checksum
                )
            """),
                params,
            ):
                raise ValueError("revision_reused")
            conn.execute(
                text("INSERT INTO foodpg02d.frozen VALUES (:g) ON CONFLICT DO NOTHING"), params
            )

    def finalize(self) -> Totals:
        self._freeze()
        with session(_WRITER, self.schema) as conn:
            totals = _verify(conn, self.manifest, False)
        with session(_OWNER, self.schema) as conn:
            if not _receipt(conn, self.manifest):
                _predecessor(conn, self.manifest)
                conn.execute(
                    text("INSERT INTO foodpg02d.receipts VALUES (:g,:fingerprint,:manifest)"),
                    {
                        "g": self.manifest.generation,
                        "fingerprint": self.manifest.fingerprint,
                        "manifest": self.manifest.model_dump_json(),
                    },
                )
        return totals

    def read(self, write: Callable[[bytes], object] | None = None) -> Totals:
        with session(_READER, self.schema) as conn:
            if not _receipt(conn, self.manifest):
                raise ValueError("unpublished")
            return _verify(conn, self.manifest, True, write)
