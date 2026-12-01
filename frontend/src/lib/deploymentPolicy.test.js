import assert from 'node:assert/strict';
import test from 'node:test';
import {apiOrigin,withApi} from '../../../config/vercel-policy.mjs';
test('production requires a configured HTTPS domain and has no IP fallback',()=>{
 for(const value of [undefined,'http://api.example','https://1.2.3.4','https://[::1]','https://user:password@api.example','https://api.example/path'])assert.throws(()=>apiOrigin(value,true));
 assert.equal(apiOrigin('https://api.example',true),'https://api.example');
 const config=withApi({},'https://api.example',true);
 assert.equal(config.rewrites[0].destination,'https://api.example/api/$1');
});


test('static Vercel branch policy prevents automatic payments deployments',async()=>{
 const {readFile}=await import('node:fs/promises');
 const config=JSON.parse(await readFile(new URL('../../../vercel.json',import.meta.url),'utf8'));
 assert.equal(config.git.deploymentEnabled['feat/payments'],false);
 assert.equal(config.rewrites.some(row=>row.destination.startsWith('http')),false);
});

test('explicit deployment generator requires HTTPS API config and preserves the branch policy',async()=>{
 const {mkdtemp,readFile,rm}=await import('node:fs/promises');
 const {tmpdir}=await import('node:os');
 const {join}=await import('node:path');
 const {fileURLToPath}=await import('node:url');
 const {execFileSync}=await import('node:child_process');
 const folder=await mkdtemp(join(tmpdir(),'swiftchart-vercel-config-'));
 try{
  const output=join(folder,'vercel.json');
  const generator=fileURLToPath(new URL('../../../scripts/generate_vercel_config.mjs',import.meta.url));
  for(const origin of ['', 'http://api.example.test', 'https://1.2.3.4']){
   assert.throws(()=>execFileSync(process.execPath,[generator,output],{env:{...process.env,API_ORIGIN:origin},stdio:'pipe'}));
  }
  execFileSync(process.execPath,[generator,output],{env:{...process.env,API_ORIGIN:'https://api.example.test'}});
  const config=JSON.parse(await readFile(output,'utf8'));
  assert.equal(config.git.deploymentEnabled['feat/payments'],false);
  assert.equal(config.rewrites[0].destination,'https://api.example.test/api/$1');
 }finally{await rm(folder,{recursive:true,force:true});}
});
