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

For the native run use only the dedicated, disposable, socket-only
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
## DB-02D isolated cross-source rehearsal

### Private identification

Use one approved export revision inside a dedicated private Linux directory
(mode 0700). Keep all raw inputs, detailed results and archive locations out
of source control, public storage, CI and logs. The operator supplies the
expected SHA-256 of `SHA256SUMS` independently. A digest computed from the
incoming package alone cannot authorize its use. This is an offline audit.
No table edits, network calls, database imports or publication are permitted.

The export is UTF-8. `edition.txt` starts with an ISO UTC timestamp, optionally
prefixed by `UTC `. GNU-format `SHA256SUMS` covers that file and every
`sI-NNNNNN.jsonl` chunk, with one-based first row number, contiguous per
sheet. Each line is a JSON array of unformatted cells. Include the header
exactly once and preserve empty rows and internal gaps. Trailing empty
cells may be omitted. The positional contract is fixed.

| Sheet selector | Width | Fields used |
| --- | ---: | --- |
| `--recipes s0` | 1 | A original recipe ID |
| `--sml s1` | 20 | A recipe, B size, T semicolon-separated external ID = edible grams |
| `--variants s2` | 4 | A recipe, B size, D original composition ID |
| `--profiles s3` | 4 | A external ID, B description, C dataset, D publication date |
| `--portions s4` | 21 | A composition, C recipe, D version, E variant, F size, K yield |
| `--components s5` | 28 | A composition, B component, E inclusion, H unit, K edible grams, N source, O profile, P revision, R origin, U basis, V conversion, X–AA salt evidence, AB proposed ID |

Use exact IDs with original case. Accept dot or comma decimals. K already
contains edible mass for the occurrence. Never multiply by count. Compare
DISH and SML multisets with repetitions preserved. New candidates keep
temporary keys and provenance. Unmeasured yield stays unknown.
A profile's publication date cannot establish the release of its dataset.

```bash
umask 077
python -m scripts.verify_food_catalog_identity --input-dir "$PRIVATE" --manifest-sha256 "$PIN" --output-dir report
```

The output name must be a new direct child. The process writes private
JSONL for profiles, occurrences, proposed additions, portions, exceptions,
decisions and exclusions. `summary.json` binds inputs and output digests.
Keep the summary digest separately for the next run. Pass
`--previous report --previous-sha256 "$PREVIOUS_PIN" --output-dir next`
on the next authorized audit. Each run revalidates the full export and
reports changed dependency digests. Only changed or new open questions
are emitted. Use `--complete-replacement` only for separately confirmed
deletions in a complete export. An interrupted audit can be restarted
against the same verified inputs. No incomplete output becomes the named
report. No messages are sent.

For registered provider files only, optionally supply one or more
`--source-pair CURRENT CURRENT_SHA256 INCOMING INCOMING_SHA256` sets.
Use independently pinned local manifest filenames under the private root.
The repository's catalog and onboarding policies govern each dry run.
The private sheets are a separate unregistered analysis source. Passing
a file preflight does not authorize store or serve operations.

The optional independent inputs are `--fooddb`, `--fooddb-sha256`,
`--bindings` and `--bindings-sha256`, supplied together. Both filenames are
direct children of the private directory. Their strict JSON schemas are
`FoodDB` and `Bindings` in `core/food_sources/catalog_identity.py`.
The food owner approves `food_id`, which is the case-sensitive string used
by `Ingredient.food_id`, SQLite `foods.id` and `FoodItem.food_id`.
`FoodItem.id` is the integer database key. An external number, matching
name, cache entry or proposed ID supplies no approval. Each witness binds
an exact occurrence token to a checked binding version, complete profile
identity and reviewed variant. Use explicit `unknown`, `n/a` and `absent`
where applicable. An unknown required attribute keeps the choice on hold.
The independent `DishReview` names the recipe, composition, size,
version, variant and evidence digest for this occurrence. A change to D
or E of the DISH portion invalidates its witnesses. Missing DISH metadata
keeps that existing portion on hold. An SML-only candidate still requires
a separate review. The title in column C of the variant table and the
SML completeness indicator supply no version. Unknown, absent and n/a
are invalid DISH versions and variants. Both SML and DISH enforce the
4,096 component ceiling before constructing oversized candidate lists.
An occurrence token covers the entire composition's sorted membership
and multiplicities. Shortening both sources or replacing temporary
components with original DISH entries requires new confirmations.

Each approved binding carries a positive integer `version`. Increment it
on change, including revocation and repair. Independent attestations pin
`checked_binding` and `checked_evidence` for that binding. The prior
summary retains per-profile version and content history. A new registry
edition alone leaves unrelated approvals and questions unchanged. Obtain
new attestations for affected components. The revised witness format
does not accept the old global `checked_registry` field.

Non-gram units require independent `conversion` evidence naming the
original unit, the column V reference, the exact positive `edible_g`
already supplied and its evidence digest. Column K of the portion must
contain a positive decimal yield in grams before the yield gap closes.

Revocation and changed evidence require rechecking affected portions.
Questions include local conversion and yield gaps plus iodine coverage
by profile and revision. Salt data cannot establish full iodine coverage.
Only separate reviewed `iodine_evidence` closes that gap. Permission to
publish remains separate from the queue of ingredient questions.

Exit 0 means identity resolved for every included occurrence. Exit 2 means
a completed audit with holds. Exit 1 means rejection. Publication stays
held in all three cases. An absent independent registry supplies zero
approved matches. Treat source preflight, operational permission, nutrient
completeness and capacity as separate evidence. Audit ceilings are 512 MiB
per sheet file, one million rows per sheet, one MiB per row, 30 minutes
and 2 GiB client memory. Allow at most 4,096 included components per
composition, 16 MiB per input metadata file and 64 MiB per approval
file. Monitor process limits externally as well.

Both publication and `--previous` accept a complete `summary.json` of
at most 128 MiB. Allow at most 500,000 distinct profile references across
active and retired bindings. Each canonical history record fits within
150 bytes including its separator, two SHA-256 values and a positive
version of up to ten digits. A retired record keeps the version and an
empty digest. All other fields together have a 48 MiB budget measured
as compact, sorted UTF-8 JSON without `binding_history`, including the
trailing newline. The output is streamed into the private work directory
and its actual size checked before rename.

An oversized predecessor or combined history rejects the audit before
publication. Keep the previous report and digest intact. Do not remove
retired references, reset the history or omit the predecessor to fit a
limit. An increase requires a reviewed capacity change.

### Disposable PostgreSQL 18 fixture

Use a fresh socket-only instance for v2 with the DB-01 database and roles
above, no v1 schema, and a readable `public.sentinel(value)` containing only
17. Retain the same installation, isolation and recovery checks. Give no
role access to application data. Do not run under xdist or on shared CI.

Before every installation and restore, the independent `postgres` role
creates `public.db02d_identity(marker text primary key)` with one distinct
random 64-character lowercase hexadecimal marker for that instance.
Grant only SELECT to the three rehearsal roles. Do not grant PUBLIC or
column privileges. Supply the matching `FOODPG02D_MARKER` independently
in the verification process environment. Exclude the marker table from
the dump and never reuse a marker. Each session requires
`session_replication_role = origin`. Installation receipts bind the
instance marker, including during removal. A source receipt cannot
authorize removing a restored installation even if its OIDs match.

The fixture controller provides an independently trusted manifest digest
for `isolated.synthetic.v2`. The release accepts only `fixture_profiles`
and `fixture_recipes`. Ingestion and offline verification require the
canonical nutrient unit and a method exactly for measured values.
One explicit release includes entries in profile,
composition, portion order, sorted by original ID within each type.
The transport manifest pins chunk hashes, source hashes, registry,
generation, content fingerprint and predecessor. Chunk boundaries do
not enter the graph fingerprint. Limits are 256 rows and 1 MiB per
part, 120,000 records, 600,000 links and 1 GiB total canonical JSONL.

The writer stages the final graph once in private relations. Before
each COPY, compare the actual next edge count plus stored per-part counts
against both the declared total and 600,000 hard limit. Repeat an
identical part to reconcile progress. A gap, changed delivery or stale
predecessor fails. Freeze waits for outstanding writes, verifies part
membership and prevents later appends. Before inserting a receipt the
controller rereads ordered records and typed links on a new connection.
A short transaction rechecks the predecessor under a database advisory
lock. Reader grants cover only receipts and their committed views.
After a lost acknowledgement, call `Release.read()` on a fresh connection
before deciding whether to resume. An invalid frozen graph requires
quarantine and recovery on another isolated installation.

`export_snapshot` writes a private immutable content-addressed file.
`inspect_snapshot` takes an explicit expected manifest and rechecks the
entire file without PostgreSQL. Keep the prior pin on any error. No code
activates the copy, writes `current`, projects v2 into PRO or changes
the existing scheduler.

### Capacity and recovery

Before launch, reserve 2 CPUs, 2 GiB client memory, 4 GiB server memory,
8 connections, 16 GiB working storage including indexes, backup, temporary
files and WAL, and 30 minutes per scale. Check headroom and enforce
external resource monitoring throughout. Stop before exhaustion and retain
actual progress. A crash or timeout cannot demonstrate safe rejection.

The capacity test pins four separately approved DB02D-G2 manifest
digests by scale and part size in `tests/edges/test_catalog_capacity.py`.
A mismatch fails before installation or restored-schema access. Never
refresh a pin from the incoming generator output.

Run the native integrity suite first in its own isolated instance.

```bash
FOODPG01_TEST=1 python -m pytest -q -s -m integration tests/edges/test_catalog_release.py
```

Run the following on new fixtures in order with the named selection.
Use `scale_1x`, `scale_5x`, `stress_10x`, then `scale_5x` with
`FOODPG02D_HALF=1` for 128-row chunks. Preserve that setting for its
matching restore. Keep each instance isolated from every previous one.

```bash
FOODPG01_TEST=1 FOODPG02D_RETAIN=1 python -m pytest -q -s -m integration tests/edges/test_catalog_capacity.py -k "$SELECTION"
```

| DB02D-G2 seed 19 | Records | Ingredient links | All links | Edible grams | Unrounded control |
| --- | ---: | ---: | ---: | ---: | ---: |
| ×1 | 9894 | 43179 | 47979 | 1859800.35 | 57126.828465 |
| ×5 | 49470 | 215895 | 239895 | 9314081.85 | 287317.952745 |
| ×10 | 98940 | 431790 | 479790 | 18663073.95 | 578618.429790 |

Use a complete custom-format `pg_dump --schema=foodpg02d`, verify its
contents, then `pg_restore --exit-on-error` into a second clean fixture
with the same roles. Preserve ownership and grants. Verify restored
objects independently and repeat the matching selection in verification
mode. The owner deparses the checked-in schema in a separate savepoint on
install and restore. It rolls back the reference schema before admitting
the target. A name collision fails the check. Each session rechecks
relation identities, constraints, view definitions, role and column
grants, and the enabled append guards. Restore verification reads the
published generation without staging or committing catalog content.

```bash
FOODPG01_TEST=1 FOODPG02D_RESTORED=1 python -m pytest -q -s -m integration tests/edges/test_catalog_capacity.py -k "$SELECTION"
```

Compare counts, manifest and content fingerprint across each restore.
Compare both ×5 content fingerprints and controls across different part
sizes. Record stage timings, p95, throughput, client peak RSS, server
metrics and disk usage alongside the source revision and exit codes.
Verify retained evidence before releasing the exact disposable instances.
An isolated pass supplies no staging, production or managed capacity claim.
