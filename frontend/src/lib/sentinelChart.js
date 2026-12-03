import { isQualifiedAsset, spotOpportunities } from "./sentinel.js";
import { setupRange } from "./sentinelPresentation.js";

function positive(value) {
  if (value === null || value === undefined || value === "" || typeof value === "boolean") return null;
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? number : null;
}

export function sentinelChartModel(asset, timeframe) {
  const candles = asset.candles?.[timeframe] || [];
  const idea = spotOpportunities(asset, timeframe)[0];
  let signal = null;
  if (idea && candles.length && ["1h", "4h"].includes(timeframe)) {
    const entry = Array.isArray(idea.entry_zone) ? idea.entry_zone.map(positive) : [];
    const stop = positive(idea.stop_loss), target1 = positive(idea.take_profit_1), target2 = positive(idea.take_profit_2);
    if (entry.length === 2 && entry.every((value) => value !== null) && entry[0] <= entry[1]
        && stop !== null && stop < entry[0] && target1 !== null && target1 > entry[1] && target2 !== null && target2 >= target1) {
      signal = { side:"long", timeframe:timeframe.toUpperCase(), entryLow:entry[0], entryHigh:entry[1], entryLabel:setupRange(entry).replace(/^\$/, ""), stop, target1, target2, demo:asset.demo === true };
    }
  }
  const prices = candles.map((candle) => positive(candle.close)).filter((value) => value !== null);
  const latestClose=prices.at(-1);
  if (signal) prices.push(signal.entryLow, signal.entryHigh, signal.stop, signal.target1, signal.target2);
  const smallest = prices.length ? Math.min(...prices) : 1;
  const precision = Math.min(12, Math.max(2, Math.ceil(-Math.log10(smallest)) + 3));
  const evidence=asset.intelligence?.frames?.find(frame=>frame.timeframe===timeframe);
  const structure=[];
  if(isQualifiedAsset(asset) && evidence?.analysis_version && evidence.mint===asset.mint && evidence.analyzed_at===asset.updated_at) {
    const close=latestClose;
    const validZone=zone=>positive(zone.lower)!==null && positive(zone.upper)!==null && zone.lower<=zone.upper;
    const support=(evidence.support_zones || []).filter(zone=>validZone(zone) && zone.upper<=close).sort((a,b)=>b.upper-a.upper)[0];
    const resistance=(evidence.resistance_zones || []).filter(zone=>validZone(zone) && zone.lower>=close).sort((a,b)=>a.lower-b.lower)[0];
    if(support) structure.push({id:"support",title:"SUP",price:support.upper,zone:[support.lower,support.upper]});
    if(resistance) structure.push({id:"resistance",title:"RES",price:resistance.lower,zone:[resistance.lower,resistance.upper]});
  }
  return { candles, signal, precision, structure, demo:asset.demo===true };
}
