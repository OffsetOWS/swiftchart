import assert from "node:assert/strict";
import test from "node:test";
import { sentinelChartModel } from "./sentinelChart.js";

const idea = { direction:"Long", strategy_decision:"TRADE", entry_status:"READY", entry_zone:[71.8,72.2], stop_loss:70, take_profit_1:78, take_profit_2:82 };
function asset(opportunity = idea) {
  return { state:"ESTABLISHED", qualified:true, stale:false,
    candles:{ "4h":[{ timestamp:"2026-12-01T00:00:00Z", open:71, high:73, low:70, close:72 }] },
    analysis:[{ timeframe:"4h", opportunities:[opportunity] }] };
}
test("confirmed setup overlays use the engine's exact entry, stop and targets", () => {
  const model = sentinelChartModel(asset(), "4h");
  assert.equal(model.signal.entryLow,71.8);
  assert.equal(model.signal.entryHigh,72.2);
  assert.equal(model.signal.stop,70);
  assert.equal(model.signal.target1,78);
  assert.equal(model.signal.target2,82);
  assert.equal(model.signal.timeframe,"4H");
  assert.equal(model.precision,2);
});
test("watchlist, stale, unready, short and wrong-timeframe ideas never draw signals", () => {
  for (const current of [{...asset(),state:"WATCHLIST",qualified:false}, {...asset(),stale:true},
    asset({...idea,entry_status:"WAIT_FOR_RETEST"}), asset({...idea,direction:"Short"}), asset({...idea,strategy_decision:"SHADOW"})]) {
    assert.equal(sentinelChartModel(current,"4h").signal,null);
  }
  assert.equal(sentinelChartModel(asset(),"1h").signal,null);
});
test("incomplete, nonnumeric and inconsistent levels cannot become chart signals", () => {
  for (const changed of [{stop_loss:null},{entry_zone:[72.2,71.8]},{entry_zone:[null,72.2]},
    {entry_zone:[true,72.2]},{stop_loss:75},{take_profit_1:71},{take_profit_2:77},{take_profit_1:Infinity}]) {
    assert.equal(sentinelChartModel(asset({...idea,...changed}),"4h").signal,null);
  }
  assert.equal(sentinelChartModel({...asset(),candles:{}},"4h").signal,null);
});
test("small token charts retain meaningful price precision", () => {
  const current = {...asset(),qualified:false,candles:{"4h":[{close:0.0000000123}]}};
  const model=sentinelChartModel(current,"4h");
  assert.equal(model.signal,null);
  assert.ok(model.precision>=10);
  assert.notEqual((0.0000000123).toFixed(model.precision), (0).toFixed(model.precision));
});
