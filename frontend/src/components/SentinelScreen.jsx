import { useEffect, useMemo, useState } from "react";
import { ArrowLeft, ChevronRight, RefreshCw, Search, ShieldCheck } from "lucide-react";
import { getSentinelAsset, getSentinelUniverse } from "../lib/api.js";
import { filterSentinelAssets, isQualifiedAsset, preferredSentinelSetup, SENTINEL_CATEGORIES, sentinelChange, sentinelNumber, sentinelPrice, spotOpportunities, visibleQualificationReasons } from "../lib/sentinel.js";
import GraphiteStateCard from "./GraphiteStateCard.jsx";
import ForexPairChart from "./ForexPairChart.jsx";
import InstrumentLogo from "./InstrumentLogo.jsx";
import "../styles/sentinel.css";

function updatedLabel(value) {
  const date = new Date(value || "");
  return Number.isFinite(date.getTime()) ? date.toLocaleString(undefined, { dateStyle: "short", timeStyle: "short" }) : "Awaiting discovery";
}

function Qualification({ asset }) {
  const reasons = visibleQualificationReasons(asset);
  return (
    <section className="sentinel-qualification" aria-label="Asset qualification">
      <span className={`sentinel-status ${isQualifiedAsset(asset) ? "qualified" : ""}`}>
        <ShieldCheck size={14} aria-hidden="true" />{asset.stale ? "Stale data" : isQualifiedAsset(asset) ? "Qualified" : "Watchlist"}
      </span>
      {reasons.length ? <details className="sentinel-qualification-details"><summary>Qualification details</summary><ul>{reasons.map((reason) => <li key={reason}>{reason}</li>)}</ul></details> : null}
      <p>Updated {updatedLabel(asset.updated_at)}</p>
    </section>
  );
}

function TokenLogo({ asset, preview = false }) {
  // Match bundled brand icons by mint; ticker collisions must not imply identity.
  const known = {
    So11111111111111111111111111111111111111112: "SOL",
    cbbtcf3aa214zXHbiAZQwf4122FBYbraNdFqgw4iMij: "BTC",
  };
  const symbol = known[asset.mint] || (preview ? asset.symbol : null);
  if (symbol) return <InstrumentLogo symbol={symbol} marketType="crypto" size={34} />;
  return <span className="sentinel-token-mark" aria-hidden="true">{String(asset.symbol || "?").slice(0, 2)}</span>;
}

function MarketRow({ asset, onSelect, preview = false }) {
  const setup = preferredSentinelSetup(asset);
  const change = sentinelChange(asset.price_change_24h);
  return (
    <button type="button" className="sentinel-asset" onClick={() => onSelect(asset.mint)} aria-label={`View ${asset.symbol} analysis`}>
      <TokenLogo asset={asset} preview={preview} />
      <span className="sentinel-token-name">
        <strong>{asset.name || asset.symbol}</strong>
        <span><span>{asset.symbol}</span>{asset.stale ? <small>Stale data</small> : setup ? <small className="sentinel-setup-status">Long · {String(setup.timeframe || "4h").toUpperCase()}</small> : null}</span>
      </span>
      <span className="sentinel-token-values">
        <strong>{sentinelPrice(asset.price_usd)}</strong>
        <span className={change.tone} aria-label={change.available ? `${change.label} in 24 hours` : "24-hour change unavailable"}>{change.label}</span>
      </span>
      <ChevronRight size={14} aria-hidden="true" />
    </button>
  );
}

function AssetDetail({ asset, light, onClose, previewDetail = null }) {
  const [detail, setDetail] = useState(previewDetail);
  const [error, setError] = useState("");
  const [timeframe, setTimeframe] = useState("4h");
  useEffect(() => {
    if (previewDetail) {
      setDetail(previewDetail);
      return undefined;
    }
    let active = true;
    getSentinelAsset(asset.mint).then((value) => {
      if (active) setDetail(value);
    }).catch(() => { if (active) setError("Asset details could not be refreshed."); });
    return () => { active = false; };
  }, [asset.mint, asset.updated_at, previewDetail]);
  // The latest universe status always overrides previously fetched qualification.
  const current = { ...(detail || asset), state: asset.state, qualified: asset.qualified, stale: asset.stale, qualification_reasons: asset.qualification_reasons };
  const candles = detail?.candles?.[timeframe] || [];
  const chart = useMemo(() => ({ candles }), [candles]);
  const opportunities = spotOpportunities(current, timeframe);
  const analysis = (current.analysis || []).find((entry) => entry.timeframe === timeframe);
  return (
    <article className="sentinel-detail">
      <button type="button" className="sentinel-back" onClick={onClose}><ArrowLeft size={16} />Back to Sentinel</button>
      <div className="sentinel-asset-title"><h1>{asset.symbol}</h1><span>Solana · Spot</span></div>
      <p>{asset.name}</p>
      <strong className="sentinel-price">{sentinelPrice(asset.price_usd)}</strong>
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
        {candles.length ? <ForexPairChart snapshot={chart} light={light} /> : <p className="sentinel-note">{detail ? "Chart data is incomplete or unavailable." : "Loading chart…"}</p>}
        {analysis ? <p>{String(analysis.market_regime || "").replaceAll("_", " ")} · {String(analysis.direction || "").replaceAll("_", " ")}</p> : null}
        {opportunities.length ? opportunities.map((idea, index) => (
          <section className="sentinel-opportunity" key={index}>
            <h3>{previewDetail ? "Demo · " : ""}Long setup · {timeframe.toUpperCase()}</h3><p>{idea.reason}</p>
            <dl className="sentinel-metrics">
              <div><dt>Entry zone</dt><dd>{(idea.entry_zone || []).map((v) => sentinelNumber(v, true)).join(" – ")}</dd></div>
              <div><dt>Stop-loss</dt><dd>{sentinelNumber(idea.stop_loss, true)}</dd></div>
              <div><dt>Take-profit 1</dt><dd>{sentinelNumber(idea.take_profit_1, true)}</dd></div>
              <div><dt>Take-profit 2</dt><dd>{sentinelNumber(idea.take_profit_2, true)}</dd></div>
              <div><dt>Risk / reward</dt><dd>{sentinelNumber(idea.risk_reward_ratio)}R</dd></div>
            </dl>
            <p>Invalidation: {idea.invalid_condition || "Unavailable"}</p>
          </section>
        )) : <p className="sentinel-note">No setup available right now.</p>}
      </section>
    </article>
  );
}

export default function SentinelScreen({ light = false }) {
  const demoMode = import.meta.env.DEV && new URLSearchParams(window.location.search).get("demo") === "opportunity";
  const [snapshot, setSnapshot] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const [reload, setReload] = useState(0);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("QUALIFIED");
  const [selectedMint, setSelectedMint] = useState("");
  useEffect(() => {
    let active = true;
    if (demoMode) {
      import("../dev/sentinelOpportunity.js").then(({ createOpportunityPreview }) => {
        if (!active) return;
        const preview = createOpportunityPreview();
        setSnapshot(preview);
        setSelectedMint("");
        setLoading(false);
        setError("");
      });
      return () => { active = false; };
    }
    let pending = false;
    const load = () => {
      if (pending) return;
      pending = true;
      setRefreshing(true);
      return getSentinelUniverse().then((value) => {
      if (!Array.isArray(value.assets)) throw new Error("Invalid asset response");
      if (active) { setSnapshot(value); setError(""); }
    }).catch(() => { if (active) setError("Market data is unavailable. Please try again shortly."); }).finally(() => {
      pending = false;
      if (active) { setLoading(false); setRefreshing(false); }
    });
    };
    load();
    const timer = window.setInterval(load, 30_000);
    return () => { active = false; window.clearInterval(timer); };
  }, [reload, demoMode]);
  const assets = snapshot?.assets || [];
  // An unavailable refresh cannot leave a formerly qualified opportunity actionable.
  const visibleAssets = useMemo(() => error || snapshot?.error ? assets.map((asset) => ({ ...asset, stale: true, qualified: false })) : assets, [assets, error, snapshot?.error]);
  const filtered = useMemo(() => filterSentinelAssets(visibleAssets, { query, category }), [visibleAssets, query, category]);
  const selectedAsset = visibleAssets.find((asset) => asset.mint === selectedMint && asset.state !== "EXCLUDED");
  const unavailable = Boolean(error || snapshot?.error);
  const stale = assets.some((asset) => asset.stale);
  const incomplete = filtered.some((asset) => sentinelPrice(asset.price_usd) === "—" || !sentinelChange(asset.price_change_24h).available);
  const emptyTitle = query ? "No matching assets" : category === "SETUPS" ? "No setups right now" : category === "WATCHLIST" ? "No assets on watchlist" : "No qualified assets right now";
  return (
    <div className="graphite-screen sentinel-screen">
      {demoMode ? <aside className="sentinel-demo-banner" role="status"><span>Demo · sample data</span><a href="/app/sentinel?market=crypto">Live view</a></aside> : null}
      {selectedAsset ? <AssetDetail asset={selectedAsset} light={light} onClose={() => setSelectedMint("")} previewDetail={demoMode ? selectedAsset : null} /> : <>
        <header className="sentinel-heading"><div><h1>Sentinel</h1><span>Solana · Onchain</span></div><button type="button" className="sentinel-refresh" aria-label="Refresh Sentinel" title="Refresh" onClick={() => setReload((value) => value + 1)} disabled={demoMode || refreshing} aria-busy={refreshing}><RefreshCw size={17} aria-hidden="true" /></button></header>
        <label className="graphite-search sentinel-search"><Search size={17} aria-hidden="true" /><input aria-label="Search Solana tokens" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search tokens" type="search" /></label>
        <div className="sentinel-categories" aria-label="Asset categories">{SENTINEL_CATEGORIES.map(([value, label]) => <button type="button" key={value} aria-pressed={category === value} onClick={() => setCategory(value)}>{label}</button>)}</div>
        {loading ? <p className="sentinel-empty" role="status">Loading assets…</p> : null}
        {unavailable ? <GraphiteStateCard tone="error" eyebrow="Market data" title="Market data unavailable" message="Please refresh in a moment." actionLabel="Retry" onAction={() => setReload((value) => value + 1)} /> : stale ? <GraphiteStateCard tone="cached" eyebrow="Market data" title="Some market data is out of date" message="Refresh for the latest prices and setups." /> : null}
        {!loading && !unavailable && snapshot && !filtered.length ? <div className="sentinel-empty" role="status"><p>{emptyTitle}</p>{query ? <span>Try another token name or symbol.</span> : null}</div> : null}
        {filtered.length ? <section className="sentinel-assets" aria-label="Solana markets"><div className="sentinel-list-labels" aria-hidden="true"><span>Asset</span><span>Price / 24h</span></div>{filtered.map((asset) => <MarketRow key={asset.mint} asset={asset} onSelect={setSelectedMint} preview={demoMode} />)}</section> : null}
        {incomplete ? <p className="sentinel-note" role="status">Some prices or 24-hour changes are unavailable.</p> : null}
      </>}
      <footer className="sentinel-attribution">{demoMode ? <span>Illustrative sample data</span> : <a href="https://www.coingecko.com/en/api" target="_blank" rel="noreferrer">Data by CoinGecko API</a>}</footer>
    </div>
  );
}
