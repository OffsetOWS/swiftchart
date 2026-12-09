import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  extractQuantitativeConfirmations,
  extractResearchParagraphs,
  hasValidResearchReport,
  isSignalResearchEligible,
  normalizeResearchState,
} from "./aiResearch.js";
import { createScanDemoSignals } from "../dev/scanExperience.js";

const sentinelFixture = JSON.parse(
  readFileSync(new URL("../dev/sentinelExperienceFixture.json", import.meta.url), "utf8"),
);

test("isSignalResearchEligible only allows confirmed READY signals", () => {
  assert.equal(isSignalResearchEligible({ entry_status: "READY", strategy_decision: "TRADE" }), true);
  assert.equal(isSignalResearchEligible({ entry_status: "WAIT_FOR_RETEST", strategy_decision: "WAIT_FOR_RETEST" }), false);
  assert.equal(isSignalResearchEligible({ entry_status: "READY", strategy_decision: "SHADOW" }), false);
  assert.equal(isSignalResearchEligible({ entry_status: "READY", isPending: true }), false);
  assert.equal(isSignalResearchEligible({ entry_status: "READY" }, { confirmed: false }), false);
});

test("normalizeResearchState handles single cohesive AI Research Insight across all states", () => {
  const readyJup = sentinelFixture.jup_variants.ready.intelligence.frames.find((f) => f.timeframe === "4h").candidates[0].ai_research;
  assert.equal(hasValidResearchReport(readyJup.report), true);
  assert.equal(extractResearchParagraphs(readyJup.report).length, 3);

  assert.equal(normalizeResearchState(null, { eligible: false }).status, "ineligible");
  assert.equal(normalizeResearchState(null, { eligible: true, loading: true }).status, "loading");
  assert.equal(normalizeResearchState(null, { eligible: true, loading: false, error: "offline" }).status, "unavailable");

  const aiState = normalizeResearchState(readyJup, { eligible: true });
  assert.equal(aiState.status, "completed");
  assert.equal(aiState.title, "AI Research Insight");
  assert.equal(aiState.isAiGenerated, true);
  assert.equal(aiState.badge, "AI Research");
  assert.equal(aiState.model, "meta/muse-ember-1.1:free");
  assert.ok(aiState.wordCount >= 150 && aiState.wordCount <= 250);

  const fallbackState = normalizeResearchState({ ...readyJup, status: "fallback", is_ai_generated: false }, { eligible: true });
  assert.equal(fallbackState.status, "fallback");
  assert.equal(fallbackState.isAiGenerated, false);
  assert.equal(fallbackState.badge, "Quantitative brief");

  const genState = normalizeResearchState({ ...readyJup, status: "generating", is_ai_generated: false }, { eligible: true });
  assert.equal(genState.status, "generating");
  assert.equal(genState.badge, "Generating insight");
});

test("extractQuantitativeConfirmations preserves separate quantitative confirmations cleanly", () => {
  const scanSignals = createScanDemoSignals();
  const sol = scanSignals.find((s) => s.symbol === "SOLUSDT");
  const list = extractQuantitativeConfirmations(sol);
  assert.ok(list.length >= 3);
  assert.match(list[0], /\$178\.2/);
});

test("Sentinel and Scan DEMO fixtures attach Muse AI Research Insight strictly to confirmed READY setups only", () => {
  // Developing JUP must have NO AI research (zero LLM calls on developing setups).
  const devJupCand = sentinelFixture.jup_variants.developing.intelligence.frames.find((f) => f.timeframe === "4h").candidates[0];
  assert.equal(devJupCand.ai_research, null);

  // Ready, active, take-profit, and stop-loss JUP share validated Muse AI Research Insight.
  for (const state of ["ready", "active", "take-profit", "stop-loss"]) {
    const cand = sentinelFixture.jup_variants[state].intelligence.frames.find((f) => f.timeframe === "4h").candidates[0];
    assert.equal(hasValidResearchReport(cand.ai_research?.report), true, `Expected AI insight on JUP:${state}`);
    assert.equal(cand.ai_research.model, "meta/muse-ember-1.1:free");
    assert.equal(cand.ai_research.report.title, "AI Research Insight");
  }

  // Secondary assets: JTO (ready) has Muse AI insight; PYTH (developing), RAY, WIF, ORCA have none.
  const jto = sentinelFixture.secondary_assets.find((a) => a.symbol === "JTO");
  const jtoCand = jto.intelligence.frames.find((f) => f.timeframe === "4h").candidates[0];
  assert.equal(hasValidResearchReport(jtoCand.ai_research?.report), true);
  assert.equal(jtoCand.ai_research.model, "meta/muse-ember-1.1:free");

  for (const sym of ["PYTH", "RAY", "WIF", "ORCA"]) {
    const asset = sentinelFixture.secondary_assets.find((a) => a.symbol === sym);
    for (const frame of asset.intelligence?.frames || []) {
      for (const cand of frame.candidates || []) {
        assert.equal(cand.ai_research ?? null, null, `Unexpected AI research on ${sym}`);
      }
    }
  }

  // Crypto Scan DEMO fixture: SOLUSDT (READY) has Muse AI insight; ETHUSDT (developing) has null.
  const scanSignals = createScanDemoSignals();
  const sol = scanSignals.find((s) => s.symbol === "SOLUSDT");
  const eth = scanSignals.find((s) => s.symbol === "ETHUSDT");
  assert.equal(hasValidResearchReport(sol.rawIdea.ai_research?.report), true);
  assert.equal(sol.rawIdea.ai_research.model, "meta/muse-ember-1.1:free");
  assert.equal(eth.rawIdea.ai_research, null);
});
