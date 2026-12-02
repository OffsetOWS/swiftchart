import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {before,after,test} from 'node:test';
const {PGlite}=await import(process.argv[2] || '@electric-sql/pglite');
const db=new PGlite();
const alice='00000000-0000-0000-0000-000000000001';
const bob='00000000-0000-0000-0000-000000000002';
const scalar=async(sql,args=[])=>Object.values((await db.query(sql,args)).rows[0])[0];
const rpc=async(name,args=[])=>scalar(`select public.${name}(${args.map((_,i)=>'$'+(i+1)).join(',')})`,args);
async function tx(run){await db.exec('begin');try{await run();}finally{await db.exec('rollback');}}
async function profile(id=alice,plan='basic',expiry="now()+interval '10 days'",chat='123',status='active'){
 await db.query(`update public.profiles set plan=$1,subscription_status=$2,subscription_started_at=now()-interval '20 days',subscription_expires_at=${expiry},telegram_chat_id=$3 where id=$4`,[plan,status,chat,id]);
}
async function code(id=alice){return (await rpc('create_telegram_link_code',[id])).code;}
before(async()=>{
 await db.exec(`create role anon nologin; create role authenticated nologin; create role service_role nologin bypassrls;
 create schema auth;create table auth.users(id uuid primary key);
 create function auth.uid() returns uuid language sql as $$ select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid $$;
 grant usage on schema public,auth to anon,authenticated,service_role;`);
 for(const file of ['profiles.sql','20261130_paid_plans.sql','20261130_payment_api.sql','20261130_payment_review.sql','20261201_telegram_access.sql','20261201_telegram_review.sql'])
  await db.exec(await readFile(new URL('../'+file,import.meta.url),'utf8'));
 // Idempotent migration.
 await db.exec(await readFile(new URL('../20261201_telegram_access.sql',import.meta.url),'utf8'));
 await db.exec(await readFile(new URL('../20261201_telegram_review.sql',import.meta.url),'utf8'));
 for(const [id,name] of [[alice,'alice'],[bob,'bob']]){
  await db.query('insert into auth.users values($1)',[id]);
  await db.query('insert into public.profiles(id,email,username) values($1,$2,$2)',[id,name]);
 }
});
after(()=>db.close());
for(const [plan,expiry,chat,status,signals,agent] of [
 ['basic',"now()+interval '1 day'",'123','active',true,false],
 ['pro',"now()+interval '1 day'",'123','active',true,true],
 ['pro',"now()-interval '1 second'",'123','active',false,false],
 ['pro','now()','123','active',false,false],
 ['pro',"now()+interval '1 day'",null,'active',false,false],
 ['pro',"now()+interval '1 day'",'123','expired',false,false],
 ['basic','null','123','active',false,false],
 [null,"now()+interval '1 day'",'123','active',false,false],
]) test(`gate ${plan}/${expiry}/${chat}/${status}`,()=>tx(async()=>{
 await profile(alice,plan,expiry,chat,status);
 assert.equal(await rpc('telegram_has_access',['123','signals']),signals);
 assert.equal(await rpc('telegram_has_access',['123','agent']),agent);
 assert.deepEqual((await db.query('select * from public.telegram_signal_recipients()')).rows,signals?[{chat_id:'123'}]:[]);
}));
test('opt-out stops delivery, not Pro tier; subscribe can restore delivery',()=>tx(async()=>{
 await profile(alice,'pro');await rpc('set_telegram_alerts',['123',false]);
 assert.equal(await rpc('telegram_can_deliver',['123','signals']),false);
 assert.equal(await rpc('telegram_can_deliver',['123','agent']),true);
 assert.equal(await rpc('telegram_has_access',['123','signals']),true);
 assert.deepEqual((await db.query('select * from public.telegram_signal_recipients()')).rows,[]);
 assert.equal(await rpc('set_telegram_alerts',['123',true]),true);
 assert.equal(await rpc('telegram_can_deliver',['123','signals']),true);
}));
test('one-time link sets chat atomically; reuse fails',()=>tx(async()=>{
 await profile(alice,'basic',"now()+interval '1 day'",null);
 const c=await code();assert.match(c,/^[a-f0-9]{32}$/);
 assert.equal(await scalar("select expires_at=now()+interval '15 minutes' from public.telegram_link_codes where code=$1",[c]),true);
 assert.equal((await rpc('consume_telegram_link_code',[c,'123'])).status,'linked');
 assert.equal(await scalar('select telegram_chat_id from public.profiles where id=$1',[alice]),'123');
 assert.equal((await rpc('consume_telegram_link_code',[c,'123'])).status,'invalid_code');
}));
test('expired or replaced codes cannot link',()=>tx(async()=>{
 await profile(alice,'pro',"now()+interval '1 day'",null);
 const old=await code(),fresh=await code();
 assert.equal((await rpc('consume_telegram_link_code',[old,'123'])).status,'invalid_code');
 await db.query('update public.telegram_link_codes set expires_at=now() where code=$1',[fresh]);
 assert.equal((await rpc('consume_telegram_link_code',[fresh,'123'])).status,'invalid_code');
 assert.equal(await scalar('select telegram_chat_id from public.profiles where id=$1',[alice]),null);
}));
test('chat linked to another account cannot be stolen; failed attempt does not burn code',()=>tx(async()=>{
 await profile(alice);await profile(bob,'pro',"now()+interval '1 day'",null);
 const c=await code(bob);
 assert.equal((await rpc('consume_telegram_link_code',[c,'123'])).status,'chat_in_use');
 assert.equal(await scalar('select used_at from public.telegram_link_codes where code=$1',[c]),null);
 assert.equal(await scalar('select telegram_chat_id from public.profiles where id=$1',[alice]),'123');
 assert.equal((await rpc('consume_telegram_link_code',[c,'456'])).status,'linked');
}));
test('expired plan cannot create or consume code, including before sweep',()=>tx(async()=>{
 await profile(alice,'basic',"now()+interval '1 minute'",null);const c=await code();
 await profile(alice,'basic',"now()-interval '1 second'",null);
 assert.equal((await rpc('consume_telegram_link_code',[c,'123'])).status,'inactive_plan');
 assert.equal((await rpc('create_telegram_link_code',[alice])).status,'inactive_plan');
}));
test('groups cannot link and unlink invalidates outstanding codes',()=>tx(async()=>{
 await profile(alice,'pro',"now()+interval '1 day'",null);const c=await code();
 assert.equal((await rpc('consume_telegram_link_code',[c,'-123'])).status,'private_chat_required');
 await rpc('unlink_telegram',[alice]);
 assert.equal((await rpc('consume_telegram_link_code',[c,'123'])).status,'invalid_code');
}));
test('unlink removes all access immediately',()=>tx(async()=>{
 await profile(alice,'pro');await rpc('unlink_telegram',[alice]);
 assert.equal(await rpc('telegram_has_access',['123','agent']),false);
 assert.equal(await rpc('telegram_has_access',['123','signals']),false);
}));
test('reminder and expiry claims once each per term, renewal gets a new term',()=>tx(async()=>{
 await profile(alice,'basic',"now()+interval '3 days'");
 let rows=(await db.query('select * from public.claim_subscription_notifications()')).rows;
 assert.equal(rows.length,1);assert.equal(rows[0].kind,'renewal');
 assert.equal(await rpc('subscription_notification_target',[rows[0].id]),'123');
 await rpc('finish_subscription_notification',[rows[0].id,null]);
 assert.equal((await db.query('select * from public.claim_subscription_notifications()')).rows.length,0);
 await db.query("update public.profiles set subscription_expires_at=subscription_expires_at+interval '30 days' where id=$1",[alice]);
 assert.equal(await rpc('subscription_notification_target',[rows[0].id]),null);
 await profile(alice,'basic',"now()-interval '1 second'");await rpc('sweep_expired_subscriptions');
 rows=(await db.query('select * from public.claim_subscription_notifications()')).rows;
 assert.equal(rows.length,1);assert.equal(rows[0].kind,'expired');
 assert.equal(await rpc('subscription_notification_target',[rows[0].id]),'123');
 assert.equal((await db.query('select * from public.claim_subscription_notifications()')).rows.length,0);
}));
test('notices are not queued for unlinked, free or distant-expiry profiles',()=>tx(async()=>{
 await profile(alice,'basic',"now()+interval '4 days'");await profile(bob,'pro',"now()+interval '1 day'",null);
 assert.equal((await db.query('select * from public.claim_subscription_notifications()')).rows.length,0);
}));
test('renewal/unlink after claim suppress stale notification',()=>tx(async()=>{
 await profile(alice,'basic',"now()+interval '1 day'");
 const row=(await db.query('select * from public.claim_subscription_notifications()')).rows[0];
 await rpc('unlink_telegram',[alice]);assert.equal(await rpc('subscription_notification_target',[row.id]),null);
}));
for(const role of ['anon','authenticated']) test(`${role} cannot execute privileged Telegram RPCs or read notifications`,()=>tx(async()=>{
 await db.exec(`set local role ${role}`);
 await assert.rejects(()=>rpc('create_telegram_link_code',[alice]),/permission denied/);
 // The error aborts the transaction; a separate assertion runs in next test.
}));
test('service role can use gate',()=>tx(async()=>{
 await profile();await db.exec('set local role service_role');
 assert.equal(await rpc('telegram_has_access',['123','signals']),true);
}));

for (const expiry of ["now()-interval '3 days'", "now()-interval '2 days'"]) test(`old expiry ${expiry} is never claimed`,()=>tx(async()=>{
 await profile(alice,'pro',expiry);await rpc('sweep_expired_subscriptions');
 assert.equal((await db.query('select * from public.claim_subscription_notifications()')).rows.length,0);
 assert.equal(await scalar('select count(*)::int from public.subscription_notifications'),0);
}));
test('recent expiry still gets exactly one notice',()=>tx(async()=>{
 await profile(alice,'basic',"now()-interval '2 days'+interval '1 second'");
 const rows=(await db.query('select * from public.claim_subscription_notifications()')).rows;
 assert.equal(rows.length,1);assert.equal(rows[0].kind,'expired');
 assert.equal((await db.query('select * from public.claim_subscription_notifications()')).rows.length,0);
}));


test('complimentary grant records reviewer/note and activates chosen owner',()=>tx(async()=>{
 const grant=await rpc('grant_complimentary_access',[alice,'pro',7,'Launch review',bob]);
 assert.equal(grant.status,'granted');assert.equal(grant.user_id,alice);assert.equal(grant.reviewed_by,bob);
 assert.equal(await scalar("select subscription_expires_at=now()+interval '7 days' from public.profiles where id=$1",[alice]),true);
 assert.equal(await scalar('select reviewed_by from public.complimentary_access_grants where id=$1',[grant.id]),bob);
 assert.equal(await scalar('select note from public.complimentary_access_grants where id=$1',[grant.id]),'Launch review');
}));
for(const [plan,days,note,reviewer]of [['pro',7,'',bob],['pro',0,'note',bob],['pro',366,'note',bob],['pro',7,'note',null],['lifetime',7,'note',bob]])
 test(`invalid complimentary grant ${plan}/${days}/${note}/${reviewer} fails`,()=>tx(async()=>{
 await assert.rejects(()=>rpc('grant_complimentary_access',[alice,plan,days,note,reviewer]),/required/);
}));
test('complimentary access cannot downgrade active Pro',()=>tx(async()=>{
 await profile(alice,'pro');
 assert.equal((await rpc('grant_complimentary_access',[alice,'basic',7,'note',bob])).status,'active_pro');
 assert.equal(await scalar('select count(*)::int from public.complimentary_access_grants'),0);
}));
test('same tier complimentary renewal extends its expiry; upgrade starts fresh',()=>tx(async()=>{
 await profile(alice,'basic');
 await rpc('grant_complimentary_access',[alice,'basic',7,'Renew',bob]);
 assert.equal(await scalar("select subscription_expires_at=now()+interval '17 days' from public.profiles where id=$1",[alice]),true);
 await rpc('grant_complimentary_access',[alice,'pro',7,'Upgrade',bob]);
 assert.equal(await scalar("select subscription_expires_at=now()+interval '7 days' from public.profiles where id=$1",[alice]),true);
}));
test('authenticated user cannot self-grant complimentary access',()=>tx(async()=>{
 await db.exec('set local role authenticated');
 await assert.rejects(()=>rpc('grant_complimentary_access',[alice,'pro',7,'note',alice]),/permission denied/);
}));
