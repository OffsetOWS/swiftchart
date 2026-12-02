do $smoke$
declare
  payer uuid := gen_random_uuid();
  claimant uuid := gen_random_uuid();
  reviewer uuid := gen_random_uuid();
  quote public.payment_intents;
  old_quote public.payment_intents;
  fresh_quote public.payment_intents;
  payment public.payments;
  term timestamptz;
  link_code text;
  outcome jsonb;
  hash text;
  passed text[] := array[]::text[];
begin
  begin
    insert into auth.users(id,email) values
      (payer,'staging-payer-'||payer||'@example.test'),
      (claimant,'staging-claimant-'||claimant||'@example.test'),
      (reviewer,'staging-reviewer-'||reviewer||'@example.test');
    insert into public.profiles(id,email,username)
      select id,email,'staging-'||id from auth.users where id in(payer,claimant,reviewer);

    select * into quote from public.reserve_payment_intent(payer,'pro_monthly',19.991234);
    begin
      perform public.reserve_payment_intent(claimant,'pro_monthly',19.991234);
      raise exception 'duplicate quote accepted';
    exception when unique_violation then null; end;
    passed := array_append(passed,'open quote amount uniqueness');

    update public.payment_intents set created_at=now()-interval '1 hour',
      expires_at=now()-interval '30 minutes' where id=quote.id;
    perform public.sweep_expired_payment_intents();
    assert (select status='expired' from public.payment_intents where id=quote.id), 'intent sweep failed';
    hash := '0x'||replace(gen_random_uuid()::text,'-','')||replace(gen_random_uuid()::text,'-','');
    payment := public.record_payment_decision(p_submitter=>claimant,p_plan=>'pro_monthly',
      p_transaction_hash=>hash,p_status=>'verified',p_received_amount=>19.991234,
      p_block_number=>123,p_block_timestamp=>now()-interval '45 minutes',p_intent_id=>quote.id);
    assert payment.status='verified' and payment.user_id=payer, 'late verification credited wrong user';
    assert (select status='paid' and payment_id=payment.id from public.payment_intents where id=quote.id), 'intent not paid atomically';
    assert (select plan='pro' and subscription_status='active' and subscription_expires_at>now() from public.profiles where id=payer), 'owner not activated';
    assert (select plan is null and subscription_status='free' from public.profiles where id=claimant), 'submitter got access';
    passed := array_append(passed,'on-time mined payment verified after expiry credits only intent owner');

    select subscription_expires_at into term from public.profiles where id=payer;
    perform public.record_payment_decision(p_submitter=>payer,p_plan=>'pro_monthly',p_transaction_hash=>hash,p_status=>'pending');
    assert (select subscription_expires_at=term from public.profiles where id=payer), 'repeat extended expiry';
    assert (select count(*)=2 from public.payment_claims where payment_id=payment.id), 'repeat claimant missing';
    passed := array_append(passed,'terminal resubmission idempotency and distinct claimants');
    begin
      perform public.reserve_payment_intent(claimant,'pro_monthly',19.991234);
      raise exception 'paid amount reused within cooldown';
    exception when unique_violation then null; end;
    passed := array_append(passed,'24-hour cooldown includes paid quotes');

    insert into public.payment_intents(user_id,plan,quoted_amount,created_at,expires_at,status)
      values(claimant,'basic_monthly',9.991234,now()-interval '1 hour',now()-interval '30 minutes','expired') returning * into quote;
    hash := '0x'||replace(gen_random_uuid()::text,'-','')||replace(gen_random_uuid()::text,'-','');
    payment := public.record_payment_decision(p_submitter=>payer,p_plan=>'basic_monthly',p_transaction_hash=>hash,
      p_status=>'verified',p_received_amount=>9.991234,p_block_number=>124,
      p_block_timestamp=>now()-interval '1 minute',p_intent_id=>quote.id);
    assert payment.status='needs_review', 'after-window payment auto-verified';
    assert (select plan is null from public.profiles where id=claimant), 'expired intent owner activated';
    passed := array_append(passed,'payment mined after expiry requires review');

    insert into public.payment_intents(user_id,plan,quoted_amount,created_at,expires_at,status)
      values(payer,'pro_monthly',19.991235,now()-interval '25 hours',now()-interval '24 hours 30 minutes','expired') returning * into old_quote;
    select * into fresh_quote from public.reserve_payment_intent(claimant,'pro_monthly',19.991235);
    hash := '0x'||replace(gen_random_uuid()::text,'-','')||replace(gen_random_uuid()::text,'-','');
    payment := public.record_payment_decision(p_submitter=>claimant,p_plan=>'pro_monthly',p_transaction_hash=>hash,
      p_status=>'verified',p_received_amount=>19.991235,p_block_number=>125,
      p_block_timestamp=>now()-interval '24 hours 45 minutes',p_intent_id=>old_quote.id);
    assert payment.status='verified' and payment.user_id=payer and payment.intent_id=old_quote.id, 'new owner stole old amount';
    assert (select status='open' from public.payment_intents where id=fresh_quote.id), 'new quote consumed';
    assert (select plan is null from public.profiles where id=claimant), 'new quote owner activated';
    passed := array_append(passed,'reused amount matches old block-time window rather than new owner');

    hash := '0x'||replace(gen_random_uuid()::text,'-','')||replace(gen_random_uuid()::text,'-','');
    payment := public.record_payment_decision(p_submitter=>claimant,p_plan=>'pro_monthly',p_transaction_hash=>hash,p_status=>'needs_review',p_received_amount=>19.98);
    perform public.record_payment_decision(p_submitter=>payer,p_plan=>'pro_monthly',p_transaction_hash=>hash,p_status=>'pending');
    begin
      perform public.record_payment_decision(p_submitter=>claimant,p_plan=>'pro_monthly',p_transaction_hash=>hash,
        p_status=>'verified',p_reviewed_by=>reviewer,p_review_note=>'staging smoke');
      raise exception 'manual approval without beneficiary accepted';
    exception when invalid_parameter_value then null; end;
    begin
      update public.payments set status='verified',intent_id=null,reviewed_by=null where id=payment.id;
      raise exception 'manual approval without reviewer accepted';
    exception when check_violation then null; end;
    payment := public.record_payment_decision(p_submitter=>claimant,p_plan=>'pro_monthly',p_transaction_hash=>hash,
      p_status=>'verified',p_reviewed_by=>reviewer,p_review_note=>'staging smoke selected payer',p_beneficiary=>payer);
    assert payment.status='verified' and payment.user_id=payer and payment.intent_id is null and payment.reviewed_by=reviewer, 'manual approval beneficiary incorrect';
    assert (select plan is null from public.profiles where id=claimant), 'first claimant got manual access';
    assert (select count(*)=2 from public.payment_claims where payment_id=payment.id), 'manual claimants missing';
    passed := array_append(passed,'manual review requires beneficiary and reviewer; chosen payer alone credited');

    update public.profiles set telegram_chat_id='770000000001' where id=payer;
    assert public.telegram_has_access('770000000001','signals') and public.telegram_has_access('770000000001','agent'), 'Pro gate failed';
    update public.profiles set plan='basic',subscription_status='active',subscription_expires_at=now()+interval '10 days',telegram_chat_id='770000000002' where id=reviewer;
    assert public.telegram_has_access('770000000002','signals') and not public.telegram_has_access('770000000002','agent'), 'Basic gate failed';
    assert not public.telegram_has_access('770000000003','signals') and not public.telegram_has_access('770000000003','agent'), 'unlinked gate failed';
    passed := array_append(passed,'Pro both; Basic signals only; unlinked neither');

    perform public.unlink_telegram(payer);
    outcome := public.create_telegram_link_code(payer); link_code := outcome->>'code';
    assert outcome->>'status'='created', 'link creation failed';
    outcome := public.consume_telegram_link_code(link_code,'770000000001');
    assert outcome->>'status'='linked', 'link consumption failed';
    outcome := public.consume_telegram_link_code(link_code,'770000000001');
    assert outcome->>'status'='invalid_code', 'link reuse succeeded';
    perform public.unlink_telegram(reviewer);
    outcome := public.create_telegram_link_code(reviewer); link_code := outcome->>'code';
    outcome := public.consume_telegram_link_code(link_code,'770000000001');
    assert outcome->>'status'='chat_in_use', 'chat link stolen';
    update public.telegram_link_codes set expires_at=now()-interval '1 second' where telegram_link_codes.code=link_code;
    outcome := public.consume_telegram_link_code(link_code,'770000000002');
    assert outcome->>'status'='invalid_code', 'expired code succeeded';
    passed := array_append(passed,'link reuse, expiry and chat conflict fail safely');

    update public.profiles set subscription_expires_at=now()-interval '1 second' where id=payer;
    assert not public.telegram_has_access('770000000001','signals') and not public.telegram_has_access('770000000001','agent'), 'expiry gap allowed access';
    assert not exists(select 1 from public.telegram_signal_recipients() where chat_id='770000000001'), 'expired recipient returned';
    passed := array_append(passed,'expiry denies access before daily sweep');
    perform public.sweep_expired_subscriptions();
    assert (select subscription_status='expired' from public.profiles where id=payer), 'subscription sweep failed';
    assert (select count(*)=1 from public.claim_subscription_notifications()), 'expiry notice missing';
    assert (select count(*)=0 from public.claim_subscription_notifications()), 'notice duplicate';
    update public.profiles set subscription_status='expired',subscription_expires_at=now()-interval '3 days',telegram_chat_id='770000000002' where id=reviewer;
    assert (select count(*)=0 from public.claim_subscription_notifications()), 'historical notice claimed';
    passed := array_append(passed,'once-per-term expiry notice and no historical backlog');

    raise exception using errcode='P9001',message='rollback synthetic staging smoke fixtures';
  exception when sqlstate 'P9001' then null;
  end;
  perform set_config('swiftchart.staging_smoke_results',array_to_json(passed)::text,false);
end;
$smoke$;
select current_setting('swiftchart.staging_smoke_results')::json as passed_checks;
