// Isolated auth regression rehearsal against a production frontend build.
// Every Supabase request is intercepted. No login, email or profile write leaves this browser.
import assert from 'node:assert/strict';
import {readFile, mkdir, writeFile} from 'node:fs/promises';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
const [driver,privateDir,outputDir,base='http://127.0.0.1:5283']=process.argv.slice(2);
if(!driver || !privateDir || !outputDir)throw new Error('Usage: auth-redirects.mjs <playwright-module> <private-config> <private-output> [production-build-url]');
const {chromium}=await import(pathToFileURL(resolve(driver)).href);
const auth=JSON.parse(await readFile(resolve(privateDir,'public-auth.json'),'utf8'));
const authHost=new URL(auth.VITE_SUPABASE_URL).hostname;
const origin='https://swiftchart-auth-review-offsetows-projects.vercel.app';
const user={id:'00000000-0000-4000-8000-000000000001',aud:'authenticated',role:'authenticated',email:'preview-auth@example.test',user_metadata:{username:'preview_auth'},created_at:new Date().toISOString()};
const enc=(value)=>Buffer.from(JSON.stringify(value)).toString('base64url');
const token=enc({alg:'HS256'})+'.'+enc({sub:user.id,aud:'authenticated',role:'authenticated',exp:Math.floor(Date.now()/1000)+3600})+'.isolated-fixture';
const session={access_token:token,refresh_token:'isolated-auth-fixture',expires_in:3600,token_type:'bearer',user};
const profile={...user,username:'preview_auth',signup_date:user.created_at,last_login:user.created_at,subscription_status:'free'};
await mkdir(outputDir,{recursive:true,mode:0o700});
const browser=await chromium.launch({headless:true,executablePath:process.platform==='darwin'?'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome':undefined});
const results=[];
try {
  for(const width of [1440,390])for(const flow of ['google','password','recovery','signup','unsafe-return']) {
    const context=await browser.newContext({viewport:{width,height:width<600?844:1000},reducedMotion:'reduce'});
    const captured=[],escaped=[],errors=[];
    let providerCallback;
    await context.addInitScript(()=>sessionStorage.setItem('swiftchart.appSplashSeen.v1','true'));
    await context.route('**/*',async(route)=>{
      const request=route.request(),url=new URL(request.url());
      if(url.origin===origin){
        if(url.pathname.startsWith('/_vercel/'))return route.fulfill({status:200,contentType:'application/javascript',body:''});
        if(url.pathname.startsWith('/api/')){
          assert.equal(request.method(),'GET','No data API writes');
          return route.fulfill({status:200,json:url.pathname==='/api/candles'?[]:{ideas:[],trades:[],records:[]}});
        }
        const response=await route.fetch({url:base+url.pathname+url.search});
        return route.fulfill({response});
      }
      if(url.hostname!==authHost){escaped.push({host:url.hostname,method:request.method()});return route.abort();}
      if(url.pathname.endsWith('/authorize')){
        const callback=new URL(url.searchParams.get('redirect_to'));
        captured.push({flow:'google',origin:callback.origin,path:callback.pathname,returnTo:callback.searchParams.get('returnTo')});
        assert.equal(callback.origin,origin,'OAuth must not leave the redesigned preview');
        callback.searchParams.set('code','isolated-authorization-code');
        providerCallback=callback.toString();
        return route.fulfill({status:200,contentType:'text/html',body:'<p>Isolated provider callback captured</p>'});
      }
      if(url.pathname.endsWith('/token'))return route.fulfill({status:200,json:session});
      if(url.pathname.endsWith('/recover') || url.pathname.endsWith('/signup')){
        const callback=new URL(url.searchParams.get('redirect_to'));
        captured.push({flow,origin:callback.origin,path:callback.pathname,returnTo:callback.searchParams.get('returnTo')});
        assert.equal(callback.origin,origin,'Email callback must stay on the preview');
        return route.fulfill({status:200,json:flow==='signup'?{user,session:null}:{}});
      }
      if(url.pathname.endsWith('/user'))return route.fulfill({status:200,json:user});
      if(url.pathname.includes('/profiles'))return route.fulfill({status:200,json:request.method()==='GET'?[profile]:profile});
      return route.fulfill({status:200,json:null});
    });
    const page=await context.newPage();page.on('pageerror',(error)=>errors.push(error.message));
    try {
      const returnTo='/app/account?view=settings-appearance';
      const entry=flow==='recovery'?'/forgot-password':flow==='signup'?'/signup':'/login';
      const requested=flow==='unsafe-return'?'/\\untrusted.example':returnTo;
      await page.goto(origin+entry+'?returnTo='+encodeURIComponent(requested));
      if(flow==='google'){
        await page.getByRole('button',{name:'Continue with Google',exact:true}).click();
        await page.getByText('Isolated provider callback captured',{exact:true}).waitFor();
        // A separate navigation ensures Playwright intercepts the entire callback request.
        await page.goto(providerCallback);
      }
      else {
        await page.getByLabel('Email',{exact:true}).fill(user.email);
        if(flow!=='recovery')await page.getByLabel('Password',{exact:true}).fill('isolated-test-password');
        if(flow==='signup'){
          await page.getByLabel('Username',{exact:true}).fill('preview_auth');
          await page.getByLabel('Confirm password',{exact:true}).fill('isolated-test-password');
        }
        await page.getByRole('button',{name:flow==='recovery'?'Send reset link':flow==='signup'?'Create account':'Sign in',exact:true}).click();
      }
      if(flow==='recovery' || flow==='signup'){
        await page.getByText(flow==='recovery'?'Reset link sent. Check your inbox and spam folder.':'Verify your email',{exact:true}).waitFor();
        assert.deepEqual(captured,[{flow,origin,path:flow==='recovery'?'/reset-password':'/auth',returnTo}]);
      } else {
        const path=flow==='unsafe-return'?'/app/home':returnTo;
        await page.waitForURL(origin+path,{timeout:10000});
        if(flow!=='unsafe-return')await page.getByRole('heading',{name:'Appearance',exact:true}).waitFor();
        if(flow==='google')assert.deepEqual(captured,[{flow,origin,path:'/auth',returnTo}]);
      }
      assert.deepEqual(escaped,[],'No request may escape to production, Google or another site');
      assert.deepEqual(errors,[]);
      await page.screenshot({path:resolve(outputDir,`${width}-${flow}.png`),fullPage:true});
      results.push({width,flow,passed:true,liveAuthRequests:0});
      console.log(`passed ${width} ${flow}`);
    } catch(error){
      await writeFile(resolve(outputDir,`${width}-${flow}-failure.json`),JSON.stringify({url:page.url(),captured,escaped,errors,text:await page.locator('body').innerText()},null,2),{mode:0o600});
      throw error;
    } finally {await context.close();}
  }
  await writeFile(resolve(outputDir,'results.json'),JSON.stringify({mode:'production bundle; isolated Supabase responses; trusted preview hostname',results},null,2),{mode:0o600});
  console.log(JSON.stringify({passed:results.length,liveAuthRequests:0}));
} finally {await browser.close();}
