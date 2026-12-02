import assert from "node:assert/strict";
import test from "node:test";
import { validatePublicBuildEnv } from "./publicBuildEnv.js";
const jwt = (role) => ['header', Buffer.from(JSON.stringify({role})).toString('base64url'), 'signature'].join('.');
const production = { VERCEL_ENV:"production", SWIFTCHART_BACKEND_ORIGIN:"https://backend.example", VITE_API_BASE:"https://backend.example", VITE_SUPABASE_URL:"https://project.supabase.co" };
test("public builds accept publishable and legacy anon keys", () => {
  for (const key of ['sb_publishable_local-fixture',jwt('anon')]) {
    assert.equal(validatePublicBuildEnv({...production,VITE_SUPABASE_ANON_KEY:key}).authenticationConfigured,true);
  }
});
test("elevated keys fail before frontend assets are built", () => {
  for (const key of ['sb_secret_local-fixture',jwt('service_role'),jwt('authenticated')]) {
    assert.throws(()=>validatePublicBuildEnv({...production,VITE_SUPABASE_ANON_KEY:key}));
  }
});
test("production requires configured auth and a matching direct HTTPS origin", () => {
  assert.throws(()=>validatePublicBuildEnv(production));
  assert.throws(()=>validatePublicBuildEnv({...production,SWIFTCHART_BACKEND_ORIGIN:"",VITE_SUPABASE_ANON_KEY:jwt("anon")}));
  for (const overrides of [{VITE_API_BASE:''},{VITE_API_BASE:'https://other.example'},{SWIFTCHART_BACKEND_ORIGIN:'http://backend.example'}, {API_TRANSPORT:'rewrite'}, {VITE_DEV_AUTH_BYPASS:'true'}, {VITE_PRO_PLAN_ENABLED:'true'}, {VITE_PRO_PLAN_ENABLED:' TRUE '}, {API_ORIGIN:'https://other.example'}]) {
    assert.throws(()=>validatePublicBuildEnv({...production,VITE_SUPABASE_ANON_KEY:jwt('anon'),...overrides}));
  }
  assert.throws(()=>validatePublicBuildEnv({...production,VITE_SUPABASE_ANON_KEY:jwt('anon'),VITE_SUPABASE_URL:'https://user:credential@project.supabase.co'}));
  assert.equal(validatePublicBuildEnv({}).authenticationConfigured,false);
});
