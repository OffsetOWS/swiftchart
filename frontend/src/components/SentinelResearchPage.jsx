import { useEffect, useMemo, useState } from "react";
import { ArrowLeft, Bookmark, CheckCircle2, Copy, MessageCircle, Share2 } from "lucide-react";
import { getSentinelAsset } from "../lib/api.js";
import { isQualifiedAsset, sentinelChange, sentinelPrice } from "../lib/sentinel.js";
import { compactValue, setupPrice } from "../lib/sentinelPresentation.js";
import { assetStatus, readable, researchFrame, safeResearchRequirements } from "../lib/sentinelResearch.js";
import SentinelQualification from "./SentinelQualification.jsx";
import SentinelTokenLogo from "./SentinelTokenLogo.jsx";
import SentinelSignalCard from "./SentinelSignalCard.jsx";

const DATE = (value) => {
  const date = new Date(value || "");
  return Number.isFinite(date.getTime()) ? date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "Not recorded";
};
function Metric({ label, value, scope }) {
  return <div><dt>{label}</dt><dd>{value}</dd>{scope ? <small>{scope}</small> : null}</div>;
}
function Change({ value }) {
  const change = sentinelChange(value);
  return <span className={"sentinel-change " + change.tone}>{change.label}</span>;
}

function MarketStructureSummary({ asset, frame }) {
  const supports = frame.support_zones || [];
  const resistances = frame.resistance_zones || [];
  const sweeps = frame.liquidity_sweeps || [];
  const security = asset.security?.status === "provider_reported" ? asset.security : null;
  const primary = asset.market_research?.pools?.find((p) => p.address === asset.pool_address);
  const tx = primary?.transactions?.h24;
  const txTotal = (tx?.buys || 0) + (tx?.sells || 0);
  const buyPct = txTotal > 0 ? ((tx.buys / txTotal) * 100).toFixed(1) : null;

  return (
    <section className="sentinel-structure-panel" aria-label="Market structure, liquidity and token risk">
      <header className="sentinel-structure-head">
        <h3>Market structure, liquidity &amp; token risk</h3>
      </header>
      <dl className="sentinel-metrics sentinel-metric-cards">
        <Metric
          label="Market structure"
          value={frame.structure || readable(frame.market_regime)}
          scope={`HTF bias · ${readable(frame.higher_timeframe_bias)}`}
        />
        <Metric
          label="Primary support"
          value={supports[0] ? `${setupPrice(supports[0].lower)}–${setupPrice(supports[0].upper).replace(/^\$/, "")}` : "—"}
          scope={supports[0] ? `${supports[0].touches} touches · strength ${Math.round((supports[0].strength || 0) * 100)}%` : "No active support zone"}
        />
        <Metric
          label="Overhead resistance"
          value={resistances[0] ? `${setupPrice(resistances[0].lower)}–${setupPrice(resistances[0].upper).replace(/^\$/, "")}` : "—"}
          scope={resistances[1] ? `Next: ${setupPrice(resistances[1].lower)}–${setupPrice(resistances[1].upper).replace(/^\$/, "")}` : resistances[0] ? `${resistances[0].touches} touches` : "No overhead zone"}
        />
        <Metric
          label="Liquidity sweep"
          value={sweeps[0] ? `${readable(sweeps[0].direction)} · ${setupPrice(sweeps[0].swept_level)}` : "None recorded"}
          scope={sweeps[0] ? `Reclaimed ${setupPrice(sweeps[0].reclaim_price)} (${sweeps[0].confirmation_status})` : "No recent sweep"}
        />
        <Metric
          label="Pool liquidity &amp; volume"
          value={`${compactValue(asset.liquidity_usd, true)} / ${compactValue(asset.volume_24h_usd, true, 4)}`}
          scope={`${primary?.dex || "Primary pool"} · ${asset.pool_age_days ? `${Math.floor(asset.pool_age_days)}d old` : "—"}${buyPct ? ` · ${buyPct}% buys` : ""}`}
        />
        <Metric
          label="Token risk check"
          value={security?.honeypot === false ? "No restrictions" : security?.honeypot === true ? "Restricted" : "Unverified"}
          scope={security?.top_10_percentage != null ? `Top 10: ${Number(security.top_10_percentage).toFixed(1)}% · ${compactValue(security.holder_count)} holders` : "Provider-reported"}
        />
      </dl>
    </section>
  );
}

function DemoHistoryAndAlerts({ asset }) {
  const lc = asset.demo ? asset.demo_lifecycle : null;
  const messages = lc?.telegram_messages || [];
  if (!messages.length) return null;

  return (
    <section className="sentinel-demo-integrations" aria-label="Demo Telegram alert preview">
      <div className="sentinel-demo-section-block">
        <header className="sentinel-structure-head">
          <h3><MessageCircle size={16} aria-hidden="true" /> Telegram alert preview</h3>
          <span className="sentinel-demo-pill">DEMO · NO LIVE SEND</span>
        </header>
        <p className="sentinel-note">
          Rendered directly by <code>bot/formatter.py</code> (<code>format_trade_alert</code> &amp; <code>format_outcome_event</code>). Strictly isolated—zero messages are sent to Telegram recipients.
        </p>
        <div className="sentinel-telegram-stack">
          {messages.map((msg, idx) => (
            <article key={`${msg.kind}-${idx}`} className={`sentinel-telegram-bubble is-${msg.kind}`}>
              <header>
                <strong>{msg.channel}</strong>
                <span className={`sentinel-telegram-badge${msg.dispatched ? " is-sent" : ""}`}>{msg.badge}</span>
              </header>
              <pre>{msg.text}</pre>
              <footer>
                <span>{msg.note}</span>
                <time>{DATE(msg.timestamp)}</time>
              </footer>
            </article>
          ))}
        </div>
      </div>
    </section>
  );
}

function TechnicalAnalysis({ asset, demoLifecycleTrades = [], activeDemoState = "", onSelectDemoState = null }) {
  const [timeframe, setTimeframe] = useState("4h");
  const frame = useMemo(() => researchFrame(asset, timeframe), [asset, timeframe]);
  const candidates = frame.candidates || [];

  return (
    <section aria-label="Technical research">
      <div className="sentinel-section-title">
        <h2>Technical analysis</h2>
        <div className="sentinel-timeframes">
          {["1h", "4h"].map((value) => (
            <button type="button" key={value} aria-pressed={value === timeframe} onClick={() => setTimeframe(value)}>
              {value.toUpperCase()}
            </button>
          ))}
        </div>
      </div>
      {asset.demo ? <p className="sentinel-note" role="status">DEMO · Sample Solana spot analysis conforming to SwiftChart strategy schemas—not a live signal.</p> : null}

      {!candidates.length ? (
        <section className="sentinel-no-trade">
          <h2>{frame.status === "unavailable" ? "Assessment unavailable" : "Why no trade?"}</h2>
          <p>{frame.summary}</p>
          <dl className="sentinel-metrics sentinel-assessment">
            <Metric label="Market direction" value={readable(frame.market_regime)} />
            <Metric label="Higher-timeframe bias" value={readable(frame.higher_timeframe_bias)} />
            <Metric label="Setup status" value={readable(frame.status)} />
            <Metric label="Analysis time" value={DATE(frame.analyzed_at)} />
          </dl>
          {safeResearchRequirements(frame.requirements).length ? (
            <>
              <h3>Requirements still unmet</h3>
              <ul>{safeResearchRequirements(frame.requirements).map((reason, i) => <li key={i}>{reason}</li>)}</ul>
            </>
          ) : null}
          {isQualifiedAsset(asset) && frame.status !== "unavailable" ? (
            <>
              <h3>What could change?</h3>
              <p>The recorded blocking conditions must clear and the strategy must detect and approve a complete spot-long trigger on a subsequent evaluation.</p>
            </>
          ) : (
            <p>Fresh, sufficient market history and completed asset qualification are required before a strategy assessment can be made.</p>
          )}
        </section>
      ) : (
        candidates.map((candidate, index) => (
          <SentinelSignalCard key={candidate.idea.opportunity_key || index} candidate={candidate} asset={asset} frame={frame} />
        ))
      )}

      <MarketStructureSummary asset={asset} frame={frame} />

      {asset.demo ? (
        <DemoHistoryAndAlerts
          asset={asset}
          demoLifecycleTrades={demoLifecycleTrades}
          activeDemoState={activeDemoState}
          onSelectDemoState={onSelectDemoState}
        />
      ) : null}
    </section>
  );
}

export default function SentinelResearchPage({
  asset,
  onClose,
  previewDetail,
  saved,
  onToggleSaved,
  feedUnavailable = false,
  demoLifecycleTrades = [],
  activeDemoState = "",
  onSelectDemoState = null,
}) {
  const [detail, setDetail] = useState(previewDetail || null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    if (previewDetail) {
      setDetail(previewDetail);
      return;
    }
    if (asset.qualification_explanation && asset.intelligence) {
      setDetail(asset);
      setError("");
      return;
    }
    let active = true;
    getSentinelAsset(asset.mint)
      .then((value) => { if (active) { setDetail(value); setError(""); } })
      .catch(() => { if (active) setError("Asset research could not be refreshed. Previously loaded technical conclusions are unavailable."); });
    return () => { active = false; };
  }, [asset.mint, asset.updated_at, previewDetail]);

  const matchingDetail = detail?.mint === asset.mint && detail.updated_at === asset.updated_at;
  const current = useMemo(() => ({
    ...asset,
    ...(matchingDetail ? detail : {}),
    state: asset.state,
    qualified: Boolean(asset.qualified && !error),
    stale: Boolean(asset.stale || error),
    updated_at: asset.updated_at,
    qualification_reasons: asset.qualification_reasons ?? (matchingDetail ? detail?.qualification_reasons : []),
  }), [detail, asset, error, matchingDetail]);

  const copy = async (value, message) => {
    try { await navigator.clipboard.writeText(value); setNotice(message); }
    catch { setNotice("Clipboard unavailable. Select and copy the address below."); }
  };
  const share = async () => {
    const url = new URL("/app/sentinel", window.location.origin);
    url.searchParams.set("market", "crypto");
    url.searchParams.set("asset", asset.mint);
    // Explicit action copies a public link; it never sends a message on the user's behalf.
    await copy(url.href, "Analysis link copied. Recipients see the latest assessment, not a fixed price quote.");
  };

  return (
    <article className="sentinel-detail sentinel-research-page">
      <button type="button" className="sentinel-back" onClick={onClose}><ArrowLeft size={16} />Back to Sentinel</button>
      <header className="sentinel-research-asset-header">
        <div className="sentinel-research-identity">
          <SentinelTokenLogo asset={asset} preview={Boolean(previewDetail)} />
          <div>
            <div className="sentinel-research-title-row">
              <h1>{asset.symbol}</h1>
              {asset.demo ? <span className="sentinel-demo-pill">DEMO</span> : null}
            </div>
            <p>{asset.name || asset.symbol}</p>
          </div>
        </div>
        <div className="sentinel-research-quote">
          <strong>{sentinelPrice(asset.price_usd)}</strong>
          <Change value={asset.price_change_24h} />
        </div>
      </header>
      <div className="sentinel-research-context">
        <span>Solana · Spot</span>
        <span>{assetStatus(current)}</span>
        {asset.qualified ? <span className="sentinel-qualified-tag"><CheckCircle2 size={12} aria-hidden="true" /> Qualified</span> : null}
      </div>
      <div className="sentinel-asset-actions">
        <button type="button" disabled={Boolean(asset.demo)} aria-pressed={saved} onClick={onToggleSaved}><Bookmark size={16} fill={saved ? "currentColor" : "none"} />{saved ? "Saved" : "Save"}</button>
        <button type="button" disabled={Boolean(asset.demo)} onClick={() => copy(asset.mint, "Token mint copied.")}><Copy size={16} />Copy mint</button>
        <button type="button" disabled={Boolean(asset.demo)} onClick={share}><Share2 size={16} />Share</button>
      </div>
      <p className="sentinel-save-scope">{asset.demo ? "Isolated DEMO preview · actions disabled" : "Personal watchlist · saved on this device"}</p>
      {notice ? <p role="status" className="sentinel-note">{notice}</p> : null}
      {error ? <p role="alert" className="sentinel-note">{error}</p> : null}
      {feedUnavailable ? <p role="alert" className="sentinel-note">Market data could not be refreshed. Previous trading conclusions cannot be treated as current.</p> : null}
      {!matchingDetail && !error ? <p role="status" className="sentinel-note">Loading asset research…</p> : null}
      <div className="sentinel-research-panel">
        <TechnicalAnalysis
          asset={current}
          demoLifecycleTrades={demoLifecycleTrades}
          activeDemoState={activeDemoState}
          onSelectDemoState={onSelectDemoState}
        />
        {!current.qualified && current.qualification_explanation ? <SentinelQualification asset={current} /> : null}
      </div>
    </article>
  );
}
