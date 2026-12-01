-- Stage 4. Review/apply after all 20261130 payment migrations. No live apply.
begin;

alter table public.profiles add column if not exists telegram_alerts_enabled boolean not null default true;

create or replace function public.protect_profile_entitlements()
returns trigger language plpgsql security invoker set search_path = '' as $$
begin
  if current_user in ('postgres','supabase_admin','service_role') then return new; end if;
  if tg_op = 'INSERT' then
    if new.plan is not null or new.subscription_status is distinct from 'free'
      or new.subscription_started_at is not null or new.subscription_expires_at is not null
      or new.telegram_chat_id is not null or new.telegram_alerts_enabled is distinct from true then
      raise exception 'Subscription and Telegram fields are managed by the service' using errcode='42501';
    end if;
  elsif new.plan is distinct from old.plan or new.subscription_status is distinct from old.subscription_status
    or new.subscription_started_at is distinct from old.subscription_started_at
    or new.subscription_expires_at is distinct from old.subscription_expires_at
    or new.telegram_chat_id is distinct from old.telegram_chat_id
    or new.telegram_alerts_enabled is distinct from old.telegram_alerts_enabled then
    raise exception 'Subscription and Telegram fields are managed by the service' using errcode='42501';
  end if;
  return new;
end $$;

-- One predicate for delivery, commands, agent answers and link eligibility.
-- Callers must provide a linked chat. Opt-out is a delivery preference, not a tier.
create or replace function public.telegram_has_access(p_chat_id text, p_feature text)
returns boolean language sql stable security definer set search_path = '' as $$
  select exists(select 1 from public.profiles p
    where p.telegram_chat_id = p_chat_id and p.subscription_status = 'active'
      and p.subscription_expires_at > now()
      and ((p_feature='signals' and p.plan in ('basic','pro')) or (p_feature='agent' and p.plan='pro')))
$$;

create or replace function public.telegram_signal_recipients()
returns table(chat_id text) language sql stable security definer set search_path = '' as $$
  select p.telegram_chat_id from public.profiles p
  where p.telegram_alerts_enabled and public.telegram_has_access(p.telegram_chat_id,'signals')
$$;

create or replace function public.telegram_can_deliver(p_chat_id text, p_feature text)
returns boolean language sql stable security definer set search_path = '' as $$
  select public.telegram_has_access(p_chat_id,p_feature) and
    (p_feature <> 'signals' or exists(select 1 from public.profiles where telegram_chat_id=p_chat_id and telegram_alerts_enabled))
$$;

create or replace function public.create_telegram_link_code(p_user_id uuid)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare p public.profiles; c public.telegram_link_codes;
begin
  select * into p from public.profiles where id=p_user_id for update;
  if not found then return jsonb_build_object('status','no_profile'); end if;
  if p.telegram_chat_id is not null then return jsonb_build_object('status','already_linked'); end if;
  if p.subscription_status <> 'active' or p.subscription_expires_at is null
    or p.subscription_expires_at <= now() or p.plan is null or p.plan not in ('basic','pro') then
    return jsonb_build_object('status','inactive_plan');
  end if;
  update public.telegram_link_codes set used_at=now() where user_id=p_user_id and used_at is null;
  insert into public.telegram_link_codes(user_id) values(p_user_id) returning * into c;
  return jsonb_build_object('status','created','code',c.code,'expires_at',c.expires_at);
end $$;

create or replace function public.consume_telegram_link_code(p_code text, p_chat_id text)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare c public.telegram_link_codes; p public.profiles; beneficiary uuid;
begin
  if p_chat_id !~ '^[1-9][0-9]{0,19}$' then return jsonb_build_object('status','private_chat_required'); end if;
  -- Serialize competing claims for the same chat, even for different codes/users.
  perform pg_advisory_xact_lock(hashtextextended('telegram-chat:' || p_chat_id,0));
  select * into c from public.telegram_link_codes where code=p_code;
  if not found then return jsonb_build_object('status','invalid_code'); end if;
  -- Same lock order as create/unlink: profile then code; avoids deadlocks.
  select * into p from public.profiles where id=c.user_id for update;
  if not found then return jsonb_build_object('status','invalid_code'); end if;
  if exists(select 1 from public.profiles where telegram_chat_id=p_chat_id and id<>p.id) then
    return jsonb_build_object('status','chat_in_use');
  end if;
  if p.telegram_chat_id is not null and p.telegram_chat_id<>p_chat_id then
    return jsonb_build_object('status','already_linked');
  end if;
  if p.subscription_status <> 'active' or p.subscription_expires_at is null
    or p.subscription_expires_at <= now() or p.plan is null or p.plan not in ('basic','pro') then
    return jsonb_build_object('status','inactive_plan');
  end if;
  update public.telegram_link_codes set used_at=now()
    where code=p_code and used_at is null and expires_at > now() returning user_id into beneficiary;
  if not found then return jsonb_build_object('status','invalid_code'); end if;
  update public.profiles set telegram_chat_id=p_chat_id,telegram_alerts_enabled=true where id=beneficiary;
  return jsonb_build_object('status','linked','plan',p.plan,'expires_at',p.subscription_expires_at);
exception when unique_violation then
  -- Rolls back code consumption as well. Never steal another account's chat.
  return jsonb_build_object('status','chat_in_use');
end $$;

create or replace function public.unlink_telegram(p_user_id uuid)
returns void language plpgsql security definer set search_path = '' as $$
begin
  perform 1 from public.profiles where id=p_user_id for update;
  update public.profiles set telegram_chat_id=null,telegram_alerts_enabled=true where id=p_user_id;
  update public.telegram_link_codes set used_at=now() where user_id=p_user_id and used_at is null;
end $$;

create or replace function public.set_telegram_alerts(p_chat_id text,p_enabled boolean)
returns boolean language plpgsql security definer set search_path = '' as $$
begin
  if not public.telegram_has_access(p_chat_id,'signals') then return false; end if;
  update public.profiles set telegram_alerts_enabled=p_enabled where telegram_chat_id=p_chat_id;
  return found;
end $$;

-- At most one delivery attempt per expiry/notification kind. Claims are durable
-- before Telegram I/O; ambiguous failures are recorded, never blindly resent.
create table if not exists public.subscription_notifications(
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  term_expires_at timestamptz not null,
  kind text not null check(kind in ('renewal','expired')),
  claimed_at timestamptz not null default now(),
  sent_at timestamptz,
  error text,
  unique(user_id,term_expires_at,kind)
);
alter table public.subscription_notifications enable row level security;
revoke all on public.subscription_notifications from public,anon,authenticated;
grant all on public.subscription_notifications to service_role;

create or replace function public.claim_subscription_notifications()
returns table(id uuid,chat_id text,kind text,term_expires_at timestamptz)
language sql security definer set search_path = '' as $$
  with due as (
    select p.id user_id,p.subscription_expires_at expiry,
      case when p.subscription_expires_at<=now() then 'expired' else 'renewal' end kind
    from public.profiles p where p.telegram_chat_id is not null and p.plan in ('basic','pro')
      and p.subscription_expires_at is not null
      and ((p.subscription_status='active' and p.subscription_expires_at>now()
        and p.subscription_expires_at<=now()+interval '3 days')
        or (p.subscription_status in ('active','expired') and p.subscription_expires_at<=now()))
  ), claimed as (
    insert into public.subscription_notifications(user_id,term_expires_at,kind)
      select user_id,expiry,kind from due on conflict(user_id,term_expires_at,kind) do nothing
      returning *
  ) select c.id,p.telegram_chat_id,c.kind,c.term_expires_at from claimed c
    join public.profiles p on p.id=c.user_id
$$;

-- Recheck immediately before the control message: renewed/unlinked users must
-- not receive stale expiry messages from an earlier claim.
create or replace function public.subscription_notification_target(p_id uuid)
returns text language sql stable security definer set search_path = '' as $$
  select p.telegram_chat_id from public.subscription_notifications n join public.profiles p on p.id=n.user_id
    where n.id=p_id and n.sent_at is null and n.error is null
      and p.subscription_expires_at=n.term_expires_at and p.telegram_chat_id is not null
      and ((n.kind='renewal' and public.telegram_has_access(p.telegram_chat_id,'signals'))
        or (n.kind='expired' and p.subscription_expires_at<=now() and p.subscription_status in ('active','expired')))
$$;

create or replace function public.finish_subscription_notification(p_id uuid,p_error text default null)
returns void language sql security definer set search_path = '' as $$
  update public.subscription_notifications set sent_at=case when p_error is null then now() end,
    error=left(p_error,240) where id=p_id and sent_at is null and error is null
$$;

-- Pin every new RPC to service_role; owner RLS cannot mint codes or self-link.
do $$ declare signature text; begin
  foreach signature in array array[
    'telegram_has_access(text,text)','telegram_signal_recipients()','telegram_can_deliver(text,text)',
    'create_telegram_link_code(uuid)','consume_telegram_link_code(text,text)','unlink_telegram(uuid)',
    'set_telegram_alerts(text,boolean)','claim_subscription_notifications()',
    'subscription_notification_target(uuid)','finish_subscription_notification(uuid,text)'
  ] loop
    execute 'revoke all on function public.' || signature || ' from public,anon,authenticated';
    execute 'grant execute on function public.' || signature || ' to service_role';
  end loop;
end $$;
notify pgrst,'reload schema';
commit;
