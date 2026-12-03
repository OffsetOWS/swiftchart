import { setupPrice,setupRange,riskReward } from "../lib/sentinelPresentation.js";
import { readable } from "../lib/sentinelResearch.js";
import { recordedInvalidation,tradeReasonParagraphs } from "../lib/sentinelSignal.js";
import "../styles/signalDetail.css";

export default function SentinelSignalCard({candidate,asset,frame}) {
  const {idea,thesis}=candidate,levels=thesis.levels;
  const confirmed=thesis.status==="confirmed";
  const rows=levels ? [
    {key:"tp2",label:"TP2",value:setupPrice(levels.take_profit_2),r:riskReward(levels.rr2),tone:"target"},
    {key:"tp1",label:"TP1",value:setupPrice(levels.take_profit_1),r:riskReward(levels.rr1),tone:"target"},
    {key:"entry",label:confirmed ? "Entry zone" : "Candidate entry",value:setupRange(levels.entry_zone),tone:"entry"},
    {key:"stop",label:"Stop loss",value:setupPrice(levels.stop_loss),r:"−1.0R",tone:"stop"},
  ] : [];
  const date=value=>value ? new Date(value).toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"}) : "Not recorded";
  return <article className="sentinel-signal" aria-label="Spot trading analysis">
    <header className="sentinel-signal-heading"><strong>{asset.demo ? "Demo · " : ""}{confirmed ? "Spot long" : thesis.status==="developing" ? "Developing spot setup" : "Candidate not approved"}</strong><span>{String(idea.timeframe).toUpperCase()} · {thesis.setup_type}</span></header>
    {rows.length ? <section className="sd-ladder" aria-label="Trade plan">
      <div className="sd-ladder-head"><div><span className="sd-eyebrow">{asset.demo ? "Sample price" : "Last reported price"}</span><strong className="sd-price">{setupPrice(asset.price_usd)}</strong></div><span className="sd-status">{confirmed ? "Confirmed" : "Awaiting confirmation"}</span></div>
      <ol className="sd-rows">{rows.map(row=><li key={row.key} className={"sd-row is-"+row.tone}><span className="sd-node" aria-hidden="true"/><div className="sd-row-label"><strong>{row.label}</strong></div><div className="sd-row-value"><b>{row.value}</b>{row.r ? <span>{row.r}</span> : null}</div></li>)}</ol>
      {!confirmed ? <p className="sentinel-note">Candidate levels only. The strategy has not approved an entry.</p> : null}
    </section> : <p className="sentinel-note">Complete strategy levels are unavailable. No actionable trade plan is shown.</p>}
    <section className="sentinel-signal-reason" aria-label="Why this trade"><h3>Why this trade</h3>{tradeReasonParagraphs(candidate).map((text,index)=><p key={index}>{text}</p>)}<p className="sentinel-signal-invalidation"><strong>Invalidation</strong> {recordedInvalidation(candidate)}</p></section>
    <dl className="sentinel-signal-facts"><div><dt>Risk / reward</dt><dd>{riskReward(levels?.rr2)}</dd></div><div><dt>Entry confirmation</dt><dd>{readable(idea.entry_status)}</dd></div><div><dt>Market regime</dt><dd>{readable(frame.market_regime)}</dd></div>{idea.tracking_deadline ? <div><dt>Valid until</dt><dd>{date(idea.tracking_deadline)}</dd></div> : null}</dl>
    <p className="sentinel-note">{asset.demo ? "Sample analysis" : "Analyzed"} · {date(frame.analyzed_at)}</p>
  </article>;
}
