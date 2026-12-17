import { AlertTriangle, CheckCircle2 } from "lucide-react";
import { extractQuantitativeConfirmations, isSignalResearchEligible } from "../lib/aiResearch.js";
import { executionLadderState } from "../lib/executionLadder.js";
import { setupPrice, setupRange, riskReward } from "../lib/sentinelPresentation.js";
import { readable } from "../lib/sentinelResearch.js";
import { recordedInvalidation, tradeReasonParagraphs } from "../lib/sentinelSignal.js";
import AIResearchPanel from "./AIResearchPanel.jsx";
import { TradeLadder } from "./SignalDetail.jsx";
import "../styles/signalDetail.css";

function lifecycleMeta(asset, confirmed, thesisStatus) {
  const lc = asset.demo ? asset.demo_lifecycle : null;
  if (lc?.state === "active") return { tone: "active", label: lc.unrealized_r != null ? `Active · +${Number(lc.unrealized_r).toFixed(1)}R` : "Active", tradeStatus: "OPEN" };
  if (lc?.state === "take-profit") return { tone: "tp", label: lc.realized_r != null ? `TP2 Hit · +${Number(lc.realized_r).toFixed(1)}R` : "TP2 Hit", tradeStatus: "TP2_HIT" };
  if (lc?.state === "stop-loss") return { tone: "sl", label: lc.realized_r != null ? `Stopped · −${Math.abs(Number(lc.realized_r)).toFixed(1)}R` : "Stopped", tradeStatus: "STOPPED" };
  if (lc?.state === "developing" || thesisStatus === "developing") return { tone: "developing", label: "Developing · Awaiting Retest", tradeStatus: "PENDING_ENTRY" };
  if (confirmed) return { tone: "ready", label: "Ready · Executable", tradeStatus: "PENDING_ENTRY" };
  return { tone: "neutral", label: "Not approved", tradeStatus: "PENDING_ENTRY" };
}

export default function SentinelSignalCard({ candidate, asset, frame }) {
  const { idea, thesis } = candidate;
  const levels = thesis.levels;
  const confirmed = thesis.status === "confirmed";
  const lc = asset.demo ? asset.demo_lifecycle : null;
  const badge = lifecycleMeta(asset, confirmed, thesis.status);

  const singleTarget = levels && Math.abs(Number(levels.take_profit_1) - Number(levels.take_profit_2)) < 1e-12;
  const rrDisplay = !levels
    ? "—"
    : singleTarget
      ? riskReward(levels.rr1)
      : `${riskReward(levels.rr1)} / ${riskReward(levels.rr2)}`;

  const confidence = Number.isFinite(Number(idea.confidence_score ?? idea.setup_score))
    ? Math.round(Number(idea.confidence_score ?? idea.setup_score))
    : null;
  const regimeConfidence = Number.isFinite(Number(idea.regime_confidence_score ?? idea.regime_confidence))
    ? Math.round(Number(idea.regime_confidence_score ?? idea.regime_confidence))
    : null;
  const biasText = readable(idea.higher_timeframe_bias || frame.higher_timeframe_bias);
  const alignmentText = idea.trend_alignment ? readable(idea.trend_alignment) : null;

  const sections = thesis.sections || [];
  const thesisSupporting = sections.find((s) => s.title === "Supporting evidence")?.items || [];
  const supporting = extractQuantitativeConfirmations(idea, thesisSupporting);
  const risks = sections.find((s) => s.title === "Conflicting evidence and risks")?.items || [];

  // Build actual SwiftChart TradeLadder + executionLadderState input when confirmed levels exist.
  let ladderSignal = null;
  let ladderProgress = null;
  if (confirmed && levels) {
    ladderSignal = {
      direction: idea.direction || "Long",
      status: badge.tradeStatus,
      entryLow: levels.entry_zone[0],
      entryHigh: levels.entry_zone[1],
      activatedEntryPrice: lc?.activated_entry_price ?? null,
      stopLoss: levels.stop_loss,
      takeProfit1: levels.take_profit_1,
      takeProfit2: levels.take_profit_2,
      latestPrice: lc?.current_price ?? asset.price_usd,
      rawIdea: idea,
    };
    ladderProgress = executionLadderState(ladderSignal);
  }

  const candidateRows = levels ? [
    ...(singleTarget ? [] : [{ key: "tp2", label: "TP2", value: setupPrice(levels.take_profit_2), r: riskReward(levels.rr2), tone: "target" }]),
    { key: "tp1", label: singleTarget ? "TP1 / TP2" : "TP1", value: setupPrice(levels.take_profit_1), r: riskReward(levels.rr1), tone: "target" },
    { key: "entry", label: confirmed ? "Entry zone" : "Candidate entry", value: setupRange(levels.entry_zone), tone: "entry" },
    { key: "stop", label: "Stop loss", value: setupPrice(levels.stop_loss), r: "−1.0R", tone: "stop" },
  ] : [];

  const date = (value) => value ? new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "Not recorded";

  return (
    <article className={`sentinel-signal is-${badge.tone}`} aria-label="Spot trading analysis">
      <header className="sentinel-signal-heading">
        <div className="sentinel-signal-title-wrap">
          <div className="sentinel-signal-badges">
            {asset.demo ? <span className="sentinel-demo-pill">DEMO</span> : null}
            <span className="graphite-side long">SPOT LONG</span>
            <span className={`sentinel-state-pill is-${badge.tone}`}>{badge.label}</span>
            <span className="sentinel-exp-pill">Experimental research</span>
          </div>
          <strong>{confirmed ? "Spot long opportunity" : thesis.status === "developing" ? "Developing spot setup" : "Candidate not approved"}</strong>
          <span className="sentinel-signal-sub">{String(idea.timeframe).toUpperCase()} · {thesis.setup_type}{idea.setup_grade ? ` · ${idea.setup_grade}` : ""}</span>
        </div>
      </header>

      {lc?.summary ? <p className={`sentinel-lifecycle-note is-${badge.tone}`}>{lc.summary}</p> : null}

      <dl className="sentinel-ta-summary" aria-label="Directional bias and setup confidence">
        <div>
          <dt>Directional bias</dt>
          <dd>{biasText}</dd>
          <small>{alignmentText || "Spot long only"}</small>
        </div>
        <div>
          <dt>Setup confidence</dt>
          <dd>{confidence !== null ? `${confidence}%` : "—"}</dd>
          {confidence !== null ? (
            <div className="sentinel-confidence-bar" role="img" aria-label={`Setup confidence ${confidence} percent`}>
              <i style={{ width: `${Math.min(100, Math.max(0, confidence))}%` }} />
            </div>
          ) : null}
          <small>{idea.setup_grade || "Strategy scored"}</small>
        </div>
        <div>
          <dt>Market regime</dt>
          <dd>{readable(frame.market_regime)}</dd>
          <small>{regimeConfidence !== null ? `${regimeConfidence}% regime conf` : readable(idea.regime_label || "Classified")}</small>
        </div>
        <div>
          <dt>Risk / reward</dt>
          <dd>{rrDisplay}</dd>
          <small>{singleTarget ? "Single target" : "TP1 (50%) · TP2 (50%)"}</small>
        </div>
      </dl>

      {ladderSignal && ladderProgress ? (
        <div className="sentinel-trade-ladder-wrap">
          <TradeLadder signal={ladderSignal} progress={ladderProgress} />
          {asset.demo ? <p className="sentinel-note sentinel-ladder-caption">Simulated price progression ({badge.label}) · Entry-zone midpoint before fees and slippage.</p> : null}
        </div>
      ) : candidateRows.length ? (
        <section className="sd-ladder" aria-label="Trade plan">
          <div className="sd-ladder-head">
            <div>
              <span className="sd-eyebrow">{asset.demo ? "Sample price" : "Last reported price"}</span>
              <strong className="sd-price">{setupPrice(asset.price_usd)}</strong>
            </div>
            <span className="sd-status">{confirmed ? "Confirmed" : "Awaiting confirmation"}</span>
          </div>
          <ol className="sd-rows">
            {candidateRows.map((row) => (
              <li key={row.key} className={"sd-row is-" + row.tone}>
                <span className="sd-node" aria-hidden="true" />
                <div className="sd-row-label"><strong>{row.label}</strong></div>
                <div className="sd-row-value"><b>{row.value}</b>{row.r ? <span>{row.r}</span> : null}</div>
              </li>
            ))}
          </ol>
          {!confirmed ? <p className="sentinel-note">Candidate levels only. The strategy has not approved an entry until retest confirmation completes.</p> : null}
        </section>
      ) : (
        <p className="sentinel-note">Complete strategy levels are unavailable. No actionable trade plan is shown.</p>
      )}

      {supporting.length || !confirmed ? (
        <section className="sentinel-signal-reason" aria-label="Supporting quantitative evidence">
          {!confirmed ? (
            <>
              <h3>Quantitative setup notes</h3>
              {tradeReasonParagraphs(candidate).map((text, index) => <p key={index}>{text}</p>)}
            </>
          ) : null}

          {supporting.length ? (
            <div className="sentinel-evidence-block">
              <h4>Supporting confirmations</h4>
              <ul className="sentinel-evidence-list is-positive">
                {supporting.map((item, idx) => (
                  <li key={idx}><CheckCircle2 size={14} aria-hidden="true" /><span>{item}</span></li>
                ))}
              </ul>
            </div>
          ) : null}

          {!confirmed && risks.length ? (
            <div className="sentinel-evidence-block">
              <h4>Risks &amp; context</h4>
              <ul className="sentinel-evidence-list is-caution">
                {risks.map((item, idx) => (
                  <li key={idx}><AlertTriangle size={14} aria-hidden="true" /><span>{item}</span></li>
                ))}
              </ul>
            </div>
          ) : null}

          <p className="sentinel-signal-invalidation"><strong>Invalidation</strong> {recordedInvalidation(candidate)}</p>
        </section>
      ) : null}

      <AIResearchPanel
        source="sentinel"
        signalId={idea.opportunity_key || null}
        symbol={asset.symbol}
        timeframe={idea.timeframe || frame.timeframe || "4h"}
        exchange={idea.exchange || "coingecko"}
        mint={asset.mint}
        eligible={confirmed && isSignalResearchEligible(idea, { confirmed })}
        initialEnvelope={candidate.ai_research || null}
        demo={Boolean(asset.demo)}
      />

      <dl className="sentinel-signal-facts">
        <div><dt>Entry confirmation</dt><dd>{readable(idea.entry_status)}</dd></div>
        <div><dt>Move maturity</dt><dd>{readable(idea.move_maturity || "Early")}</dd></div>
        <div><dt>Exhaustion risk</dt><dd>{readable(idea.exhaustion_risk || "Low")}</dd></div>
        {idea.tracking_deadline ? <div><dt>Valid until</dt><dd>{date(idea.tracking_deadline)}</dd></div> : null}
      </dl>
      <p className="sentinel-note">{asset.demo ? "DEMO sample analysis" : "Analyzed"} · {date(frame.analyzed_at)}</p>
    </article>
  );
}
