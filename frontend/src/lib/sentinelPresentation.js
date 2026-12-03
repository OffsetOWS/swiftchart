import { isQualifiedAsset } from "./sentinel.js";

function finite(value) {
  if (value === null || value === undefined || value === "" || typeof value === "boolean") return null;
  return Number.isFinite(Number(value)) ? Number(value) : null;
}

export function compactValue(value, currency = false, digits = 3) {
  const number = finite(value);
  if (number === null) return "—";
  return new Intl.NumberFormat("en-US", {
    ...(currency ? { style:"currency", currency:"USD" } : {}), notation:"compact", maximumSignificantDigits:digits,
  }).format(number);
}

export function setupRange(values) {
  if (!Array.isArray(values) || values.length !== 2 || values.some((v) => finite(v) === null)) return "—";
  if(Number(values[0])===Number(values[1])) return setupPrice(values[0]);
  return `${setupPrice(values[0])}–${setupPrice(values[1]).replace(/^\$/, "")}`;
}

export function setupPrice(value) {
  const number = finite(value);
  return number === null ? "—" : new Intl.NumberFormat("en-US", { style:"currency", currency:"USD", minimumFractionDigits:2, maximumFractionDigits:12 }).format(number);
}

export function riskReward(value) {
  const number = finite(value);
  return number !== null && number > 0 ? `${number.toFixed(1)}R` : "—";
}

function minimum(text, days = false) {
  const expression = days
    ? /(?:at least|above (?:its|the))\s+([\d,]+)(?:\s*[- ]\s*|\s+)days?/i
    : /(?:at least|above (?:the|its)|against (?:a|an))\s+\$([\d,.]+)(?:\s+(thousand|million|billion))?/i;
  const match = text.match(expression);
  if (!match) return null;
  return Number(match[1].replaceAll(",", "")) * ({ thousand:1000, million:1000000, billion:1000000000 }[match[2]?.toLowerCase()] || 1);
}

export function qualificationRow(asset, check) {
  const title = check.title.toLowerCase();
  const status = { passed:"Passed", pending:"Pending", failed:"Failed", unavailable:"Unavailable", sample:"Sample" }[check.status] || "Pending";
  let label = check.title, value = null, threshold = null, currency = true, days = false, digits = 3;
  if (title.includes("volume")) { label="24h volume"; value=asset.volume_24h_usd; digits=4; }
  else if (title.includes("liquidity")) { label="Liquidity"; value=asset.liquidity_usd; }
  else if (/market (?:capitalization|value)/.test(title)) { label="Market cap"; value=asset.market_cap_usd; }
  else if (title.includes("pool history")) { label="Pool age"; value=asset.pool_age_days; days=true; }
  else if (title.includes("buying") || title.includes("transactions")) {
    return { label:"Trading activity", summary:`${compactValue(asset.transactions_24h)} trades · 24h`, status };
  } else if (title.includes("chart")) {
    const frames = [["1h","Hourly"],["4h","Four-hour"],["1d","Daily"]];
    const history = frames.map(([frame,name]) => {
      const supplied = check.text.match(new RegExp(`${name}: (\\d+) of (\\d+) completed candles`,"i"));
      return supplied ? `${frame.toUpperCase()} ${supplied[1]}/${supplied[2]}` : `${frame.toUpperCase()} ${asset.candles?.[frame]?.length || 0}`;
    }).join(" · ");
    return { label:"Chart history", status, summary:check.status === "sample" ? "Illustrative candles" : history };
  } else if (title.includes("consistency")) {
    return { label:"Stability", status, summary:check.status === "passed" ? "Repeat observations confirmed" : check.status === "sample" ? "Illustrative observations" : "Repeat observations pending" };
  }
  threshold = minimum(check.text, days);
  const amount = days ? finite(value) === null ? "—" : `${Math.floor(Number(value))}d` : compactValue(value,currency,digits);
  const floor = threshold === null ? "" : ` · min ${days ? `${threshold}d` : compactValue(threshold,currency)}`;
  return { label, summary:`${amount}${floor}`, status };
}

export function qualificationIntro(asset) {
  if (asset.demo) return "Illustrative qualification checks. Sample data only.";
  if (asset.stale) return "Fresh data needed to confirm qualification.";
  if (isQualifiedAsset(asset)) return "Meets Sentinel’s market and chart requirements.";
  return asset.state === "WATCHLIST" ? "Meets core market requirements. Qualification pending." : "Some market or data requirements are not met.";
}

export function trendLabel(analysis) {
  if (!analysis) return "";
  const regime = { TRENDING_UP:"Uptrend", TRENDING_DOWN:"Downtrend", RANGE_BOUND:"Range", RANGING:"Range", HIGH_VOLATILITY:"Volatile" }[analysis.market_regime];
  const direction = { HTF_BULLISH:"Bullish", HTF_BEARISH:"Bearish", HTF_NEUTRAL:"Neutral" }[analysis.direction];
  return [regime,direction].filter(Boolean).join(" · ");
}
