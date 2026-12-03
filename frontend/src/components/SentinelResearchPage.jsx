import { useEffect,useMemo,useRef,useState } from "react";
import { ArrowLeft, Bookmark, Copy, Share2 } from "lucide-react";
import { getSentinelAsset } from "../lib/api.js";
import { isQualifiedAsset,sentinelChange,sentinelPrice } from "../lib/sentinel.js";
import { compactValue } from "../lib/sentinelPresentation.js";
import { assetStatus,readable,researchFrame,safeResearchRequirements } from "../lib/sentinelResearch.js";
import SentinelTokenLogo from "./SentinelTokenLogo.jsx";
import SentinelSignalCard from "./SentinelSignalCard.jsx";

const DATE=value=>{const date=new Date(value || "");return Number.isFinite(date.getTime()) ? date.toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"}) : "Not recorded";};
function Metric({label,value,scope}) {return <div><dt>{label}</dt><dd>{value}</dd>{scope ? <small>{scope}</small> : null}</div>;}
function Change({value}) {const change=sentinelChange(value);return <span className={"sentinel-change "+change.tone}>{change.label}</span>;}
function Address({value}) {return <code className="sentinel-address">{value || "Not reported"}</code>;}

function Overview({asset}) {
  const market=asset.market_research;
  const primary=market?.pools?.find(p=>p.address===asset.pool_address);
  const pools=market?.pools || (asset.pool_prices || []).map(p=>({address:p.pool_address,liquidity_usd:p.liquidity}));
  const transactions=primary?.transactions?.h24 || {};
  const total=(transactions.buys || 0)+(transactions.sells || 0);
  const security=asset.security?.status==="provider_reported" ? asset.security : {};
  const periods=[["h1","1h"],["h6","6h"],["h24","24h"]];
  return <section className="sentinel-overview" aria-label="Market overview">
    <header className="sentinel-research-heading"><h2>Market overview</h2><span>As of {DATE(asset.updated_at)}</span></header>
    {asset.stale ? <p className="sentinel-note" role="alert">These readings are out of date. Refresh before relying on this assessment.</p> : null}
    <dl className="sentinel-metrics sentinel-metric-cards">
      <Metric label="Market capitalization" value={compactValue(asset.market_cap_usd,true)} scope="Token · circulating supply"/>
      <Metric label="Fully diluted valuation" value={compactValue(asset.fdv_usd,true)} scope="Token · fully diluted"/>
      <Metric label="Available liquidity" value={compactValue(asset.liquidity_usd,true)} scope="Primary pool"/>
      <Metric label="24h volume" value={compactValue(asset.volume_24h_usd,true,4)} scope="Primary pool"/>
      <Metric label="Pool age" value={asset.pool_age_days==null ? "—" : Math.floor(asset.pool_age_days)+"d"} scope="Primary pool"/>
      <Metric label="24h transactions" value={compactValue(asset.transactions_24h)} scope="Primary pool · buys + sells"/>
      {security.holder_count!=null ? <Metric label="Holders" value={compactValue(security.holder_count)} scope="Token · provider reported"/> : null}
      {security.top_10_percentage!=null ? <Metric label="Top 10 holders" value={Number(security.top_10_percentage).toFixed(2)+"%"} scope="Token · provider reported"/> : null}
      {market?.token_total_reserve_usd!=null ? <Metric label="Reported total reserve" value={compactValue(market.token_total_reserve_usd,true)} scope="Token · available pools"/> : null}
    </dl>
    {asset.market_cap_usd>asset.fdv_usd && asset.fdv_usd>0 ? <p className="sentinel-note">Reported market capitalization exceeds reported FDV. Verify supply coverage before comparing these provider figures.</p> : null}
    <section className="sentinel-research-section"><h3>Price & activity</h3><p className="sentinel-note">Price changes and volume below describe the primary pool. Unreported periods remain unavailable.</p>
      <div className="sentinel-data-table" role="table" aria-label="Primary pool activity"><div role="row" className="sentinel-table-head"><span role="columnheader">Period</span><span role="columnheader">Price change</span><span role="columnheader">Volume</span></div>
        {periods.map(([key,label])=><div role="row" key={key}><span role="cell">{label}</span><span role="cell"><Change value={primary?.price_change_percentage?.[key] ?? (key==="h24" ? asset.price_change_24h : null)}/></span><span role="cell">{compactValue(primary?.volume_usd?.[key] ?? (key==="h24" ? asset.volume_24h_usd : null),true,4)}</span></div>)}
      </div>
    </section>
    {Object.values(transactions).some(v=>v!=null) ? <section className="sentinel-research-section"><h3>Pool transactions · 24h</h3><p className="sentinel-note">Pool-reported counts, not token-wide totals.{primary?.token_side==="quote" ? " This asset is the quote token; the pool’s buy/sell labels are not a directional signal for it." : ""}</p><dl className="sentinel-metrics">
      <Metric label="Pool-reported buys" value={compactValue(transactions.buys)}/><Metric label="Pool-reported sells" value={compactValue(transactions.sells)}/>
      {transactions.buyers!=null ? <Metric label="Unique pool buyers" value={compactValue(transactions.buyers)}/> : null}
      {transactions.sellers!=null ? <Metric label="Unique pool sellers" value={compactValue(transactions.sellers)}/> : null}
      {transactions.unique_traders!=null ? <Metric label="Unique traders" value={compactValue(transactions.unique_traders)}/> : null}
    </dl>{total>0 && transactions.buys!=null && transactions.sells!=null ? <><div className="sentinel-activity-bar" role="img" aria-label={transactions.buys+" buy transactions and "+transactions.sells+" sell transactions in the primary pool"}><i style={{flex:transactions.buys}}/><i style={{flex:transactions.sells}}/></div><p className="sentinel-note">Transaction mix · {(transactions.buys/total*100).toFixed(1)}% buys · {(transactions.sells/total*100).toFixed(1)}% sells</p></> : null}</section> : null}
    {market?.token_volume_usd?.h24!=null ? <section className="sentinel-research-section"><h3>Token-wide activity</h3><dl className="sentinel-metrics"><Metric label="Reported 24h volume" value={compactValue(market.token_volume_usd.h24,true,4)} scope="Token · provider aggregate"/></dl><p className="sentinel-note">This aggregate is distinct from the selected pool’s volume used by Sentinel.</p></section> : null}
    <section className="sentinel-research-section"><h3>Liquidity pools</h3><p className="sentinel-note">Available pools reported by CoinGecko. This list does not imply complete coverage.</p>
      {pools.length ? <ul className="sentinel-pool-list">{pools.map((pool,index)=><li key={pool.address || index}><div><strong>{pool.address===asset.pool_address ? "Primary pool" : "Other pool"}{pool.dex ? " · "+pool.dex : ""}</strong><span>{compactValue(pool.liquidity_usd,true)} liquidity</span></div><Address value={pool.address}/>{pool.name ? <small>{pool.name}</small> : null}</li>)}</ul> : <p className="sentinel-note">Pool information is unavailable.</p>}
    </section>
  </section>;
}

function TechnicalAnalysis({asset}) {
  const [timeframe,setTimeframe]=useState("4h");
  const frame=useMemo(()=>researchFrame(asset,timeframe),[asset,timeframe]);
  const candidates=frame.candidates || [];
  return <section aria-label="Technical research"><div className="sentinel-section-title"><h2>Technical analysis</h2><div className="sentinel-timeframes">{["1h","4h"].map(value=><button type="button" key={value} aria-pressed={value===timeframe} onClick={()=>setTimeframe(value)}>{value.toUpperCase()}</button>)}</div></div>
    {asset.demo ? <p className="sentinel-note" role="status">Demo · sample analysis, not a live trading opportunity.</p> : null}
    {!candidates.length ? <section className="sentinel-no-trade"><h2>{frame.status==="unavailable" ? "Assessment unavailable" : "Why no trade?"}</h2><p>{frame.summary}</p>
      <dl className="sentinel-metrics sentinel-assessment"><Metric label="Market direction" value={readable(frame.market_regime)}/><Metric label="Higher-timeframe bias" value={readable(frame.higher_timeframe_bias)}/><Metric label="Setup status" value={readable(frame.status)}/><Metric label="Analysis time" value={DATE(frame.analyzed_at)}/></dl>
      {safeResearchRequirements(frame.requirements).length ? <><h3>Requirements still unmet</h3><ul>{safeResearchRequirements(frame.requirements).map((reason,i)=><li key={i}>{reason}</li>)}</ul></> : null}
      {isQualifiedAsset(asset) && frame.status!=="unavailable" ? <><h3>What could change?</h3><p>The recorded blocking conditions must clear and the strategy must detect and approve a complete spot-long trigger on a subsequent evaluation.</p></> : <p>Fresh, sufficient market history and completed asset qualification are required before a strategy assessment can be made.</p>}
    </section> : candidates.map((candidate,index)=><SentinelSignalCard key={candidate.idea.opportunity_key || index} candidate={candidate} asset={asset} frame={frame}/>)}
  </section>;
}

export default function SentinelResearchPage({asset,light,onClose,previewDetail,saved,onToggleSaved,feedUnavailable=false}) {
  const [detail,setDetail]=useState(previewDetail || null),[error,setError]=useState(""),[notice,setNotice]=useState("");
  const [view,setView]=useState("overview");
  const tabsRef=useRef(null),panelRef=useRef(null);
  useEffect(()=>{
    const container=panelRef.current?.closest(".graphite-content"),tabs=tabsRef.current;
    if(container?.scrollTop>0 && tabs) {
      const top=panelRef.current.getBoundingClientRect().top-container.getBoundingClientRect().top+container.scrollTop-tabs.offsetHeight-parseFloat(getComputedStyle(tabs).marginBottom);
      container.scrollTo({top:Math.max(0,top)});
    }
  },[view]);
  useEffect(()=>{
    if(previewDetail) {setDetail(previewDetail);return;}
    if(asset.qualification_explanation && asset.intelligence) {setDetail(asset);setError("");return;}
    let active=true;
    getSentinelAsset(asset.mint).then(value=>{if(active){setDetail(value);setError("");}}).catch(()=>{if(active)setError("Asset research could not be refreshed. Previously loaded technical conclusions are unavailable.");});
    return ()=>{active=false;};
  },[asset.mint,asset.updated_at,previewDetail]);
  const matchingDetail=detail?.mint===asset.mint && detail.updated_at===asset.updated_at;
  const current=useMemo(()=>({...asset,...(matchingDetail ? detail : {}),state:asset.state,qualified:Boolean(asset.qualified && !error),stale:Boolean(asset.stale || error),updated_at:asset.updated_at,qualification_reasons:asset.qualification_reasons ?? (matchingDetail ? detail?.qualification_reasons : [])}),[detail,asset,error,matchingDetail]);
  const copy=async(value,message)=>{try{await navigator.clipboard.writeText(value);setNotice(message);}catch{setNotice("Clipboard unavailable. Select and copy the address below.");}};
  const share=async()=>{
    const url=new URL("/app/sentinel",window.location.origin);url.searchParams.set("market","crypto");url.searchParams.set("asset",asset.mint);
    // Explicit action copies a public link; it never sends a message on the user's behalf.
    await copy(url.href,"Analysis link copied. Recipients see the latest assessment, not a fixed price quote.");
  };
  return <article className="sentinel-detail sentinel-research-page">
    <button type="button" className="sentinel-back" onClick={onClose}><ArrowLeft size={16}/>Back to Sentinel</button>
    <header className="sentinel-research-asset-header"><div className="sentinel-research-identity"><SentinelTokenLogo asset={asset} preview={Boolean(previewDetail)}/><div><h1>{asset.symbol}</h1><p>{asset.name || asset.symbol}</p></div></div><div className="sentinel-research-quote"><strong>{sentinelPrice(asset.price_usd)}</strong><Change value={asset.price_change_24h}/></div></header>
    <div className="sentinel-research-context"><span>Solana · Spot</span><span>{assetStatus(current)}</span></div>
    <div className="sentinel-asset-actions"><button type="button" disabled={Boolean(asset.demo)} aria-pressed={saved} onClick={onToggleSaved}><Bookmark size={16} fill={saved ? "currentColor" : "none"}/>{saved ? "Saved" : "Save"}</button><button type="button" disabled={Boolean(asset.demo)} onClick={()=>copy(asset.mint,"Token mint copied.")}><Copy size={16}/>Copy mint</button><button type="button" disabled={Boolean(asset.demo)} onClick={share}><Share2 size={16}/>Share</button></div>
    <p className="sentinel-save-scope">Personal watchlist · saved on this device</p>
    {notice ? <p role="status" className="sentinel-note">{notice}</p> : null}
    {error ? <p role="alert" className="sentinel-note">{error}</p> : null}
    {feedUnavailable ? <p role="alert" className="sentinel-note">Market data could not be refreshed. Previous trading conclusions cannot be treated as current.</p> : null}
    {!matchingDetail && !error ? <p role="status" className="sentinel-note">Loading asset research…</p> : null}
    <div ref={tabsRef} className="sentinel-research-tabs" role="tablist" aria-label="Asset research sections">{[["overview","Overview"],["technical","Technical Analysis"]].map(([key,label],index)=><button type="button" role="tab" key={key} id={"sentinel-tab-"+key} aria-controls={"sentinel-panel-"+key} aria-selected={view===key} tabIndex={view===key ? 0 : -1} onClick={()=>setView(key)} onKeyDown={event=>{
      if(!["ArrowLeft","ArrowRight","Home","End"].includes(event.key)) return;
      event.preventDefault();const keys=["overview","technical"];
      const next=event.key==="Home" ? 0 : event.key==="End" ? 1 : (index+1)%2;
      setView(keys[next]);event.currentTarget.parentElement.querySelectorAll("button")[next].focus();
    }}>{label}</button>)}</div>
    <div ref={panelRef} role="tabpanel" id={"sentinel-panel-"+view} aria-labelledby={"sentinel-tab-"+view} className="sentinel-research-panel">
      {view==="overview" ? <Overview asset={current}/> : <TechnicalAnalysis asset={current}/>}
    </div>
  </article>;
}
