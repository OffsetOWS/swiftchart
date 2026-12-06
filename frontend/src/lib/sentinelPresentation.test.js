import assert from "node:assert/strict";
import test from "node:test";
import { compactValue, qualificationIntro, qualificationRow, riskReward, setupPrice, setupRange, trendLabel } from "./sentinelPresentation.js";

test("compact rows abbreviate values and preserve the server's actual thresholds", () => {
  const asset={volume_24h_usd:10354477,liquidity_usd:522409,market_cap_usd:41187781,pool_age_days:113.8};
  assert.equal(qualificationRow(asset,{title:"24-hour trading volume",status:"passed",text:"The requirement is at least $200,000."}).summary,"$10.35M · min $200K");
  assert.equal(qualificationRow(asset,{title:"Available liquidity",status:"passed",text:"At least $500,000."}).summary,"$522K · min $500K");
  assert.equal(qualificationRow(asset,{title:"Market capitalization",status:"passed",text:"At least $5,000,000."}).summary,"$41.2M · min $5M");
  assert.equal(qualificationRow(asset,{title:"Pool history",status:"passed",text:"At least 90 days."}).summary,"113d · min 90d");
  assert.equal(qualificationRow(asset,{title:"24-hour trading volume",status:"passed",text:"At least $3,000,000."}).summary,"$10.35M · min $3M");
  assert.equal(qualificationRow(asset,{title:"Available liquidity",status:"passed",text:"No supplied threshold."}).summary,"$522K");
});
test("sample copy, missing values and chart history remain explicit", () => {
  assert.equal(qualificationRow({volume_24h_usd:8600000},{title:"24-hour trading volume",status:"sample",text:"Above the $200 thousand minimum."}).summary,"$8.6M · min $200K");
  assert.equal(compactValue(null,true),"—");
  assert.equal(compactValue(false,true),"—");
  assert.equal(qualificationRow({candles:{"1h":[{}],"1d":[{},{}]}},{title:"Chart history",status:"pending",text:""}).summary,"1H 1 · 4H 0 · 1D 2");
  assert.equal(qualificationRow({},{title:"Chart history",status:"pending",text:"Hourly: 260 of 300 completed candles. Four-hour: 260 of 280 completed candles. Daily: 95 of 250 completed candles."}).summary,"1H 260/300 · 4H 260/280 · 1D 95/250");
  assert.equal(qualificationIntro({state:"WATCHLIST",qualified:false}),"Meets core market requirements. Qualification pending.");
});
test("setup prices use concise dollar ranges without losing fractional precision", () => {
  assert.equal(setupRange([71.8,72.2]),"$71.80–72.20");
  assert.equal(setupPrice(70),"$70.00");
  assert.equal(setupRange([1.2344,1.2346]),"$1.2344–1.2346");
  assert.equal(setupRange([null,72.2]),"—");
  assert.equal(riskReward(3),"3.0R");
  assert.equal(riskReward(null),"—");
  assert.equal(trendLabel({market_regime:"TRENDING_UP",direction:"HTF_BULLISH"}),"Uptrend · Bullish");
});
