// Local mocked comparison: reconstruct c118386f global registration, then compare
// private payment aliases. Also captures pre-payment-font behavior as a control.
import assert from 'node:assert/strict';
import {mkdir,writeFile} from 'node:fs/promises';
import {resolve} from 'node:path';
const {chromium}=await import(process.argv[2]||'playwright');
const output=resolve(process.argv[3]||'docs/payments-stage4-review');
const base=process.argv[4]||'http://127.0.0.1:5188';
const anonymous=process.argv[5]||'http://127.0.0.1:5192';
await mkdir(output,{recursive:true});
for(const url of [base,anonymous]){
 let ready=false;
 for(let attempt=0;attempt<30;attempt++){
  try{if((await fetch(url,{signal:AbortSignal.timeout(2000)})).ok){ready=true;break;}}catch{}
  await new Promise(resolve=>setTimeout(resolve,500));
 }
 assert.ok(ready,`Preview unavailable: ${url}`);
}
const browser=await chromium.launch({headless:true,executablePath:process.env.PLAYWRIGHT_CHROME_EXECUTABLE||(process.platform==='darwin'?'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome':undefined)});
const screens=[
 ['home','/app/home'],['home-forex','/app/home?market=forex'],
 ['scan','/app/scan'],['scan-forex','/app/scan?market=forex'],
 ['history','/app/history'],['account-shell','/app/account'],['notifications','/app/notifications'],
 ['signal-detail','/app/signal/audit-missing-signal'],['forex-pair','/app/forex/EURUSD'],
 ['currency-strength','/app/forex/currency-strength'],['settings','/app/account?view=settings'],
 ['support','/app/account?view=support'],
 ...['profile','notifications','trading','appearance','security','info'].map(view=>['settings-'+view,'/app/account?view=settings-'+view]),
 ...['help','contact','bug','feature','telegram','docs','legal'].map(view=>['support-'+view,'/app/account?view=support-'+view]),
 ['docs','/docs'],['preview','/preview'],
 ['launch','/launch',true],['login','/login',true],['signup','/signup',true],
 ['forgot-password','/forgot-password',true],['reset-password','/reset-password',true],
];
const results=[];
async function render(name,path,isAnonymous,variant,width=1440,shot=false){
 const ctx=await browser.newContext({viewport:{width,height:1000},reducedMotion:'reduce',locale:'en-GB',timezoneId:'Africa/Lagos'});
 console.log('audit',name,variant,width);
 const page=await ctx.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));await page.clock.install({time:new Date('2026-12-01T14:00:00Z')});
 await page.addInitScript(()=>sessionStorage.setItem('swiftchart.appSplashSeen.v1','true'));
 await page.route('**/api/**',route=>{
  const p=new URL(route.request().url()).pathname;
  let data={ideas:[],pending_setups:[],trades:[],signals:[],pairs:[],opportunities:[],currencies:[],sessions:[],history:[],ranking:[],levels:{},candles:[],updated_at:'2026-12-01T14:00:00Z'};
  if(p.includes('paper-trades')) data=[];
  if(p==='/api/me/plan')data={plan:'basic',status:'active',days_left:14,expires_at:'2026-12-15T14:00:00Z',telegram_linked:false};
  return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(data)});
 });
 await page.goto((isAnonymous?anonymous:base)+path);await page.clock.fastForward(3500);
 await page.waitForFunction(()=>document.body.innerText.length>60);
 await page.evaluate(()=>document.fonts.ready);
 await page.clock.runFor(500);
 await page.locator(".app-splash-screen").waitFor({state:"hidden"});
 if(variant==='before'){
  await page.evaluate(async()=>{
   for(const [family,stem,weights]of [['Inter','inter',[400,500,600]],['IBM Plex Mono','ibm-plex-mono',[400,500]]]){
    for(const weight of weights){const font=new FontFace(family,`url('/src/assets/fonts/${stem}-${weight}.woff2')`,{weight:String(weight)});await font.load();document.fonts.add(font);}
   }
   document.documentElement.style.setProperty('--sans','Inter, -apple-system, BlinkMacSystemFont, "SF Pro Display", "Helvetica Neue", Arial, sans-serif');
  });
 }
 // Text-only nodes outside the intentionally scoped payment/account region.
 const sample=await page.evaluate(()=>[...document.querySelectorAll('h1,h2,h3,p,button,span,code,label,dt,dd')]
  .filter(e=>!e.closest('.payment-ui,.payment-account')&&e.textContent.trim()&&e.getClientRects().length&&[...e.children].every(c=>!c.textContent.trim()))
  .slice(0,45).map((e,i)=>{e.setAttribute('data-font-audit',String(i));return{text:e.textContent.trim().slice(0,50),family:getComputedStyle(e).fontFamily};}));
 const cdp=await ctx.newCDPSession(page);await cdp.send('DOM.enable');await cdp.send('CSS.enable');
 const {root}=await cdp.send('DOM.getDocument');const {nodeIds}=await cdp.send('DOM.querySelectorAll',{nodeId:root.nodeId,selector:'[data-font-audit]'});
 const families=new Set();let custom=0;
 for(const nodeId of nodeIds){const {fonts}=await cdp.send('CSS.getPlatformFontsForNode',{nodeId});for(const font of fonts){families.add(font.familyName);if(font.isCustomFont)custom+=font.glyphCount;}}
 if(variant!=='before')assert.equal(custom,0,`Payment font leaked outside scope: ${name}`);
 if(shot)await page.screenshot({path:resolve(output,`${width<600?'mobile':'desktop'}-${name}-${variant}.png`),fullPage:true,animations:'disabled'});
 const result={screen:name,path,variant,width,actualFonts:[...families].sort(),customGlyphs:custom,sample};
 assert.deepEqual(errors,[],`Browser errors in ${name}`);
 await ctx.close();return result;
}
try{
 for(const [name,path,anon]of screens){
  const before=await render(name,path,anon,'before',1440,['home','scan'].includes(name));
  const after=await render(name,path,anon,'after',1440,['home','scan'].includes(name));
  results.push({screen:name,path,before:before.actualFonts,after:after.actualFonts,affected:before.customGlyphs>0,samples:{before:before.sample,after:after.sample}});
 }
 for(const width of [1440,390])for(const name of ['home','scan']){
  const original=await render(name,'/app/'+name,false,'original',width,true);
  if(width<600){await render(name,'/app/'+name,false,'before',width,true);await render(name,'/app/'+name,false,'after',width,true);}
  assert.deepEqual(original.actualFonts,results.find(r=>r.screen===name).after,'Global fallback changed from original');
 }
 await writeFile(resolve(output,'font-audit.json'),JSON.stringify({mocked:true,before:'c118386f global font registration reconstructed on same app source',after:'scoped payment aliases; original global tokens',results},null,2)+'\n');
 console.log(JSON.stringify({audited:results.length,affected:results.filter(r=>r.affected).map(r=>r.screen),output}));
}finally{await browser.close();}
