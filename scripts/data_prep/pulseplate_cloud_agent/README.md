# PulsePlate cloud food-data pilot

This standalone Google Apps Script project accepts an existing Drive CSV and a
question. It produces advisory findings, a PDF, a chart and a separate draft for
human review. It does not write to the shared sheet or product database. Dot may
prepare the CSV and question; the authorized owner starts the job.

## Current verification boundary

The implementation has been exercised only with synthetic service doubles. Real
Google owner identity and consent, the actual API project and model access,
current balances, provider spend-control behavior, Drive publication and human
acceptance remain unobserved. No deployment or paid run is implied by these files.
The feature is disabled unless `PP_ENABLED` is explicitly set to `true`.

The owner permits **all already-existing API credits**, including the separately
observed credit, with no new purchases or auto-recharge. Account 1 comes first.
Account 2 is eligible for a new job after the owner explicitly confirms the full
account-1 API-credit balance is zero or negative as a time-limited manual observation, or
after the application receives an exact `credit_balance_exhausted` response for
account-1 create without input. Each observation is bound to its account,
organization, project and key. Generic 429, timeout, 401, a partial or unknown
balance, and a positive but insufficient balance do not establish exhaustion.
An owner-confirmed negative account-1 balance is displayed as debt, not available
credit; a separately verified account 2 may be used for a new task without paying
that debt. A negative account-2 balance cannot fund a run.
The app blocks an exact bound replay of an uncertain or partially accepted task
on the other account, including under a different request ID. The protected,
versioned replay identity uses the exact captured CSV bytes, declared UTF-8 and
delimiter, and exact question; file ID, Drive version, actor, account and context
are provenance rather than permission to repeat it. This detects byte-identical
inputs only, not paraphrases or alternative encodings. Do not repeat known
uncertain work by rephrasing it. On `WORK_UNRESOLVED`, the current browser tab
holds the start control, including after reload when session storage is available.
The response does not identify the blocking job: enter a previously known ID to
inspect it, or explicitly choose to prepare a different task. This tab-level
control does not determine semantic equivalence and cannot prevent a repeat in
other tabs or clients; the server's exact replay guard remains separate. A prior
unresolved legacy job without this identity blocks new admission because its original question
cannot be reconstructed. A saved job counts as finished only with a bound root
turn, three complete output receipts and matching readback; the same work is
never automatically repeated on another account.

The owner manually observes the balance and disabled auto-recharge on the provider
dashboard. The app records a **MANUAL_AS_OF** observation for five minutes, bound
to the verified Google owner, configured account IDs and a server-computed key
fingerprint. It is a trusted owner's assertion about what was seen, not automatic
billing verification or proof of key/project affiliation. Other consumers may
spend concurrently. OpenAI warns that prepaid cutoff can be delayed and the
balance can become negative; no application-side rate or request quota prevents
that: <https://help.openai.com/en/articles/8264644-what-is-prepaid-billing>.
Auto-recharge being off alone does not prove prepaid-only billing. The owner must
also confirm a suitable prepaid arrangement without postpaid billing, or launch
stays blocked. See <https://help.openai.com/en/articles/8264644-setting-up-and-managing-prepaid-api-billing>.

Each create request requires a positive configured `spend_control.limit` in USD
cents no larger than the observed balance. The application retains the returned
session ID and sends no question if the returned limit is absent or mismatched.
The SDK reference describes the limit as optional and consumption as best-effort;
the general HTTP reference currently omits the field. Its real HTTP support and
coverage of sandbox, search and other charges are unknown. It is not an absolute
or account-wide financial cap. There is no fallback to an unlimited session.

Under one script lock, each organization starts with an opening credit envelope
and a cumulative effective commitment: the reserved limit for an unreconciled
session, or the owner-attested upper bound on all its final charges for a reconciled
session. A new admission must fit both
the remaining opening envelope and the latest owner-observed balance after
subtracting session limits whose accounting has not been specifically reconciled.
The second check includes all new reservations since that observation. A later
balance observation never increases or resets the opening envelope. Key or
project changes cannot reset the organization's shared pool. The bounded aggregate
is checked against separately stored jobs; malformed, missing or partial state
blocks admission. These checks are conservative in-script accounting, not a
guarantee of charges, cutoff timing, or other consumers' activity.

An authorized owner may record a **MANUAL_AS_OF** reconciliation only for a
specific known terminal session. Before doing so, the owner must independently
find evidence that its hosted compute actually stopped and its final charge is
already included in the current full-balance observation, with both facts true
no later than that balance observation. The server records the local terminal
transition against the job and session and requires a new owner balance
observation strictly after that transition; equal or older timestamps, a
missing marker and clock ambiguity block reconciliation. The marker establishes
only when the application observed its own terminal state. Legacy receipts or
jobs without that bound marker remain held or block admission until an explicitly
reviewed recovery establishes their state; re-entering the balance does not
migrate them. A local terminal
status, a requested asynchronous session DELETE, a usage estimate or re-entering
a balance does not provide that evidence. The owner supplies a nonsecret record
identifier and a verified upper bound on the complete charges, and confirms the
evidence for that session. The server rounds a decimal upper bound upward to
whole cents and retains the supplied decimal in the protected receipt. For
example, USD 0.051 becomes a six-cent commitment. The documented `consumed`
value is best-effort and rounded down to whole cents; it does not establish an
upper bound on all session costs by itself. If completeness, precision or an
upper bound cannot be established, do not reconcile and keep the reservation.
The record is
bound to the owner, session, organization, project and balance observation; only
a hash of its identifier is stored. If the provider cannot supply sufficient
session-specific closure and accounting evidence, reconciliation is unavailable
and the full reservation remains held. This is an owner statement, not an
automatic or independently verified provider result. UNKNOWN, running and partial
publication jobs cannot be reconciled by this flow. If a historical RUNNING or
UNKNOWN job belongs to a former Google principal, its original principal and
reservation remain intact; the current owner cannot access its ordinary status or
result. Reconciliation has no supported path until the required terminal state
exists. Keep affected actions on hold and use a separately review-approved
recovery; do not reassign the job or release its reservation to proceed. No actual
historical job or deployed cutover is established by the offline tests. The
attested upper bound replaces the original session cap in the envelope and is not subtracted again
from a later balance confirmed to include it. A charge may exceed its cap; it
is retained at the attested amount and blocks new admissions if it exhausts the
envelope. Receipt and ledger updates use a pending write: an interrupted update
stops admissions and is not displayed as a completed reconciliation.

A separately confirmed new grant can start a new envelope only when its distinct,
nonsecret source identifier, amount, issuance time and organization are
attested by the owner as already granted after the previous cycle began, without
a purchase. Its amount cannot exceed the current as-of balance. The app retains
a hashed grant identifier to reject reuse, and carries all unreconciled session
limits into the new envelope. A balance refresh alone cannot start a cycle.
Actual grant provenance still needs independent human inspection; the software
does not retrieve the grant document or prove that it is authentic. If evidence
is unavailable, the cycle remains blocked. For new reservations the private job is saved before accounting or any
create attempt. It records the exact original exposure and quota/rate states
and their intended successors. If a write is interrupted, enter the same job ID
and check its status. Under the script lock the app can finish this one original
reservation, stop the never-dispatched job and retain its full reserve. The
normal owner's no-session reconciliation requires separate evidence and a later
balance before changing that amount. The journal retains room for its terminal record and both original
aggregate writes. A capacity refusal is definitive only after storing the
same-owner, same-request rejection fence. If that fence cannot be persisted,
keep the original ID and inspect status before any further launch. No-session
settlement asks the owner to attest independent evidence of an absent session
and zero charges against the later balance. Only a known session uses the
session-closure and charge-completeness attestations. A durable create intent can already have
crossed the dispatch boundary and follows the existing uncertain-session path.
An older isolated pending marker without a job cannot prove the original facts.
The owner sees a legacy-proof diagnostic; the marker and exposure stay held.
Do not clear historical reservations, interrupted settlements or cycle records by hand.

When a known session remains paused at its budget, refresh its status and choose
the explicit local-stop action if further local processing is unwanted. The app
checks the exact paused session again. This action does not raise a limit,
resume, delete or remotely terminate the session or release any credit. Only
separate owner-confirmed evidence of provider cessation, final costs and a
later matching balance can settle the hold through normal reconciliation.

Admission serializes the existing-ID check, bounded source/context/account
validation, fixed read probes and reservation under a real script lock. No
session create is attempted before the durable reservation.
Disabled and malformed new requests create no job records and consume no quota.
Up to 32 rejected IDs are fenced for ten minutes in one bounded property so a
concurrent request already waiting for the lock cannot turn that rejection into
a submission; capacity or persistence uncertainty fails closed. The fence is a
bounded duplicate-request protection, not a claim about arbitrarily delayed future
network requests. A known submitted or uncertain ID always returns its stored
state, not a fresh `NOT_SENT` result.
Google documents 9 KB per property and 500 KB per store; storage exhaustion is
fail-closed and may occur before the 1000-job census bound:
<https://developers.google.com/apps-script/guides/services/quotas>.

## Private setup

Keep the standalone script project, its properties, credentials and job receipts
outside the existing restricted sports folder. The manifest selects
`USER_ACCESSING` and a signed-in audience; every exposed handler checks the
active Google user and scopes. Set the following private Script Properties in a
project controlled by the owner:

- `PP_ALLOWED_USERS`: JSON array containing exactly one owner-confirmed Google
  email address. `PP_OWNER_EMAIL` must contain the same address, compared without
  case sensitivity. Use ASCII addresses without whitespace, with alphanumeric
  local-part groups separated by `.`, `_`, `%`, `+`, or `-`, and a dot-separated
  domain; an old two-user list is rejected. Independently verify that both values
  name the actual owner before live use: matching properties alone do not prove identity.
- `PP_ACCOUNT1_ORG`, `PP_ACCOUNT1_PROJECT` and the existing `PP_ACCOUNT1_KEY`.
  Configure the corresponding `PP_ACCOUNT2_*` values separately before its use.
  Provision existing keys through an owner-controlled secure flow; do not commit,
  display, log, or give them to the model.
- `PP_MONTHLY_REQUEST_LIMIT`: positive integer; `PP_SESSION_LIMIT_CENTS`: positive
  integer cents for a single session. These limits do not establish a monetary cap.
- `PP_PRIVATE_BINDINGS` contains lowercase named `owner` and `writer` emails,
  the four distinct Drive IDs `folder`, `pilot`, `oracleDoc`, `sportsSheet`,
  and `sources` with the six approved Space IDs under `nutrition`, `productGoals`,
  `projectAssistant`, `foodDatabase`, `literature` and `menuCalculations`.
  Populate these from the owner's independently confirmed private inventory.
  The owner who uses Dot is the same Google principal. The private properties
  and their editors are the trust boundary. Admission binds a digest of these
  fields to the job. The native Drive folder must have limited access, exactly
  the named owner and writer for content, and no other content reader. Inherited
  metadata-only readers can see the folder name while its contents stay restricted.
  No handler writes permissions on folders, source files or receipts.
- `PP_CONTEXT_PACK`: the private versioned metadata snapshot described below.
- `PP_ENABLED`: `true` only when the owner intends to allow launches.

The owner opens **Подтверждение условий API владельцем**, displays the configured
organization and project, checks the corresponding dashboard, then records the
observed balance and confirms auto-recharge is off. The server derives the actual
Google principal, timestamp, expiry and key binding; it does not accept a caller's
email or timestamp. Repeat after expiry or a key, organization or project change.
Only the configured Google owner may launch or attest observations. The two
OpenAI API accounts are separate from this single Google identity.

Script Properties are shared by the web app, and project editors may have access
to its code or secrets. A standalone project alone does not prove key containment.
The actual owner identity, chosen deployment mode, project editors, file and
folder access and all consent scopes require independent verification.

The manifest requests `userinfo.email` for caller identity, `drive` to read an
existing selected CSV and create/read back outputs, and `script.external_request`
for the fixed OpenAI endpoints and USDA FoodData Central API. Google's `drive` scope is broad; the fixed output
folder limits this code's destination, not the permission Google grants. A
`drive.file` scope does not establish access to an arbitrary existing CSV in the
current ID-entry flow. Real owner consent remains unverified.

## Context and data

A CSV in the Mac's Google Drive folder is accessible to this agent only after it
has synchronized to the owner's online Drive. The agent does not automatically
read unsynchronized files on the Mac.

`PP_CONTEXT_PACK` is private JSON containing a version, six exact Space source
IDs with observed sequence and SHA-256, and `oracleDoc` with its exact Google Doc
ID, observed Drive `version` and `modifiedTime`. The owner can view the Doc's
current metadata using the page button; missing metadata remains unknown. The
application rechecks both Doc fields before launch and again before publication.
A manual observation binds the exact submitted curated text and all reference
metadata, names a confirmed user,
and has an explicit UTC check time and expiry at most 30 minutes later. Recheck
and refresh it if a source changes or the observation expires. The current Space
reader is unavailable, so the UI identifies this as a manual as-of observation;
it does not automatically detect later changes. Manual source evidence is a
trusted editor's assertion, not proof of a human act or continuous freshness.
To reproduce each Space observation, use the authorized Pages `read_page` full
view for the displayed ID. Require the actual `content.through_sequence` and
complete `content.markdown`; hash the exact UTF-8 Markdown bytes without newline
normalization and compare with the displayed sequence and digest. If either
field is absent, truncated or inaccessible, freshness is UNKNOWN and the owner
must not confirm it. Separately compare the displayed curated text with the
reviewed references. A source change requires refreshing the metadata and
reviewing and confirming the exact curated text again. Do not put full Space
pages, books, personal data or private receipts in the
repository, model context or restricted output folder.

The curated model context contains only planning-first wellness, menu/recipe and
sport constraints, the roles and limitations of USDA, Canadian Nutrient File and
Open Food Facts, the restaurant manual-evidence restriction and proposed,
unexecuted O03/O04/O08/O09 oracles. It does not inherit Space access or give the
model authority to approve a result.

The default selectable input is the existing USDA pilot export; another CSV ID may
be entered manually. The current pilot requires the 14 observed Russian headers in
`Csv.gs`, not arbitrary CSV schemas. Select comma or semicolon delimiter. UTF-8
BOM, quoted fields/newlines and decimal commas are supported. Malformed quoting,
duplicate headers or identities, non-finite/negative numbers, unknown columns,
and unreadable or changed input fail visibly. Blank nutrients remain unknown;
numeric zero remains zero. Nutrient values accept at most 64 decimal digits;
unsupported precision is rejected rather than rounded. Normalized decimal
strings are compared and exported exactly. The captured source's `Проверено` value is preserved
and escaped for safe CSV display, but is **not** independent verification. The
app counts actual blank source flags separately from `source_verification=unknown`
and `human_review=pending`.

## Session and outputs

The API creates a non-streaming hosted session without initial input, with only
the random nonsecret job ID in session metadata, then sends
one message using a per-request idempotency key only after validating the returned
session configuration and limit. Session creation itself may incur cost and proves
neither a completed turn nor scientific validity. Sandbox network is explicitly
disabled and the private agent has an empty tool list. The original question
and a normalized CSV with numeric values, blank indicators and surrogate row
handles go to the verified idle session. Original row text, Drive and Space
locators, and raw source content stay outside the model input. The owner types
the question and should include only content intended for the private model.

Separately, the owner may select a public food topic in the form. The default
performs no public lookup. Apps Script sends only the selected literal from the
seven published choices to the USDA Foundation Foods search endpoint, then gets
the exact numeric record returned by USDA. Each report can cite one observed
record with its UTC observation time. The link opens the corresponding FDC
record; a human must check whether it supports a particular CSV row. A directory
suggested by the model has a separate label. A failed or empty public lookup
is shown as unavailable, and cannot invent a visited record. The USDA requests
use the public `DEMO_KEY` for pilot use (30 calls/hour and 50 calls/day per IP)
and carry no OpenAI or Google authorization. [USDA API Guide](https://fdc.nal.usda.gov/api-guide/).

 Input, sources and model output are untrusted; prompt
rules do not prove universal resistance to injection. The model receives neither
Google credentials nor a Drive write tool. Review Agents API privacy and retention
before use: <https://developers.openai.com/api/docs/guides/agents-api/overview>.

Before create, after input, context, billing and request-guard checks, the server
performs fixed GETs for a bounded session list filtered by the random job ID and
for the exact configured model, using the same organization, project and key.
Failures block create. These reads show endpoint and model visibility only, not
create permission or successful execution; their actual pricing is unknown. An
empty filtered list is not proof that a previous create failed because indexing
can lag: <https://developers.openai.com/api/reference/resources/beta/subresources/agents/subresources/sessions/methods/list>,
<https://developers.openai.com/api/reference/resources/models/methods/retrieve>.

A result requires a completed root turn and unique draft and proposal artifacts
for the exact session, turn and paths. The model may propose only a closed typed
operation: blank source-recorded verification, missing nutrients (all or one of
the six fields), minimum, maximum, top 1–20 for one field, or unsupported. It
may also select from three fixed source IDs. The operation is the model's
unconfirmed interpretation of the actual question; it is not evidence that the
question was understood correctly. Unsupported, ambiguous, malformed or free-text
proposals produce an explicitly partial report requiring human review, not a
default answer to another question. Proposed reference IDs do not prove a
source-value match. No model
prose, PDF or PNG is published. The server generates a report from fixed language
and the captured CSV using HtmlService, a chart using Charts, and a formula-neutralized
CSV draft from the captured input. The report lists product ID and name, the exact
source-recorded verification mark, FDC ID, original source field and data-release
value, preparation state and 100 g basis, and missing numeric nutrient fields. A
blank data-release value is shown as unknown. For the blank-verification operation,
blank marks appear first and the chart compares filled and blank marks, without
treating filled as verified. Missing-nutrient operations show matching rows;
minimum, maximum and top operations exclude and count unknown values while keeping
zero. Equal extremes and all ties at the top boundary are included, with ID order
breaking display-order ties. Values in different preparation states are merely
observed as recorded, not declared equivalent or recommended. Chart numbers use
floating-point display and are labeled approximate; the table carries the exact
decimal values and units. All interpretations and answers remain partial pending
human review. Values and labels from the CSV are displayed as attributed data and
escaped. Only the canonical FDC food-details URL whose numeric ID matches its
row is rendered as a link; other source strings remain text, and no link implies
availability or a source-value match.

The report includes at most 100 complete rows and at most 65,536 UTF-8 bytes of
HTML. If a row cannot fit, it is omitted rather than silently truncated; the
report and page show total, included and omitted counts, including counts for
blank verification marks. The separately linked draft CSV retains all captured
rows, with formula-leading text neutralized. The actual Google conversion services and their
outputs have not been observed in live use. Code checks bounded PDF structure,
PNG chunks and CRCs, MIME and size, but does not claim to implement full PDF or
PNG decoders. A PDF with a missing valid cross-reference or a PNG with invalid
compressed data can pass these bounded checks. The output state is `OUTPUTS_SAVED`
and PDF/PNG `formatValidity` remains `UNKNOWN`, including for blobs supplied by
Google. Rejection of every malformed PDF or PNG has not been established:
<https://developers.google.com/apps-script/reference/html/html-output>,
<https://developers.google.com/apps-script/reference/charts/charts>.
Files are written only to the existing sports
folder and read back; private receipts bind observed IDs and hashes. Physical filenames have the job ID as a prefix. Named editors may later modify files. Recheck the
reviewed bytes and current sheet before any separately authorized transfer.

Every saved-output status or result lookup re-reads the three IDs, parent, MIME
and hashes; a mismatch is `CHANGED` and an inaccessible file is `UNKNOWN`.
An authenticated owner may report opening the PDF and PNG only after the app
rechecks those same bytes. The recorded `OWNER_REPORTED_OPENED_AS_OF` statement
binds the owner, job, file IDs, a server-derived digest and a 30-minute expiry.
It is a human statement, not a machine decode, proof that a person saw particular
bytes, security review, source verification or a promise against later edits.
If bytes or parents change, the current statement is not presented as matching.
This observation never changes the job's saved state or financial settlement.

The app retains and displays a known session ID before checking the returned
configuration. A stopped job records the local reason. A failed turn may already have consumed
credit. Following an exact creation rejection without a session, reconciliation
requires an independent owner observation of no hosted session or charge,
zero final cost, and a balance observation later than the recorded rejection. Saved-output sessions are not deleted automatically;
after preserving and reviewing artifacts, the owner can inspect or deliberately
delete the session using the documented lifecycle. A `409` or uncertain deletion
is not proof of cleanup: <https://developers.openai.com/api/docs/guides/agents-api/sessions/manage>.

Pre-publication collection uses a server-time lease and fenced token. A later
collector may replace an expired claim only before any publication marker; once a
file creation may have started, the state remains unknown or partial and is not
automatically retried. Expired manual context, unavailable source access and
conversion failures can be retried against the same session after their conditions
are restored; changed input or context requires human review. An event intent is
persisted before message submission and is never automatically re-sent.

The page stores a nonsecret job ID, a previously viewed ID and an unresolved-work
hold marker in per-tab session storage and permits manual ID recovery. A known
session may be observed again; an uncertain create or message is never automatically
submitted again. For a rejected, unsubmitted request,
correctable input errors can be fixed before a new attempt. `WORK_UNRESOLVED`
requires investigating the earlier work and must not be repeated by rephrasing.
A browser exception or `JOB_NOT_FOUND`
after a possible submission does not prove non-submission. Set `PP_ENABLED` to
false to disable new launches; existing files and permissions remain unchanged.
The owner may use the job ID as the session metadata filter during investigation;
session listing can lag, so an empty list is not proof that creation failed and
does not permit a retry. See <https://developers.openai.com/api/reference/resources/beta/subresources/agents/subresources/sessions/methods/list>.

## Offline checks

`tests/test_pulseplate_cloud_agent.py` executes the actual `.gs` functions in a
Node harness with synthetic service doubles. Every environment collecting
the module (local hooks, bare pytest, hosted matrix and Linux containers)
requires the repo-supported Node.js runtime on PATH to execute the Apps Script.
The ordinary Python profiles already include pinned Pillow. Its independent PDF
parser follows the cross-reference table, catalog and page tree, then decodes
the single fixture page's content stream. A malformed trailer must produce the
specific PDF parse error. The PNG controls independently check chunk CRCs and
decompression. These tests use synthetic services and make no live API calls.
Focused mocks do not establish real identity, billing correctness, API access,
source verification, scientific validity, hosted artifacts or human acceptance.
