import { useEffect, useMemo, useState } from "react";
import { ArrowLeft, ChevronRight, RefreshCw, Search, ShieldCheck } from "lucide-react";
import { useAuth } from "../lib/AuthContext.jsx";
import { getSentinelAsset, getSentinelUniverse, runSentinelScan } from "../lib/api.js";
import { filterSentinelAssets, isQualifiedAsset, SENTINEL_CATEGORIES, sentinelNumber, spotOpportunities } from "../lib/sentinel.js";
import GraphiteStateCard from "./GraphiteStateCard.jsx";
import ForexPairChart from "./ForexPairChart.jsx";
import "../styles/sentinel.css";

function updatedLabel(value) {
  const date = new Date(value || "");
  return Number.isFinite(date.getTime()) ? date.toLocaleString(undefined, { dateStyle: "short", timeStyle: "short" }) : "Awaiting discovery";
}

function Qualification({ asset }) {
  return (
    <section className="sentinel-qualification" aria-label="Asset qualification">
      <span className={`sentinel-status ${isQualifiedAsset(asset) ? "qualified" : ""}`}>
        <ShieldCheck size={14} aria-hidden="true" />{asset.stale ? "Stale data" : isQualifiedAsset(asset) ? "Qualified" : asset.state === "EXCLUDED" ? "Excluded" : "Under review"}
      </span>
      <ul>{(asset.qualification_reasons || []).map((reason) => <li key={reason}>{reason}</li>)}</ul>
      <p>Updated {updatedLabel(asset.updated_at)}</p>
    </section>
  );
}

function AssetDetail({ asset, light, onClose }) {
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState("");
  const [timeframe, setTimeframe] = useState("4h");
  useEffect(() => {
    let active = true;
    getSentinelAsset(asset.mint).then((value) => {
      if (active) setDetail(value);
    }).catch(() => { if (active) setError("Asset details could not be refreshed."); });
    return () => { active = false; };
  }, [asset.mint, asset.updated_at]);
  // The latest universe status always overrides previously fetched qualification.
  const current = { ...(detail || asset), state: asset.state, qualified: asset.qualified, stale: asset.stale, qualification_reasons: asset.qualification_reasons };
  const candles = detail?.candles?.[timeframe] || [];
  const chart = useMemo(() => ({ candles }), [candles]);
  const opportunities = spotOpportunities(current, timeframe);
  const analysis = (current.analysis || []).find((entry) => entry.timeframe === timeframe);
  return (
    <article className="sentinel-detail">
      <button type="button" className="sentinel-back" onClick={onClose}><ArrowLeft size={16} />All assets</button>
      <div className="sentinel-asset-title"><h1>{asset.symbol}</h1><span>Solana · Spot</span></div>
      <p>{asset.name}</p>
      <strong className="sentinel-price">{sentinelNumber(asset.price_usd, true)}</strong>
      <dl className="sentinel-metrics">
        <div><dt>Liquidity</dt><dd>{sentinelNumber(asset.liquidity_usd, true)}</dd></div>
        <div><dt>24h volume</dt><dd>{sentinelNumber(asset.volume_24h_usd, true)}</dd></div>
        <div><dt>24h transactions</dt><dd>{sentinelNumber(asset.transactions_24h)}</dd></div>
        <div><dt>Market cap</dt><dd>{sentinelNumber(asset.market_cap_usd, true)}</dd></div>
        <div><dt>FDV</dt><dd>{sentinelNumber(asset.fdv_usd, true)}</dd></div>
        <div><dt>Pool age</dt><dd>{asset.pool_age_days == null ? "—" : `${Math.floor(asset.pool_age_days)} days`}</dd></div>
      </dl>
      <Qualification asset={current} />
      {error ? <p role="alert">{error}</p> : null}
      <section aria-label="Token chart and technical analysis">
        <div className="sentinel-section-title"><h2>Technical analysis</h2><div className="sentinel-timeframes">{["1h", "4h"].map((frame) => <button type="button" key={frame} aria-pressed={frame === timeframe} onClick={() => setTimeframe(frame)}>{frame.toUpperCase()}</button>)}</div></div>
        {candles.length ? <ForexPairChart snapshot={chart} light={light} /> : <p className="sentinel-note">{detail ? "Historical candles have not passed qualification for this asset." : "Loading asset details…"}</p>}
        {analysis ? <p>{String(analysis.market_regime || "").replaceAll("_", " ")} · {String(analysis.direction || "").replaceAll("_", " ")}</p> : null}
        {opportunities.length ? opportunities.map((idea, index) => (
          <section className="sentinel-opportunity" key={index}>
            <h3>Long setup · {timeframe.toUpperCase()}</h3><p>{idea.reason}</p>
            <dl className="sentinel-metrics">
              <div><dt>Entry zone</dt><dd>{(idea.entry_zone || []).map((v) => sentinelNumber(v, true)).join(" – ")}</dd></div>
              <div><dt>Stop-loss</dt><dd>{sentinelNumber(idea.stop_loss, true)}</dd></div>
              <div><dt>Take-profit 1</dt><dd>{sentinelNumber(idea.take_profit_1, true)}</dd></div>
              <div><dt>Take-profit 2</dt><dd>{sentinelNumber(idea.take_profit_2, true)}</dd></div>
              <div><dt>Risk / reward</dt><dd>{sentinelNumber(idea.risk_reward_ratio)}R</dd></div>
            </dl>
            <p>Invalidation: {idea.invalid_condition || "Unavailable"}</p>
          </section>
        )) : <p className="sentinel-note">{isQualifiedAsset(current) ? analysis?.reason || "No qualified spot setup at this time." : "Technical opportunities appear after all mandatory qualification checks pass."}</p>}
      </section>
      <section className="sentinel-identifiers"><h2>Asset identity</h2><span>Token mint</span><code>{asset.mint}</code><span>Primary pool</span><code>{asset.pool_address}</code></section>
      {detail?.security ? <p className="sentinel-note">Security data: {detail.security.status === "provider_reported" ? "provider reported; not a safety guarantee" : "unverified"}. Holder concentration: {detail.security.top_10_percentage == null ? "unavailable" : `${detail.security.top_10_percentage}% in the top 10 (provider reported)`}.</p> : null}
      {detail?.qualification_history?.length ? <details className="sentinel-history"><summary>Qualification history</summary>{detail.qualification_history.map((entry, index) => <p key={index}>{updatedLabel(entry.assessed_at * 1000)} · {entry.state}<br />{entry.reasons.join(" ")}</p>)}</details> : null}
    </article>
  );
}

export default function SentinelScreen({ light = false, onNavigate }) {
  const auth = useAuth();
  const [snapshot, setSnapshot] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [scanBusy, setScanBusy] = useState(false);
  const [scanMessage, setScanMessage] = useState("");
  const [reload, setReload] = useState(0);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("QUALIFIED");
  const [sort, setSort] = useState("liquidity_usd");
  const [selectedMint, setSelectedMint] = useState("");
  useEffect(() => {
    let active = true;
    const load = () => getSentinelUniverse().then((value) => {
      if (!Array.isArray(value.assets)) throw new Error("Invalid asset response");
      if (active) { setSnapshot(value); setError(""); }
    }).catch(() => { if (active) setError("Solana discovery is unavailable. Please try again shortly."); }).finally(() => { if (active) setLoading(false); });
    load();
    const timer = window.setInterval(load, 30_000);
    return () => { active = false; window.clearInterval(timer); };
  }, [reload]);
  const assets = snapshot?.assets || [];
  // An unavailable refresh cannot leave a formerly qualified opportunity actionable.
  const visibleAssets = useMemo(() => error || snapshot?.error ? assets.map((asset) => ({ ...asset, stale: true, qualified: false })) : assets, [assets, error, snapshot?.error]);
  const filtered = useMemo(() => filterSentinelAssets(visibleAssets, { query, category, sort }), [visibleAssets, query, category, sort]);
  const selectedAsset = visibleAssets.find((asset) => asset.mint === selectedMint);
  async function scan() {
    if (!auth.isAuthenticated) { onNavigate?.("/login?returnTo=%2Fapp%2Fsentinel"); return; }
    setScanBusy(true); setScanMessage("");
    try {
      const result = await runSentinelScan(auth.session?.access_token);
      setScanMessage(result.message); setReload((value) => value + 1);
    } catch (error) { setScanMessage(error?.message || "Scan could not start. Try again shortly."); }
    finally { setScanBusy(false); }
  }
  return (
    <div className="graphite-screen sentinel-screen">
      {selectedAsset ? <AssetDetail asset={selectedAsset} light={light} onClose={() => setSelectedMint("")} /> : <>
        <section className="sentinel-intro"><div><span className="sentinel-eyebrow">Solana · Onchain</span><h1>Discover with conviction.</h1><p>Liquid, active assets. Qualified for SwiftChart analysis.</p></div><button type="button" className="sentinel-scan" onClick={scan} disabled={!snapshot || scanBusy || snapshot.refreshing} aria-busy={scanBusy || snapshot?.refreshing}><RefreshCw size={15} aria-hidden="true" />{scanBusy || snapshot?.refreshing ? "Scanning…" : "Scan Solana"}</button></section>
        <div className="sentinel-overview"><div><strong>{snapshot ? visibleAssets.filter(isQualifiedAsset).length : "—"}</strong><span>Qualified assets</span></div><div><strong>{snapshot ? assets.length : "—"}</strong><span>Discovered assets</span></div><div><strong>{snapshot ? assets.filter((a) => a.state === "WATCHLIST").length : "—"}</strong><span>On watchlist</span></div></div>
        <label className="graphite-search sentinel-search"><Search size={17} aria-hidden="true" /><input aria-label="Search Solana tokens" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search token or mint address" type="search" /></label>
        <div className="sentinel-categories" aria-label="Asset categories">{SENTINEL_CATEGORIES.map(([value, label]) => <button type="button" key={value} aria-pressed={category === value} onClick={() => setCategory(value)}>{label}</button>)}</div>
        <div className="sentinel-section-title"><h2>{category === "ALL" ? "Discovered assets" : SENTINEL_CATEGORIES.find(([value]) => value === category)?.[1]}</h2><label className="sentinel-sort">Sort by<select aria-label="Sort Solana assets" value={sort} onChange={(event) => setSort(event.target.value)}><option value="liquidity_usd">Liquidity</option><option value="volume_24h_usd">24h volume</option><option value="transactions_24h">Activity</option></select></label></div>
        {loading ? <GraphiteStateCard tone="loading" title="Discovering Solana assets" message="Loading Sentinel's latest verified snapshot." busy /> : null}
        {error || snapshot?.error ? <GraphiteStateCard tone="error" title="Discovery unavailable" message={error || snapshot.error} actionLabel="Retry" onAction={() => setReload((value) => value + 1)} /> : null}
        {!loading && snapshot && !filtered.length ? <GraphiteStateCard tone="empty" title={query ? "No matching tokens" : category === "QUALIFIED" ? "No assets qualified yet" : "No assets in this category"} message={query ? "Try a name, symbol or full Solana mint address." : "Assets appear here after Sentinel verifies their market data and qualification checks."} actionLabel={category === "QUALIFIED" && assets.length ? "Browse discovered assets" : undefined} onAction={() => setCategory("ALL")} /> : null}
        <div className="sentinel-assets">{filtered.map((asset) => <button type="button" key={asset.mint} className="sentinel-asset" onClick={() => setSelectedMint(asset.mint)} aria-label={`View ${asset.symbol} qualification and analysis`}><span className="sentinel-token-mark" aria-hidden="true">{asset.symbol.slice(0, 2)}</span><span className="sentinel-token-name"><strong>{asset.symbol}</strong><span>{asset.name}</span><small>{asset.stale ? "Stale data" : isQualifiedAsset(asset) ? "Qualified" : asset.state === "EXCLUDED" ? "Excluded" : "Watchlist"}</small></span><span className="sentinel-token-values"><strong>{sentinelNumber(asset.liquidity_usd, true)}</strong><span>Liquidity</span><small>{sentinelNumber(asset.volume_24h_usd, true)} vol / 24h</small></span><ChevronRight size={14} aria-hidden="true" /></button>)}</div>
        {scanMessage ? <p className="sentinel-note" role="status">{scanMessage}</p> : null}
        {snapshot ? <p className="sentinel-note">Updated {updatedLabel(snapshot.updated_at)}{snapshot.coverage?.partial ? " · Discovery coverage is partial" : ""}{snapshot.provisional_policy ? " · Qualification policy under review" : ""}</p> : null}
      </>}
      <footer className="sentinel-attribution"><a href="https://www.coingecko.com/en/api" target="_blank" rel="noreferrer">Data by CoinGecko API</a><span>Solana spot market intelligence</span></footer>
    </div>
  );
}
