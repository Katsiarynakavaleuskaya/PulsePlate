# Authenticated Principal Mapping Contract

## Purpose

This document records the current PulsePlate authenticated-principal mapping
contract. Account sessions cover only self-read and logout. This work does
not complete full BOLA, does not implement runtime alerting, and preserves
existing API-key-derived subjects for their original consumers.

The current runtime contract is:

```text
credential or transport auth -> principal source -> ownership policy -> route/object expectation
```

## Native Apple account sessions

Set `FEATURE_ACCOUNT_APPLE_SIGN_IN=true` only in an admitted environment.
Supply the server's `ACCOUNT_APPLE_TEAM_ID`, `ACCOUNT_APPLE_CLIENT_ID` and
rotated, pre-signed `ACCOUNT_APPLE_CLIENT_SECRET` through private configuration.
One client and one Apple team are configured per deployment. Review any change
of team or grouping as an identity migration. Keep the switch off for public
traffic until native sign-in, recovery, deletion and provider revocation have
been verified.

1. Pass the server challenge state and nonce unchanged to native Apple login.
   Return the matching state, authorization code and identity token. An atomic
   delete consumes the five-minute attempt before any provider call. Restart
   login after a failed or lost response. Never retry an uncertain exchange.
2. The adapter fetches fresh keys from Apple's fixed HTTPS endpoint, validates
   RS256 with the locked cryptography library, and requires both signed tokens
   to agree on the subject, issuer, audience and nonce with valid timestamps.
   The team-scoped subject fingerprint owns the unique binding. Email and name
   play no part in account lookup. See `app/services/apple_sign_in.py:1`
   and [Apple verification](https://developer.apple.com/documentation/signinwithapple/verifying-a-user).
3. The server serializes first login in PostgreSQL and commits the owner,
   binding and session together. The client receives an opaque random token.
   Each authenticated read checks the stored fingerprint, original account
   reference, owner, binding status, generation and both expiry boundaries.
   Sessions expire after 30 days or seven days of inactivity, whichever comes
   first. Require a fresh login after expiry. Logout deletes one session.
   Internal global revocation increments the generation even when blocking.
   Unblocking must preserve that increment. See `app/security/account_session.py:1`.
4. Refuse mixed credentials and ambiguous headers. No account session grants
   a subscription, consent, history, support export or billing identity.
   Numeric matches with journal or analyzer identifiers confer no access.
   Old CRUD and support helpers reject native owners before exposing data.

For rollback disable issuance and self-read, retain logout, and revoke affected
generations. Preserve all identity rows. Once an account exists, restore only
versions that enforce the same isolation. Downgrade refuses populated account
data. SQLite migration requires a dedicated offline connection with foreign
keys off for the parent-table rebuild. Verify child integrity before reopening.

Run `python -m pytest -q tests/test_account_auth.py` for S01–S12.
For the PostgreSQL concurrency and connection reuse case, configure
`SEC_AUTH_TEST_DATABASE_URL` for a dedicated, migrated `sec01` database
with the non-owner `secapp` role before running the same command.
These fixtures do not verify an Apple device, Apple credentials or production.

## Current Mapping

| Surface | Current code source | Principal source | Ownership policy |
| --- | --- | --- | --- |
| Own account and logout | `app/routers/account.py:81` | `ACCOUNT_SESSION` | `AUTHENTICATED_SUBJECT` |
| PRO/VIP header or cookie tier context | `app/middleware/api_tiers.py:95` (`TierAuthContext`), `app/middleware/api_tiers.py:471` (`resolve_pro_auth_context`) | `CREDENTIAL_DERIVED_SUBJECT` | `AUTHENTICATED_SUBJECT` |
| API-key-derived subject | `app/middleware/api_tiers.py:735` (`derive_subject_id_from_api_key`), `app/middleware/api_tiers.py:766` (`CurrentUser`), `app/middleware/api_tiers.py:779` (`get_current_user`) | `CREDENTIAL_DERIVED_SUBJECT` | `AUTHENTICATED_SUBJECT` |
| Manual RU/BY billing transport | `app/routers/billing.py:165` (`_validate_billing_transport_key`), `app/routers/billing.py:280` (`_get_effective_manual_billing_key_validator`), `app/services/payments_activation.py:1238` (`issuer_from_api_key`) | `BILLING_ISSUER` | `ISSUER_SCOPED` |
| Feedback credential | `app/routers/feedback.py:83` (`get_feedback_user`) | `CREDENTIAL_DERIVED_SUBJECT` | `AUTHENTICATED_SUBJECT` |
| Bayesian adherence | `app/routers/bayes_adherence.py:52` and `app/routers/bayes_adherence.py:97` (`Depends(get_current_user)`) | `CREDENTIAL_DERIVED_SUBJECT` | `AUTHENTICATED_SUBJECT` |
| Legacy paid aliases | `tests/security/_api_authz_contracts.py:236` and `tests/security/_api_authz_contracts.py:297` | `CREDENTIAL_DERIVED_SUBJECT` | Must not be weaker than canonical paid routes |

The security classification source of truth remains
`tests/security/_api_authz_contracts.py:60` (`PrincipalSource`) and
`tests/security/_api_authz_contracts.py:71` (`OwnershipPolicy`). The PRO/VIP
subject tuple is defined at `tests/security/_api_authz_contracts.py:130`, and
the billing route contract starts at `tests/security/_api_authz_contracts.py:153`.

## Boundaries

The API-key-derived subject is a deterministic, positive, bigint-compatible
runtime identifier used for isolation. It is not a database `users.id`, not a
human-authenticated account, and not a replacement for the deferred first-class
user-authentication mapping.

Manual RU/BY billing routes are pre-entitlement transport-auth surfaces. A valid
transport key can create or reconcile a billing intent, but it does not unlock
PRO/VIP paid routes unless the backend later persists a valid active
entitlement. Manual billing access remains issuer-scoped through the resolved
issuer marker and payment activation audit owner.

Payload fields such as `user_id`, `subject_id`, issuer hints, or object IDs are
never principal truth by themselves. Object-level authorization must compare the
requested object against the authenticated principal source and ownership
policy for that route.

## Existing Evidence

- The auth/tier/BOLA contract pack registers sensitive routes with auth class,
  principal source, ownership policy, exposure, and foreign-object status:
  `docs/security/API_AUTH_TIER_BOLA_CONTRACT_PACK.md:11`.
- SEC-001 for Bayesian adherence is implemented for auth-derived identity:
  `docs/security/SEC-001-bayes-adherence-horizontal-privilege-escalation.md:31`.
- The remaining first-class user-authentication mapping and operational
  alerting follow-up is still open:
  `docs/roadmap/BACKLOG_LEDGER.md#ledger-p1-first-class-auth-principal-mapping`.

## Future Alert Labels

The labels below are a future observability contract only. This PR does not emit
production telemetry, runtime alerts, metrics, or logs for these labels.

```text
auth_principal_mismatch
tier_transport_confusion
legacy_alias_auth_mismatch
object_owner_mismatch
dependency_override_auth_attempt
```

Runtime alerting for suspicious cross-subject attempts remains deferred under
`docs/roadmap/BACKLOG_LEDGER.md#ledger-p1-first-class-auth-principal-mapping`.
