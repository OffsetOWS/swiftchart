import assert from 'node:assert/strict';
import {mkdtempSync, writeFileSync, readFileSync, existsSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import test from 'node:test';

const script = fileURLToPath(new URL('../../../scripts/deploy_frontend.sh', import.meta.url));
const project = 'prj_ISXZ98mUW2ymsbiBvIKfLIWNDeog';
function run(args=[], extra={}) {
  const root=mkdtempSync(join(tmpdir(),'swiftchart-deploy-test-'));
  const marker=join(root,'commands');
  const executable=(name,body)=>writeFileSync(join(root,name),'#!/bin/sh\n'+body,{mode:0o700});
  executable('git', `case "$1" in status) exit 0;; rev-parse) echo aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa;; branch) echo release/redesign;; diff) echo "\${FAKE_CHANGED_PATH:-frontend/src/App.jsx}";; esac\n`);
  executable('npm', 'exit 0\n');
  executable('npx', `echo "$1 $2" >> "$TEST_COMMANDS"\ncase "$1" in api) echo '{"id":"${project}","ssoProtection":{"deploymentType":"all_except_custom_domains"}}';; vercel) case "$2" in api) echo '{"id":"${project}","ssoProtection":{"deploymentType":"all_except_custom_domains"}}';; deploy) echo '{"status":"ok","deployment":{"readyState":"READY","url":"https://review.example.vercel.app","id":"dpl_test"}}';; *) exit 99;; esac;; *) exit 98;; esac\n`);
  try {
    const env={...process.env,PATH:root+':'+process.env.PATH,TEST_COMMANDS:marker,
      SWIFTCHART_BACKEND_ORIGIN:'https://backend.example',VITE_SUPABASE_URL:'https://project.supabase.co',
      VITE_SUPABASE_ANON_KEY:'sb_publishable_fixture',...extra};
    delete env.APPROVED_FRONTEND_PRODUCTION_SHA;
    const result=spawnSync('bash',[script,...args],{env,encoding:'utf8'});
    return {...result,commands:existsSync(marker)?readFileSync(marker,'utf8'):''};
  } finally {rmSync(root,{recursive:true,force:true});}
}

test('manual deploy defaults to preview and never promotes or aliases',()=>{
  const result=run();
  assert.equal(result.status,0,result.stderr);
  assert.match(result.stdout,/"environment":"preview"/);
  assert.equal(JSON.parse(result.stdout).url,'https://review.example.vercel.app');
  assert.match(result.commands,/vercel deploy/);
  assert.doesNotMatch(result.commands,/promote|alias/);
});
test('production is refused before contacting Vercel without ship-it approval',()=>{
  const result=run(['production','https://review.example.vercel.app']);
  assert.equal(result.status,1);
  assert.match(result.stderr,/ship-it approval/);
  assert.equal(result.commands,'');
});
test('frontend-only soak exception cannot include a backend change',()=>{
  const result=run([],{FAKE_CHANGED_PATH:'backend/app/config.py'});
  assert.equal(result.status,1);
  assert.match(result.stderr,/changed non-frontend path/);
  assert.equal(result.commands,'');
});
