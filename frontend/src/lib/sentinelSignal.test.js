import test from "node:test";
import assert from "node:assert/strict";
import { recordedInvalidation,tradeReasonParagraphs } from "./sentinelSignal.js";

test("compact trade reasoning preserves decimal levels, entry restrictions and every conflicting risk",()=>{
  const candidate={idea:{invalid_condition:"Close below 59.5971."},thesis:{status:"developing",sections:[
    {title:"Market context",text:"The higher timeframe is bearish."},
    {title:"Why this trade?",text:"Price reclaimed 59.5 with a close at 59.7. A higher low formed at 60. The detector retained a bounce."},
    {title:"Entry reasoning",text:"Entry is 60.9. Confirmation is still required. No entry outside the zone is approved."},
    {title:"Stop-loss reasoning",text:"The stop is buffered below the swing at 60. It is 59.597143."},
    {title:"Target reasoning",text:"The target is overhead resistance at 64.5. Both targets share this objective."},
    {title:"Conflicting evidence and risks",items:["The setup opposes the broader trend.","Nearby resistance limits upside."]},
    {title:"Analyst conclusion",text:"This is a developing setup, not a confirmed opportunity."},
    {title:"Invalidation",text:"Close below 59.5971. A stop touch and a candle-close invalidation are different events."},
  ]}};
  const original=JSON.stringify(candidate),paragraphs=tradeReasonParagraphs(candidate),text=paragraphs.join(" ");
  assert.equal(paragraphs.length,3);
  for(const evidence of ["reclaimed 59.5 with a close at 59.7","Entry is 60.9","No entry outside the zone","overhead resistance at 64.5","opposes the broader trend","Nearby resistance","not a confirmed opportunity"]) assert.ok(text.includes(evidence),evidence);
  assert.match(recordedInvalidation(candidate),/stop touch and a candle-close/);
  assert.equal(JSON.stringify(candidate),original);
});
test("missing evidence never becomes invented trade reasoning",()=>{
  assert.deepEqual(tradeReasonParagraphs({idea:{}}),[]);
  assert.equal(recordedInvalidation({idea:{}}),"Invalidation conditions were not recorded.");
  assert.equal(recordedInvalidation({idea:{invalid_condition:"Cancel below support."}}),"Cancel below support.");
});
