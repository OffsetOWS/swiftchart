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

The migration adds:

- Profile tiers (`basic` / `pro`) and subscription start/expiry timestamps.
- Payments with checkout plan IDs (`basic_monthly` / `pro_monthly`), exact
  six-decimal numeric amounts and unique lowercase transaction hashes.
- Private, random Telegram link codes with a default 15-minute lifetime.
- `refresh_my_subscription_status()` for the authenticated caller and
  `sweep_expired_subscriptions()` for the service-role daily worker.
- Owner-only payment reads, service-role writes, and a profile trigger that
  prevents clients from assigning subscription entitlements or Telegram links.

Existing profiles and their status/Telegram values are preserved. No tiers or
dates are inferred for existing subscribers. Access checks in the later stages
must require an allowed tier, `active` status, and a future expiry timestamp;
an old `active` status without dates must not grant access.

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

The fixture emulates Supabase's roles, `auth.uid()`, and permissive default
grants, then runs the real SQL with RLS enabled. It covers reruns/data
preservation, ownership and write permissions, entitlement tampering, payment
constraints, code expiry/consumption and expiry RPC permissions/behavior.
The `Paid plans database` GitHub Actions workflow runs the same checks. These
tests do not replace validation on a Supabase staging project before rollout.
