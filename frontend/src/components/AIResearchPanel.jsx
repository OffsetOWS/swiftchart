import { useEffect, useState } from "react";
import { Sparkles } from "lucide-react";
import { getSignalResearch } from "../lib/api.js";
import { hasValidResearchReport, normalizeResearchState } from "../lib/aiResearch.js";
import "../styles/aiResearch.css";

export default function AIResearchPanel({
  source = "scan",
  signalId = null,
  symbol = null,
  timeframe = "4h",
  exchange = "all",
  mint = null,
  eligible = true,
  initialEnvelope = null,
  demo = false,
}) {
  const [envelope, setEnvelope] = useState(initialEnvelope);
  const [loading, setLoading] = useState(() => Boolean(eligible && !demo && !hasValidResearchReport(initialEnvelope?.report)));
  const [error, setError] = useState("");
  const [retryCount, setRetryCount] = useState(0);

  useEffect(() => {
    setEnvelope(initialEnvelope);
    setError("");
    setLoading(Boolean(eligible && !demo && !hasValidResearchReport(initialEnvelope?.report)));
    // Reset only when the target signal identity or eligibility changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [eligible, demo, signalId, symbol, timeframe, mint]);

  useEffect(() => {
    if (initialEnvelope && hasValidResearchReport(initialEnvelope.report)) {
      setEnvelope(initialEnvelope);
      setLoading(false);
      setError("");
    }
  }, [initialEnvelope]);

  useEffect(() => {
    if (!eligible || demo) return undefined;
    if (envelope && envelope.status === "completed" && hasValidResearchReport(envelope.report)) return undefined;
    if (envelope && envelope.status === "fallback" && hasValidResearchReport(envelope.report)) return undefined;

    let active = true;
    let pollTimer = null;
    let polls = 0;
    const controller = new AbortController();

    const fetchReport = async () => {
      try {
        const result = await getSignalResearch(
          { source, signalId, symbol, timeframe, exchange, mint },
          { signal: controller.signal },
        );
        if (!active) return;
        setEnvelope(result);
        setLoading(false);
        setError("");
        if (result?.status === "generating" && polls < 8) {
          polls += 1;
          pollTimer = window.setTimeout(fetchReport, 2500);
        }
      } catch (err) {
        if (!active || controller.signal.aborted) return;
        setLoading(false);
        setError(err?.message || "Research service is temporarily unavailable.");
      }
    };

    fetchReport();
    return () => {
      active = false;
      controller.abort();
      if (pollTimer) window.clearTimeout(pollTimer);
    };
  }, [eligible, demo, source, signalId, symbol, timeframe, exchange, mint, retryCount]);

  const state = normalizeResearchState(envelope, { eligible, loading, error });

  if (state.status === "ineligible") {
    return (
      <section className="air-panel is-ineligible" aria-label="AI Research Insight status">
        <div className="air-head-row">
          <h3 className="air-title">AI Research Insight</h3>
          <div className="air-badges">
            <span className="air-badge">{state.badge}</span>
            {demo ? <span className="sentinel-demo-pill">DEMO</span> : null}
          </div>
        </div>
        <p className="air-note">
          AI Research Insight activates automatically only after SwiftChart&apos;s quantitative engine confirms a ready entry. No AI request is made for developing or unconfirmed setups.
        </p>
      </section>
    );
  }

  if (state.status === "loading") {
    return (
      <section className="air-panel is-generating" aria-label="AI Research Insight loading" aria-busy="true">
        <div className="air-head-row">
          <h3 className="air-title">AI Research Insight</h3>
          <span className="air-badge is-generating"><Sparkles size={11} aria-hidden="true" /> {state.badge}</span>
        </div>
        <p className="air-note">Synthesizing market research from verified evidence. Trade levels above are immediately actionable.</p>
        <div className="air-skeleton" aria-hidden="true"><span /><span /><span /></div>
      </section>
    );
  }

  if (state.status === "unavailable" || !state.paragraphs.length) {
    return (
      <section className="air-panel is-unavailable" aria-label="AI Research Insight unavailable">
        <div className="air-head-row">
          <h3 className="air-title">AI Research Insight</h3>
          <span className="air-badge">{state.badge}</span>
        </div>
        <p className="air-note">{state.fallbackReason}</p>
        {!demo ? (
          <button type="button" className="air-retry" onClick={() => setRetryCount((n) => n + 1)}>
            Retry insight
          </button>
        ) : null}
      </section>
    );
  }

  const panelTone = state.isAiGenerated ? "is-ai" : state.status === "generating" ? "is-generating" : "is-fallback";

  return (
    <section className={`air-panel ${panelTone}`} aria-label="AI Research Insight">
      <div className="air-header">
        <div className="air-head-row">
          <h3 className="air-title">{state.title}</h3>
          <div className="air-badges">
            <span className={`air-badge ${panelTone}`}>
              <Sparkles size={11} aria-hidden="true" />
              {state.badge}
            </span>
            {demo ? <span className="sentinel-demo-pill">DEMO</span> : null}
          </div>
        </div>
        <p className="air-subtitle">
          {state.isAiGenerated
            ? "AI-synthesized market thesis from verified evidence. Quantitative levels above remain authoritative."
            : "Deterministic market research brief synthesized from verified quantitative evidence."}
        </p>
      </div>

      <div className="air-narrative">
        {state.paragraphs.map((paragraph, idx) => (
          <p key={idx}>{paragraph}</p>
        ))}
      </div>

      {state.historicalContext ? (
        <div className="air-hist" aria-label="Comparable Multi-Asset History">
          <div className="air-hist-head">
            <span className="air-hist-label">Comparable Multi-Asset History</span>
            <span className="air-hist-count">
              {state.historicalContext.filledTrades} entered / {state.historicalContext.totalOpportunities} comparable
            </span>
          </div>
          <p className="air-hist-scope">
            Comparable past setups across assets (not {symbol ? `${symbol}-only` : "single-asset"} history)
          </p>
          {state.historicalContext.status === "SUFFICIENT" && state.historicalContext.metrics ? (
            <div className="air-hist-grid">
              <div><span>Pos. freq</span><strong>{state.historicalContext.metrics.positive_outcome_frequency_pct}%</strong></div>
              <div><span>TP1 / TP2</span><strong>{state.historicalContext.metrics.tp1_frequency_pct}% / {state.historicalContext.metrics.tp2_frequency_pct}%</strong></div>
              <div><span>Full SL</span><strong>{state.historicalContext.metrics.full_stop_frequency_pct}%</strong></div>
              <div><span>Avg net R</span><strong>{Number(state.historicalContext.metrics.avg_modeled_net_r_per_filled) >= 0 ? "+" : ""}{Number(state.historicalContext.metrics.avg_modeled_net_r_per_filled).toFixed(2)}R</strong></div>
            </div>
          ) : (
            <p className="air-hist-note">
              {state.historicalContext.insufficiencyReason || "Insufficient historical evidence to display outcome frequencies."}
            </p>
          )}
          {state.historicalContext.warnings.length > 0 ? (
            <ul className="air-hist-warnings">
              {state.historicalContext.warnings.map((w, idx) => <li key={idx}>{w}</li>)}
            </ul>
          ) : null}
          {state.historicalContext.limitations.length > 0 ? (
            <p className="air-hist-limit">{state.historicalContext.limitations.join(" ")}</p>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
