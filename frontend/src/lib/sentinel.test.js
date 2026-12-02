import assert from "node:assert/strict";
import test from "node:test";
import { filterSentinelAssets, isQualifiedAsset, sentinelNumber, spotOpportunities } from "./sentinel.js";

// Isolated UI contract fixtures, not live market or qualification evidence.
const assets = [
  { mint: "mint-alpha", symbol: "SAME", name: "Alpha", state: "ESTABLISHED", qualified: true, liquidity_usd: 20, volume_24h_usd: 10 },
  { mint: "mint-beta", symbol: "SAME", name: "Beta", state: "WATCHLIST", qualified: false, liquidity_usd: 10, volume_24h_usd: 30 },
  { mint: "mint-stale", symbol: "OLD", state: "EMERGING", qualified: true, stale: true },
];
test("only fresh explicitly qualified established/emerging assets are admitted", () => {
  assert.deepEqual(filterSentinelAssets(assets).map((asset) => asset.mint), ["mint-alpha"]);
  assert.equal(isQualifiedAsset({ qualified: true, state: "WATCHLIST" }), false);
  assert.equal(isQualifiedAsset({ qualified: "true", state: "ESTABLISHED" }), false);
});
test("search distinguishes mints sharing a ticker and filters/sorts without mutating source", () => {
  assert.deepEqual(filterSentinelAssets(assets, { category: "ALL", query: "mint-beta" }).map((asset) => asset.name), ["Beta"]);
  assert.equal(filterSentinelAssets(assets, { category: "WATCHLIST", query: " SAME " }).length, 1);
  assert.equal(filterSentinelAssets(assets, { category: "ALL", sort: "volume_24h_usd" })[0].name, "Beta");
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
