export const SENTINEL_CATEGORIES = [
  ["QUALIFIED", "Qualified"], ["SETUPS", "Setups"], ["WATCHLIST", "Watchlist"],
];

export function isQualifiedAsset(asset) {
  return asset?.qualified === true && !asset.stale && ["ESTABLISHED", "EMERGING"].includes(asset.state);
}

export function filterSentinelAssets(assets, { query = "", category = "QUALIFIED" } = {}) {
  const needle = query.trim().toLowerCase();
  const selected = SENTINEL_CATEGORIES.some(([key]) => key === category) ? category : "QUALIFIED";
  return assets.filter((asset) => (
    (selected === "WATCHLIST" ? asset.state === "WATCHLIST"
      : selected === "SETUPS" ? Boolean(preferredSentinelSetup(asset)) : isQualifiedAsset(asset))
    && (!needle || [asset.name, asset.symbol, asset.mint].some((value) => String(value || "").toLowerCase().includes(needle)))
  )).sort((a, b) => (Number(b.liquidity_usd) || 0) - (Number(a.liquidity_usd) || 0));
}

export function sentinelNumber(value, currency = false) {
  if (value === null || value === undefined || value === "" || !Number.isFinite(Number(value))) return "—";
  return new Intl.NumberFormat(undefined, {
    ...(currency ? { style: "currency", currency: "USD" } : {}),
    notation: Number(value) >= 1000 ? "compact" : "standard",
    maximumFractionDigits: currency && Number(value) < 1 ? 8 : 2,
  }).format(Number(value));
}

export function spotOpportunities(asset, timeframe) {
  if (!isQualifiedAsset(asset)) return [];
  return (asset.analysis || []).filter((analysis) => analysis.timeframe === timeframe)
    .flatMap((analysis) => analysis.opportunities || [])
    .filter((idea) => String(idea.direction).toLowerCase() === "long" && idea.strategy_decision === "TRADE" && idea.entry_status === "READY");
}

export function preferredSentinelSetup(asset) {
  for (const timeframe of ["4h", "1h"]) {
    const setup = spotOpportunities(asset, timeframe)[0];
    if (setup) return { ...setup, timeframe };
  }
  return null;
}

export function sentinelPrice(value) {
  if (value === null || value === undefined || value === "" || !Number.isFinite(Number(value))) return "—";
  const amount = Number(value);
  const precision = amount > 0 && amount < 1 ? { minimumSignificantDigits: 2, maximumSignificantDigits: 4 } : { maximumFractionDigits: 2 };
  return new Intl.NumberFormat(undefined, { style: "currency", currency: "USD", ...precision }).format(amount);
}

export function sentinelChange(value) {
  if (value === null || value === undefined || value === "" || !Number.isFinite(Number(value))) return { label: "—", tone: "", available: false };
  const amount = Number(value);
  return {
    label: `${amount > 0 ? "+" : ""}${amount.toFixed(2)}%`,
    tone: amount > 0 ? "positive" : amount < 0 ? "negative" : "",
    available: true,
  };
}

export function visibleQualificationReasons(asset) {
  return (asset.qualification_reasons || [])
    .filter((reason) => !/automatic admission|qualification review|request budget|queued|policy/i.test(reason))
    .map((reason) => reason === "Awaiting sustained liquidity and volume observations."
      ? "Liquidity and volume history is still being verified." : reason);
}
