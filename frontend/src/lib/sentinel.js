export const SENTINEL_CATEGORIES = [
  ["READY", "Ready"], ["DEVELOPING", "Developing"], ["WATCHLIST", "Watchlist"], ["QUALIFIED", "Qualified"],
];

export function normalizeSentinelCategory(value) {
  const upper = String(value || "").toUpperCase();
  if (upper === "SETUPS") return "READY";
  return SENTINEL_CATEGORIES.some(([key]) => key === upper) ? upper : "READY";
}

export function isQualifiedAsset(asset) {
  return asset?.qualified === true && !asset.stale && ["ESTABLISHED", "EMERGING"].includes(asset.state);
}

export function preferredDevelopingSetup(asset) {
  if (!isQualifiedAsset(asset) || preferredSentinelSetup(asset)) return null;
  for (const timeframe of ["4h", "1h"]) {
    const row = (asset.analysis || []).find((analysis) => analysis.timeframe === timeframe && analysis.setup_status === "developing");
    if (row) return { ...(row.developing_setup || {}), timeframe, market_regime: row.developing_setup?.market_regime || row.market_regime, direction: row.developing_setup?.direction || row.direction };
  }
  return null;
}

export function filterSentinelAssets(assets, { query = "", category = "READY" } = {}) {
  const needle = query.trim().toLowerCase();
  const selected = normalizeSentinelCategory(category);
  return assets.filter((asset) => (
    (selected === "WATCHLIST" ? asset.state === "WATCHLIST"
      : selected === "READY" ? Boolean(preferredSentinelSetup(asset))
        : selected === "DEVELOPING" ? Boolean(preferredDevelopingSetup(asset))
          : isQualifiedAsset(asset))
    && (!needle || [asset.name, asset.symbol, asset.mint].some((value) => String(value || "").toLowerCase().includes(needle)))
  )).sort((a, b) => (Number(b.liquidity_usd) || 0) - (Number(a.liquidity_usd) || 0));
}

export function sentinelNumber(value, currency = false) {
  if (value === null || value === undefined || value === "" || !Number.isFinite(Number(value))) return "—";
  return new Intl.NumberFormat("en-US", {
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
  return new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", ...precision }).format(amount);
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
