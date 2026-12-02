export const SENTINEL_CATEGORIES = [
  ["QUALIFIED", "Qualified"], ["ESTABLISHED", "Established"], ["EMERGING", "Emerging"],
  ["WATCHLIST", "Watchlist"], ["ALL", "All assets"],
];

export function isQualifiedAsset(asset) {
  return asset?.qualified === true && !asset.stale && ["ESTABLISHED", "EMERGING"].includes(asset.state);
}

export function filterSentinelAssets(assets, { query = "", category = "QUALIFIED", sort = "liquidity_usd" } = {}) {
  const needle = query.trim().toLowerCase();
  const sortKey = ["liquidity_usd", "volume_24h_usd", "transactions_24h"].includes(sort) ? sort : "liquidity_usd";
  return assets.filter((asset) => (
    (category === "ALL" || (category === "QUALIFIED" ? isQualifiedAsset(asset) : asset.state === category))
    && (!needle || [asset.name, asset.symbol, asset.mint].some((value) => String(value || "").toLowerCase().includes(needle)))
  )).sort((a, b) => (Number(b[sortKey]) || 0) - (Number(a[sortKey]) || 0));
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
