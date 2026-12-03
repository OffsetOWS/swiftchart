import { isQualifiedAsset, preferredSentinelSetup, spotOpportunities, visibleQualificationReasons } from "./sentinel.js";

export const SENTINEL_SORTS = [["liquidity","Liquidity"],["volume","24h volume"],["market_cap","Market cap"],["performance","24h performance"],["setups","Setup availability"]];
export function sortResearchAssets(assets, sort = "liquidity", savedOnly = false, saved = []) {
  const fields = {liquidity:"liquidity_usd",volume:"volume_24h_usd",market_cap:"market_cap_usd",performance:"price_change_24h"};
  const value = asset => sort === "setups" ? preferredSentinelSetup(asset) ? 2 : isQualifiedAsset(asset) && asset.analysis?.some(a=>a.setup_status==="developing") ? 1 : 0 : asset[fields[sort] || fields.liquidity];
  return assets.filter(a => !savedOnly || saved.includes(a.mint)).slice().sort((a,b) => {
    const av=value(a),bv=value(b);
    const an=av === null || av === undefined || av === "" || !Number.isFinite(Number(av));
    const bn=bv === null || bv === undefined || bv === "" || !Number.isFinite(Number(bv));
    return an !== bn ? an ? 1 : -1 : (an ? 0 : Number(bv)-Number(av)) || String(a.symbol).localeCompare(String(b.symbol));
  });
}
export function assetStatus(asset) {
  return asset.demo ? asset.demo_scenario==="qualified" ? "Qualified · Demo" : "Simulated qualification" : asset.stale ? "Stale data" : isQualifiedAsset(asset) ? "Qualified" : asset.state === "WATCHLIST" ? "Qualification pending" : "Not qualified";
}
export function readable(value) { return String(value || "Not evaluated").replace(/^HTF_/,"").replaceAll("_"," ").toLowerCase().replace(/^\w/, c=>c.toUpperCase()); }
export function researchFrame(asset, timeframe) {
  if (!isQualifiedAsset(asset)) return {status:"not_evaluated",title:"Why no trade?",summary:asset.stale
    ? "Market data is out of date. Technical direction and setups cannot be confirmed."
    : "This asset has not completed qualification, so it has not been approved for technical scanning. Watchlist status does not imply a bearish market.",
    requirements:visibleQualificationReasons(asset),candidates:[]};
  const frame=asset.intelligence?.frames?.find(f=>f.timeframe===timeframe);
  if (!frame?.analysis_version || frame.mint !== asset.mint || frame.analyzed_at !== asset.updated_at) return {status:"unavailable",title:"Why no trade?",summary:"A current strategy assessment with supporting evidence is unavailable. A fresh evaluation is required.",requirements:[],candidates:[]};
  const candidates=(frame.candidates || []).filter(candidate=>{
    if(!Array.isArray(candidate.thesis?.sections) || !candidate.thesis.sections.length || candidate.thesis.sections.some(section=>typeof section.title!=="string" || !(typeof section.text==="string" || Array.isArray(section.items) && section.items.every(item=>typeof item==="string")))) return false;
    if (String(candidate.idea?.direction).toLowerCase()!=="long") return false;
    if (candidate.thesis?.status!=="confirmed") return true;
    return spotOpportunities(asset,timeframe).some(idea=>["entry_zone","stop_loss","take_profit_1","take_profit_2"].every(key=>JSON.stringify(idea[key])===JSON.stringify(candidate.idea[key])));
  });
  if((frame.candidates || []).some(candidate=>candidate.thesis?.status==="confirmed") && !candidates.some(candidate=>candidate.thesis?.status==="confirmed")) return {status:"unavailable",title:"Assessment unavailable",summary:"The recorded thesis does not match the current approved strategy levels. A fresh assessment is required.",requirements:[],candidates:[]};
  return {...frame,candidates,status:candidates.some(c=>c.thesis.status==="confirmed") ? "confirmed" : candidates.some(c=>c.thesis.status==="developing") ? "developing" : "no_trade"};
}
export function safeResearchRequirements(values=[]) {
  return values.filter(v=>! /automatic admission|request budget|queued|policy|qualification review/i.test(v));
}
export function savedAssetsKey(userId) { return "swiftchart.sentinel.saved.v1:"+ (userId || "guest"); }
export function loadSavedAssets(storage,key) {
  try { const value=JSON.parse(storage.getItem(key)||"[]"); return Array.isArray(value) ? [...new Set(value.filter(m=>typeof m==="string" && /^[1-9A-HJ-NP-Za-km-z]{32,44}$/.test(m)))].slice(0,500) : []; } catch { return []; }
}
