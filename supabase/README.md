# SwiftChart Supabase Auth Setup

1. Create a Supabase project.
2. In Supabase SQL Editor, run `supabase/profiles.sql`.
3. In Supabase SQL Editor, run `supabase/paper_trades.sql`.
4. In Supabase Auth providers, enable Google OAuth.
5. Add these redirect URLs in Supabase Auth URL configuration:
   - `https://swiftchart.xyz/app`
   - `http://localhost:5173/app`
6. Add these frontend environment variables in Vercel:
   - `VITE_SUPABASE_URL`
   - `VITE_SUPABASE_ANON_KEY`

Only the Supabase anon key belongs in the frontend. Do not add Google client secrets or Supabase service role keys to Vite variables.

## Paid plans: Stage 1 migration

Review `supabase/20261130_paid_plans.sql` before applying it to the live database.
Run it as `postgres` in the Supabase SQL Editor after `profiles.sql`, only after
the migration has been approved. Stage 1 does not enable checkout or bots.
Stage 2 adds `supabase/20261130_payment_api.sql`; apply it after the approved
Stage 1 migration. See `DEPLOYMENT.md` for backend configuration and endpoint
contracts. Neither migration is applied automatically by the API.
The Stage 2 review adds `supabase/20261130_payment_review.sql`; run it last. It
adds claimant history and review evidence, replaces the settlement signature
with an explicit manual beneficiary, and protects active Pro from downgrade.

The migration adds:

- Profile tiers (`basic` / `pro`) and subscription start/expiry timestamps.
- Payments with checkout plan IDs (`basic_monthly` / `pro_monthly`), exact
  six-decimal numeric amounts, unique lowercase transaction hashes, the Base
  `block_timestamp`, and an explicit `review_note` for manual overrides.
- Owner-readable, service-managed payment intents with 30-minute expiries,
  distinct open quote amounts, and nullable `payments.intent_id` links for
  manually handled legacy/unmatched payments.
- Private, random Telegram link codes with a default 15-minute lifetime.
- `refresh_my_subscription_status()` for the authenticated caller and
  `sweep_expired_subscriptions()` / `sweep_expired_payment_intents()` for the
  service-role daily worker.
- `reserve_payment_intent()` for atomic, service-only quote reservation with a
  24-hour amount cooldown across every intent status.
- Owner-only payment reads, service-role writes, and a profile trigger that
  prevents clients from assigning subscription entitlements or Telegram links.

Existing profiles and their status/Telegram values are preserved. No tiers or
dates are inferred for existing subscribers. Access checks in the later stages
must require an allowed tier, `active` status, and a future expiry timestamp;
an old `active` status without dates must not grant access.

### Stage 2 payment behavior

Checkout creates an intent for the authenticated user and selected plan. The
service must generate the quoted amount using exact decimal/integer arithmetic:
Basic is `9.99` plus a random `0.000001`–`0.009999` USDC suffix; Pro is `19.99`
plus that suffix (for example, `19.990347`). The implemented
`backend/app/services/payment_intents.py` service sweeps elapsed open intents,
then reserves each candidate through `reserve_payment_intent()`. That RPC
serializes candidates by amount and rejects any amount belonging to an intent
created in the last 24 hours, across **all statuses**, including the exact
24-hour cutoff. The `(quoted_amount, created_at)` index supports that lookup.
The partial unique index additionally prevents reusing an amount still held
by any open intent. On a collision the service tries a new random suffix,
returning a clear error if its bounded retries are exhausted. Active Pro users
cannot obtain a Basic quote. Basic-to-Pro checkout returns a fresh-term flag and
message explaining that unused Basic days are not carried over. The backend
checkout route uses this service/RPC rather than directly inserting quotes or
doing a separate cooldown lookup followed by an insert.

The on-chain verifier must use an **exact** received amount, the configured
Base USDC contract, recipient, receipt success, and confirmation count. Fetch
the transfer block from Base and persist its timestamp in
`payments.block_timestamp`; never substitute verification time, submission
time, or a client-supplied timestamp. Match the exact quote and the inclusive
window `intent.created_at <= block_timestamp <= intent.expires_at`. Do not
filter on "currently open" or require `expires_at > now()`. An `expired`
intent remains eligible for a transfer mined on time; a cancelled or already
consumed intent cannot pay a new hash. The service's `match_transfer()` queries
historical `open` and `expired` intents by amount and block-time window, returning
no match when the history is ambiguous. It never selects the newest quote just
because its amount matches. The intent determines the beneficiary and plan;
the hash submitter does not.

This exact-quote requirement supersedes the original `received >= expected`
rule and the original "exact amount or more" checkout wording. Stage 3 must
display the full six-decimal quote and require that exact amount, without
rounding or permitting overpayment.

If no intent matches (including out-of-window transfers, cancelled intents,
missing intents, ambiguous historical matches, underpayment, and overpayment),
persist `needs_review` with a clear reason.
Never automatically activate a plan for an unmatched hash. Nullable intent
links are retained for explicit admin review, not an automatic-payment fallback.
An admin approval without an exact match must keep `intent_id` null, set
`reviewed_by` to the authenticated allowlisted admin, and record a nonblank
`review_note` explaining the override. The admin must explicitly choose a
`beneficiary`; the RPC requires `p_beneficiary` and checks that this user has a
profile. It never infers the beneficiary from who submitted first. The review
migration drops the obsolete settlement overload so it cannot bypass this rule.
The API verifies admin authorization and never fabricates an intent match.

Re-posting a hash whose stored status is `pending` must lock and reverify that
existing row, retaining its ID rather than inserting a duplicate or returning
"already used". Match the receipt to its intent and set the payment's `user_id`
to the intent owner, even if another user submitted the hash first. Do not
disclose the owner's identity to that submitter. Already verified payments must
return an idempotent result without extending the subscription again.

Within one database transaction, lock the payment and matched intent, recheck
the exact amount, its inclusive block-time window and unconsumed/uncancelled
state, associate/verify the payment, mark the intent `paid` with `paid_at` and
`payment_id`, and activate only its owner. Recheck expiry against block time,
even if the expiry sweep has changed the intent to `expired` in the meantime.
The database rejects mismatched ownership/plan/quote, missing/out-of-window
block timestamps, and two verified payments for one intent. Stage 2 implements
on-chain verification in `backend/app/services/base_payments.py` and settlement
through `record_payment_decision()` in `20261130_payment_api.sql`. That service-only
RPC locks the hash, matched intent and profile, then verifies the payment,
consumes the intent and activates the profile in a single transaction. It returns
existing verified results idempotently and allows automatic reverification only
for pending hashes. Admin approval/rejection uses the same transaction boundary.
Same-tier renewals extend the active term. Basic-to-Pro starts a fresh term;
Basic payments for active Pro become `needs_review` without changing the Pro
profile or consuming the intent, including Basic quotes issued before an upgrade.

`payment_claims` retains one timestamped row per payment/submitter pair, including
repeat submissions of pending, needs-review, rejected and verified hashes.
Users can select their own claims; only the service role writes. Claim recording
occurs before terminal-row early returns. Admin review itself does not add a
claim. Historical payment owners are not backfilled as inferred claimants.

The admin queue enriches payment rows through the service-only
`payment_review_context` RPC: all claimants and up to five intents with windows
overlapping the block time ±1 hour, ordered by amount difference and then time.
Candidates include owner, plan, quote and window, and are contextual evidence
rather than automatic matches. Sender, received amount and block timestamp stay
on the payment row. Stage 3 must require the admin to choose a beneficiary and
provide a note; it must not preselect the original row owner or first claimant.

The daily worker must call both expiry sweeps. The intent sweep changes only
elapsed `open` intents to `expired`, preserving all historical records. It is
idempotent, service-role only, and does not invalidate on-time transfers that
are verified later.

### Required Stage 2/4 access and Telegram behavior

At request and dispatch time, entitlement always requires
`subscription_status = 'active' AND subscription_expires_at > now()` plus the
appropriate plan tier. A null expiry denies access. Do not rely on the daily
sweep having run or trust status alone. Basic/Pro receive signals; only Pro
receives Agent Swift access.

`profiles.telegram_chat_id` is already unique. Stage 4 must handle the unique
constraint violation (`23505`) when another profile owns the chat, including
concurrent linking attempts. Roll back both code consumption and the profile
update and return a clear message such as "This Telegram chat is already linked
to another SwiftChart account. Use that account or contact support." Do not
reassign the chat, expose the other user's identity, or return an HTTP 500.

The script is transactional and rerunnable. It waits at most five seconds for
each database lock; on an error, roll back the transaction before retrying.
Profile checks are initially `NOT VALID` so legacy values do not prevent adding
the schema. They still reject invalid new or updated rows. Audit existing rows
before separately validating the checks:

```sql
select id, plan, subscription_status
from public.profiles
where (plan is not null and plan not in ('basic', 'pro'))
   or subscription_status not in ('free', 'active', 'expired');
```

After resolving any returned rows with the owner, validation can be performed:

```sql
alter table public.profiles validate constraint profiles_paid_plan_check;
alter table public.profiles validate constraint profiles_subscription_status_check;
```

The admin-override check is also initially `NOT VALID` to preserve legacy rows
without inventing audit information. Audit verified, intent-less payments with
missing reviewers/notes, resolve them through explicit admin review, then
validate `payments_verified_admin_review_check`. New and updated verified rows
must satisfy this check immediately.

The later linking endpoint must atomically consume a code using
`UPDATE ... WHERE used_at IS NULL AND expires_at > now() RETURNING ...` in the
same transaction as updating the profile's Telegram chat. Merely storing a
`used_at` timestamp does not implement one-time consumption.

The definer functions use a fixed empty search path and explicit execute grants
following [Supabase's function security guidance](https://supabase.com/docs/guides/database/functions).
The entitlement trigger deliberately uses invoker privileges to distinguish
client writes from trusted service-role and database-owner writes.

### Local migration checks

Use Node.js 22 and a temporary PGlite installation (an in-memory PostgreSQL
runtime). These tests never use Supabase credentials or connect to a server:

```bash
npm install --prefix /tmp/swiftchart-payments-db-test --no-audit --no-fund --ignore-scripts @electric-sql/pglite@0.6.1
node supabase/tests/paid_plans.test.mjs /tmp/swiftchart-payments-db-test/node_modules/@electric-sql/pglite/dist/index.js
```

Run the focused backend service tests (httpx is pinned in backend requirements;
pytest also discovers these unittest-compatible tests):

```bash
PYTHONPATH=backend python3 -m unittest discover -s backend/tests -p test_payment_intents.py -v
```

The fixture emulates Supabase's roles, `auth.uid()`, and permissive default
grants, then runs the real SQL with RLS enabled. It covers reruns/data
preservation, ownership and write permissions, entitlement tampering, payment
and intent constraints, the 24-hour reservation cooldown across all statuses,
owner attribution, late verification of on-time transfers, out-of-window
transfers, historical amount reuse, admin audit requirements, pending-row
updates, code expiry/consumption and expiry RPC permissions/behavior. Service
tests verify cooldown collision retries and block-time matching. Attribution
tests exercise the database boundary. The Stage 2 pytest suite in
`backend/tests/test_payments_api.py` tests receipt decoding, auth, ownership,
retries, admin handling and entitlement, and runs
`supabase/tests/payment_api.test.mjs` against real PostgreSQL for atomic activation,
renewals/upgrades, idempotency, permissions and rollback. Its runtime setup is
documented in `DEPLOYMENT.md`.
The `Paid plans database` GitHub Actions workflow runs the same checks. These
tests do not replace validation on a Supabase staging project before rollout.


## Stage 4 Telegram migration

Review `20261201_telegram_access.sql` and apply as `postgres` only after the
approved payment migrations, in timestamp order. It adds service-only linking,
strict live entitlement RPCs, subscription notification claims, and an alert
opt-out preference protected by the existing profile trigger. No live SQL is
applied by the app. The payment flag remains off by default.

`telegram_has_access` is the single predicate used by delivery/commands/Agent:
linked chat, active status, future expiry, Basic/Pro signals or Pro Agent Swift.
Code consumption uses a conditional `UPDATE ... RETURNING`, a profile lock and a
chat advisory lock in one transaction. Reuse, expired codes, group chats and
another account's linked chat cannot grant access. Unlink invalidates outstanding
codes and immediately removes the chat entitlement.

Reminders are claimed once per user/expiry/kind before Telegram I/O and rechecked
against the current link/term before send. Delivery errors remain recorded rather
than blindly retried; see DEPLOYMENT.md for the at-most-one-attempt policy.

```bash
node supabase/tests/telegram_access.test.mjs /tmp/swiftchart-payments-db-test/node_modules/@electric-sql/pglite/dist/index.js
```


Stage 4 review adds `20261201_telegram_review.sql` after the access migration.
It limits expiry notifications to the last two days. Replay the amendment after
replaying the original access migration, since the latter defines the older RPC.
The same Telegram test script tests old-expiry exclusion and the strict boundary.
