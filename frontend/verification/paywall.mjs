import assert from 'node:assert/strict';
import {mkdir,writeFile} from 'node:fs/promises';
import {resolve} from 'node:path';
const {chromium}=await import(process.argv[2]||'playwright');
const output=resolve(process.argv[3]||'../docs/screenshots/launch-paywall');
const base=process.argv[4]||'http://127.0.0.1:5188';
const anonymous=process.argv[5]||'http://127.0.0.1:5192';
const disabled=process.argv[6]||'http://127.0.0.1:5189';
await mkdir(output,{recursive:true});
const browser=await chromium.launch({headless:true,executablePath:process.env.PLAYWRIGHT_CHROME_EXECUTABLE||(process.platform==='darwin'?'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome':undefined)});
const paths=['/app/home','/app/scan','/app/history','/app/notifications','/app/signal/example','/app/forex/EURUSD','/app/forex/currency-strength','/preview','/mobile-demo'];
const results=[];
async function scenario(width,name,run,{plan='basic',status='active',expiry=86400000,origin=base,outage=false,denyData=false}={}){
 const ctx=await browser.newContext({viewport:{width,height:900},reducedMotion:'reduce',locale:'en-GB'});
 const page=await ctx.newPage();await page.clock.install({time:new Date('2026-12-01T12:00:00Z')});
 await page.addInitScript(()=>sessionStorage.setItem('swiftchart.appSplashSeen.v1','true'));
 const state={dataCalls:0,grants:[],plan,status,expiry};const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.route('**/api/**',async route=>{
  const request=route.request();const path=new URL(request.url()).pathname;
  const json=(value,code=200)=>route.fulfill({status:code,contentType:'application/json',body:JSON.stringify(value)});
  if(path==='/api/me/plan')return outage?json({detail:'Supabase is unavailable'},503):json({plan:state.plan,status:state.status,days_left:1,expires_at:new Date(Date.parse('2026-12-01T12:00:00Z')+state.expiry).toISOString(),telegram_linked:false});
  if(path==='/api/payments/admin/access')return json({is_admin:true});
  if(path==='/api/payments/admin/submissions')return json([]);
  if(path==='/api/payments/admin/complimentary'){const body=request.postDataJSON();state.grants.push(body);state.plan=body.plan;state.status='active';state.expiry=body.days*86400000;return json({id:'grant-audit',expires_at:'2027-01-01T12:00:00Z'});}
  if(path.startsWith('/api/payments')||path.startsWith('/api/me/telegram'))return json({});
  state.dataCalls++;
  assert.ok(request.headers().authorization,`Missing bearer token on ${path}`);
  if(denyData)return json({code:'plan_required',checkout_url:base+'/app/upgrade'},402);
  return json(path.includes('paper-trades')?[]:{ideas:[],trades:[],signals:[],pending_setups:[],pairs:[],currencies:[],opportunities:[],levels:{},candles:[]});
 });
 const shot=async label=>{await page.evaluate(()=>document.fonts.ready);await page.clock.runFor(300);await page.screenshot({path:resolve(output,`${width<600?'mobile':'desktop'}-${label}.png`),fullPage:true,animations:'disabled'});};
 try{await run({page,state,shot,origin});assert.deepEqual(errors,[],name);results.push({name,width,passed:true});}finally{await ctx.close();}
}
try{
 for(const width of [1440,390]){
  await scenario(width,'unpaid blocked on every data screen',async({page,state,origin,shot})=>{
   for(const path of paths){await page.goto(origin+path);await page.waitForURL('**/app/upgrade');await page.getByRole('heading',{name:'Choose your access.'}).waitFor();}
   assert.equal(state.dataCalls,0);await shot('unpaid-checkout');
  },{plan:null,status:'free'});
  await scenario(width,'expiry gap blocks every data screen',async({page,state,origin})=>{
   for(const path of paths){await page.goto(origin+path);await page.waitForURL('**/app/upgrade');}
   assert.equal(state.dataCalls,0);
  },{expiry:-1});
  await scenario(width,'account support remain reachable and nav cannot bypass paywall',async({page,state,origin,shot})=>{
   await page.goto(origin+'/app/account');await page.getByRole('button',{name:'View plans'}).waitFor();assert.equal(await page.getByRole('button',{name:'Manage Telegram'}).count(),0);await shot('unpaid-account');
   await page.getByRole('button',{name:'Support',exact:true}).click();await page.getByRole('heading',{name:'Support',exact:true}).waitFor();
   await page.getByRole('button',{name:'Home',exact:true}).click();await page.waitForURL('**/app/upgrade');assert.equal(state.dataCalls,0);
  },{plan:null,status:'free'});
  for(const plan of ['basic','pro'])await scenario(width,`${plan} can enter Home and Scan`,async({page,state,origin,shot})=>{
   await page.goto(origin+'/app/home');await page.getByText('Latest opportunities',{exact:true}).waitFor();await shot(plan+'-home');
   await page.getByRole('button',{name:'Scan',exact:true}).last().click();await page.waitForURL(url=>url.pathname==='/app/scan');await page.getByRole('heading',{name:'Find clean setups'}).waitFor();assert.ok(state.dataCalls>0);
  },{plan});
  await scenario(width,'any 402 redirects even with cached active plan',async({page,origin})=>{await page.goto(origin+'/app/home');await page.waitForURL('**/app/upgrade');},{denyData:true});
  await scenario(width,'web access disappears at exact expiry',async({page,origin})=>{
   await page.goto(origin+'/app/home');await page.getByText('Latest opportunities',{exact:true}).waitFor();await page.clock.fastForward(3000);await page.waitForURL('**/app/upgrade');
  },{expiry:2000});
  await scenario(width,'Supabase outage never renders data',async({page,state,origin,shot})=>{
   await page.goto(origin+'/app/scan');await page.getByRole('heading',{name:'Access check unavailable'}).waitFor();assert.equal(state.dataCalls,0);await shot('access-unavailable');
  },{outage:true});
  await scenario(width,'flag off keeps paywall and recovery page',async({page,state,origin})=>{
   await page.goto(origin+'/app/home');await page.waitForURL('**/app/upgrade');await page.getByRole('heading',{name:'Checkout is temporarily unavailable.'}).waitFor();assert.equal(state.dataCalls,0);
  },{origin:disabled,plan:null,status:'free'});
  await scenario(width,'admin complimentary form validates and audits',async({page,state,origin,shot})=>{
   await page.goto(origin+'/admin/payments');await page.getByRole('heading',{name:'Grant complimentary access'}).waitFor();
   const button=page.getByRole('button',{name:'Grant complimentary access',exact:true});assert.ok(await button.isDisabled());
   await page.getByRole('button',{name:'Use my account'}).click();assert.ok(await button.isDisabled());
   await page.getByLabel('Grant review note').fill('Launch complimentary Pro access');await shot('admin-grant');await button.click();
   await page.getByRole('status').filter({hasText:'Access granted until'}).waitFor();assert.equal(state.grants.length,1);assert.equal(state.grants[0].plan,'pro');
  },{plan:null,status:'free'});
  await scenario(width,'signed out data screen goes to login with checkout return',async({page,origin,shot})=>{
   for(const path of paths){await page.goto(origin+path);await page.waitForURL('**/login?returnTo=*');assert.equal(new URL(page.url()).searchParams.get('returnTo'),'/app/upgrade');}
   await shot('login-required');
  },{origin:anonymous});
 }
 await writeFile(resolve(output,'results.json'),JSON.stringify({mocked:true,results},null,2)+'\n');console.log(JSON.stringify({passed:results.length,output}));
}finally{await browser.close();}
