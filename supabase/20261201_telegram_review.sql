-- Stage 4 review: skip historical expiry notices; no live application.
begin;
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
        or (p.subscription_status in ('active','expired') and p.subscription_expires_at<=now()
        and p.subscription_expires_at>now()-interval '2 days'))
  ), claimed as (
    insert into public.subscription_notifications(user_id,term_expires_at,kind)
      select user_id,expiry,kind from due on conflict(user_id,term_expires_at,kind) do nothing
      returning *
  ) select c.id,p.telegram_chat_id,c.kind,c.term_expires_at from claimed c
    join public.profiles p on p.id=c.user_id
$$;

revoke all on function public.claim_subscription_notifications() from public,anon,authenticated;
grant execute on function public.claim_subscription_notifications() to service_role;
-- Launch hard-paywall administration. This is part of the fifth migration so
-- staging/production replay the same five reviewed, idempotent files in order.
create table if not exists public.complimentary_access_grants (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id),
  plan text not null check (plan in ('basic','pro')),
  days integer not null check (days between 1 and 365),
  note text not null check (length(btrim(note)) between 1 and 2000),
  reviewed_by uuid not null references auth.users(id),
  granted_at timestamptz not null default now(),
  previous_plan text,
  previous_status text,
  previous_expires_at timestamptz,
  expires_at timestamptz not null
);
alter table public.complimentary_access_grants enable row level security;
revoke all on public.complimentary_access_grants from public,anon,authenticated;
grant all on public.complimentary_access_grants to service_role;

create or replace function public.grant_complimentary_access(
  p_user_id uuid,p_plan text,p_days integer,p_note text,p_reviewed_by uuid)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare p public.profiles; expiry timestamptz; grant_id uuid;
begin
  if p_reviewed_by is null or p_plan not in ('basic','pro') or p_plan is null
    or p_days is null or p_days not between 1 and 365 or p_note is null
    or length(btrim(p_note)) not between 1 and 2000 then
    raise exception 'Reviewer, supported plan, 1-365 days and a review note are required';
  end if;
  select * into p from public.profiles where id=p_user_id for update;
  if not found then return jsonb_build_object('status','no_profile'); end if;
  if p.plan='pro' and p.subscription_status='active' and p.subscription_expires_at>now() and p_plan='basic' then
    return jsonb_build_object('status','active_pro');
  end if;
  expiry = case when p.plan=p_plan and p.subscription_status='active' and p.subscription_expires_at>now()
    then p.subscription_expires_at else now() end + make_interval(days=>p_days);
  insert into public.complimentary_access_grants(user_id,plan,days,note,reviewed_by,previous_plan,previous_status,previous_expires_at,expires_at)
    values(p_user_id,p_plan,p_days,btrim(p_note),p_reviewed_by,p.plan,p.subscription_status,p.subscription_expires_at,expiry)
    returning id into grant_id;
  update public.profiles set plan=p_plan,subscription_status='active',subscription_expires_at=expiry,
    subscription_started_at=case when p.plan=p_plan and p.subscription_status='active' and p.subscription_expires_at>now()
      then p.subscription_started_at else now() end where id=p_user_id;
  return jsonb_build_object('status','granted','id',grant_id,'user_id',p_user_id,'plan',p_plan,'expires_at',expiry,'reviewed_by',p_reviewed_by);
end $$;
revoke all on function public.grant_complimentary_access(uuid,text,integer,text,uuid) from public,anon,authenticated;
grant execute on function public.grant_complimentary_access(uuid,text,integer,text,uuid) to service_role;

-- The existing profiles bootstrap predates the paid-plan migration. Pin its
-- invoker trigger lookup path as well as the security-definer payment RPCs.
alter function public.set_profile_updated_at() set search_path = '';

notify pgrst,'reload schema';
commit;
