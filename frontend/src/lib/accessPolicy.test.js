import assert from 'node:assert/strict';
import test from 'node:test';
import {activePlan,requiresPaidScreen} from './accessPolicy.js';
const now=Date.parse('2026-12-01T12:00:00Z');
for(const plan of ['basic','pro'])test(`${plan} requires active status and future expiry`,()=>{
 assert.equal(activePlan({plan,status:'active',expires_at:'2026-12-02T12:00:00Z'},now),true);
 assert.equal(activePlan({plan,status:'active',expires_at:'2026-12-01T12:00:00Z'},now),false);
 assert.equal(activePlan({plan,status:'expired',expires_at:'2026-12-02T12:00:00Z'},now),false);
});
test('all data screens require payment, recovery screens remain reachable',()=>{
 for(const path of ['/app','/app/home','/app/scan','/app/history','/app/notifications','/app/signal/1','/app/forex/EURUSD','/app/forex/currency-strength','/preview','/mobile-demo'])assert.equal(requiresPaidScreen(path),true,path);
 for(const path of ['/app/account','/app/upgrade','/admin/payments','/docs','/login'])assert.equal(requiresPaidScreen(path),false,path);
});
