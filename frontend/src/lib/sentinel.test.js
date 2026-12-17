import assert from "node:assert/strict";
import test from "node:test";
import { filterSentinelAssets, isQualifiedAsset, normalizeSentinelCategory, preferredDevelopingSetup, preferredSentinelSetup, SENTINEL_CATEGORIES, sentinelChange, sentinelNumber, sentinelPrice, spotOpportunities, visibleQualificationReasons } from "./sentinel.js";

// Isolated UI contract fixtures, not live market or qualification evidence.
const assets = [
  { mint: "mint-alpha", symbol: "SAME", name: "Alpha", state: "ESTABLISHED", qualified: true, liquidity_usd: 20, volume_24h_usd: 10 },
  { mint: "mint-beta", symbol: "SAME", name: "Beta", state: "WATCHLIST", qualified: false, liquidity_usd: 10, volume_24h_usd: 30 },
  { mint: "mint-stale", symbol: "OLD", state: "EMERGING", qualified: true, stale: true },
  { mint: "mint-excluded", symbol: "REJECTED", state: "EXCLUDED", qualified: false, liquidity_usd: 1000 },
];
test("only fresh explicitly qualified established/emerging assets are admitted", () => {
  assert.deepEqual(filterSentinelAssets(assets, { category: "QUALIFIED" }).map((asset) => asset.mint), ["mint-alpha"]);
  assert.equal(isQualifiedAsset({ qualified: true, state: "WATCHLIST" }), false);
  assert.equal(isQualifiedAsset({ qualified: "true", state: "ESTABLISHED" }), false);
});
test("search distinguishes mints sharing a ticker without exposing rejected assets", () => {
  assert.deepEqual(filterSentinelAssets(assets, { category: "WATCHLIST", query: "mint-beta" }).map((asset) => asset.name), ["Beta"]);
  assert.equal(filterSentinelAssets(assets, { category: "WATCHLIST", query: " SAME " }).length, 1);
  for (const category of ["QUALIFIED", "SETUPS", "WATCHLIST", "ALL", "ESTABLISHED", "EMERGING"]) {
    assert.equal(filterSentinelAssets(assets, { category, query: "REJECTED" }).length, 0);
  }
  assert.equal(assets[0].name, "Alpha");
});
test("missing metrics stay unavailable instead of zero", () => {
  for (const value of [null, undefined, "", NaN]) assert.equal(sentinelNumber(value, true), "—");
  assert.notEqual(sentinelNumber(0, true), "—");
});
test("spot opportunities never include shorts, unready entries, or stale assets", () => {
  const ready = { direction: "Long", strategy_decision: "TRADE", entry_status: "READY" };
  const asset = { ...assets[0], analysis: [{ timeframe: "4h", opportunities: [ready, { ...ready, direction: "Short" }, { ...ready, entry_status: "WAIT_FOR_RETEST" }, { ...ready, strategy_decision: "SHADOW" }] }] };
  assert.deepEqual(spotOpportunities(asset, "4h"), [ready]);
  assert.deepEqual(spotOpportunities({ ...asset, stale: true }, "4h"), []);
  assert.deepEqual(spotOpportunities(asset, "1h"), []);
});

test("Ready, Developing, Watchlist, and Qualified are strictly separated", () => {
  const ready = { direction: "Long", strategy_decision: "TRADE", entry_status: "READY" };
  const setupAsset = { ...assets[0], analysis: [{ timeframe: "1h", opportunities: [ready] }] };
  const developingAsset = { ...assets[0], mint: "mint-dev", analysis: [{ timeframe: "4h", setup_status: "developing", opportunities: [], developing_setup: { entry_zone: [1, 1.1], stop_loss: 0.9, take_profit_1: 1.3 } }] };
  const unready = { ...setupAsset, mint: "unready", analysis: [{ timeframe: "4h", opportunities: [{ ...ready, entry_status: "WAIT_FOR_RETEST" }] }] };
  assert.deepEqual(SENTINEL_CATEGORIES.map(([, label]) => label), ["Ready", "Developing", "Watchlist", "Qualified"]);
  assert.equal(normalizeSentinelCategory("SETUPS"), "READY");
  assert.deepEqual(filterSentinelAssets([...assets, setupAsset, developingAsset, unready, { ...setupAsset, stale: true }], { category: "READY" }), [setupAsset]);
  assert.deepEqual(filterSentinelAssets([...assets, setupAsset, developingAsset, unready], { category: "SETUPS" }), [setupAsset]);
  assert.deepEqual(filterSentinelAssets([...assets, setupAsset, developingAsset, unready], { category: "DEVELOPING" }), [developingAsset]);
  assert.equal(preferredSentinelSetup(setupAsset).timeframe, "1h");
  assert.equal(preferredSentinelSetup(developingAsset), null);
  assert.equal(preferredDevelopingSetup(developingAsset).timeframe, "4h");
});

test("market rows distinguish missing changes from zero and keep prices precise", () => {
  assert.deepEqual(sentinelChange(null), { label: "—", tone: "", available: false });
  assert.equal(sentinelChange(0).label, "0.00%");
  assert.equal(sentinelChange("2.84").label, "+2.84%");
  assert.equal(sentinelChange(-1.25).tone, "negative");
  assert.equal(sentinelPrice(undefined), "—");
  assert.match(sentinelPrice(12345.67), /12,345\.67/);
  assert.notEqual(sentinelPrice(0.0000000012), sentinelPrice(0));
});

test("qualification detail suppresses development controls while retaining data warnings", () => {
  const reasons = ["Automatic admission is pending qualification review.", "Candle qualification is queued within the request budget.", "1D candles have gaps.", "Awaiting sustained liquidity and volume observations."];
  const current = { qualification_reasons: reasons };
  assert.deepEqual(visibleQualificationReasons(current), ["1D candles have gaps.", "Liquidity and volume history is still being verified."]);
  assert.equal(current.qualification_reasons, reasons);
});
