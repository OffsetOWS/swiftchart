-- Stage 1 only. Review before running as postgres in the Supabase SQL Editor.
-- Requires supabase/profiles.sql. No live data is deleted or backfilled.
begin;
set local lock_timeout = '5s';

alter table public.profiles
  add column if not exists plan text,
  add column if not exists subscription_started_at timestamptz,
  add column if not exists subscription_expires_at timestamptz;

-- NOT VALID preserves legacy rows; the checks still apply to new/updated rows.
-- Audit legacy data before separately validating these two constraints.
do $$
begin
  if not exists (
    select 1 from pg_catalog.pg_constraint
    where conrelid = 'public.profiles'::regclass and conname = 'profiles_paid_plan_check'
  ) then
    alter table public.profiles add constraint profiles_paid_plan_check
      check (plan is null or plan in ('basic', 'pro')) not valid;
  end if;
  if not exists (
    select 1 from pg_catalog.pg_constraint
    where conrelid = 'public.profiles'::regclass and conname = 'profiles_subscription_status_check'
  ) then
    alter table public.profiles add constraint profiles_subscription_status_check
      check (subscription_status in ('free', 'active', 'expired')) not valid;
  end if;
end;
$$;

create index if not exists profiles_active_subscription_expiry_idx
  on public.profiles (subscription_expires_at)
  where subscription_status = 'active';

-- Profiles store entitlement tiers; payments store the checkout plan IDs.
create table if not exists public.payments (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  plan text not null check (plan in ('basic_monthly', 'pro_monthly')),
  expected_amount numeric(20, 6) not null
    check (expected_amount > 0 and expected_amount <> 'NaN'::numeric),
  received_amount numeric(20, 6)
    check (received_amount >= 0 and received_amount <> 'NaN'::numeric),
  transaction_hash text not null unique
    check (transaction_hash ~ '^0x[0-9a-f]{64}$'),
  sender_wallet text check (sender_wallet ~ '^0x[0-9a-fA-F]{40}$'),
  status text not null default 'pending'
    check (status in ('pending', 'verified', 'rejected', 'needs_review')),
  rejection_reason text,
  block_number bigint check (block_number >= 0),
  submitted_at timestamptz not null default now(),
  verified_at timestamptz,
  reviewed_by uuid references auth.users(id) on delete set null
);

create index if not exists payments_user_submitted_idx
  on public.payments (user_id, submitted_at desc);
create index if not exists payments_review_queue_idx
  on public.payments (submitted_at)
  where status in ('pending', 'needs_review');

alter table public.payments enable row level security;
revoke all on public.payments from public, anon, authenticated;
grant select on public.payments to authenticated;
grant all on public.payments to service_role;

drop policy if exists "Payments are readable by owner" on public.payments;
create policy "Payments are readable by owner"
  on public.payments for select to authenticated
  using ((select auth.uid()) = user_id);

-- The checkout service generates a random suffix of 1..9999 USDC micro-units
-- above the plan's base price, retrying a collision on the open-amount index.
-- Store/compare exact decimals; never use float arithmetic for these quotes.
create table if not exists public.payment_intents (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  plan text not null check (plan in ('basic_monthly', 'pro_monthly')),
  quoted_amount numeric(20, 6) not null check (
    (plan = 'basic_monthly' and quoted_amount > 9.99 and quoted_amount < 10.00)
    or (plan = 'pro_monthly' and quoted_amount > 19.99 and quoted_amount < 20.00)
  ),
  status text not null default 'open'
    check (status in ('open', 'paid', 'expired', 'cancelled')),
  created_at timestamptz not null default now(),
  expires_at timestamptz not null default (now() + interval '30 minutes'),
  paid_at timestamptz,
  payment_id uuid references public.payments(id),
  check (expires_at > created_at)
);

create unique index if not exists payment_intents_open_amount_idx
  on public.payment_intents (quoted_amount) where status = 'open';
create index if not exists payment_intents_user_created_idx
  on public.payment_intents (user_id, created_at desc);
create index if not exists payment_intents_open_expiry_idx
  on public.payment_intents (expires_at) where status = 'open';
create index if not exists payment_intents_amount_created_idx
  on public.payment_intents (quoted_amount, created_at);

alter table public.payment_intents enable row level security;
revoke all on public.payment_intents from public, anon, authenticated;
grant select on public.payment_intents to authenticated;
grant all on public.payment_intents to service_role;

drop policy if exists "Payment intents are readable by owner" on public.payment_intents;
create policy "Payment intents are readable by owner"
  on public.payment_intents for select to authenticated
  using ((select auth.uid()) = user_id);

-- Nullable only to support manual review of legacy/unmatched transfers.
alter table public.payments
  add column if not exists intent_id uuid references public.payment_intents(id),
  add column if not exists block_timestamp timestamptz,
  add column if not exists review_note text;

-- Preserve legacy rows without manufacturing an admin identity or note. This
-- constraint still applies to every new/updated row; audit before validation.
do $$
begin
  if not exists (
    select 1 from pg_catalog.pg_constraint
    where conrelid = 'public.payments'::regclass and conname = 'payments_verified_admin_review_check'
  ) then
    alter table public.payments add constraint payments_verified_admin_review_check
      check (status <> 'verified' or intent_id is not null or (
        reviewed_by is not null and review_note is not null and btrim(review_note) <> ''
      )) not valid;
  end if;
end;
$$;
create index if not exists payments_intent_idx on public.payments (intent_id);
create unique index if not exists payments_one_verified_per_intent_idx
  on public.payments (intent_id) where status = 'verified' and intent_id is not null;

-- Defense in depth for the later verifier: a submitter cannot become the
-- beneficiary of someone else's intent. The backend must persist its owner's
-- user_id, lock/consume the intent, and activate that owner in one transaction.
-- block_timestamp comes from the Base block, never the request/verification time.
create or replace function public.enforce_payment_intent()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
declare
  intent public.payment_intents%rowtype;
begin
  if new.intent_id is null then
    return new; -- Legacy/unmatched payments require explicit admin handling.
  end if;

  select * into intent from public.payment_intents
    where id = new.intent_id for update;
  if not found then
    raise exception 'Payment intent does not exist' using errcode = '23503';
  end if;
  if new.user_id is distinct from intent.user_id
    or new.plan is distinct from intent.plan
    or new.expected_amount is distinct from intent.quoted_amount then
    raise exception 'Payment must match the intent owner, plan and quoted amount'
      using errcode = '23514';
  end if;

  -- Swept expired intents remain payable by transfers mined during their window.
  -- Paid intents cannot pay a second hash; annotations on a verified row are OK.
  if new.status = 'verified' and (
    tg_op = 'INSERT' or old.status is distinct from 'verified'
    or new.intent_id is distinct from old.intent_id
  ) then
    if intent.status not in ('open', 'expired') then
      raise exception 'Verification requires an unconsumed, uncancelled payment intent'
        using errcode = '23514';
    end if;
  end if;
  if new.status = 'verified' and (
    new.block_timestamp is null or not isfinite(new.block_timestamp)
    or new.block_timestamp < intent.created_at or new.block_timestamp > intent.expires_at
  ) then
    raise exception 'Payment block timestamp must fall within the intent window'
      using errcode = '23514';
  end if;
  if new.status = 'verified' and new.received_amount is distinct from intent.quoted_amount then
    raise exception 'Received amount must exactly match the intent quote'
      using errcode = '23514';
  end if;
  return new;
end;
$$;

revoke all on function public.enforce_payment_intent() from public, anon, authenticated;
grant execute on function public.enforce_payment_intent() to service_role;
drop trigger if exists enforce_payment_intent on public.payments;
create trigger enforce_payment_intent
  before insert or update on public.payments
  for each row execute function public.enforce_payment_intent();

-- The quote service calls this RPC, rather than a racy SELECT then INSERT.
-- Serialize candidates by their exact micro-USDC amount. All statuses count
-- toward the rolling 24-hour cooldown; the partial index also blocks old opens.
create or replace function public.reserve_payment_intent(
  p_user_id uuid, p_plan text, p_quoted_amount numeric
)
returns setof public.payment_intents
language plpgsql
security definer
set search_path = ''
as $$
begin
  if p_quoted_amount is null or not (
    (p_plan = 'basic_monthly' and p_quoted_amount > 9.99 and p_quoted_amount < 10.00)
    or (p_plan = 'pro_monthly' and p_quoted_amount > 19.99 and p_quoted_amount < 20.00)
  ) or p_quoted_amount <> round(p_quoted_amount, 6) then
    raise exception 'Invalid payment intent quote' using errcode = '22023';
  end if;
  perform pg_catalog.pg_advisory_xact_lock(771805, (p_quoted_amount * 1000000)::integer);
  if exists (
    select 1 from public.payment_intents
    where quoted_amount = p_quoted_amount and created_at >= now() - interval '24 hours'
  ) then
    raise exception 'Payment quote amount is within its 24-hour cooldown'
      using errcode = '23505';
  end if;
  return query insert into public.payment_intents (user_id, plan, quoted_amount)
    values (p_user_id, p_plan, p_quoted_amount) returning *;
end;
$$;

revoke all on function public.reserve_payment_intent(uuid, text, numeric) from public, anon, authenticated;
grant execute on function public.reserve_payment_intent(uuid, text, numeric) to service_role;

-- UUID-derived codes contain 122 random bits and are safe in Telegram deep links.
-- Only the backend may issue, inspect, or consume a code. Consumption must be an
-- atomic UPDATE ... WHERE used_at IS NULL AND expires_at > now() RETURNING ... .
create table if not exists public.telegram_link_codes (
  code text primary key default replace(gen_random_uuid()::text, '-', '')
    check (code ~ '^[0-9a-f]{32}$'),
  user_id uuid not null references auth.users(id) on delete cascade,
  expires_at timestamptz not null default (now() + interval '15 minutes'),
  used_at timestamptz
);

create index if not exists telegram_link_codes_user_idx
  on public.telegram_link_codes (user_id);
create index if not exists telegram_link_codes_unused_expiry_idx
  on public.telegram_link_codes (expires_at) where used_at is null;

alter table public.telegram_link_codes enable row level security;
revoke all on public.telegram_link_codes from public, anon, authenticated;
grant all on public.telegram_link_codes to service_role;

-- Existing owner UPDATE/INSERT policies must not allow self-granted access.
-- Keep this SECURITY INVOKER: current_user must be the actual executing role.
-- Definer expiry functions below run as the trusted migration owner (postgres).
create or replace function public.protect_profile_entitlements()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
begin
  if current_user in ('postgres', 'supabase_admin', 'service_role') then
    return new;
  end if;

  if tg_op = 'INSERT' then
    if new.plan is not null
      or new.subscription_status is distinct from 'free'
      or new.subscription_started_at is not null
      or new.subscription_expires_at is not null
      or new.telegram_chat_id is not null then
      raise exception 'Subscription and Telegram fields are managed by the service'
        using errcode = '42501';
    end if;
  elsif new.plan is distinct from old.plan
    or new.subscription_status is distinct from old.subscription_status
    or new.subscription_started_at is distinct from old.subscription_started_at
    or new.subscription_expires_at is distinct from old.subscription_expires_at
    or new.telegram_chat_id is distinct from old.telegram_chat_id then
    raise exception 'Subscription and Telegram fields are managed by the service'
      using errcode = '42501';
  end if;
  return new;
end;
$$;

revoke all on function public.protect_profile_entitlements() from public, anon, authenticated;
drop trigger if exists protect_profile_entitlements on public.profiles;
create trigger protect_profile_entitlements
  before insert or update on public.profiles
  for each row execute function public.protect_profile_entitlements();

-- No user_id parameter: authenticated callers can only expire their own row.
create or replace function public.refresh_my_subscription_status()
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.profiles
    set subscription_status = 'expired'
    where id = (select auth.uid())
      and subscription_status = 'active'
      and subscription_expires_at < now();
end;
$$;

revoke all on function public.refresh_my_subscription_status() from public, anon, authenticated;
grant execute on function public.refresh_my_subscription_status() to authenticated;

-- Called by the daily service-role worker; returns the number of expired rows.
create or replace function public.sweep_expired_subscriptions()
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  expired_count integer;
begin
  update public.profiles
    set subscription_status = 'expired'
    where subscription_status = 'active'
      and subscription_expires_at < now();
  get diagnostics expired_count = row_count;
  return expired_count;
end;
$$;

revoke all on function public.sweep_expired_subscriptions() from public, anon, authenticated;
grant execute on function public.sweep_expired_subscriptions() to service_role;

-- Daily worker and checkout maintenance. Expiration does not invalidate a
-- transfer mined on time; the verifier matches amount AND the block-time window.
create or replace function public.sweep_expired_payment_intents()
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  expired_count integer;
begin
  update public.payment_intents set status = 'expired'
    where status = 'open' and expires_at < now();
  get diagnostics expired_count = row_count;
  return expired_count;
end;
$$;

revoke all on function public.sweep_expired_payment_intents() from public, anon, authenticated;
grant execute on function public.sweep_expired_payment_intents() to service_role;

commit;
