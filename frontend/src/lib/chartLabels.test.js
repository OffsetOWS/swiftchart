import assert from "node:assert/strict";
import test from "node:test";
import { visibleChartLabels } from "./chartLabels.js";

test("nearby current-price and target tags yield to the higher-priority entry and stop", () => {
  const labels=[{id:"entry",coordinate:100,priority:4},{id:"current",coordinate:104,priority:0},
    {id:"stop",coordinate:150,priority:3},{id:"target1",coordinate:50,priority:2},{id:"target2",coordinate:42,priority:1}];
  assert.deepEqual([...visibleChartLabels(labels,14)],["entry","stop","target1"]);
  assert.equal(labels.length,5);
});
test("labels at the minimum separation remain visible, while unpositioned labels are omitted", () => {
  assert.deepEqual([...visibleChartLabels([{id:"a",coordinate:10,priority:2},{id:"b",coordinate:24,priority:1},
    {id:"c",coordinate:null,priority:5}],14)],["a","b"]);
});
