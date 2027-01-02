# API Canonical Map

**Status:** Canonical operator map (docs sync baseline, 2026-03-08)

## Source of truth

Use these sources in order:

1. Backend OpenAPI generated from `app.main.app` for routes currently exposed in schema
2. `docs/contracts/PRODUCT_TIER_MAP.md` for tier and namespace semantics
3. `docs/contracts/OPENAPI_PATHS_AUDIT.md` for historical audit evidence
4. `docs/contracts/PAYMENTS_RU_BY_IOS_BASELINE.md:27`, `app/routers/billing.py:346`, and `app/routers/billing.py:106` for the additive Apple verify seam `/api/v1/billing/apple/verify-receipt`
5. `docs/roadmap/BACKLOG_LEDGER.md` for planned or deferred target-state work

Billing evidence note:
- `docs/contracts/PAYMENTS_RU_BY_IOS_BASELINE.md` is the contract lock for B1 baseline. Apple verify seam: `app/routers/billing.py`, `app/routers/billing.py:106`. RU/BY manual rails: `app/routers/pro_payments.py`. Webhook signature contract: `app/services/payments_activation.validate_webhook_signature`. B1 scope closed; B2 (Apple verify full activation) deferred.

## Rules

1. Repo-wide canonical namespaces are `/api/v1/bmi/*` (FREE), `/api/v1/pro/*` (PRO), and `/api/v1/vip/*` (VIP); `/api/v1/insight` and the additive Apple verify seam `/api/v1/billing/apple/verify-receipt` are canonical exceptions outside the tier namespace families (evidence: `docs/contracts/PAYMENTS_RU_BY_IOS_BASELINE.md:27`, `app/routers/billing.py:346`, `app/routers/billing.py:106`, `docs/roadmap/BACKLOG_LEDGER.md:61`).
2. `/api/v1/premium/*` is a compatibility surface only. It is not a separate product tier and must delegate to canonical paths when a canonical replacement exists.
3. Planned routes must stay marked as planned or additive until runtime rollout and OpenAPI exposure are real.
4. README may summarize capability areas, but this file is the operator-facing route map.
5. Web and iOS remain thin adapters and must not invent alternative route semantics.
6. FitChef umbrella foundation work must preserve the live `/api/v1/insight/fitchef*` canon until a dedicated additive contract PR promotes future structured-coach paths.

## Native account operations

The following exact operations are tier-independent exceptions. Their OpenAPI
visibility is stable while account login and self-read are disabled by default.
See `app/routers/account.py:48` and the
[principal contract](../security/AUTHENTICATED_PRINCIPAL_MAPPING.md).

| Method and path | Input | Result |
| --- | --- | --- |
| POST `/api/v1/auth/apple/start` | No credential | Single-use state, nonce and expiry |
| POST `/api/v1/auth/apple/exchange` | State, code and identity token | Independent opaque Bearer session and expiry |
| GET `/api/v1/account/me` | AccountBearer | Own opaque account reference and active status |
| POST `/api/v1/auth/logout` | AccountBearer | 204, revoke only this token, also while login is off |
| GET `/api/v1/account/profile` | AccountBearer | Empty or confirmed profile, current revision and write availability |
| POST `/api/v1/account/profile/preview` | AccountBearer, base revision and changes | Validated proposal for five minutes, with no change to confirmed data |
| POST `/api/v1/account/profile/confirm` | AccountBearer, preview reference and operation ID | Accepted revision and current state, including on exact retry |
| POST `/api/v1/account/profile/restrict` | AccountBearer, base revision, target version and action | Pause or withdraw a goal, or revoke its named permission |

The account router owns these operations (`app/routers/account.py:213`).
The server binds the owner to the locked SEC-AUTH session for each operation.
The initial revision is zero. The first review requires explicit activity,
nutrition goal, units and observed age alongside sex, height and weight.
Keep measurements numeric in centimetres and kilograms, with up to three
decimal places. A partial edit preserves omitted fields. For diet flags,
`null` clears the selection and `[]` records an explicitly empty list.

Coaching is optional. A new goal never inherits permission.
Its period includes the first UTC day and excludes the end day.
A new goal already expired at preview returns 422. If it expires before
the first confirmation, the server returns 409 even within the five-minute
preview window.
Changing the nutrition goal pauses active coaching until a separate review.
A permission for planning prompts grants no diary, billing or external AI
access. The profile operations do not invoke FitChef or change a meal plan.

A restriction that changes state requires the current `base_revision`.
Repeating a restriction already in effect for that target returns current state.
After a 409, reload and target the latest revision before trying again.

After a lost response, retry the same confirmation with the same operation ID
while writes are enabled and within seven days of acceptance.
A stale revision, unavailable preview or reuse of a retained operation ID
for another preview returns 409. Expiry never
reactivates a consumed preview. At 1,000 unexpired receipts per account, new
confirmations return 503 until space opens. This limit does not block exact
retries, reads or restrictions.
Display the returned current state even if its revision exceeds the receipt.
Responses are private and use `Cache-Control: no-store`.
The default-off `FEATURE_ACCOUNT_PROFILE` enables preview and confirm.
Disabling it returns 403 for preview and confirm, including exact retries.
Authenticated owners can still read the committed state and apply restrictions.
Re-enabling writes does not restart the seven-day receipt window.
Profile revisions must remain exact in JavaScript. From revision `2^53 - 4`,
preview and new confirmations return 503 to reserve the final three revisions
for pause, permission revocation and withdrawal.

### Native account profile export, deletion and retention

Use `export_profile` and `purge_profile` in `app/services/account_profile.py`
only with the owner's active SEC-AUTH session. Keep credentials and exported
data out of logs and ordinary support records. These helpers cover the profile,
current and prior goal versions, associated permission state, pending changes
and operation receipts. Export omits account and preview handles.
Purge removes all four sets of rows together. It leaves login, subscriptions
and unrelated account data intact. A pause or permission withdrawal preserves
the owner's ability to read their profile.

Previews cease to authorize confirmation after five minutes. Confirmation
receipts support exact retries while writes are enabled for up to seven days
after acceptance. Each account can retain at most 1,000 receipts.
The next successful profile transaction for that owner removes expired
previews and receipts. An inactive account may
therefore retain expired rows until cleanup or purge. Confirmed state and
version links persist through the profile lifetime.
Before public enablement, review retention and recovery for the deployment.

#### Recovery from a pre-revocation backup

Keep the restored environment isolated with both `FEATURE_ACCOUNT_APPLE_SIGN_IN`
and `FEATURE_ACCOUNT_PROFILE` off. A backup alone cannot establish which
permissions, accounts or records were revoked or deleted after its timestamp.
Independently verify an upper bound on every profile revision issued across
all accounts and previous recoveries, including changes since the backup.
Keep access closed if the bound is unknown. In an exclusive maintenance
transaction with access to all rows, pass this integer as
`issued_revision_bound` to `invalidate_restored_profiles`. The service rejects
values below zero, below a restored profile or receipt revision, or at or above
`2^53 - 4`. It cannot verify the history missing from the backup.
It sets each restored profile revision to the bound plus one, clears login
attempts, sessions, previews and grants, and pauses active goals.
Verify the committed result. Separately reconcile profiles missing from the
backup, later withdrawals, blocks and deletions from independent records
before reopening account access.
If reconciliation is unavailable, keep access closed. Require fresh login and
explicit permission before personalizing. No FitChef consumer is enabled here.

## Canonical Runtime Now

These routes are the current canonical operator surface.

| Capability | Endpoint | Method | Tier | Notes |
|---|---|---:|---|---|
| Weekly meal planning | `/api/v1/pro/meal/weekly` | POST | PRO | Canonical PRO weekly-planning route. Shares 10 requests/minute per rate-limit client key with the deprecated bridge in the same limiter storage. Excess requests return 429 before generation. |
| Daily nutrition / plate | `/api/v1/pro/nutrition/daily` | GET | PRO | Canonical PRO nutrition-day route |
| Nutrition targets | `/api/v1/pro/nutrition/targets` | POST | PRO | Canonical PRO targets route |
| Generated plate | `/api/v1/pro/nutrition/plate` | POST | PRO | Canonical PRO generated-plate route |
| BMR and TDEE | `/api/v1/pro/nutrition/bmr` | POST | PRO | Canonical PRO BMR/TDEE route; uses `BMRRequest` and `BMRResponse` |
| Nutrient gaps | `/api/v1/pro/nutrition/gaps` | POST | PRO | Canonical PRO nutrient-gap route; uses `NutrientGapsRequest` and `NutrientGapsResponse` |
| Payment activation | `/api/v1/pro/payments/activate` | POST | PRO | Canonical payment activation route |
| Payment activation status | `/api/v1/pro/payments/activations/{activation_id}` | GET | PRO | Canonical payment status route |
| FitChef structured explain | `/api/v1/pro/fitchef/explain` | POST | PRO | Feature-gated PRO structured Distortion Simulator route landed via PR #1215; additive to the live mascot canon |
| FitChef support handoff | `/api/v1/pro/fitchef/recommend` | POST | PRO | Landed via PR #2320 / `f95a329d899d5ac4fa73f198e90cfed44d0fc45c` as a feature-gated deterministic descriptor-only route with no navigation, execution, or plan-mutation authority; utility remains unmeasured |
| FitChef support outcome | `/api/v1/pro/fitchef/recommend/outcome` | POST | PRO | Default-off, rate-limited, credential-subject-scoped intake for `acknowledged`/`dismissed` client assertions; it proves no click, prior handoff, consent, navigation, plan execution, effectiveness, or causality |
| FitChef structured insight | `/api/v1/vip/fitchef/insight` | POST | VIP | Feature-gated VIP structured Identity Loop Mapper route landed via PR #1870; additive to the live mascot canon |
| Apple receipt verification | `/api/v1/billing/apple/verify-receipt` | POST | Billing transport seam | Implemented verify-only iOS receipt baseline; server-side only, production-first with single `21007` sandbox fallback, no activation side effects (evidence: `docs/contracts/PAYMENTS_RU_BY_IOS_BASELINE.md:27`, `app/routers/billing.py:346`, `app/services/payments_activation.py:424`, `app/routers/billing.py:106`, `docs/roadmap/BACKLOG_LEDGER.md:61`) |
| RU/BY payment intent | `/api/v1/pro/payments/ru-by/manual-intent` | POST | PRO | Implemented manual payment intent route |
| RU/BY reconciliation | `/api/v1/pro/payments/ru-by/reconcile` | POST | PRO | Implemented manual reconciliation route |
| RU/BY reconciliation status | `/api/v1/pro/payments/ru-by/reconcile/{intent_id}` | GET | PRO | Implemented reconciliation status route |
| Weekly menu planning | `/api/v1/vip/menu/weekly/plan` | POST | VIP | Canonical VIP weekly-planning route |
| Weekly menu repair | `/api/v1/vip/menu/weekly/repair` | POST | VIP | Canonical VIP repair route |
| Shoplist export | `/api/v1/vip/shoplist/export` | POST | VIP | Canonical VIP export surface |
| Recipe synthesis | `/api/v1/vip/recipes/synthesize` | POST | VIP | Canonical VIP recipe synthesis route |
| Insight | `/api/v1/insight` | POST | VIP-only (`require_vip_tier()`) | AI insight route; API-key access is enforced through VIP middleware. Route ownership lives in `app/routers/legacy_insight.py` (registered via `app/main.py` route-family bootstrap); execution orchestration stays in `app/services/insight_application_service.py` |
| FitChef mascot insight | `/api/v1/insight/fitchef` | POST | VIP-only (`require_vip_tier()`) | Canonical FitChef mascot coaching route under the insight namespace; feature-gated by `FEATURE_FITCHEF_MASCOT` |
| FitChef weekly reflection | `/api/v1/insight/fitchef/weekly-reflection` | POST | VIP-only (`require_vip_tier()`) | Canonical FitChef weekly reflection route under the insight namespace; feature-gated by `FEATURE_FITCHEF_MASCOT` |
| FitChef slip support | `/api/v1/insight/fitchef/slip-support` | POST | VIP-only (`require_vip_tier()`) | Canonical FitChef slip-support route under the insight namespace; feature-gated by `FEATURE_FITCHEF_MASCOT` |

FitChef initiative note:
- The live mascot routes above remain canonical during the FitChef umbrella foundation and visual/App Store waves.
- The live mascot routes above remain canonical after the structured-coach contract freeze as well; they are not migrated by that phase.
- `POST /api/v1/pro/fitchef/explain` is now a feature-gated PRO structured runtime and OpenAPI-exposed route, landed via PR #1215 / `70bdbd9e51d977d440b605eed3064c71212cff97`.
- `POST /api/v1/pro/fitchef/recommend` landed via PR #2320 on 2026-08-25 at `f95a329d899d5ac4fa73f198e90cfed44d0fc45c`. Its `target_surface` is an opaque backend-owned product-surface slug, not proof of client navigation, downstream execution, plan mutation, deployment, or product value. The route accepts only an exact case-insensitive `application/json` base media type before the first `;`; every rejected media type uses the stable JSON `422` envelope.
- `POST /api/v1/pro/fitchef/recommend/outcome` is a separate default-off intake with canonical PRO auth, a 4096-byte streamed-body cap, strict closed JSON, race-safe per-subject idempotency, forced PostgreSQL RLS, support-led export/delete, and a 12-series metric ceiling. It does not retroactively strengthen the `/recommend` descriptor or the PR #2337 frontend evidence.
- `POST /api/v1/vip/fitchef/insight` is now a feature-gated VIP structured Identity Loop Mapper runtime and OpenAPI-exposed route, landed via PR #1870 / `7802ed25e99e0a4f346d14487270a037bb5ec97a`.
- `POST /api/v1/vip/fitchef/chat` and `POST /api/v1/vip/fitchef/week-repair` remain contract-frozen additive follow-ups.
- Canonical reference: `docs/contracts/FITCHEF_INITIATIVE_FOUNDATION.md`.
- Contract freeze reference: `docs/contracts/FITCHEF_STRUCTURED_COACH_CONTRACT.md`.

### Hidden food update operations

Both `POST /api/v1/admin/force-update` and `POST /api/v1/admin/rollback` require
one exact `X-API-Key` matching `API_KEY` and one `Authorization: Bearer` token
matching a separately provisioned `FOOD_UPDATE_ADMIN_TOKEN`. Use an independent
random 32–256 character token drawn from ASCII letters, digits and `._~-`.
Missing configuration or ambiguous credentials deny the operation before
scheduler access. Keep the operator secret out of clients. Read-only status,
the internal worker and public OpenAPI remain unchanged. See
`app/routers/admin_operations.py:41` and `tests/test_admin_scheduler_access.py:1700`.

## Deprecated Alias / Proxy-Only Surface

These routes remain for compatibility and migration. They must not be described as an alternative canonical namespace. When no canonical replacement is documented yet, keep the route marked as legacy-compatible rather than inventing a target path.

| Compatibility route | Method | Current tier semantics | Canonical target | Status |
|---|---:|---|---|---|
| `/api/v1/premium/plan/week-flexible` | POST | PRO | `/api/v1/pro/meal/weekly` | Deprecated PRO bridge. Shares the canonical weekly-planning limit and 429 response. |
| `/premium_bmr` | POST | Historical public compatibility | `/api/v1/pro/nutrition/bmr` | Retained pending a separate auth and consumer-sunset decision |
| `/premium_targets` | POST | Legacy app-client credential | `/api/v1/pro/nutrition/targets` | Retained pending a separate root-alias sunset decision |
| `/api/v1/premium/plan/week` | POST | VIP | `/api/v1/vip/menu/weekly/plan` | Broken naming compatibility route under deprecated namespace |
| `/api/v1/vip/weekly-plan` | POST | VIP | `/api/v1/vip/menu/weekly/plan` | Deprecated VIP alias |
| `/insight` | POST | VIP | `/api/v1/insight` | Hidden deprecated legacy alias; owned by `app/routers/legacy_insight.py` |

### Compatibility Notes

- `/api/v1/premium/plan/week` is the most important namespace mismatch: it requires VIP semantics while living under `/premium/*`.
- [LEGACY-FINAL-2B](../roadmap/BACKLOG_LEDGER.md#ledger-p2-premium-nutrition-alias-retirement) removes POST `/api/v1/premium/bmr`, `/api/v1/premium/targets`, `/api/v1/premium/plate` and `/api/v1/premium/gaps`. Each returns the ordinary FastAPI 404 without redirect or service dispatch. The corresponding PRO routes above keep their authorization and public OpenAPI contracts.
- Web Nutrition Setup calls the canonical PRO BMR, targets and plate routes with a server session.
- `/api/v1/premium/tdee` is not a registered runtime route. TDEE remains part of `BMRResponse` from `/api/v1/pro/nutrition/bmr`; requests to the stale standalone path receive the ordinary FastAPI 404.
- `/premium_bmr` and `/premium_targets` are separate root-namespace compatibility decisions and are not authorized for removal by the versioned-alias telemetry window.
- The hidden day/week CSV test/demo aliases under `/api/v1/premium/exports/*`
  are retired, are no longer compatibility surface, and return the ordinary
  FastAPI 404. Both canonical export families remain registered behind the
  canonical API-key dependency: plan sign/weekly CSV/PDF (`POST
  /api/v1/export/sign`, `GET /api/v1/plan/week/export.{csv,pdf}`) and shoplist
  JSON/CSV/PDF (`GET /api/v1/shoplist`, `GET
  /api/v1/shoplist/export.{csv,pdf}`). `PRIVATE_EXPORTS_ENABLED` additionally
  enforces signed tokens only for weekly plan CSV/PDF; it controls neither
  route-family registration nor any shoplist route.

## Historical Audit vs Current Map

- `docs/contracts/OPENAPI_PATHS_AUDIT.md` remains the historical evidence pack for the earlier `/premium/*` exposure snapshot.
- `docs/contracts/PRODUCT_TIER_MAP.md` remains the detailed tier/audit specification.
- This file is the current operator-facing route map to use in README, runbooks, and migration notes.

## Planned / Target-State Follow-Ups

- OpenAPI workflow hardening for backend/frontend split targets: `docs/roadmap/BACKLOG_LEDGER.md#ledger-p1-openapi-decoupling-split`
- `docker compose` v2 migration for repo command surfaces: `docs/roadmap/BACKLOG_LEDGER.md#ledger-p1-compose-v2-migration`
- AI runtime extraction into a dedicated bounded context: `docs/roadmap/BACKLOG_LEDGER.md#ledger-p1-ai-bounded-context-extraction`
- FitChef umbrella foundation and preserved live-canon policy: `docs/contracts/FITCHEF_INITIATIVE_FOUNDATION.md`
- Structured coach target-state follow-ups kept planned after the landed PRO routes:
  - `POST /api/v1/vip/fitchef/chat`
  - `POST /api/v1/vip/fitchef/week-repair`

## Legacy Compatibility Guidance

- Legacy or shim routes may stay available for migration and client stability, but they should be documented as proxy-only or deprecated.
- When public route semantics change, update this file and `README.md` together, then confirm whether `docs/contracts/PRODUCT_TIER_MAP.md` also requires a tier/audit update.
- If a target-state is not implemented in runtime yet, keep it in the backlog instead of promoting it to the canonical runtime table.
