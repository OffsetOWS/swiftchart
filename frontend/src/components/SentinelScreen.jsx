import { useEffect, useMemo, useRef, useState } from "react";
import { Bookmark, ChevronDown, RefreshCw, Search, SlidersHorizontal } from "lucide-react";
import { getSentinelAsset, getSentinelUniverse, searchSentinelAssets } from "../lib/api.js";
import { filterSentinelAssets, isQualifiedAsset, preferredSentinelSetup, SENTINEL_CATEGORIES, sentinelChange, sentinelPrice, spotOpportunities, visibleQualificationReasons } from "../lib/sentinel.js";
import { SENTINEL_SORTS, loadSavedAssets, savedAssetsKey, sortResearchAssets } from "../lib/sentinelResearch.js";
import SentinelResearchPage from "./SentinelResearchPage.jsx";
import GraphiteStateCard from "./GraphiteStateCard.jsx";
import TokenLogo from "./SentinelTokenLogo.jsx";
import "../styles/sentinel.css";

function MarketRow({ asset, onSelect, preview = false, searchResult = false }) {
  const setup = preferredSentinelSetup(asset);
  const developing=isQualifiedAsset(asset) && asset.analysis?.some(analysis=>analysis.setup_status==="developing");
  const change = sentinelChange(asset.price_change_24h);
  return (
    <button type="button" className="market-pair-row sentinel-asset" onClick={() => onSelect(asset.mint)} aria-label={`View ${asset.symbol} analysis`}>
      <span className="sentinel-token-identity">
        <TokenLogo asset={asset} preview={preview} />
        <span className="market-pair-copy">
          <div><strong>{asset.symbol}</strong>{asset.stale ? <span className="sentinel-row-status">Stale data</span> : setup ? <span className="graphite-side long">long · {String(setup.timeframe || "4h").toUpperCase()}</span> : developing ? <span className="sentinel-row-status">Developing</span> : searchResult ? <span className="sentinel-row-status">{isQualifiedAsset(asset) ? "Qualified" : asset.discovery_status === "unavailable" ? "Data unavailable" : asset.state === "WATCHLIST" ? "Watchlist" : "Not qualified"}</span> : null}</div>
          <small>{asset.name || asset.symbol}</small>
        </span>
      </span>
      <span className="market-pair-quality">
        <strong>{sentinelPrice(asset.price_usd)}</strong>
        <small className={change.tone} aria-label={change.available ? `${change.label} in 24 hours` : "24-hour change unavailable"}>{change.label}</small>
      </span>
    </button>
  );
}

export default function SentinelScreen({ light = false, userId = null }) {
  const screenRef=useRef(null);
  const demoType=new URLSearchParams(window.location.search).get("demo");
  const demoMode = import.meta.env.DEV && ["opportunity","qualified"].includes(demoType);
  const [snapshot, setSnapshot] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const [reload, setReload] = useState(0);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("QUALIFIED");
  const [selectedMint, setSelectedMint] = useState(()=>new URLSearchParams(window.location.search).get("asset") || "");
  useEffect(()=>{
    const sync=()=>{setSelectedMint(new URLSearchParams(window.location.search).get("asset") || "");setDirectError("");};
    window.addEventListener("popstate",sync);return ()=>window.removeEventListener("popstate",sync);
  },[]);
  useEffect(()=>{screenRef.current?.closest(".graphite-content")?.scrollTo({top:0});},[selectedMint]);
  const [directAsset,setDirectAsset]=useState(null),[directError,setDirectError]=useState("");
  const [sort,setSort]=useState("liquidity"),[savedOnly,setSavedOnly]=useState(false);
  const saveKey=savedAssetsKey(userId);
  const [saved,setSaved]=useState(()=>loadSavedAssets(window.localStorage,saveKey));
  const [saveError,setSaveError]=useState("");
  useEffect(()=>{setSaved(loadSavedAssets(window.localStorage,saveKey));},[saveKey]);
  function toggleSaved(mint) {
    const next=saved.includes(mint) ? saved.filter(value=>value!==mint) : [...saved,mint];
    try {window.localStorage.setItem(saveKey,JSON.stringify(next));setSaved(next);setSaveError("");}
    catch {setSaveError("Your personal watchlist could not be saved on this device.");}
  }
  function openAsset(mint) {
    setSelectedMint(mint);setDirectError("");
    const url=new URL(window.location.href);
    if(mint) url.searchParams.set("asset",mint); else url.searchParams.delete("asset");
    if(url.pathname+url.search!==window.location.pathname+window.location.search) window.history.pushState(window.history.state,"",url.pathname+url.search);
  }
  const [search, setSearch] = useState({ query:"", assets:[], loading:false, error:"" });
  const needle = query.trim();
  const catalogSearch = !demoMode && needle.length >= 2;
  useEffect(() => {
    if (!catalogSearch) return undefined;
    let active = true;
    const controller = new AbortController();
    setSearch({ query:needle, assets:[], loading:true, error:"" });
    let pending = false;
    const load = () => {
      if (pending) return;
      pending = true;
      searchSentinelAssets(needle, { signal:controller.signal }).then((result) => {
        if (!Array.isArray(result.assets)) throw new Error("Invalid search response");
        if (active) setSearch({ query:needle, assets:result.error ? result.assets.map((asset) => ({ ...asset, qualified:false, analysis:[] })) : result.assets,
          loading:false, error:result.error ? "Some market data could not be refreshed." : "", total:result.total });
      }).catch(() => { if (active) setSearch({ query:needle, assets:[], loading:false, error:"Token search is unavailable. Please try again." }); })
        .finally(() => { pending = false; });
    };
    const timer = window.setTimeout(load, 300);
    const poll = window.setInterval(load, 30_000);
    return () => { active = false; window.clearTimeout(timer); window.clearInterval(poll); controller.abort(); };
  }, [catalogSearch, needle, reload]);
  useEffect(() => {
    let active = true;
    if (demoMode) {
      const loadPreview=demoType==="qualified"
        ? import("../dev/sentinelQualified.js").then(({createQualifiedPreview})=>createQualifiedPreview())
        : import("../dev/sentinelOpportunity.js").then(({createOpportunityPreview})=>createOpportunityPreview());
      loadPreview.then((preview) => {
        if (!active) return;
        setSnapshot(preview);
        const requested=new URLSearchParams(window.location.search).get("asset");
        setSelectedMint(preview.assets.some(asset=>asset.mint===requested) ? requested : "");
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
  }, [reload, demoMode, demoType]);
  const assets = snapshot?.assets || [];
  // An unavailable refresh cannot leave a formerly qualified opportunity actionable.
  const visibleAssets = useMemo(() => error || snapshot?.error ? assets.map((asset) => ({ ...asset, stale: true, qualified: false })) : assets, [assets, error, snapshot?.error]);
  const localFiltered = useMemo(() => filterSentinelAssets(visibleAssets, { query, category }), [visibleAssets, query, category]);
  const searchAssets = search.query === needle ? search.assets : [];
  const filtered = useMemo(()=>sortResearchAssets(catalogSearch ? searchAssets : localFiltered,sort,savedOnly,saved),[catalogSearch,searchAssets,localFiltered,sort,savedOnly,saved]);
  const listedAsset = [...visibleAssets, ...searchAssets].find((asset) => asset.mint === selectedMint);
  const selectedSource = listedAsset || (directAsset?.mint===selectedMint ? directAsset : null);
  const selectedAsset = selectedSource && (error || snapshot?.error ? {...selectedSource,qualified:false,stale:true} : selectedSource);
  useEffect(()=>{
    if(!selectedMint || listedAsset || demoMode) return;
    let active=true;
    const load=()=>getSentinelAsset(selectedMint).then(value=>{if(active){setDirectAsset(value);setDirectError("");}}).catch(()=>{if(active){setDirectError("This asset is unavailable or does not meet the minimum market requirements.");setDirectAsset(value=>value ? {...value,qualified:false,stale:true} : null);}});
    load();const timer=window.setInterval(load,30_000);
    return ()=>{active=false;window.clearInterval(timer);};
  },[selectedMint,Boolean(listedAsset),reload,demoMode]);
  const unavailable = Boolean(error || snapshot?.error);
  // Historical rejected assets remain in the audit store. Their age should not
  // label a fresh public market list as stale; a wholly expired feed still warns.
  const stale = snapshot?.data_stale || assets.some((asset) => asset.stale && asset.state !== "EXCLUDED")
    || (assets.length > 0 && assets.every((asset) => asset.stale));
  const incomplete = filtered.some((asset) => sentinelPrice(asset.price_usd) === "—" || !sentinelChange(asset.price_change_24h).available);
  const hasWatchlist = visibleAssets.some((asset) => asset.state === "WATCHLIST" && !asset.stale);
  const emptyTitle = savedOnly ? query ? "No matching saved assets" : "No saved assets in this view" : query ? "No matching assets" : category === "SETUPS" ? "No setups right now" : category === "WATCHLIST" ? "No assets on watchlist" : "No qualified assets right now";
  const searchLoading = catalogSearch && (search.query !== needle || search.loading);
  return (
    <div className="graphite-screen sentinel-screen" ref={screenRef}>
      {demoMode ? <aside className="sentinel-demo-banner" role="status"><span>Demo · sample data</span><a href="/app/sentinel?market=crypto">Live view</a></aside> : null}
      {saveError ? <p className="sentinel-note" role="alert">{saveError}</p> : null}
      {selectedAsset ? <SentinelResearchPage key={selectedMint} asset={selectedAsset} light={light} onClose={() => openAsset("")} previewDetail={demoMode ? selectedAsset : null} feedUnavailable={Boolean(error || snapshot?.error || directError)} saved={saved.includes(selectedMint)} onToggleSaved={()=>toggleSaved(selectedMint)}/> : selectedMint ? <div className="sentinel-empty" role="status"><p>{directError || "Loading asset research…"}</p><button type="button" className="tm-link" onClick={()=>openAsset("")}>Back to Sentinel</button></div> : <>
        <header className="sentinel-heading"><div><h1>Sentinel</h1><span>Solana · Onchain</span></div><button type="button" className="sentinel-refresh" aria-label="Refresh Sentinel" title="Refresh" onClick={() => setReload((value) => value + 1)} disabled={demoMode || refreshing} aria-busy={refreshing}><RefreshCw size={17} aria-hidden="true" /></button></header>
        <label className="graphite-search sentinel-search"><Search size={17} aria-hidden="true" /><input aria-label="Search Solana tokens" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search tokens" type="search" /></label>
        <div className="sentinel-categories" aria-label="Asset categories">{SENTINEL_CATEGORIES.map(([value, label]) => <button type="button" key={value} aria-pressed={category === value} onClick={() => setCategory(value)}>{label}</button>)}</div>
        <details className="sentinel-market-controls"><summary><SlidersHorizontal size={15}/><span>Filter & sort</span><small>{SENTINEL_SORTS.find(([key])=>key===sort)?.[1]}</small><ChevronDown size={14}/></summary><div>
          <label>Sort by<select aria-label="Sort Sentinel assets" value={sort} onChange={event=>setSort(event.target.value)}>{SENTINEL_SORTS.map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>
          <label className="sentinel-saved-filter"><input type="checkbox" checked={savedOnly} onChange={event=>setSavedOnly(event.target.checked)}/><Bookmark size={15}/>Saved on this device</label>
        </div></details>
        {catalogSearch ? <p className="sentinel-search-scope">Solana search results</p> : null}
        {loading && !catalogSearch ? <p className="sentinel-empty" role="status">Loading assets…</p> : null}
        {searchLoading ? <p className="sentinel-empty" role="status">Searching tokens…</p> : null}
        {catalogSearch && search.error && search.query === needle ? <p className="sentinel-note" role="alert">{search.error}</p> : null}
        {unavailable ? <GraphiteStateCard tone="error" eyebrow="Market data" title="Market data unavailable" message="Please refresh in a moment." actionLabel="Retry" onAction={() => setReload((value) => value + 1)} /> : stale ? <GraphiteStateCard tone="cached" eyebrow="Market data" title="Some market data is out of date" message="Refresh for the latest prices and setups." /> : null}
        {!loading && !unavailable && snapshot && !filtered.length && !searchLoading && !(catalogSearch && search.error) ? <div className="sentinel-empty" role="status"><p>{!demoMode && needle.length === 1 ? "Enter at least two characters" : emptyTitle}</p>{query ? <span>Search Solana tokens by name, ticker or mint address.</span> : category !== "WATCHLIST" && hasWatchlist ? <button type="button" className="tm-link" onClick={() => setCategory("WATCHLIST")}>View watchlist</button> : null}</div> : null}
        {filtered.length ? <section className="market-pair-list sentinel-assets" aria-label="Solana markets">{filtered.map((asset) => <MarketRow key={asset.mint} asset={asset} onSelect={openAsset} preview={demoMode} searchResult={catalogSearch} />)}</section> : null}
        {catalogSearch && !savedOnly && search.total > searchAssets.length && !searchLoading ? <p className="sentinel-note">Showing the first {searchAssets.length} matches. Refine your search to find a specific token.</p> : null}
        {incomplete ? <p className="sentinel-note" role="status">Some prices or 24-hour changes are unavailable.</p> : null}
      </>}
      <footer className="sentinel-attribution">{demoMode ? <span>Illustrative sample data</span> : <a href="https://www.coingecko.com/en/api" target="_blank" rel="noreferrer">Data by CoinGecko API</a>}</footer>
    </div>
  );
}
