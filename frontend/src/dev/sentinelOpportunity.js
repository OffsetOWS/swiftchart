// Explicit design fixture, loaded only by the development opportunity preview.
// No discovery, qualification or trading results are represented as live data.
function sampleCandles(timeframe) {
  const step = timeframe === "1h" ? 3600 : 14400;
  const end = Math.floor(Date.now() / 1000 / step) * step;
  return Array.from({ length: 100 }, (_, index) => {
    const progress = index / 99;
    const close = 62 + progress * 10.1 + Math.sin(index * 0.28) * Math.sin(progress * Math.PI) * 1.4;
    const open = close - Math.sin(index * 0.7) * 0.45;
    return {
      timestamp: new Date((end - (100 - index) * step) * 1000).toISOString(),
      open, high: Math.max(open, close) + 0.35, low: Math.min(open, close) - 0.35,
      close, volume: 10000 + (index % 9) * 1300,
    };
  });
}

export function createOpportunityPreview() {
  const setup = {
    direction: "Long", strategy_decision: "TRADE", entry_status: "READY",
    entry_zone: [71.8, 72.2], stop_loss: 70, take_profit_1: 78,
    take_profit_2: 82, risk_reward_ratio: 3,
    reason: "Illustrative pullback into support with bullish higher-timeframe alignment.",
    invalid_condition: "A 4H close below $70 invalidates this sample setup.",
  };
  const asset = {
    mint: "demo-solana-opportunity", pool_address: "demo-pool",
    symbol: "SOL", name: "Solana · sample asset", network: "solana", market_type: "spot",
    state: "ESTABLISHED", qualified: true, stale: false,
    updated_at: new Date().toISOString(), price_usd: 72.1, price_change_24h: 2.84,
    liquidity_usd: 4200000, volume_24h_usd: 8600000, transactions_24h: 8400,
    market_cap_usd: 12500000000, fdv_usd: 15000000000, pool_age_days: 365,
    qualification_reasons: ["Example of the qualified state for layout review."],
    candles: { "1h": sampleCandles("1h"), "4h": sampleCandles("4h") },
    analysis: ["1h", "4h"].map((timeframe) => ({
      timeframe, direction: "HTF_BULLISH", market_regime: "TRENDING_UP",
      opportunities: [{ ...setup, timeframe }],
    })),
  };
  return { assets: [asset], refreshing: false, error: null, updated_at: asset.updated_at };
}
