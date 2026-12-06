import test from "node:test";
import assert from "node:assert/strict";
import { qualificationNarrative } from "./qualificationNarrative.js";

function asset() {
  return {symbol:"PUMP",state:"WATCHLIST",qualified:false,stale:false,updated_at:"2026-12-03T12:00:00Z",
    qualification_explanation:{qualified:false,stale:false,updated_at:"2026-12-03T12:00:00Z",blockers:[],checks:[
      {title:"Available liquidity",status:"passed",observed:522409,required:500000},
      {title:"24-hour trading volume",status:"passed",observed:10354477,required:200000},
      {title:"Market capitalization",status:"passed",observed:41187781,required:5000000},
      {title:"Pool history",status:"passed",observed:113,required:90},
      {title:"Recent buying and selling",status:"passed",observed:112000},
      {title:"Consistency over time",status:"passed"},
      {title:"Chart history",status:"pending",observed:{"1h":260,"4h":260,"1d":95},required:{"1h":260,"4h":260,"1d":220}},
    ]}};
}
test("three paragraphs retain actual values, thresholds and the outstanding chart requirement",()=>{
  const value=asset(),paragraphs=qualificationNarrative(value);
  assert.equal(paragraphs.length,3);
  assert.match(paragraphs[0],/\$522K against a \$500K minimum/);
  assert.match(paragraphs[0],/\$10\.35M against a \$200K minimum/);
  assert.match(paragraphs[0],/113 days old against a 90-day minimum/);
  assert.match(paragraphs[1],/daily chart has 95 of 220/);
  assert.doesNotMatch(paragraphs[1],/1-hour chart has/);
  assert.match(paragraphs[2],/not a trading signal/);
  value.qualification_explanation.checks[6].required["1d"]=300;
  assert.match(qualificationNarrative(value)[1],/95 of 300/);
});
test("stale measurements are explicitly historical and do not confirm previous passes",()=>{
  const value=asset();value.stale=true;value.qualification_explanation.stale=true;
  const text=qualificationNarrative(value).join(" ");
  assert.match(text,/last recorded/);
  assert.match(text,/cannot be treated as current/);
  assert.doesNotMatch(text,/Separate observations confirm/);
});
test("blocking risks remain visible while optional missing security data is not an admission blocker",()=>{
  const value=asset();value.qualification_explanation.blockers=["Pool liquidity fell sharply; scanning is suspended."];
  value.qualification_explanation.checks.push({title:"Trading restrictions",status:"unavailable",required_for_qualification:false});
  const paragraphs=qualificationNarrative(value);
  assert.match(paragraphs[1],/liquidity fell sharply/);
  assert.match(paragraphs[2],/optional trading-restriction/);
  assert.doesNotMatch(paragraphs[1],/trading-restriction/);
});
test("superseded evidence and unknown metrics never become invented current measurements",()=>{
  const value=asset();value.qualification_explanation.updated_at="2026-12-02";
  const text=qualificationNarrative(value).join(" ");
  assert.match(text,/could not be refreshed/);
  assert.doesNotMatch(text,/\$522K|95 of 220/);
  value.qualification_explanation.updated_at=value.updated_at;
  value.qualification_explanation.checks[0].observed=null;
  assert.match(qualificationNarrative(value)[0],/liquidity is unavailable/);
});
test("synthetic qualification remains unmistakably labeled",()=>{
  const text=qualificationNarrative({...asset(),demo:true}).join(" ");
  assert.match(text,/synthetic/);
  assert.match(text,/must not be treated as a live/);
});
test("qualified layout preview includes metrics while remaining explicitly fictional",()=>{
  const value=asset();
  Object.assign(value,{demo:true,demo_scenario:"qualified",state:"ESTABLISHED",qualified:true});
  value.qualification_explanation.qualified=true;
  value.qualification_explanation.checks.forEach(check=>{check.status="passed";});
  const paragraphs=qualificationNarrative(value),text=paragraphs.join(" ");
  assert.equal(paragraphs.length,3);
  assert.match(text,/Fictional demo data/);
  assert.match(text,/\$522K/);
  assert.match(text,/In this preview, PUMP is shown as qualified/);
  assert.match(text,/not a live qualification or trading signal/);
  assert.doesNotMatch(text,/Sentinel currently classifies/);
});
