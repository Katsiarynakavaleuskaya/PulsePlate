# Food catalog rehearsal

This procedure exercises the isolated catalog on PostgreSQL 18. It keeps the
[current read path](../architecture/ADR_FOODS_POSTGRES_RUNTIME_CUTOVER_SEAM_2026-04-17.md)
and every provider, subscription and deployment setting unchanged. No action
in this procedure connects to staging or a managed cluster.

## Inputs and boundaries

Use the two repository controls frozen on 2026-12-27 UTC. The input owner is
`core/food_sources/catalog_batch.py`. Its two exact SHA-256 checks bind
`data/food_db_new.csv` and `data/recipes_new.csv` before parsing. They are
rehearsal fixtures only. The 10 foods, 6 recipes and 20 ingredient references
include one breakfast. The 26 reported zeros carry no laboratory claim.
The PRO fixture supplies eight micronutrients, including vitamin D in IU and
folate in µg. It provides neither B6, selenium nor a barcode. Synthetic
barcodes, measurement methods, portions and a synthetic chain exercise
additional paths. The volume control uses 240 synthetic profiles, 424
names, 1,272 compositions, 1,272 portions and 8,865 ingredient references.
These are structural tests. No external records are included.

The only rehearsal sources are `pro_control` and `synthetic`. Keep the
USDA conversion owner in NUTR-01, scaling in SCALE-01 and cache integrity
in its existing lane. Never convert vitamin D a second time. External
ingredients require a reviewed identity and yield contract. Restaurant
imports need a decision per chain. The existing MenuStat bridge remains
separate and must never start its own transaction inside this rehearsal.
Preflight and successful parsing confer no grant to store or serve data.

The application migration `202604120001` owns the `foods`,
`restaurant_chains` and `restaurant_menu_items` compatibility tables and
their indexes. Its GIN statements explicitly reference `public.foods`.
Its fixed-precision non-null nutrient columns cannot express every
measurement state. Do not run the app migration chain, `init_db()` or ORM
metadata creation in the dedicated catalog. The separate reversible
rehearsal schema stores the exact versioned payload with decimal values,
units and provenance in `entries`, composite foreign keys and edible grams
in `links`, and source, revision, fingerprint and per-occurrence outcomes
in `generations`. The legacy SQLite promotion script now reads in batches
and hashes the same ordered rows incrementally. Its compatibility report
counts a matched ID as an update and cannot establish a DB-01 import.
Empty legacy input fails before commit.

## Run on the admitted Linux workspace

Use the [VPS runbook](../dev/REMOTE_DEVELOPMENT.md), a dedicated tmux
session, private logs and the matching locked environment with the C
psycopg binding. Record revision, actual host and interpreter, input hashes,
native exit, elapsed time, maximum RSS and the JUnit report. Verify capacity
before each long run. Run the offline checks without the socket switch.
These exercise the same persistence queries on a temporary file database.
They cannot validate the PostgreSQL roles, locks or restore.

```bash
. .venv/bin/activate
python -m pytest -q -m 'not integration' tests/edges/test_catalog_batch.py tests/edges/test_catalog_snapshot.py tests/edges/test_catalog_refresh.py tests/edges/test_catalog_postgres.py tests/test_promote_foods_snapshot_to_postgres.py
```

The four catalog suites live in `tests/edges/` so the CI critical smoke
job collects their offline checks for the application coverage report.
The native PostgreSQL checks still require the separate socket run.

For the DB-01 native run use only the dedicated, disposable, socket-only
PostgreSQL 18 instance. The fixed socket directory is `/foodpg01`, port
5432, database `foodpg01`, with the pre-existing `public.sentinel` row 17.
The disposable bootstrap role `foodpg01` owns the database and is used only
by the older compatibility tests in their own unique schemas. Provision
three distinct LOGIN NOINHERIT roles without membership, superuser, role
creation, database creation, replication or bypass-RLS rights. Only
`foodpg01_owner` receives CREATE on this database. The migration grants
`foodpg01_writer` SELECT and INSERT, and `foodpg01_reader` SELECT, under the
fresh schema. Verify the expected grants, socket isolation, server identity
and sentinel independently before starting. Refuse any shared service,
unknown host, existing `foodpg01_catalog` or nonempty override for
`PGHOSTADDR`, `PGSERVICE` or `PGOPTIONS`. Never alter `DATABASE_URL`.

```bash
FOODPG01_TEST=1 python -m pytest -q -rs tests/edges/test_catalog_postgres.py tests/test_promote_foods_snapshot_to_postgres.py tests/edges/test_catalog_batch.py tests/edges/test_catalog_snapshot.py tests/edges/test_catalog_refresh.py
```

Run this command serially. Inspect the collected IDs, native cases and all
seven legacy PostgreSQL results. Any skipped native case leaves native proof
incomplete. Confirm the sentinel is still 17 after teardown. The native
round trip tests exercise contention, rejected links, reconciliation after
a lost commit acknowledgement, an interrupted write and a changed link at
constant count. A rollback of a transaction is separate from a backup
restore. Preserve failed runs and inspect the original operation before any
retry.

## Inspect a retained run

Outside pytest, in the same admitted sandbox, use a private, new output
directory and retain the entire installation receipt. It binds the schema,
owner and three original relation OIDs. Keep this run separate from
the tests above. With the approved checkout as cwd, run the following once.

```bash
umask 077
FOODPG01_TEST=1 python - <<'PY'
from pathlib import Path
from core.food_sources.catalog_batch import controls, digest
from core.food_sources.catalog_postgres import Store, install
from core.food_sources.catalog_snapshot import Snapshots
from core.weekly_plan_new import build_week

output = Path("artifacts/food_lane/foodpg01")
output.mkdir(parents=True, exist_ok=False)
receipt = install()
print("owned installation", receipt, flush=True)
store = Store(receipt)
batch = controls(Path("data"))
catalog = store.apply(batch)
assert store.apply(batch) == store.read(catalog.generation) == catalog
versions = Snapshots(output)
assert versions.publish(store, catalog.generation, "pro_control") == digest(catalog)
pin = versions.pin()
print(pin.contribution("pro_control", ("oatmeal_breakfast",), "protein_g"))
print(pin.contribution("pro_control", ("oatmeal_breakfast",), "VitD_IU"))
foods, recipes = pin.planner_inputs("pro_control")
week = build_week({"kcal": 2000}, [], "en", foods, recipes)
print("days", len(week["daily_menus"]), "shopping items", len(week["shopping_list"]))
PY
```

Expect unscaled 23.9 g protein and 7.5 IU vitamin D. The planner scales
portions and chooses recipes. The fixed-seed test compares its seven days
and shopping output to the exact CSV run. The reader pins one immutable
generation per request. The content-addressed directory requires private
write access and a single cooperative publisher. An absent or unusable
version is an explicit limitation. No demo result is substituted. A PRO
planner comparison establishes neither VIP nor FitChef availability. Run
the actual tier and FitChef checks independently before any cutover claim.

## Scheduled inputs and recovery

The existing `DatabaseUpdateScheduler` accepts an explicitly constructed
`Refresh(inbox, approvals, store)` for isolated tests. The normal app and
worker CLI never set it. Use two separate private directories, independently
provisioned with a read-only approvals directory to the worker. In the inbox,
place canonical `Batch.model_dump_json()` UTF-8 bytes as
`synthetic-N.json`. The independent matching file in the approvals directory
must hold `Approved` for policy `foodpg01.synthetic.v1`, exact version N,
SHA-256 and the sorted expected counts by kind. Publish complete files by
atomic rename, with the approvals file first. No downloaded file can
approve itself. This channel assumes trusted filesystem provisioning.

Each due check (default 24 hours) reads the latest committed and independently
verified synthetic version, then looks for its immediate successor. Each
batch has 1–256 records and at most 1 MiB. A materialized generation has
at most 4,096 records plus holds combined, 16,384 links and 16 MiB. Plan
storage for retained complete generations. Unknown fields, units, hash,
format, source or count changes stop the batch.

- A source-level `review_batch` rejection leaves version N uncommitted.
  Stop the worker, verify the last committed version, correct the rejected
  delivery and obtain its independent approval for the same expected N.
  Restart with a fresh `Refresh` instance to clear the terminal notice.
- A `correct_records` notice means version N committed with outstanding holds.
  Earlier holds can persist even when N has no new rejections.
  Dependents stay held even if an older key exists. Submit the
  corrected keys and held dependents in the next approved version N+1.
  The running worker can process that version without a restart.

Manual `Store.apply` is a trusted synthetic sandbox harness.
It accepts the fixed controls or trusted
synthetic batches directly and does not authorize external inputs. It and the
timer use the same database, advisory key and transaction. A different
database cannot share that exclusion.

Inspect the sanitized `notice` on failure. An unknown received count is
`None`. Rejected occurrences belong to the observed batch. Held identities
also include dependent records from earlier batches. A failed check retains
the shorter retry interval and only success advances the regular schedule.
A transient failure is bounded to three attempts per worker. An uncertain commit requires reconciliation
through a new connection before retry. Stop the worker, inspect the
persisted generation and current pointer, and isolate any suspect version.
Use `versions.activate(store, previous_generation, "pro_control")` to
return to a previously exported verified snapshot. With no previous
version, leave the reader disabled. Use a backup scoped to
`--schema=foodpg01_catalog` that contains both schema definitions and data.
Omit `--schema-only` and `--data-only`. Restore that backup into a second
authorized, isolated instance of the same version and schema.
Compare generation fingerprints, identities,
payloads, source versions, link targets, grams and receipts. Never restore
the whole shared cluster. After evidence retention and verification, use
`uninstall(receipt)` only for the exact disposable schema created by that run.
Keep the original receipt. Never rebuild it from the current tables to
authorize removal. Reads and writes lock and verify the three original
relations in the expected namespace. Removal checks their identities and
owners under exclusive locks. Replacement, ownership changes or unexpected
dependencies stop removal. A restored copy needs its own verified identities.

## Direct TLS rehearsal (DB-02A)

The operator command takes one verb. It has no URL, credential, import-file,
scheduler, application activation or drop option. Empty or unknown input
returns 2 before connecting. Run on Linux only. Use two disposable PostgreSQL
18 instances in independent private network namespaces. For each one, run
the locked client in the server's namespace, with no external interface or
published port. Use a separate third fixture for the socket tests above.
Do not inherit its test switch.

| Target | Connect | Install | Write | Publish snapshot | Serve application |
| --- | --- | --- | --- | --- | --- |
| DB-01 socket | Original socket guard | Fresh schema | Controls and synthetic tests | Private test directory | No |
| DB-02A direct TLS | Explicit test profile | Empty namespace only | Verified installation and exact controls or approved synthetic tests | Verified local test directory | No |
| Isolated staging | Hold | Hold | Hold | Hold | No |
| Managed, proxy or unknown | Refuse | Refuse | Refuse | Refuse | No |

### Provision outside the client

Use a separate trusted bootstrap on the server socket. Never give the
client bootstrap credentials, server keys, the CA signing key, or an
application configuration. Keep bootstrap, restore, grants, schema changes
and certificate rotation exclusive of worker activity. These assumptions
matter. An untrusted host administrator can replace both endpoints.

1. Generate an ephemeral private CA and a short-lived server certificate
   with DNS SAN `localhost`. Enable TLS on `127.0.0.1:5432`, requiring
   SCRAM-SHA-256 on loopback. Admit no plaintext TCP route. Use matching
   server and client clocks. Test a wrong SAN, expired certificate,
   untrusted signer and TLS disabled separately after a successful probe.
   Each negative probe must exit 1 with no catalog changes. Restore the
   working configuration and confirm the positive probe between cases.
2. As `postgres`, create `foodpg02` and `foodpg02_decoy` with owner
   `postgres`. Revoke all database privileges from PUBLIC on both and on
   every other connectable database, including `postgres` and `template1`.
   Only do this in the disposable instances. Leave the decoy inaccessible.
   A separate control connection for each role must fail on the decoy.
3. Create the same three LOGIN NOINHERIT role names as DB-01 on this
   separate instance, with no memberships, administrative attributes or
   default grants. Grant CONNECT on `foodpg02` to the three and CREATE only
   to `foodpg01_owner`. In that database revoke all PUBLIC schema privileges
   on `public`. As `postgres`, create schema `foodpg02_guard` containing
   only `identity(marker text PRIMARY KEY)` with one independently generated
   random 64-character lowercase hexadecimal marker. Grant all three roles
   direct USAGE on that schema and direct SELECT on its table. Only the
   bootstrap owner issues grants. Reject extra grantees, PUBLIC privileges,
   delegation and column grants even if effective access looks unchanged.
   Do not put the marker
   table in the catalog backup.
4. In a fresh private client mount at `/run/foodpg02` (0700), provide
   `ca.crt`, `marker`, `owner`, `writer` and `reader` as regular 0600
   files owned by the client UID. Use the CA certificate, expected marker
   and three distinct disposable SCRAM passwords respectively. Passwords
   use 32–128 ASCII alphanumeric characters. One trailing LF is allowed.
   Provision from a trusted channel, keep these files unchanged, and allow
   no input from an inbox. Do not put credentials in shell history, process
   arguments, reports, archives or test parameters. Remove ambient `PG*`,
   `SSL_CERT_FILE`, `SSL_CERT_DIR` and `FOODPG01_TEST` from this process.
5. Use psycopg C with libpq 16 or newer. The profile pins a CA file,
   `sslmode=verify-full`, `gssencmode=disable`, required SCRAM and channel
   binding. It disables implicit client certificates and password lookup.
   Connection, statement, lock and transaction ceilings are 5, 15, 3 and
   60 seconds respectively. The CLI sets a 120-second process alarm.
   Treat a deadline as terminal even after a possible commit. Preserve the
   checkpoint and inspect the generation independently before recovery.
   Keep a supervisor timeout on unattended runs. NullPool releases each
   session before the next one. It does not cap simultaneous processes.
   See the [libpq connection options](https://www.postgresql.org/docs/18/libpq-connect.html).
   This fixture exercises explicit CA trust. A provider's actual edition,
   endpoint, available roles and system trust remain unknown. For an
   Advanced edition assessment verify the edition independently and
   `sslrootcert=system` support on libpq 16+ before a separate admission.
   Do not infer trust mode from a price or enable it here.

### Install and restore

Run the first two commands inside the original instance's client only.
Use the repository root and the locked virtual environment. Preserve the
installation output and original private receipt separately. Every command
must exit zero except explicit negative controls.

```bash
umask 077
python -m scripts.verify_food_catalog_postgres probe
python -m scripts.verify_food_catalog_postgres install
```

Install binds the original namespace, owner, relations, database and marker
to a receipt, then writes the frozen generation 1 once. Never regenerate
the receipt from an existing schema on this server. Check the exact three
catalog relations, their grants and the marker independently. Exercise a
schema name collision on a disposable copy. With no receipt present, the
collision must fail before DDL. For negative privilege tests, grant the
reader UPDATE on one column through PUBLIC, allow decoy CONNECT, or change
a role membership one case at a time on a controlled fixture. Require
failure on the next relevant check and restore privileges independently.
For OID replacement, ownership and same-count corruption tests, preserve
the old receipt. Check that verification fails and `current` is unchanged.

Before any synthetic delivery, export just generation 1 including schema,
owner, ACLs and data with the trusted bootstrap on the original server.
Use a private backup location and verify its checksum before restoring.
Run the second command only on the second clean instance. It must already
have its own guard marker, client mount and roles.

```bash
pg_dump -Fc --schema=foodpg01_catalog -f catalog.dump foodpg02
pg_restore --exit-on-error --single-transaction --dbname=foodpg02 catalog.dump
```

Pass only the reviewed install report's `fingerprint` and `structure`
values as private files `restore.sha256` and `structure.sha256` in the
second mount. Never copy a receipt or checkpoint between instances.
On the second instance run the following before the synthetic tests.

```bash
python -m scripts.verify_food_catalog_postgres probe
python -m scripts.verify_food_catalog_postgres restore
```

Restore accepts only the exact original control graph and matching schema
structure. It records the restored installation's own identities. An OID
can happen to be the same on two independent servers. The separate marker
provides an additional binding.

### Verify both installations

Run the following serially on **each** installation. Run the second
command in a clean process with networking disabled, no DB credentials,
and only a private copy of `snapshots/` under the private client mount.
Compare the week hash against the independently frozen CSV result, and
keep the native JUnit and original error logs private.

```bash
python -m scripts.verify_food_catalog_postgres verify
python -m scripts.verify_food_catalog_postgres offline
FOODPG02_TEST=1 python -m pytest -q -rs -m integration tests/edges/test_catalog_postgres_tls.py
```

Verify publishes the frozen control only. Offline reads one pinned copy
and compares the full seven-day menu and shopping list with a seed-19,
2,000 kcal CSV run. The serial integration test begins with generation 1.
It checks permissions, direct SQL values and links, contention, scheduler
deliveries and recovery. After eleven approved or trusted synthetic batches,
generation 12 has 2,800 visible entries and 10,157 links, including 1,272
portion edges. Two more versions exercise holds and repair. This run
mutates the disposable target. Use a fresh installation for another run.
Retain original failures, native identities, snapshot and backup sizes,
server and client resource measurements and recovery timings separately.
An omitted or skipped native case leaves that evidence unknown.

The client writes `checkpoint.json` while holding the writer transaction
lock, after complete staging and before COMMIT. Preserve the private
directory across restarts and share it among cooperating test writers.
Before checking the checkpoint, a cooperating reader takes a nonblocking
shared advisory lock in a separate transaction on the same direct session.
It starts the repeatable-read data snapshot only after acquisition. A busy
writer triggers bounded retry. Keep the database lease through reconciliation,
export and pointer replacement. Because the server may release that lease
before the client detects a disconnect, every publisher and checkpoint
writer must share one private local checkpoint directory with working
nonblocking `flock` semantics. A separate lock on the snapshot directory
keeps cooperative `current` readers and a second publisher out of a tentative
swap. Already pinned requests can keep reading their immutable version.

Keep one publisher. If transaction exit fails after a swap, the publisher
restores the previous pointer or its prior absence only while the candidate
inode and bytes still match. It syncs the directory after replacement and
recovery. If recovery itself fails, stop consumers, preserve the original
error and any private `*.previous` link, and verify the directory before
resuming. This recovery covers observed errors in a live process. It cannot
guarantee atomicity across a host crash, a killed process, independent filesystems
or uncooperative writers. A diagnostic read
can inspect a generation without granting publication. A checkpoint with
no matching complete generation blocks writes, publication and activation.
A lost acknowledgement requires an exact comparison on a fresh
connection. The timer additionally checks the latest approved bytes and
their replay against the previous graph. Retain the latest inbox and
approval files across restarts. If any check fails, stop the test worker,
keep the last verified pointer, preserve both sides and inspect with
read-only access. Do not delete a checkpoint to force a retry. If recovery
cannot establish the original state, recreate an isolated fixture from
the verified backup. No TLS uninstall command exists. Release only the
owning disposable resources after evidence retention.

## External operation held

The [food database ledger](../roadmap/BACKLOG_LEDGER.md) still requires
reviewed source rights and transformations, an admitted staging rehearsal
with independent test data, verified rollback and an agreed transition plan.
Obtain a fresh OPS-03 report on purpose, consumers, TLS, backups,
recoverability, resources and the approved work window. An unknown field
keeps the operation on hold. Keep staging on its own PostgreSQL instance.
Independently verify the designated direct connection and remaining connection
capacity under peak load. Reserve space for the next batch, indexes, temporary
storage and recovery below the automatic disk growth threshold. Leave any
existing pool unused and unchanged by default. Never rely on session locks
through a transaction pool. Keep the catalog transaction and its
`pg_try_advisory_xact_lock` on the same verified connection.
Real loading, deployment, app switching and a tariff change are separate
decisions. No credentials, customer data or raw recipe text belong in
shared evidence.
