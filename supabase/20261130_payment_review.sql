-- Stage 2 review. Apply after 20261130_payment_api.sql; no live auto-application.
begin;
set local lock_timeout = '5s';

create table if not exists public.payment_claims (
  payment_id uuid not null references public.payments(id) on delete cascade,
  user_id uuid not null references auth.users(id) on delete cascade,
  claimed_at timestamptz not null default now(),
  primary key (payment_id, user_id)
);
alter table public.payment_claims enable row level security;
revoke all on public.payment_claims from public, anon, authenticated;
grant select on public.payment_claims to authenticated;
grant all on public.payment_claims to service_role;
drop policy if exists "Payment claims are readable by claimant" on public.payment_claims;
create policy "Payment claims are readable by claimant" on public.payment_claims
  for select to authenticated using ((select auth.uid()) = user_id);
create index if not exists payment_claims_user_idx on public.payment_claims (user_id);
create index if not exists payment_intents_window_idx
  on public.payment_intents using gist (tstzrange(created_at, expires_at, '[]'));

-- Remove the obsolete overload: it permits approvals without a beneficiary.
-- The new last argument defaults to null for automatic calls, but manual
-- approvals fail unless it is explicitly supplied and has a profile.
drop function if exists public.record_payment_decision(
  uuid, text, text, text, text, numeric, bigint, timestamptz, uuid, text, uuid, text);

create or replace function public.record_payment_decision(
  p_submitter uuid,
  p_plan text,
  p_transaction_hash text,
  p_status text,
  p_sender_wallet text default null,
  p_received_amount numeric default null,
  p_block_number bigint default null,
  p_block_timestamp timestamptz default null,
  p_intent_id uuid default null,
  p_reason text default null,
  p_reviewed_by uuid default null,
  p_review_note text default null,
  p_beneficiary uuid default null
)
returns public.payments
language plpgsql security definer set search_path = '' as $$
declare
  payment public.payments%rowtype;
  intent public.payment_intents%rowtype;
  profile public.profiles%rowtype;
  matched_count integer;
  decision text := p_status;
  reason text := p_reason;
  tier text;
  expiry_anchor timestamptz := now();
  active_profile boolean;
begin
  if p_transaction_hash !~ '^0x[0-9a-f]{64}$'
    or p_plan not in ('basic_monthly', 'pro_monthly')
    or p_status not in ('pending', 'verified', 'rejected', 'needs_review') then
    raise exception 'Invalid payment decision' using errcode = '22023';
  end if;
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended('payment:' || p_transaction_hash, 0));
  select * into payment from public.payments
    where transaction_hash = p_transaction_hash for update;
  if not found then
    if p_reviewed_by is not null then
      raise exception 'Payment not found' using errcode = 'P0002';
    end if;
    insert into public.payments (user_id, plan, expected_amount, transaction_hash, sender_wallet)
      values (p_submitter, p_plan, case p_plan when 'basic_monthly' then 9.99 else 19.99 end,
        p_transaction_hash, p_sender_wallet) returning * into payment;
  end if;

  -- Every distinct authenticated hash submitter is retained, including retries
  -- of terminal rows. Admin review is not a claim on the beneficiary's behalf.
  if p_reviewed_by is null then
    insert into public.payment_claims (payment_id, user_id) values (payment.id, p_submitter)
      on conflict (payment_id, user_id) do nothing;
  elsif p_status = 'verified' then
    if p_beneficiary is null then
      raise exception 'Manual approval requires an explicit beneficiary' using errcode = '22023';
    end if;
    select * into profile from public.profiles where id = p_beneficiary for update;
    if not found then
      raise exception 'Beneficiary has no profile' using errcode = '22023';
    end if;
    if p_review_note is null or btrim(p_review_note) = '' then
      raise exception 'Manual approval requires a review note' using errcode = '22023';
    end if;
  end if;
  if payment.status = 'verified' then
    if p_reviewed_by is not null and p_status = 'rejected' then
      raise exception 'A verified payment cannot be rejected' using errcode = '22023';
    end if;
    if p_reviewed_by is not null and p_beneficiary is distinct from payment.user_id then
      raise exception 'A verified payment cannot be reassigned' using errcode = '22023';
    end if;
    return payment;
  end if;
  if payment.status <> 'pending' and p_reviewed_by is null then
    return payment;
  end if;

  if p_reviewed_by is not null then
    if p_status not in ('verified', 'rejected') then
      raise exception 'Invalid admin decision' using errcode = '22023';
    end if;
    if p_status = 'verified' and (p_review_note is null or btrim(p_review_note) = '') then
      raise exception 'Manual approval requires a review note' using errcode = '22023';
    end if;
    if p_status = 'rejected' and (p_reason is null or btrim(p_reason) = '') then
      raise exception 'Rejection requires a reason' using errcode = '22023';
    end if;
    -- Manual overrides never manufacture an exact intent match.
    payment.intent_id := null;
    if p_status = 'verified' then
      payment.user_id := p_beneficiary;
    end if;
    payment.reviewed_by := p_reviewed_by;
    payment.review_note := p_review_note;
  elsif p_status = 'verified' then
    select count(*) into matched_count from public.payment_intents
      where quoted_amount = p_received_amount and status in ('open', 'expired')
        and created_at <= p_block_timestamp and expires_at >= p_block_timestamp;
    select * into intent from public.payment_intents
      where id = p_intent_id for update;
    if matched_count <> 1 or not found
      or intent.status not in ('open', 'expired')
      or intent.quoted_amount is distinct from p_received_amount
      or p_block_number is null or p_block_number < 0
      or p_block_timestamp is null or not isfinite(p_block_timestamp)
      or p_block_timestamp < intent.created_at or p_block_timestamp > intent.expires_at then
      decision := 'needs_review';
      reason := 'No unique, unconsumed intent matches the exact amount and block timestamp.';
    else
      payment.user_id := intent.user_id;
      payment.plan := intent.plan;
      payment.expected_amount := intent.quoted_amount;
      payment.intent_id := intent.id;
    end if;
  end if;

  if decision = 'verified' then
    select * into profile from public.profiles where id = payment.user_id for update;
    if not found then
      decision := 'needs_review';
      reason := 'Payment beneficiary has no profile. Contact support before approval.';
    else
      tier := case payment.plan when 'basic_monthly' then 'basic' else 'pro' end;
      active_profile := profile.subscription_status = 'active'
        and profile.subscription_expires_at > now() and profile.plan in ('basic', 'pro');
      if active_profile and profile.plan = 'pro' and tier = 'basic' then
        decision := 'needs_review';
        reason := 'Beneficiary has active Pro. Basic payment requires review; the Pro plan was not changed.';
      elsif active_profile and tier = profile.plan then
        expiry_anchor := profile.subscription_expires_at;
      end if;
    end if;
  end if;

  update public.payments set
    user_id = payment.user_id, plan = payment.plan, expected_amount = payment.expected_amount,
    intent_id = payment.intent_id, status = decision, rejection_reason = reason,
    sender_wallet = case when p_reviewed_by is null then p_sender_wallet
      else coalesce(p_sender_wallet, payment.sender_wallet) end,
    received_amount = coalesce(p_received_amount, payment.received_amount),
    block_number = coalesce(p_block_number, payment.block_number),
    block_timestamp = coalesce(p_block_timestamp, payment.block_timestamp),
    reviewed_by = payment.reviewed_by, review_note = payment.review_note,
    verified_at = case when decision = 'verified' then now() else null end
    where id = payment.id returning * into payment;

  if decision = 'verified' then
    if payment.intent_id is not null then
      update public.payment_intents set status = 'paid', paid_at = now(), payment_id = payment.id
        where id = payment.intent_id;
    end if;
    update public.profiles set
      plan = tier, subscription_status = 'active',
      subscription_started_at = case when active_profile and profile.plan = tier
        then coalesce(profile.subscription_started_at, now()) else now() end,
      subscription_expires_at = expiry_anchor + interval '30 days'
      where id = payment.user_id;
  end if;
  return payment;
end;
$$;
revoke all on function public.record_payment_decision(uuid, text, text, text, text, numeric, bigint, timestamptz, uuid, text, uuid, text, uuid)
  from public, anon, authenticated;
grant execute on function public.record_payment_decision(uuid, text, text, text, text, numeric, bigint, timestamptz, uuid, text, uuid, text, uuid)
  to service_role;

-- Admin-only HTTP route uses this service-role RPC in one bounded batch.
-- Nearest amounts are evidence, never automatic matches or ownership proof.
create or replace function public.payment_review_context(p_payment_ids uuid[])
returns jsonb language sql stable security definer set search_path = '' as $$
  select coalesce(jsonb_object_agg(p.id::text, jsonb_build_object(
    'claimants', (select coalesce(jsonb_agg(jsonb_build_object(
      'user_id', c.user_id, 'claimed_at', c.claimed_at) order by c.claimed_at, c.user_id), '[]'::jsonb)
      from public.payment_claims c where c.payment_id = p.id),
    'closest_intents', (select coalesce(jsonb_agg(to_jsonb(nearby) order by
      nearby.amount_difference, nearby.time_difference_seconds, nearby.id), '[]'::jsonb) from (
      select i.id, i.user_id as owner, i.plan, i.quoted_amount, i.created_at, i.expires_at, i.status,
        abs(i.quoted_amount - p.received_amount) as amount_difference,
        abs(extract(epoch from (i.created_at - p.block_timestamp))) as time_difference_seconds
      from public.payment_intents i
      where p.block_timestamp is not null and p.received_amount is not null
        and isfinite(p.block_timestamp)
        and tstzrange(i.created_at, i.expires_at, '[]') &&
          tstzrange(p.block_timestamp - interval '1 hour', p.block_timestamp + interval '1 hour', '[]')
      order by amount_difference, time_difference_seconds, i.id limit 5
    ) nearby)
  )), '{}'::jsonb) from public.payments p where p.id = any(p_payment_ids);
$$;
revoke all on function public.payment_review_context(uuid[]) from public, anon, authenticated;
grant execute on function public.payment_review_context(uuid[]) to service_role;

notify pgrst, 'reload schema';
commit;
