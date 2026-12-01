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


test('Vercel configuration survives bundling into a relocated temporary folder',async()=>{
 const {build}=await import('esbuild');
 const {mkdtemp,rm}=await import('node:fs/promises');
 const {tmpdir}=await import('node:os');
 const {join}=await import('node:path');
 const {fileURLToPath,pathToFileURL}=await import('node:url');
 const {execFileSync}=await import('node:child_process');
 const folder=await mkdtemp(join(tmpdir(),'swiftchart-vercel-config-'));
 try{
  const output=join(folder,'vercel-temp.mjs');
  await build({entryPoints:[fileURLToPath(new URL('../../../vercel.mjs',import.meta.url))],bundle:true,platform:'node',format:'esm',outfile:output});
  const script=`const {config}=await import(${JSON.stringify(pathToFileURL(output).href)});process.stdout.write(JSON.stringify(config));`;
  const config=JSON.parse(execFileSync(process.execPath,['--input-type=module','-e',script],{env:{...process.env,VERCEL_ENV:'production',API_ORIGIN:'https://api.example.test'}}));
  assert.equal(config.git.deploymentEnabled['feat/payments'],false);
  assert.equal(config.rewrites[0].destination,'https://api.example.test/api/$1');
 }finally{await rm(folder,{recursive:true,force:true});}
});
