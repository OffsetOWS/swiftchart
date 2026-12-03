import test from "node:test";
import assert from "node:assert/strict";
import {sortResearchAssets,researchFrame,loadSavedAssets,savedAssetsKey} from "./sentinelResearch.js";
const idea={direction:"Long",strategy_decision:"TRADE",entry_status:"READY",entry_zone:[99,101],stop_loss:95,take_profit_1:110,take_profit_2:120};
function asset() {
  return {mint:"A".repeat(32),symbol:"A",state:"EMERGING",qualified:true,stale:false,updated_at:"2026-12-01",analysis:[{timeframe:"4h",opportunities:[idea]}],
    intelligence:{frames:[{mint:"A".repeat(32),timeframe:"4h",analyzed_at:"2026-12-01",analysis_version:"recorded-analysis",candidates:[{idea,thesis:{status:"confirmed",sections:[{title:"Market context",text:"Recorded context."}]}}]}]}};
}
test("research never grants an entry to stale, unqualified, old or mismatched assets",()=>{
  assert.equal(researchFrame(asset(),"4h").status,"confirmed");
  for(const update of [{qualified:false},{stale:true},{state:"WATCHLIST"},{updated_at:"2026-12-02"},{mint:"B".repeat(32)}]) assert.equal(researchFrame({...asset(),...update},"4h").candidates.length,0);
  const mismatch=asset();mismatch.intelligence.frames[0].candidates[0]={idea:{...idea,stop_loss:96},thesis:{status:"confirmed"}};
  assert.equal(researchFrame(mismatch,"4h").candidates.length,0);
  const bearish=asset();bearish.intelligence.frames[0].candidates[0]={idea:{...idea,direction:"Short"},thesis:{status:"confirmed"}};
  assert.equal(researchFrame(bearish,"4h").candidates.length,0);
});
test("all market sorts keep missing values last and preserve negative performance",()=>{
  const assets=[{symbol:"A",mint:"a",liquidity_usd:1,volume_24h_usd:10,market_cap_usd:2,price_change_24h:-1},{symbol:"B",mint:"b",liquidity_usd:2,volume_24h_usd:1,market_cap_usd:10,price_change_24h:-5},{symbol:"C",mint:"c",price_change_24h:null}];
  for(const [sort,first] of [["liquidity","B"],["volume","A"],["market_cap","B"],["performance","A"]]) {
    const result=sortResearchAssets(assets,sort);assert.equal(result[0].symbol,first);assert.equal(result.at(-1).symbol,"C");
  }
  assert.deepEqual(sortResearchAssets(assets,"volume",true,["b"]).map(a=>a.symbol),["B"]);
  assert.equal(assets[0].symbol,"A");
});
test("personal watchlists are account scoped, validated and resilient to unavailable storage",()=>{
  assert.notEqual(savedAssetsKey("one"),savedAssetsKey("two"));
  assert.deepEqual(loadSavedAssets({getItem:()=>JSON.stringify(["A".repeat(32),"A".repeat(32),"bad"])},"key"),["A".repeat(32)]);
  assert.deepEqual(loadSavedAssets({getItem:()=>{throw Error("denied");}},"key"),[]);
});
