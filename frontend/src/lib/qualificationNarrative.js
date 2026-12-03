import { isQualifiedAsset } from "./sentinel.js";
import { compactValue } from "./sentinelPresentation.js";

const number=value=>value!==null && value!==undefined && value!=="" && typeof value!=="boolean" && Number.isFinite(Number(value)) ? Number(value) : null;
const join=items=>items.length<3 ? items.join(" and ") : items.slice(0,-1).join(", ")+", and "+items.at(-1);
const date=value=>{const parsed=new Date(value);return Number.isFinite(parsed.getTime()) ? parsed.toLocaleDateString(undefined,{day:"numeric",month:"short",year:"numeric"}) : null;};

export function currentQualification(asset) {
  const explanation=asset.qualification_explanation;
  return explanation && explanation.qualified===isQualifiedAsset(asset) && explanation.stale===Boolean(asset.stale) && explanation.updated_at===asset.updated_at ? explanation : null;
}

export function qualificationNarrative(asset) {
  const qualifiedDemo=asset.demo && asset.demo_scenario==="qualified";
  if(asset.demo && !qualifiedDemo) return [
    "This is a synthetic strategy verification fixture. Its qualification is simulated and does not represent a live asset passing Sentinel’s market checks.",
    "The preview is for checking the research interface only. Its prices, eligibility and trading setup must not be treated as a live market assessment.",
  ];
  const explanation=currentQualification(asset);
  if(!explanation) return [
    asset.stale ? "Market data is out of date, so the asset’s current qualification cannot be confirmed." : "The current qualification assessment could not be refreshed.",
    "Fresh, verified market and chart data are needed before Sentinel can confirm eligibility for technical scanning. A previous assessment is not a current trading signal.",
  ];
  const checks=explanation.checks || [];
  const find=pattern=>checks.find(check=>pattern.test(check.title));
  const symbol=asset.symbol || "This asset";
  const market=[
    [find(/available liquidity/i),"primary-pool liquidity",asset.liquidity_usd],
    [find(/24-hour trading volume/i),"24-hour pool volume",asset.volume_24h_usd],
    [find(/market capitalization|verified market value/i),"reported market capitalization",asset.market_cap_usd],
  ];
  const readings=market.map(([check,label,fallback])=>{
    const value=number(check && Object.hasOwn(check,"observed") ? check.observed : fallback);
    const required=number(check?.required);
    return value===null ? label+" is unavailable" : label+" is "+compactValue(value,true,label.includes("volume") ? 4 : 3)+(required===null ? "" : " against a "+compactValue(required,true)+" minimum");
  });
  let first=(qualifiedDemo ? "Fictional demo data. " : "")+(asset.stale ? "In the last recorded readings, " : symbol+"’s ")+join(readings)+".";
  const pool=find(/pool history/i),age=number(pool && Object.hasOwn(pool,"observed") ? pool.observed : asset.pool_age_days);
  if(age!==null) first+=" The pool "+(asset.stale ? "was recorded as " : "is ")+Math.floor(age)+" days old"+(number(pool?.required)===null ? "" : " against a "+pool.required+"-day minimum")+".";
  const activity=find(/recent buying|transactions/i),transactions=number(activity && Object.hasOwn(activity,"observed") ? activity.observed : asset.transactions_24h);
  if(transactions!==null) first+=" It recorded "+compactValue(transactions)+" transactions over 24 hours.";
  const consistency=find(/consistency over time/i);
  if(!asset.stale && consistency?.status==="passed") first+=" Separate observations confirm that liquidity and volume have remained above their required levels.";

  const assessment=[];
  if(asset.stale) assessment.push("These readings are out of date. Qualification and any previous trading conclusions cannot be treated as current.");
  else if(isQualifiedAsset(asset)) assessment.push(qualifiedDemo ? "In this preview, "+symbol+" is shown as qualified, with the market, historical-data and consistency checks complete." : "Sentinel currently classifies "+symbol+" as qualified for technical scanning.");
  else assessment.push(symbol+(asset.state==="WATCHLIST" ? " remains on Watchlist while its outstanding requirements are completed." : " has not passed the mandatory requirements for technical scanning."));
  assessment.push(...(explanation.blockers || []));
  if(!asset.stale) {
    const failed=checks.filter(check=>check.required_for_qualification!==false && check.status==="failed");
    if(failed.length) assessment.push(join(failed.map(check=>check.title.toLowerCase()))+" "+(failed.length===1 ? "has" : "have")+" not passed the required checks.");
    const unavailable=market.filter(([check])=>check?.status==="unavailable").map(([,label])=>label);
    if(unavailable.length) assessment.push("Current "+join(unavailable)+" cannot be verified.");
    const chart=find(/^chart history/i);
    if(chart?.status==="pending" || chart?.status==="unavailable") {
      const missing=[["1h","1-hour"],["4h","4-hour"],["1d","daily"]].flatMap(([key,label])=>{
        const observed=number(chart.observed?.[key]),required=number(chart.required?.[key]);
        return observed!==null && required!==null && observed<required ? ["the "+label+" chart has "+observed+" of "+required+" required completed candles"] : [];
      });
      if(missing.length) assessment.push("Chart history is incomplete: "+join(missing)+".");
      else if(/gaps|missing.*intervals/i.test(chart.text || "")) assessment.push("Missing candle intervals prevent the chart history from passing its continuity check.");
      else if(/out of date|stale/i.test(chart.text || "")) assessment.push("The chart history needs fresh completed candles.");
      else if(/consistent trading|sustained trading/i.test(chart.text || "")) assessment.push("Recent chart history does not yet confirm sustained trading activity.");
      else assessment.push("Sufficient, continuous chart history has not yet been verified.");
    }
    if(consistency?.status==="pending") assessment.push("Liquidity and volume still need to be verified across separate observations.");
    if(find(/final eligibility review/i)?.status==="pending") assessment.push("Final eligibility review is also pending.");
  }
  const third=[];
  const security=find(/trading restrictions/i);
  if(security?.status==="unavailable") third.push("The provider has not confirmed the optional trading-restriction information.");
  else if(security?.status==="passed") third.push("The provider reports no honeypot restriction; this limited check is not a token safety guarantee.");
  const discovered=(asset.qualification_history || []).find(event=>event.event==="discovered");
  const discoveredDate=discovered && number(discovered.assessed_at)!==null && date(discovered.assessed_at*1000);
  if(discoveredDate) third.push("Sentinel first recorded the asset on "+discoveredDate+".");
  const latest=(asset.qualification_history || [])[0];
  const latestDate=latest && number(latest.assessed_at)!==null && date(latest.assessed_at*1000);
  const transition={promoted:"promoted it to qualified status",suspended:"suspended it from scanning",returned_to_watchlist:"returned it to Watchlist"}[latest?.event];
  if(transition && latestDate) third.push("Sentinel "+transition+" on "+latestDate+".");
  third.push(qualifiedDemo ? "This is a layout preview, not a live qualification or trading signal. A real asset must independently pass Sentinel’s qualification and the strategy’s entry and risk checks." : isQualifiedAsset(asset) ? "Qualification makes the asset eligible for analysis, not a recommendation to buy. Any trade still needs a separate strategy trigger, entry confirmation and valid risk levels."
    : "This is an asset-eligibility assessment, not a trading signal. A confirmed opportunity requires completed qualification followed by the strategy’s own entry and risk checks.");
  return [first,assessment.join(" "),third.join(" ")];
}
