-- Stage 2. Apply after 20261130_paid_plans.sql; never run automatically at startup.
begin;
set local lock_timeout = '5s';

create table if not exists public.payment_rate_limits (
  key text primary key,
  window_start timestamptz not null,
  request_count integer not null
);
alter table public.payment_rate_limits enable row level security;
revoke all on public.payment_rate_limits from public, anon, authenticated;
grant all on public.payment_rate_limits to service_role;
create index if not exists payment_rate_limits_window_idx on public.payment_rate_limits (window_start);

create or replace function public.consume_payment_rate_limit(
  p_key text, p_limit integer
)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
  requests integer;
  minute_start timestamptz := date_trunc('minute', now());
begin
  if p_limit < 1 or length(p_key) > 200 then
    raise exception 'Invalid rate limit' using errcode = '22023';
  end if;
  insert into public.payment_rate_limits as limits (key, window_start, request_count)
    values (p_key, minute_start, 1)
    on conflict (key) do update set
      window_start = minute_start,
      request_count = case when limits.window_start = minute_start
        then limits.request_count + 1 else 1 end
    returning request_count into requests;
  -- Bound storage for anonymous IP buckets without a separate scheduled job.
  delete from public.payment_rate_limits where window_start < minute_start - interval '1 hour';
  return requests <= p_limit;
end;
$$;
revoke all on function public.consume_payment_rate_limit(text, integer) from public, anon, authenticated;
grant execute on function public.consume_payment_rate_limit(text, integer) to service_role;

-- One transaction owns the payment row, consumes the intent, and activates the
-- beneficiary. HTTP callers must never PATCH these three records separately.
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
  p_review_note text default null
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
  if found then
    if payment.status = 'verified' then
      if p_reviewed_by is not null and p_status = 'rejected' then
        raise exception 'A verified payment cannot be rejected' using errcode = '22023';
      end if;
      return payment;
    end if;
    -- Only pending hashes can be automatically reverified. Admin review can
    -- resolve needs_review/rejected rows, always with an audit identity/note.
    if payment.status <> 'pending' and p_reviewed_by is null then
      return payment;
    end if;
  else
    if p_reviewed_by is not null then
      raise exception 'Payment not found' using errcode = 'P0002';
    end if;
    insert into public.payments (user_id, plan, expected_amount, transaction_hash, sender_wallet)
      values (p_submitter, p_plan, case p_plan when 'basic_monthly' then 9.99 else 19.99 end,
        p_transaction_hash, p_sender_wallet) returning * into payment;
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
      -- Renewals/lower-tier purchases extend an active expiry; Basic -> Pro
      -- starts a fresh 30-day Pro term. Expired/null-dated profiles start now.
      if active_profile and (tier = profile.plan or (profile.plan = 'pro' and tier = 'basic')) then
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
revoke all on function public.record_payment_decision(uuid, text, text, text, text, numeric, bigint, timestamptz, uuid, text, uuid, text)
  from public, anon, authenticated;
grant execute on function public.record_payment_decision(uuid, text, text, text, text, numeric, bigint, timestamptz, uuid, text, uuid, text)
  to service_role;

commit;
