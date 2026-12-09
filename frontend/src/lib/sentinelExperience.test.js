import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { executionLadderState } from "./executionLadder.js";
import { buildHistoryRow } from "./historyRows.js";
import { qualificationNarrative } from "./qualificationNarrative.js";
import { filterSentinelAssets, preferredSentinelSetup, spotOpportunities } from "./sentinel.js";
import { sentinelChartModel } from "./sentinelChart.js";
import { researchFrame } from "./sentinelResearch.js";
import { recordedInvalidation, tradeReasonParagraphs } from "./sentinelSignal.js";

const fixture = JSON.parse(
  readFileSync(new URL("../dev/sentinelExperienceFixture.json", import.meta.url), "utf8"),
);

test("isolated Sentinel experience fixture covers all 5 lifecycle states with explicit DEMO flags", () => {
  assert.equal(fixture.demo, true);
  assert.equal(fixture.isolated, true);
  assert.deepEqual(fixture.states, ["developing", "ready", "active", "take-profit", "stop-loss"]);

  for (const state of fixture.states) {
    const jup = fixture.jup_variants[state];
    assert.equal(jup.demo, true);
    assert.equal(jup.qualified, true);
    assert.equal(jup.state, "ESTABLISHED");
    assert.match(jup.name, /DEMO/);

    const frame4h = researchFrame(jup, "4h");
    assert.equal(frame4h.candidates.length, 1, `expected 1 candidate on 4h for ${state}`);
    const candidate = frame4h.candidates[0];
    assert.ok(tradeReasonParagraphs(candidate).length >= 2);
    assert.match(recordedInvalidation(candidate), /1\.088/);

    const chart = sentinelChartModel(jup, "4h");
    assert.ok(chart.candles.length >= 80);
    assert.equal(chart.demo, true);

    if (state === "developing") {
      assert.equal(frame4h.status, "developing");
      assert.equal(spotOpportunities(jup, "4h").length, 0);
      assert.equal(chart.signal, null);
    } else {
      assert.equal(frame4h.status, "confirmed");
      assert.equal(spotOpportunities(jup, "4h").length, 1);
      assert.ok(chart.signal);
      assert.equal(chart.signal.entryLow, 1.142);
      assert.equal(chart.signal.entryHigh, 1.164);
      assert.equal(chart.signal.stop, 1.088);
      assert.equal(chart.signal.target1, 1.283);
      assert.equal(chart.signal.target2, 1.4);
    }

    const row = buildHistoryRow(jup.demo_lifecycle.paper_trade);
    assert.equal(row.base, "JUP");
    assert.equal(row.direction, "long");
    if (state === "take-profit") assert.equal(row.r, 2.9);
    if (state === "stop-loss") assert.equal(row.r, -1);

    const ladder = executionLadderState({
      direction: "Long",
      status: state === "active" ? "OPEN" : state === "take-profit" ? "TP2_HIT" : state === "stop-loss" ? "STOPPED" : "PENDING_ENTRY",
      entryLow: 1.142,
      entryHigh: 1.164,
      activatedEntryPrice: jup.demo_lifecycle.activated_entry_price,
      stopLoss: 1.088,
      takeProfit1: 1.283,
      takeProfit2: 1.4,
      latestPrice: jup.price_usd,
    });
    if (state === "ready") assert.equal(ladder.label, "At entry");
    if (state === "active") assert.equal(ladder.label, "Position active");
    if (state === "take-profit") assert.equal(ladder.tp2Complete, true);
    if (state === "stop-loss") assert.equal(ladder.stopComplete, true);

    assert.ok(jup.demo_lifecycle.telegram_messages.length >= 1);
    assert.match(qualificationNarrative(jup).join(" "), /Fictional demo data/);
  }
});

test("Qualified, Setups and Watchlist tabs separate multiple opportunities from watchlist assets", () => {
  const readyUniverse = [fixture.jup_variants.ready, ...fixture.secondary_assets];
  const qualified = filterSentinelAssets(readyUniverse, { category: "QUALIFIED" });
  const setups = filterSentinelAssets(readyUniverse, { category: "SETUPS" });
  const watchlist = filterSentinelAssets(readyUniverse, { category: "WATCHLIST" });

  assert.equal(qualified.length, 4);
  assert.equal(setups.length, 2);
  assert.deepEqual(setups.map((a) => a.symbol).sort(), ["JTO", "JUP"]);
  assert.equal(watchlist.length, 2);
  assert.deepEqual(watchlist.map((a) => a.symbol).sort(), ["ORCA", "WIF"]);
  assert.ok(preferredSentinelSetup(fixture.jup_variants.ready));
});
