// Browser-only fixtures exercise qualified/error states; live discovery is separate evidence.
import assert from 'node:assert/strict';
import { readFile, mkdir, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
const [driver, livePath, outputDir, base='http://127.0.0.1:5286'] = process.argv.slice(2);
const { chromium } = await import(pathToFileURL(resolve(driver)).href);
const live=JSON.parse(await readFile(livePath,'utf8'));
await mkdir(outputDir,{recursive:true,mode:0o700});
const browser=await chromium.launch({headless:true,executablePath:process.env.PLAYWRIGHT_CHROME_EXECUTABLE || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
const results=[];
const fixture=(mint,state,qualified)=>({mint:mint.repeat(32),pool_address:'D'.repeat(32),symbol:`UI-${state}`,name:'Isolated browser fixture',state,qualified,updated_at:new Date().toISOString(),liquidity_usd:1000000,volume_24h_usd:500000,price_usd:10,price_change_24h:2.4,transactions_24h:100,market_cap_usd:10000000,pool_age_days:250,qualification_reasons:['Browser fixture only.'],candles:{},analysis:[]});
const fixtures=[fixture('A','ESTABLISHED',true),fixture('B','EMERGING',true),fixture('C','WATCHLIST',false),fixture('D','EXCLUDED',false)];
fixtures[0].analysis=[{timeframe:'4h',opportunities:[{direction:'Long',strategy_decision:'TRADE',entry_status:'READY',timeframe:'4h'}]}];
try {
  for(const width of [320,390,768,1440]) for(const theme of ['dark','light']) {
    const context=await browser.newContext({viewport:{width,height:width<600?844:1000},reducedMotion:'reduce'});
    const page=await context.newPage();const errors=[];const writes=[];
    page.on('pageerror',error=>errors.push(error.message));
    await context.addInitScript(({theme})=>{
      sessionStorage.setItem('swiftchart.appSplashSeen.v1','true');
      localStorage.setItem('swiftchart.preferences.v1:guest',JSON.stringify({appearance:{theme}}));
    },{theme});
    let mode='live';
    await context.route('https://*.supabase.co/**',route=>route.fulfill({status:200,json:[]}));
    await context.route('**/api/**',async route=>{
      const req=route.request(),url=new URL(req.url());
      if(req.method()!=='GET'){writes.push(url.pathname);return route.abort();}
      if(url.pathname==='/api/sentinel/universe')return mode==='unavailable'
        ? route.fulfill({status:503,json:{detail:'Isolated outage fixture'}})
        : route.fulfill({status:200,json:mode==='fixtures'?{...live,assets:fixtures,error:null}:live});
      if(url.pathname.startsWith('/api/sentinel/assets/')) {
        const asset=(mode==='fixtures'?fixtures:live.assets).find(a=>a.mint===url.pathname.split('/').at(-1));
        return route.fulfill({status:asset?200:404,json:asset||{detail:'Unavailable'}});
      }
      if(url.pathname==='/api/top-ideas')return route.fulfill({status:200,json:{ideas:[],pending_setups:[]}});
      return route.fulfill({status:200,json:url.pathname==='/api/candles'?[]:{trades:[],records:[]}});
    });
    await page.goto(`${base}/app/sentinel`);
    await page.getByRole('heading',{name:'Sentinel',exact:true}).waitFor();
    await page.getByText('No qualified assets right now',{exact:true}).waitFor();
    assert.deepEqual(await page.locator('.sentinel-categories button').allTextContents(),['Qualified','Setups','Watchlist']);
    assert.equal(await page.locator('.sentinel-overview, .sentinel-sort').count(),0);
    assert.equal(await page.getByText('Discovery coverage is partial',{exact:false}).count(),0);
    const nav=page.locator('.graphite-nav');
    assert.deepEqual(await nav.locator('button').allTextContents(),['Home','Scan','Sentinel','History','Account']);
    assert.equal(await page.getByRole('button',{name:'Sentinel',exact:true}).count(),1);
    assert.equal(await nav.locator('[aria-current="page"]').getAttribute('aria-label'),'Sentinel');
    const geometry=await nav.evaluate(el=>({rect:el.getBoundingClientRect().toJSON(),buttons:[...el.querySelectorAll('button')].map(b=>b.getBoundingClientRect().toJSON()),pillWidth:parseFloat(getComputedStyle(el,'::before').width),activeIndex:getComputedStyle(el).getPropertyValue('--active-index')}));
    const middle=geometry.buttons[2];
    assert.ok(Math.abs(middle.x+middle.width/2-(geometry.rect.x+geometry.rect.width/2))<1,'Sentinel is centered');
    assert.ok(Math.abs(geometry.pillWidth-middle.width)<1,'active pill matches fifth-width button');
    assert.equal(geometry.activeIndex.trim(),'2');
    assert.ok(geometry.buttons.every(b=>b.width>=44&&b.height>=44),'all targets fit');
    assert.ok(Math.max(...geometry.buttons.map(b=>b.width))-Math.min(...geometry.buttons.map(b=>b.width))<1);
    await page.getByRole('button',{name:'Watchlist',exact:true}).click();
    assert.equal(await page.locator('.sentinel-asset').count(),live.assets.filter(a=>a.state==='WATCHLIST').length);
    await page.getByRole('searchbox',{name:'Search Solana tokens'}).fill('So11111111111111111111111111111111111111112');
    await page.getByRole('button',{name:'View SOL analysis',exact:true}).click();
    await page.getByRole('heading',{name:'Technical analysis',exact:true}).waitFor();
    assert.equal(await page.getByText('Asset identity',{exact:true}).count(),0);
    assert.equal(await page.getByText('Security data:',{exact:false}).count(),0);
    assert.equal(await page.getByText('Qualification history',{exact:true}).count(),0);
    await page.getByRole('button',{name:'1H',exact:true}).click();
    assert.equal(await page.getByRole('button',{name:'1H',exact:true}).getAttribute('aria-pressed'),'true');
    await page.waitForTimeout(200);
    await page.screenshot({path:resolve(outputDir,`${width}-${theme}-asset.png`),fullPage:true});
    await page.getByRole('button',{name:'Back to Sentinel',exact:true}).click();
    await page.getByRole('searchbox',{name:'Search Solana tokens'}).fill('');
    await page.getByRole('button',{name:'Watchlist',exact:true}).click();
    assert.equal(await page.locator('.sentinel-asset').count(),live.assets.filter(a=>a.state==='WATCHLIST').length);
    await page.waitForTimeout(200);
    await page.screenshot({path:resolve(outputDir,`${width}-${theme}-watchlist.png`),fullPage:true});
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false,'no horizontal overflow');
    await nav.getByRole('button',{name:'Scan',exact:true}).click();
    assert.match(new URL(page.url()).pathname,/\/app\/scan$/);
    await page.goBack();
    assert.match(new URL(page.url()).pathname,/\/app\/sentinel$/);
    await page.reload();
    await page.getByRole('heading',{name:'Sentinel',exact:true}).waitFor();
    assert.equal(await nav.locator('[aria-current="page"]').getAttribute('aria-label'),'Sentinel');
    mode='fixtures';await page.reload();
    await page.getByRole('button',{name:'View UI-ESTABLISHED analysis',exact:true}).waitFor();
    assert.equal(await page.locator('.sentinel-asset').count(),2);
    for(const [label,count] of [['Qualified',2],['Setups',1],['Watchlist',1]]){
      await page.getByRole('button',{name:label,exact:true}).click();assert.equal(await page.locator('.sentinel-asset').count(),count);
      assert.equal(await page.getByRole('button',{name:'View UI-EXCLUDED analysis',exact:true}).count(),0);
    }
    await page.getByRole('searchbox',{name:'Search Solana tokens'}).fill('no-match-fixture');
    await page.getByText('No matching assets',{exact:true}).waitFor();
    mode='unavailable';await page.reload();
    await page.getByText('Market data unavailable',{exact:true}).waitFor();
    assert.ok(await page.getByRole('link',{name:'Data by CoinGecko API'}).isVisible());
    mode='live';await page.getByRole('button',{name:'Retry',exact:true}).click();
    await page.getByText('No qualified assets right now',{exact:true}).waitFor();
    await page.getByRole('button',{name:'Refresh Sentinel',exact:true}).click();
    assert.match(new URL(page.url()).pathname,/\/app\/sentinel$/);
    assert.equal(writes.length,0,'browser never writes to a real service');
    assert.deepEqual(errors,[]);
    results.push({width,theme,status:'passed',data:'real captured Sentinel sample plus explicitly isolated UI fixtures'});
    console.log(`passed ${width} ${theme}`);
    await context.close();
  }
  await writeFile(resolve(outputDir,'results.json'),JSON.stringify(results,null,2));
} finally { await browser.close(); }
