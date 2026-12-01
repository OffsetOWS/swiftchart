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
notify pgrst,'reload schema';
commit;
