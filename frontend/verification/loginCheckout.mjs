// Real Supabase client login flow against mocked Auth/PostgREST, never live credentials.
import assert from 'node:assert/strict';
import {mkdir} from 'node:fs/promises';
import {resolve} from 'node:path';
const {chromium}=await import(process.argv[2]||'playwright');
const base=process.argv[3]||'http://127.0.0.1:5193';
const output=resolve(process.argv[4]||'../docs/screenshots/launch-paywall');
const browser=await chromium.launch({headless:true,executablePath:process.env.PLAYWRIGHT_CHROME_EXECUTABLE||(process.platform==='darwin'?'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome':undefined)});
const id='00000000-0000-4000-8000-000000000001';
const user={id,email:'trial@example.test',aud:'authenticated',app_metadata:{provider:'email'},user_metadata:{username:'trial'},created_at:'2026-12-01T00:00:00Z'};
const header=Buffer.from(JSON.stringify({alg:'HS256',typ:'JWT'})).toString('base64url');
const token=header+'.'+Buffer.from(JSON.stringify({sub:id,exp:Math.floor(Date.now()/1000)+3600,role:'authenticated'})).toString('base64url')+'.mock-signature';
await mkdir(output,{recursive:true});
try{
 for(const width of [1440,390]){
  const ctx=await browser.newContext({viewport:{width,height:900},reducedMotion:'reduce'});const page=await ctx.newPage();page.setDefaultTimeout(15000);
  await page.addInitScript(()=>sessionStorage.setItem('swiftchart.appSplashSeen.v1','true'));
  let signins=0,dataCalls=0;
  await page.route('https://supabase.invalid/**',route=>{
   const path=new URL(route.request().url()).pathname;
   let value=null;
   if(path==='/auth/v1/token'){signins++;value={access_token:token,refresh_token:'mock-refresh',expires_in:3600,token_type:'bearer',user};}
   else if(path==='/auth/v1/user')value=user;
   else if(path==='/rest/v1/profiles'){
    const profile={id,email:user.email,username:'trial',subscription_status:'free'};
    value=route.request().method()==='GET'?[profile]:profile;
   }
   return route.fulfill({status:200,contentType:'application/json',headers:{'access-control-allow-origin':'*'},body:JSON.stringify(value)});
  });
  await page.route('**/api/**',route=>{
   const path=new URL(route.request().url()).pathname;
   if(path!=='/api/me/plan'&&!path.startsWith('/api/payments'))dataCalls++;
   return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({plan:null,status:'free',days_left:0,expires_at:null,telegram_linked:false})});
  });
  await page.goto(base+'/app/scan');await page.waitForURL('**/login?returnTo=*');
  await page.getByPlaceholder('you@example.com').fill(user.email);
  await page.getByPlaceholder('Enter password').fill('mock-password-not-a-real-account');
  await page.getByRole('button',{name:'Sign In',exact:true}).click();
  await page.waitForURL('**/app/upgrade');await page.getByRole('heading',{name:'Choose your access.'}).waitFor();
  assert.equal(signins,1);assert.equal(dataCalls,0);
  await page.screenshot({path:resolve(output,`${width<600?'mobile':'desktop'}-login-to-checkout.png`),fullPage:true});await ctx.close();
 }
 console.log(JSON.stringify({passed:2,flow:'signed-out → real client sign-in → unpaid checkout',mocked:true}));
}finally{await browser.close();}
