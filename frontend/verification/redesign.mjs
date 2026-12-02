// Replay privately captured LIVE GET responses; never write to the live API.
// Auth/history layout fixtures stay isolated in browser routes, not in the app.
import assert from 'node:assert/strict';
import {readFile, mkdir, writeFile} from 'node:fs/promises';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';

const [driver, fixtureDir, outputDir, base='http://127.0.0.1:5282'] = process.argv.slice(2);
if (!driver || !fixtureDir || !outputDir) throw new Error('Usage: redesign.mjs <playwright-module> <private-live-fixtures> <private-output> [local-url]');
const {chromium} = await import(pathToFileURL(resolve(driver)).href);
await mkdir(outputDir,{recursive:true,mode:0o700});
const load=async(name,fallback)=>{try{return JSON.parse(await readFile(resolve(fixtureDir,name),'utf8'));}catch{return fallback;}};
const ideas=await load('live-top-ideas.json',{});
const active=await load('live-active.json',{trades:[]});
const history=await load('live-history.json',{records:[]});
const closed=await load('live-closed.json',history);
const btc=await load('live-btc.json',[]);
const signalCandles=await load('live-signal-candles.json',[]);
const detail=await load('live-detail.json',null);
const auth=await load('public-auth.json',{});
assert.ok(btc.length>1,'Capture real BTC candles first');
assert.ok(active.trades?.length,'Capture an actual active signal first');
const sample=active.trades[0];
const user={id:'00000000-0000-4000-8000-000000000001',email:'preview-layout@example.test',user_metadata:{username:'preview_layout'},created_at:new Date().toISOString()};
const profile={...user,username:'preview_layout',signup_date:user.created_at,last_login:user.created_at,subscription_status:'free'};
const paperRows=(closed.records||[]).map((row,index)=>({...row,id:index+1,user_id:user.id,
  entry_price:(Number(row.entry_zone_low)+Number(row.entry_zone_high))/2,taken_at:row.created_at,notes:'{}',lifecycle_status:row.status}));
const browser=await chromium.launch({headless:true,
  executablePath:process.env.PLAYWRIGHT_CHROME_EXECUTABLE || (process.platform==='darwin'?'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome':undefined)});
const results=[];

async function scenario(width,name,options,check) {
  const context=await browser.newContext({viewport:{width,height:width<600?844:1000},reducedMotion:'reduce'});
  const writes=[];const errors=[];let releaseHistory;
  const slowHistory=new Promise((r)=>{releaseHistory=r;});
  await context.addInitScript(({signedIn,auth,user,theme,showSplash})=>{
    if(!showSplash)sessionStorage.setItem('swiftchart.appSplashSeen.v1','true');
    if(theme)localStorage.setItem(`swiftchart.preferences.v1:${signedIn?user.id:'guest'}`,JSON.stringify({appearance:{theme}}));
    localStorage.setItem('swiftchart.activeMarket','crypto');
    if(signedIn){
      const ref=new URL(auth.VITE_SUPABASE_URL).hostname.split('.')[0];
      const enc=(value)=>btoa(JSON.stringify(value)).replace(/=/g,'').replace(/\+/g,'-').replace(/\//g,'_');
      const token=enc({alg:'HS256'})+'.'+enc({sub:user.id,exp:Math.floor(Date.now()/1000)+3600})+'.fixture';
      localStorage.setItem(`sb-${ref}-auth-token`,JSON.stringify({access_token:token,refresh_token:'isolated-layout-fixture',token_type:'bearer',expires_in:3600,expires_at:Math.floor(Date.now()/1000)+3600,user}));
    }
  },{signedIn:options.signedIn,theme:options.theme,showSplash:options.showSplash,auth,user});
  await context.route('https://*.supabase.co/**',async(route)=>{
    const req=route.request(),url=new URL(req.url());let value=[];
    if(url.pathname.includes('/auth/v1/'))value={user,...user};
    else if(url.pathname.includes('/profiles'))value=req.method()==='GET'?[profile]:profile;
    else if(url.pathname.includes('/rpc/'))value=null;
    await route.fulfill({status:200,json:value});
  });
  await context.route('**/api/**',async(route)=>{
    const request=route.request();const url=new URL(request.url());
    if(request.method()!=='GET'){
      writes.push({method:request.method(),path:url.pathname});await route.abort();return;
    }
    let value;
    if(url.pathname==='/api/top-ideas'){
      if(options.unavailable)return route.fulfill({status:503,json:{detail:'Unavailable'}});
      value=ideas;
    } else if(url.pathname==='/api/active-crypto-trades')value=active;
    else if(url.pathname==='/api/trade-history'){
      if(options.slowHistory)await slowHistory;
      value=closed;
    } else if(url.pathname.startsWith('/api/trade-history/')){
      if(options.missingDetail || !detail?.id)return route.fulfill({status:404,json:{detail:'Unavailable on older API'}});
      value=detail;
    } else if(url.pathname==='/api/candles')value=url.searchParams.get('symbol')==='BTCUSDT'&&url.searchParams.get('timeframe')==='1h'?btc:signalCandles;
    else if(url.pathname==='/api/paper-trades')value=paperRows;
    else if(url.pathname.startsWith('/api/paper-trades/'))value=paperRows.find((row)=>String(row.id)===url.pathname.split('/').at(-1));
    else return route.fulfill({status:404,json:{detail:'Optional endpoint unavailable'}});
    await route.fulfill({status:200,json:value??[]});
  });
  const page=await context.newPage();page.on('pageerror',(error)=>errors.push(error.message));
  try {
    await check(page);
    assert.deepEqual(writes,[],'Verification must never issue a production API write');
    assert.deepEqual(errors,[],'No uncaught UI errors');
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'No horizontal overflow');
    await page.screenshot({path:resolve(outputDir,`${width}-${name}.png`),fullPage:true});
    results.push({width,name,passed:true,productionApiWrites:0});
    console.log(`passed ${width} ${name}`);
  } catch(error) {
    await writeFile(resolve(outputDir,`${width}-${name}-failure.json`),JSON.stringify({url:page.url(),errors,text:await page.locator('body').innerText()},null,2),{mode:0o600});
    await page.screenshot({path:resolve(outputDir,`${width}-${name}-failure.png`),fullPage:true});
    throw error;
  } finally {releaseHistory();await context.close();}
}
try {
  for(const width of [1440,390,320]) {
    await scenario(width,'home-slow-history',{slowHistory:true},async(page)=>{
      await page.goto(base+'/app/home');
      await page.getByRole('heading',{name:/Trending up|Trending down|Range-bound|Market read unavailable/}).waitFor({timeout:6000});
      await page.locator('.tm-ticker-price').waitFor({timeout:6000});
      assert.equal(await page.getByRole('button',{name:'Forex',exact:true}).count(),0);
      assert.equal(await page.getByRole('button',{name:/Get Basic|Get Pro|Upgrade to Pro/}).count(),0);
      assert.equal(await page.getByText('Latest opportunities',{exact:true}).count(),0);
      assert.equal(await page.getByRole('heading',{name:'Closed recently',exact:true}).count(),0);
      await page.getByText('Active signals',{exact:true}).waitFor();
    });
    await scenario(width,'scan-opportunities',{},async(page)=>{
      await page.goto(base+'/app/scan');
      const opportunity=ideas.pending_setups?.[0] || ideas.ideas?.[0];
      assert.ok(opportunity,'Capture a real opportunity first');
      await page.locator('.market-pair-row').filter({hasText:opportunity.symbol.replace(/USDT$/, '')}).first().waitFor();
      assert.equal(await page.getByRole('heading',{name:'Closed recently',exact:true}).count(),0);
    });
    await scenario(width,'scan-detail',{missingDetail:true},async(page)=>{
      await page.goto(base+'/app/scan?market=crypto&detail='+encodeURIComponent(sample.symbol));
      await page.getByRole('dialog',{name:sample.symbol+' trade analysis'}).waitFor({timeout:8000});
      const bounds=await page.locator('.trade-sheet').boundingBox();
      const viewport=page.viewportSize();
      assert.ok(bounds.height>=viewport.height/2-2 && bounds.height<viewport.height-18,'Compact sheet leaves the page visible above it');
      assert.ok(Math.abs(bounds.y+bounds.height-viewport.height)<=2,'Trade sheet stays at the bottom');
      await page.getByRole('region',{name:'Trade plan'}).waitFor();
      if(signalCandles.length)await page.waitForFunction(()=>document.querySelector('.sd-price')?.textContent!=='—');
      assert.ok(await page.getByText('Risk / reward',{exact:true}).isVisible());
    });
    await scenario(width,'trade-sheet-dismissal',{},async(page)=>{
      await page.goto(base+'/app/scan');
      const row=page.locator('.market-pair-row').first();
      await row.click();
      const sheet=page.getByRole('dialog');
      await sheet.waitFor();
      assert.equal(await page.locator('.graphite-content h1').textContent(),'Scan','Keep the screen underneath');
      await page.keyboard.press('Shift+Tab');
      assert.ok(await page.evaluate(()=>document.querySelector('.trade-sheet').contains(document.activeElement)),'Focus stays in the modal');
      const scroll=page.locator('.graphite-detail-screen');
      assert.ok(await scroll.evaluate((element)=>element.scrollHeight<=element.clientHeight+1),'All trade information fits without scrolling');
      for(const selector of ['.sd-top','.sd-ladder','.sd-note','.sd-facts','.sd-actions']) {
        const block=page.locator(selector);
        if(!await block.count())continue;
        const bounds=await block.boundingBox(), frame=await sheet.boundingBox();
        assert.ok(bounds.y>=frame.y && bounds.y+bounds.height<=frame.y+frame.height+1,selector+' is fully visible');
      }
      await page.getByRole('button',{name:'Close trade details',exact:true}).click();
      await sheet.waitFor({state:'detached'});
      assert.ok(await row.evaluate((element)=>element===document.activeElement),'Closing restores focus to the trade');
      await row.click();
      await page.keyboard.press('Escape');
      await sheet.waitFor({state:'detached'});
      await row.click();
      await page.mouse.click(width/2,100);
      await sheet.waitFor({state:'detached'});
    });
    await scenario(width,'all-coin-details-fit',{},async(page)=>{
      await page.goto(base+'/app/scan');
      await page.locator('.market-pair-row').first().waitFor();
      const rows=page.locator('.market-pair-row');
      for(let index=0;index<await rows.count();index++) {
        await rows.nth(index).click();
        const sheet=page.getByRole('dialog');
        await sheet.waitFor();
        assert.ok(await page.locator('.graphite-detail-screen').evaluate((element)=>element.scrollHeight<=element.clientHeight+1),'Each coin fits without scrolling');
        for(const selector of ['.sd-top','.sd-ladder','.sd-note','.sd-facts','.sd-actions']) {
          const block=page.locator(selector);
          if(!await block.count())continue;
          const bounds=await block.boundingBox(), frame=await sheet.boundingBox();
          assert.ok(bounds.y>=frame.y && bounds.y+bounds.height<=frame.y+frame.height+1,selector+' stays fully visible for every coin');
        }
        await page.getByRole('button',{name:'Close trade details',exact:true}).click();
      }
    });
    await scenario(width,'history-auth-boundary',{},async(page)=>{
      await page.goto(base+'/app/history');await page.waitForURL('**/login?**');
      assert.ok(new URL(page.url()).searchParams.get('returnTo').startsWith('/app/history'));
    });
    await scenario(width,'commerce-disabled',{},async(page)=>{
      await page.goto(base+'/app/upgrade');await page.waitForURL('**/app/scan');
      await page.goto(base+'/admin/payments');await page.waitForURL('**/app/scan');
      assert.equal(await page.getByText('Continue to payment',{exact:true}).count(),0);
    });
    await scenario(width,'unavailable-feed',{unavailable:true},async(page)=>{
      await page.goto(base+'/app/home');
      await page.getByText('Live data is temporarily unavailable',{exact:true}).waitFor({timeout:6000});
      await page.locator('.tm-ticker-price').waitFor();
      assert.equal(await page.getByRole('heading',{name:'Nothing worth taking yet'}).count(),0);
    });
  }
  for(const width of [1440,390])await scenario(width,'isolated-history-layout',{signedIn:true},async(page)=>{
    await page.goto(base+'/app/history');
    await page.getByRole('heading',{name:'History',exact:true}).waitFor({timeout:8000});
    if(paperRows.length)assert.ok(await page.locator('.market-history-list').isVisible());
    await page.getByRole('heading',{name:'Closed recently',exact:true}).waitFor();
    const recent=page.getByRole('region',{name:'Closed recently',exact:true});
    assert.ok(await recent.getByText(closed.records[0].symbol.replace(/USDT$/, ''),{exact:true}).isVisible());
    assert.ok(!page.url().includes('/login'));
  });
  async function assertLight(page) {
    await page.locator('.graphite-app.is-light').waitFor();
    const colors=await page.evaluate(()=>({
      app:getComputedStyle(document.querySelector('.graphite-app')).backgroundColor,
      frame:getComputedStyle(document.querySelector('.app-view')).backgroundColor,
      body:getComputedStyle(document.body).backgroundColor,
      brand:getComputedStyle(document.querySelector('.graphite-brand span')).color,
    }));
    assert.deepEqual(colors,{app:'rgb(255, 255, 255)',frame:'rgb(255, 255, 255)',body:'rgb(255, 255, 255)',brand:'rgb(17, 17, 17)'});
  }
  for(const width of [1440,390,320]) {
    await scenario(width,'light-home-toggle',{},async(page)=>{
      await page.goto(base+'/app/home');
      await page.getByRole('button',{name:'Switch to light mode',exact:true}).click();
      await assertLight(page);
      await page.reload();
      await assertLight(page);
      await page.locator('.tm-ticker-price').waitFor();
      assert.ok(await page.getByRole('button',{name:'Switch to dark mode',exact:true}).isVisible());
    });
    await scenario(width,'light-trade-details',{theme:'light',missingDetail:true},async(page)=>{
      await page.goto(base+'/app/scan?detail='+encodeURIComponent(sample.symbol));
      await page.getByRole('dialog',{name:sample.symbol+' trade analysis'}).waitFor({timeout:8000});
      await assertLight(page);
      const sheet=page.locator('.trade-sheet');
      assert.equal(await sheet.evaluate((element)=>getComputedStyle(element).backgroundColor),'rgb(255, 255, 255)');
      const scroll=page.locator('.graphite-detail-screen');
      assert.ok(await scroll.evaluate((element)=>element.scrollHeight<=element.clientHeight+1),'Complete white trade sheet needs no scroll');
      if(signalCandles.length)await page.waitForFunction(()=>document.querySelector('.sd-price')?.textContent!=='—');
    });
    await scenario(width,'light-notifications',{theme:'light'},async(page)=>{
      await page.goto(base+'/app/home');
      await page.getByRole('button',{name:/^Notifications/}).click();
      await page.getByRole('dialog',{name:'Notifications',exact:true}).waitFor();
      await assertLight(page);
      assert.equal(await page.locator('.notification-popover').evaluate((element)=>getComputedStyle(element).backgroundColor),'rgb(255, 255, 255)');
    });
  }
  for(const width of [1440,390])for(const [name,path,heading] of [
    ['history','/app/history','History'],['account','/app/account',null],
    ['appearance','/app/account?view=settings-appearance','Appearance'],['support','/app/account?view=support','Support'],
  ])await scenario(width,'light-'+name,{theme:'light',signedIn:true},async(page)=>{
    await page.goto(base+path);
    await assertLight(page);
    if(heading)await page.getByRole('heading',{name:heading,exact:true}).waitFor();
    else await page.getByRole('button',{name:'Settings',exact:true}).waitFor();
    if(name==='appearance') {
      assert.ok((await page.getByRole('button',{name:'Light',exact:true}).getAttribute('class')).includes('active'));
      await page.getByRole('button',{name:'Dark',exact:true}).click();
      await page.locator('.graphite-app:not(.is-light)').waitFor();
      await page.getByRole('button',{name:'Light',exact:true}).click();
      await assertLight(page);
      const switches=await page.getByRole('switch').all();
      for(const control of switches) {
        const bounds=await control.boundingBox();
        assert.ok(bounds.x+bounds.width<=width-12,'Appearance controls remain within the screen');
      }
      const edges=await Promise.all(switches.map(async(control)=>{const b=await control.boundingBox();return b.x+b.width;}));
      assert.ok(Math.max(...edges)-Math.min(...edges)<1,'Appearance switches align');
    }
    if(name==='history')await page.getByRole('heading',{name:'Closed recently',exact:true}).waitFor();
  });
  await scenario(390,'light-loading-screen',{theme:'light',showSplash:true},async(page)=>{
    await page.goto(base+'/app/home');
    await assertLight(page);
    const splash=page.getByRole('region',{name:'SwiftChart application loading',exact:true});
    await splash.waitFor();
    assert.equal(await splash.evaluate((element)=>getComputedStyle(element).backgroundColor),'rgb(255, 255, 255)');
  });
  await writeFile(resolve(outputDir,'results.json'),JSON.stringify({mode:'captured-live-GETs; isolated auth/history layout fixtures',results},null,2),{mode:0o600});
  console.log(JSON.stringify({passed:results.length,output:outputDir}));
}finally{await browser.close();}
