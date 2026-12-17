import { useEffect, useMemo, useRef, useState } from "react";
import { Bookmark, ChevronDown, RefreshCw, Search, SlidersHorizontal } from "lucide-react";
import { getSentinelAsset, getSentinelUniverse, searchSentinelAssets } from "../lib/api.js";
import { filterSentinelAssets, isQualifiedAsset, normalizeSentinelCategory, preferredDevelopingSetup, preferredSentinelSetup, SENTINEL_CATEGORIES, sentinelChange, sentinelPrice } from "../lib/sentinel.js";
import { compactValue, riskReward, setupPrice, setupRange } from "../lib/sentinelPresentation.js";
import { SENTINEL_SORTS, loadSavedAssets, savedAssetsKey, sortResearchAssets } from "../lib/sentinelResearch.js";
import { formatLadderPrice } from "../lib/tradeLadder.js";
import SentinelResearchPage from "./SentinelResearchPage.jsx";
import GraphiteStateCard from "./GraphiteStateCard.jsx";
import TokenLogo from "./SentinelTokenLogo.jsx";
import "../styles/sentinel.css";

const DEMO_STATES = [
  { id: "developing", label: "Developing" },
  { id: "ready", label: "Ready" },
  { id: "active", label: "Active" },
  { id: "take-profit", label: "Take-Profit" },
  { id: "stop-loss", label: "Stop-Loss" },
];

function primaryCandidate(asset) {
  for (const tf of ["4h", "1h"]) {
    const frame = asset.intelligence?.frames?.find((f) => f.timeframe === tf);
    const candidate = frame?.candidates?.[0];
    if (candidate?.idea && candidate?.thesis?.levels) return { timeframe: tf, candidate };
  }
  return null;
}

function sentinelQuote(asset) {
  const primary = asset.market_research?.pools?.find((p) => p.address === asset.pool_address);
  const name = String(primary?.name || "");
  const parts = name.split("/").map((part) => part.trim()).filter(Boolean);
  if (parts.length === 2) {
    const sym = String(asset.symbol || "").toUpperCase();
    if (parts[0].toUpperCase() === sym) return parts[1].toUpperCase();
    if (parts[1].toUpperCase() === sym) return parts[0].toUpperCase();
  }
  return "USDC";
}

function sentinelTradeStatus(asset, setup, developing) {
  const lc = asset.demo ? asset.demo_lifecycle : null;
  if (lc?.state === "active") return "Active trade";
  if (lc?.state === "take-profit") return "TP2 hit";
  if (lc?.state === "stop-loss") return "Stopped";
  if (lc?.state === "developing" || developing) return "Retest pending";
  if (setup) return "Entry ready";
  return "Qualified setup";
}

function isSentinelTrade(asset) {
  if (asset.stale) return false;
  if (preferredSentinelSetup(asset)) return true;
  return Boolean(isQualifiedAsset(asset) && asset.analysis?.some((analysis) => analysis.setup_status === "developing"));
}

function MarketRow({ asset, onSelect, preview = false, searchResult = false }) {
  const setup = preferredSentinelSetup(asset);
  const developing = isQualifiedAsset(asset) && asset.analysis?.some((analysis) => analysis.setup_status === "developing");
  const isTrade = !asset.stale && Boolean(setup || developing);

  if (isTrade) {
    const candidateInfo = primaryCandidate(asset);
    const levels = candidateInfo?.candidate?.thesis?.levels || null;
    const idea = setup || candidateInfo?.candidate?.idea || null;
    const timeframe = String(setup?.timeframe || candidateInfo?.timeframe || "4h").toUpperCase();
    const quote = sentinelQuote(asset);
    const livePrice = Number(asset.price_usd);
    const rowPrice = Number.isFinite(livePrice) && asset.price_usd !== null ? formatLadderPrice(livePrice) : sentinelPrice(asset.price_usd);
    const rrNum = Number(levels?.rr2 ?? levels?.rr1 ?? idea?.risk_reward_ratio);
    const rrText = Number.isFinite(rrNum) && rrNum > 0 ? `R/R ${rrNum.toFixed(1)}` : "";

    return (
      <button type="button" className="market-pair-row" onClick={() => onSelect(asset.mint)} aria-label={`View ${asset.symbol} analysis`}>
        <i className="long" aria-hidden="true" />
        <div className="market-pair-copy">
          <div>
            <strong>{asset.symbol}{quote ? <em className="market-pair-quote">/{quote}</em> : null}</strong>
            <span className="graphite-side long">Long</span>
            {asset.demo ? <span className="sentinel-demo-pill">DEMO</span> : null}
          </div>
          <small>{timeframe} · {sentinelTradeStatus(asset, setup, developing)}</small>
        </div>
        <span className="market-pair-quality">
          <strong>{rowPrice}</strong>
          <small>{rrText}</small>
        </span>
      </button>
    );
  }

  const change = sentinelChange(asset.price_change_24h);
  return (
    <button type="button" className="market-pair-row sentinel-asset" onClick={() => onSelect(asset.mint)} aria-label={`View ${asset.symbol} analysis`}>
      <div className="sentinel-asset-top">
        <span className="sentinel-token-identity">
          <TokenLogo asset={asset} preview={preview} />
          <span className="market-pair-copy">
            <div>
              <strong>{asset.symbol}</strong>
              {asset.demo ? <span className="sentinel-demo-pill">DEMO</span> : null}
              {asset.stale ? (
                <span className="sentinel-row-status">Stale data</span>
              ) : searchResult ? (
                <span className="sentinel-row-status">{isQualifiedAsset(asset) ? "Qualified" : asset.discovery_status === "unavailable" ? "Data unavailable" : asset.state === "WATCHLIST" ? "Watchlist" : "Not qualified"}</span>
              ) : (
                <span className="sentinel-row-status">{isQualifiedAsset(asset) ? "Qualified · No setup" : asset.state === "WATCHLIST" ? "Watchlist" : "Not qualified"}</span>
              )}
            </div>
            <small>{asset.name || asset.symbol}</small>
          </span>
        </span>
        <span className="market-pair-quality">
          <strong>{sentinelPrice(asset.price_usd)}</strong>
          <small className={change.tone} aria-label={change.available ? `${change.label} in 24 hours` : "24-hour change unavailable"}>{change.label}</small>
        </span>
      </div>
    </button>
  );
}

function formatSignalTime(value) {
  if (!value) return "Timestamp unavailable";
  const dt = new Date(value);
  if (!Number.isFinite(dt.getTime())) return "Timestamp unavailable";
  return dt.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "UTC" }) + " UTC";
}

function OpportunityCard({ item, mode, onSelect, preview = false }) {
  const isHistorical = mode === "historical";
  const isDeveloping = mode === "developing";
  const statusLabel = isHistorical
    ? (item.status === "expired" ? "Historical · Expired" : "Historical")
    : isDeveloping
      ? "Developing · Not ready"
      : "Ready";
  const tone = isHistorical ? "historical" : isDeveloping ? "developing" : "ready";
  const timeframe = String(item.timeframe || "4h").toUpperCase();
  const entryText = setupRange(item.entry_zone);
  const slText = setupPrice(item.stop_loss);
  const tp1Text = setupPrice(item.take_profit_1);
  const hasTp2 = item.take_profit_2 !== null && item.take_profit_2 !== undefined && Number.isFinite(Number(item.take_profit_2));
  const tp2Text = hasTp2 ? setupPrice(item.take_profit_2) : "—";
  const rrText = riskReward(item.risk_reward_ratio);
  const liqText = compactValue(item.liquidity_usd, true);
  const volText = compactValue(item.volume_24h_usd, true);
  const reasonText = item.reason || (isDeveloping
    ? "Developing structure under observation; entry confirmation has not completed."
    : `Spot-long setup qualified on ${timeframe}.`);

  return (
    <button
      type="button"
      className={`sentinel-opp-card is-${tone}`}
      onClick={() => onSelect(item.mint)}
      aria-label={`View ${item.symbol} ${statusLabel} setup`}
    >
      <div className="sentinel-opp-head">
        <span className="sentinel-token-identity">
          <TokenLogo asset={item} preview={preview} />
          <span className="sentinel-opp-title">
            <span className="sentinel-opp-name-row">
              <strong>{item.symbol}</strong>
              <span className="graphite-side long">SPOT LONG</span>
              <span className={`sentinel-state-pill is-${tone}`}>{statusLabel}</span>
              <span className="sentinel-exp-pill">Experimental</span>
            </span>
            <small>{item.name || item.symbol} · {timeframe}{item.tier ? ` · ${item.tier}` : ""}</small>
          </span>
        </span>
        <span className="sentinel-opp-time">{formatSignalTime(item.signal_timestamp)}</span>
      </div>

      <dl className="sentinel-opp-grid">
        <div><dt>Entry</dt><dd>{entryText}</dd></div>
        <div><dt>Stop loss</dt><dd>{slText}</dd></div>
        <div><dt>TP1</dt><dd>{tp1Text}</dd></div>
        <div><dt>TP2</dt><dd>{tp2Text}</dd></div>
        <div><dt>R/R</dt><dd>{rrText}</dd></div>
        <div><dt>Liquidity</dt><dd>{liqText}</dd></div>
        <div><dt>24h Vol</dt><dd>{volText}</dd></div>
      </dl>

      <p className="sentinel-opp-reason">{reasonText}</p>
    </button>
  );
}

function buildLiveOpportunity(asset, mode) {
  const setup = mode === "developing" ? preferredDevelopingSetup(asset) : preferredSentinelSetup(asset);
  if (!setup) return null;
  return {
    id: `${asset.mint}:${setup.timeframe || "4h"}:${mode}`,
    mint: asset.mint,
    symbol: asset.symbol,
    name: asset.name,
    logo_url: asset.logo_url,
    tier: asset.state,
    timeframe: setup.timeframe || "4h",
    entry_zone: setup.entry_zone,
    stop_loss: setup.stop_loss,
    take_profit_1: setup.take_profit_1,
    take_profit_2: setup.take_profit_2 ?? null,
    risk_reward_ratio: setup.risk_reward_ratio,
    liquidity_usd: asset.liquidity_usd,
    volume_24h_usd: asset.volume_24h_usd,
    reason: setup.reason || null,
    signal_timestamp: setup.signal_timestamp || setup.signal_candle_time || asset.updated_at,
    status: mode,
  };
}

export default function SentinelScreen({ light = false, userId = null }) {
  const screenRef = useRef(null);
  const initialParams = new URLSearchParams(window.location.search);
  const demoType = initialParams.get("demo");
  const demoMode = import.meta.env.DEV && ["opportunity", "qualified", "experience"].includes(demoType);
  const initialCat = initialParams.get("category");
  const initialTab = initialParams.get("tab")?.toLowerCase() || "";
  const [demoState, setDemoState] = useState(() => {
    const requested = (initialParams.get("state") || "ready").toLowerCase();
    return DEMO_STATES.some((item) => item.id === requested) ? requested : "ready";
  });
  const [snapshot, setSnapshot] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const [reload, setReload] = useState(0);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState(() => initialCat ? normalizeSentinelCategory(initialCat) : "READY");
  const [selectedMint, setSelectedMint] = useState(() => new URLSearchParams(window.location.search).get("asset") || "");
  useEffect(() => {
    const sync = () => {
      const params = new URLSearchParams(window.location.search);
      setSelectedMint(params.get("asset") || "");
      const cat = params.get("category");
      if (cat) setCategory(normalizeSentinelCategory(cat));
      const st = params.get("state")?.toLowerCase();
      if (DEMO_STATES.some((item) => item.id === st)) setDemoState(st);
      setDirectError("");
    };
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, []);
  useEffect(() => { screenRef.current?.closest(".graphite-content")?.scrollTo({ top: 0 }); }, [selectedMint]);
  const [directAsset, setDirectAsset] = useState(null);
  const [directError, setDirectError] = useState("");
  const [sort, setSort] = useState("setups");
  const [savedOnly, setSavedOnly] = useState(false);
  const saveKey = savedAssetsKey(userId);
  const [saved, setSaved] = useState(() => loadSavedAssets(window.localStorage, saveKey));
  const [saveError, setSaveError] = useState("");
  useEffect(() => { setSaved(loadSavedAssets(window.localStorage, saveKey)); }, [saveKey]);
  function toggleSaved(mint) {
    const next = saved.includes(mint) ? saved.filter((value) => value !== mint) : [...saved, mint];
    try { window.localStorage.setItem(saveKey, JSON.stringify(next)); setSaved(next); setSaveError(""); }
    catch { setSaveError("Your personal watchlist could not be saved on this device."); }
  }
  function selectDemoState(nextState) {
    setDemoState(nextState);
    const url = new URL(window.location.href);
    url.searchParams.set("state", nextState);
    window.history.replaceState(window.history.state, "", url.pathname + url.search);
  }
  function openAsset(mint) {
    setSelectedMint(mint);
    setDirectError("");
    const url = new URL(window.location.href);
    if (mint) url.searchParams.set("asset", mint); else url.searchParams.delete("asset");
    if (url.pathname + url.search !== window.location.pathname + window.location.search) {
      window.history.pushState(window.history.state, "", url.pathname + url.search);
    }
  }
  const [search, setSearch] = useState({ query: "", assets: [], loading: false, error: "" });
  const needle = query.trim();
  const catalogSearch = !demoMode && needle.length >= 2;
  useEffect(() => {
    if (!catalogSearch) return undefined;
    let active = true;
    const controller = new AbortController();
    setSearch({ query: needle, assets: [], loading: true, error: "" });
    let pending = false;
    const load = () => {
      if (pending) return;
      pending = true;
      searchSentinelAssets(needle, { signal: controller.signal }).then((result) => {
        if (!Array.isArray(result.assets)) throw new Error("Invalid search response");
        if (active) {
          setSearch({
            query: needle,
            assets: result.error ? result.assets.map((asset) => ({ ...asset, qualified: false, analysis: [] })) : result.assets,
            loading: false,
            error: result.error ? "Some market data could not be refreshed." : "",
            total: result.total,
          });
        }
      }).catch(() => { if (active) setSearch({ query: needle, assets: [], loading: false, error: "Token search is unavailable. Please try again." }); })
        .finally(() => { pending = false; });
    };
    const timer = window.setTimeout(load, 300);
    const poll = window.setInterval(load, 30_000);
    return () => { active = false; window.clearTimeout(timer); window.clearInterval(poll); controller.abort(); };
  }, [catalogSearch, needle, reload]);
  useEffect(() => {
    let active = true;
    if (demoMode) {
      const loadPreview = demoType === "experience"
        ? import("../dev/sentinelExperience.js").then(({ createExperiencePreview }) => createExperiencePreview(demoState))
        : demoType === "qualified"
          ? import("../dev/sentinelQualified.js").then(({ createQualifiedPreview }) => createQualifiedPreview())
          : import("../dev/sentinelOpportunity.js").then(({ createOpportunityPreview }) => createOpportunityPreview());
      loadPreview.then((preview) => {
        if (!active) return;
        setSnapshot(preview);
        const requested = new URLSearchParams(window.location.search).get("asset");
        if (requested) {
          setSelectedMint(preview.assets.some((asset) => asset.mint === requested) ? requested : "");
        }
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
  }, [reload, demoMode, demoType, demoState]);
  const assets = snapshot?.assets || [];
  // An unavailable refresh cannot leave a formerly qualified opportunity actionable.
  const visibleAssets = useMemo(() => error || snapshot?.error ? assets.map((asset) => ({ ...asset, stale: true, qualified: false })) : assets, [assets, error, snapshot?.error]);
  const localFiltered = useMemo(() => filterSentinelAssets(visibleAssets, { query, category }), [visibleAssets, query, category]);
  const searchAssets = search.query === needle ? search.assets : [];
  const filtered = useMemo(() => sortResearchAssets(catalogSearch ? searchAssets : localFiltered, sort, savedOnly, saved), [catalogSearch, searchAssets, localFiltered, sort, savedOnly, saved]);
  const listedAsset = [...visibleAssets, ...searchAssets].find((asset) => asset.mint === selectedMint);
  const selectedSource = listedAsset || (directAsset?.mint === selectedMint ? directAsset : null);
  const selectedAsset = selectedSource && (error || snapshot?.error ? { ...selectedSource, qualified: false, stale: true } : selectedSource);
  useEffect(() => {
    if (!selectedMint || listedAsset || demoMode) return;
    let active = true;
    const load = () => getSentinelAsset(selectedMint).then((value) => { if (active) { setDirectAsset(value); setDirectError(""); } }).catch(() => { if (active) { setDirectError("This asset is unavailable or does not meet the minimum market requirements."); setDirectAsset((value) => value ? { ...value, qualified: false, stale: true } : null); } });
    load();
    const timer = window.setInterval(load, 30_000);
    return () => { active = false; window.clearInterval(timer); };
  }, [selectedMint, Boolean(listedAsset), reload, demoMode]);
  const unavailable = Boolean(error || snapshot?.error);
  // Historical rejected assets remain in the audit store. Their age should not
  // label a fresh public market list as stale; a wholly expired feed still warns.
  const stale = snapshot?.data_stale || assets.some((asset) => asset.stale && asset.state !== "EXCLUDED")
    || (assets.length > 0 && assets.every((asset) => asset.stale));
  const incomplete = filtered.some((asset) => sentinelPrice(asset.price_usd) === "—" || !sentinelChange(asset.price_change_24h).available);
  const hasWatchlist = visibleAssets.some((asset) => asset.state === "WATCHLIST" && !asset.stale);
  const emptyTitle = savedOnly ? query ? "No matching saved assets" : "No saved assets in this view" : query ? "No matching assets" : category === "READY" ? "No live READY setups right now" : category === "DEVELOPING" ? "No developing setups right now" : category === "WATCHLIST" ? "No assets on watchlist" : "No qualified assets right now";
  const searchLoading = catalogSearch && (search.query !== needle || search.loading);
  const demoTrades = snapshot?.all_lifecycle_trades || [];
  const featuredOpportunityCount = visibleAssets.filter((asset) => Boolean(preferredSentinelSetup(asset))).length;
  const developingCount = visibleAssets.filter((asset) => Boolean(preferredDevelopingSetup(asset))).length;
  const watchlistCount = visibleAssets.filter((asset) => asset.state === "WATCHLIST" && !asset.stale).length;
  const qualifiedCount = visibleAssets.filter((asset) => isQualifiedAsset(asset)).length;
  const historicalReady = useMemo(() => {
    const list = Array.isArray(snapshot?.historical_ready) ? snapshot.historical_ready : [];
    const q = query.trim().toLowerCase();
    return list.filter((item) => (
      (!savedOnly || saved.includes(item.mint))
      && (!q || [item.name, item.symbol, item.mint].some((v) => String(v || "").toLowerCase().includes(q)))
    ));
  }, [snapshot?.historical_ready, query, savedOnly, saved]);
  const categoryCounts = {
    READY: featuredOpportunityCount,
    DEVELOPING: developingCount,
    WATCHLIST: watchlistCount,
    QUALIFIED: qualifiedCount,
  };
  const showHistoricalSection = !catalogSearch && !unavailable && category === "READY" && historicalReady.length > 0;

  return (
    <div className="graphite-screen sentinel-screen" ref={screenRef}>
      {saveError ? <p className="sentinel-note" role="alert">{saveError}</p> : null}
      {selectedAsset ? (
        <SentinelResearchPage
          key={`${selectedMint}-${demoMode ? demoState : "live"}`}
          asset={selectedAsset}
          light={light}
          onClose={() => openAsset("")}
          previewDetail={demoMode ? selectedAsset : null}
          feedUnavailable={Boolean(error || snapshot?.error || directError)}
          saved={saved.includes(selectedMint)}
          onToggleSaved={() => toggleSaved(selectedMint)}
          initialTab={initialTab}
          demoLifecycleTrades={selectedAsset.mint === snapshot?.featured_mint ? demoTrades : []}
          activeDemoState={demoMode && demoType === "experience" ? demoState : ""}
          onSelectDemoState={demoMode && demoType === "experience" ? selectDemoState : null}
        />
      ) : selectedMint ? (
        <div className="sentinel-empty" role="status">
          <p>{directError || "Loading asset research…"}</p>
          <button type="button" className="tm-link" onClick={() => openAsset("")}>Back to Sentinel</button>
        </div>
      ) : (
        <>
          <header className="sentinel-heading">
            <div>
              <div className="sentinel-heading-title">
                <h1>Sentinel</h1>
                <span className="sentinel-exp-pill">Experimental research</span>
              </div>
              <span>Solana Emerging · {featuredOpportunityCount} ready · {developingCount} developing · {watchlistCount} watchlist</span>
            </div>
            <button type="button" className="sentinel-refresh" aria-label="Refresh Sentinel" title="Refresh" onClick={() => setReload((value) => value + 1)} disabled={demoMode || refreshing} aria-busy={refreshing}><RefreshCw size={17} aria-hidden="true" /></button>
          </header>
          <p className="sentinel-research-banner" role="note">
            Experimental spot-long research for emerging Solana tokens and memecoins. Tokenized equities, ETFs, stablecoins, wrapped assets, and LSTs are excluded from this feed. Not financial advice or automated execution.
          </p>
          <label className="graphite-search sentinel-search"><Search size={17} aria-hidden="true" /><input aria-label="Search Solana tokens" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search tokens" type="search" /></label>
          <div className="sentinel-categories" aria-label="Asset categories">{SENTINEL_CATEGORIES.map(([value, label]) => <button type="button" key={value} aria-pressed={category === value} onClick={() => setCategory(value)}>{label} <em className="sentinel-cat-count">{categoryCounts[value] ?? 0}</em></button>)}</div>
          <details className="sentinel-market-controls"><summary><SlidersHorizontal size={15} /><span>Filter &amp; sort</span><small>{SENTINEL_SORTS.find(([key]) => key === sort)?.[1]}</small><ChevronDown size={14} /></summary><div>
            <label>Sort by<select aria-label="Sort Sentinel assets" value={sort} onChange={(event) => setSort(event.target.value)}>{SENTINEL_SORTS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
            <label className="sentinel-saved-filter"><input type="checkbox" checked={savedOnly} onChange={(event) => setSavedOnly(event.target.checked)} /><Bookmark size={15} />Saved on this device</label>
          </div></details>
          {catalogSearch ? <p className="sentinel-search-scope">Solana search results</p> : null}
          {loading && !catalogSearch ? <p className="sentinel-empty" role="status">Loading assets…</p> : null}
          {searchLoading ? <p className="sentinel-empty" role="status">Searching tokens…</p> : null}
          {catalogSearch && search.error && search.query === needle ? <p className="sentinel-note" role="alert">{search.error}</p> : null}
          {unavailable ? <GraphiteStateCard tone="error" eyebrow="Market data" title="Market data unavailable" message="Please refresh in a moment." actionLabel="Retry" onAction={() => setReload((value) => value + 1)} /> : stale ? <GraphiteStateCard tone="cached" eyebrow="Market data" title="Some market data is out of date" message="Refresh for the latest prices and setups." /> : null}
          {!loading && !unavailable && snapshot && !filtered.length && !searchLoading && !(catalogSearch && search.error) ? (
            <div className="sentinel-empty" role="status">
              <p>{!demoMode && needle.length === 1 ? "Enter at least two characters" : emptyTitle}</p>
              <span>{query ? "Search Solana tokens by name, ticker or mint address." : category === "READY" ? "Sentinel only publishes READY setups when strict qualification and strategy checks pass. Developing setups are never promoted early." : category === "DEVELOPING" ? "No emerging Solana assets currently have an unconfirmed developing structure." : "Strict qualification filters remain active."}</span>
              {!query && category !== "WATCHLIST" && hasWatchlist ? <button type="button" className="tm-link" onClick={() => setCategory("WATCHLIST")}>View watchlist ({watchlistCount})</button> : null}
            </div>
          ) : null}
          {filtered.length ? (
            !catalogSearch && (category === "READY" || category === "DEVELOPING") ? (
              <section className="market-pair-section sentinel-opp-section" aria-label={category === "READY" ? "Live READY setups" : "Developing setups"}>
                <div className="graphite-section-head">
                  <span>{category === "READY" ? "Live READY setups" : "Developing setups"}</span>
                  <small>{filtered.length}</small>
                </div>
                <div className="sentinel-opp-list">
                  {filtered.map((asset) => {
                    const item = buildLiveOpportunity(asset, category === "DEVELOPING" ? "developing" : "ready");
                    return item ? <OpportunityCard key={item.id} item={item} mode={category === "DEVELOPING" ? "developing" : "ready"} onSelect={openAsset} preview={demoMode} /> : null;
                  })}
                </div>
              </section>
            ) : (
              (() => {
                const tradeAssets = filtered.filter(isSentinelTrade);
                const otherAssets = filtered.filter((asset) => !isSentinelTrade(asset));
                return (
                  <>
                    {tradeAssets.length ? (
                      <section className="market-pair-section sentinel-trades-section" aria-label="Available Solana trades">
                        <div className="graphite-section-head">
                          <span>Active signals</span>
                          <small>{tradeAssets.length}</small>
                        </div>
                        <div className="market-pair-list">
                          {tradeAssets.map((asset) => <MarketRow key={asset.mint} asset={asset} onSelect={openAsset} preview={demoMode} searchResult={catalogSearch} />)}
                        </div>
                      </section>
                    ) : null}
                    {otherAssets.length ? (
                      <section className="market-pair-section sentinel-assets-section" aria-label="Solana markets">
                        <div className="graphite-section-head">
                          <span>{category === "WATCHLIST" ? "Watchlist" : "Qualified emerging assets"}</span>
                          <small>{otherAssets.length}</small>
                        </div>
                        <div className="market-pair-list sentinel-assets">
                          {otherAssets.map((asset) => <MarketRow key={asset.mint} asset={asset} onSelect={openAsset} preview={demoMode} searchResult={catalogSearch} />)}
                        </div>
                      </section>
                    ) : null}
                  </>
                );
              })()
            )
          ) : null}
          {showHistoricalSection ? (
            <section className="market-pair-section sentinel-opp-section sentinel-historical-section" aria-label="Recent historical READY opportunities">
              <div className="graphite-section-head">
                <span>Recent historical READY · Expired / Archived</span>
                <small>{historicalReady.length}</small>
              </div>
              <p className="sentinel-note">Recorded from prior Sentinel cycles with original UTC timestamps. Historical setups are for experimental research review only and are not active entries.</p>
              <div className="sentinel-opp-list">
                {historicalReady.map((item) => (
                  <OpportunityCard key={item.id} item={item} mode="historical" onSelect={openAsset} preview={demoMode} />
                ))}
              </div>
            </section>
          ) : null}
          {catalogSearch && !savedOnly && search.total > searchAssets.length && !searchLoading ? <p className="sentinel-note">Showing the first {searchAssets.length} matches. Refine your search to find a specific token.</p> : null}
          {incomplete ? <p className="sentinel-note" role="status">Some prices or 24-hour changes are unavailable.</p> : null}
        </>
      )}
      <footer className="sentinel-attribution">{demoMode ? <span>DEMO · Isolated sample data (not live market, stats or Telegram)</span> : <a href="https://www.coingecko.com/en/api" target="_blank" rel="noreferrer">Data by CoinGecko API</a>}</footer>
    </div>
  );
}
