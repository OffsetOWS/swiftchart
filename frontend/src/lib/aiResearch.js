// Shared state, eligibility, and quantitative confirmation helpers for SwiftChart AI Research Insight (Scan + Sentinel).

export function isSignalResearchEligible(signalOrIdea, { confirmed = null } = {}) {
  if (!signalOrIdea || typeof signalOrIdea !== "object") return false;
  if (confirmed === false) return false;
  if (signalOrIdea.isPending) return false;
  const entryStatus = String(signalOrIdea.entry_status || signalOrIdea.rawIdea?.entry_status || "").toUpperCase();
  if (entryStatus && entryStatus !== "READY") return false;
  const decision = String(signalOrIdea.strategy_decision || signalOrIdea.rawIdea?.strategy_decision || "").toUpperCase();
  if (decision && decision !== "TRADE") return false;
  return true;
}

export function extractResearchParagraphs(report) {
  if (!report || typeof report !== "object") return [];
  if (Array.isArray(report.paragraphs)) {
    return report.paragraphs
      .map((item) => String(item || "").trim())
      .filter(Boolean);
  }
  if (typeof report.narrative === "string" && report.narrative.trim()) {
    return report.narrative
      .split(/\n\s*\n+/)
      .map((item) => item.trim())
      .filter(Boolean);
  }
  return [];
}

export function hasValidResearchReport(report) {
  const paragraphs = extractResearchParagraphs(report);
  return paragraphs.length >= 3 && paragraphs.length <= 4 && paragraphs.every((p) => p.length >= 25);
}

export function extractQuantitativeConfirmations(signalOrIdea, fallbackItems = []) {
  const raw = signalOrIdea?.rawIdea || signalOrIdea || {};
  const evidenceConfirmations = raw?.quantitative_evidence?.setup_scoring?.confirmations;
  const reversalConfirmations = raw?.reversal_confirmations;
  const candidates = [
    ...(Array.isArray(fallbackItems) ? fallbackItems : []),
    ...(Array.isArray(reversalConfirmations) ? reversalConfirmations : []),
    ...(Array.isArray(evidenceConfirmations) ? evidenceConfirmations : []),
  ];
  const seen = new Set();
  const unique = [];
  for (const item of candidates) {
    const text = String(item || "").trim();
    if (!text) continue;
    const key = text.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    unique.push(text.charAt(0).toUpperCase() + text.slice(1));
  }
  return unique.slice(0, 6);
}

export function normalizeResearchState(envelope, { eligible = true, loading = false, error = "" } = {}) {
  if (!eligible) {
    return {
      status: "ineligible",
      title: "AI Research Insight",
      badge: "Awaiting confirmation",
      isAiGenerated: false,
      model: null,
      cached: false,
      fallbackReason: null,
      paragraphs: [],
      wordCount: 0,
      report: null,
    };
  }
  if (envelope && hasValidResearchReport(envelope.report)) {
    const status = envelope.status || (envelope.is_ai_generated ? "completed" : "fallback");
    const isAi = Boolean(envelope.is_ai_generated && status === "completed");
    const paragraphs = extractResearchParagraphs(envelope.report);
    const wordCount = Number(envelope.report.word_count)
      || paragraphs.join(" ").trim().split(/\s+/).filter(Boolean).length;
    return {
      status,
      title: String(envelope.report.title || "AI Research Insight"),
      badge: status === "generating"
        ? "Generating insight"
        : isAi
          ? "AI Research"
          : "Quantitative brief",
      isAiGenerated: isAi,
      model: envelope.model || null,
      cached: Boolean(envelope.cached),
      fallbackReason: envelope.fallback_reason || null,
      generatedAt: envelope.generated_at || null,
      tokenUsage: envelope.token_usage || null,
      paragraphs,
      wordCount,
      historicalContext: normalizeHistoricalContext(envelope.historical_performance_context),
      report: envelope.report,
    };
  }
  if (loading) {
    return {
      status: "loading",
      title: "AI Research Insight",
      badge: "Generating insight",
      isAiGenerated: false,
      model: null,
      cached: false,
      fallbackReason: null,
      paragraphs: [],
      wordCount: 0,
      report: null,
    };
  }
  return {
    status: "unavailable",
    title: "AI Research Insight",
    badge: "Insight unavailable",
    isAiGenerated: false,
    model: null,
    cached: false,
    fallbackReason: error || "AI research insight is temporarily unavailable. Quantitative trade levels above remain authoritative.",
    paragraphs: [],
    wordCount: 0,
    historicalContext: null,
    report: null,
  };
}

export function normalizeHistoricalContext(raw) {
  if (!raw || typeof raw !== "object") return null;
  const rec = raw.recorded_production_a1;
  const summary = rec?.summary;
  if (!summary || typeof summary !== "object") return null;
  const den = summary.denominators || {};
  const metrics = summary.status === "SUFFICIENT" ? summary.metrics || null : null;
  const warnings = Array.isArray(raw.market_intelligence?.warnings)
    ? raw.market_intelligence.warnings.map((w) => String(w || "").trim()).filter(Boolean)
    : [];
  const limitations = Array.isArray(summary.limitations)
    ? summary.limitations.map((l) => String(l || "").trim()).filter(Boolean)
    : summary.disclaimer
      ? [String(summary.disclaimer)]
      : [];
  return {
    status: summary.status || "INSUFFICIENT_EVIDENCE",
    cohortLabel: rec.cohort_label || rec.cohort || "verified_a1",
    matchedLevel: rec.matched_level ?? null,
    matchedLevelName: rec.matched_level_name || null,
    droppedConditions: Array.isArray(rec.dropped_conditions) ? rec.dropped_conditions : [],
    totalOpportunities: Number(den.total_opportunities || 0),
    filledTrades: Number(den.filled_trades || 0),
    metrics,
    warnings,
    limitations,
    insufficiencyReason: summary.insufficiency_reason || null,
  };
}
