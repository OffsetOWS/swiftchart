import assert from 'node:assert/strict';
import test from 'node:test';
import {apiOrigin,withApi} from '../../../config/vercel-policy.mjs';
test('production requires a configured HTTPS domain and has no IP fallback',()=>{
 for(const value of [undefined,'http://api.example','https://1.2.3.4','https://[::1]','https://user:password@api.example','https://api.example/path'])assert.throws(()=>apiOrigin(value,true));
 assert.equal(apiOrigin('https://api.example',true),'https://api.example');
 const config=withApi({},'https://api.example',true);
 assert.equal(config.rewrites[0].destination,'https://api.example/api/$1');
});


test('payments branch never auto-deploys before production approval',async()=>{
 const {readFile}=await import('node:fs/promises');
 const base=JSON.parse(await readFile(new URL('../../../config/vercel-base.json',import.meta.url),'utf8'));
 assert.equal(base.git.deploymentEnabled['feat/payments'],false);
});
