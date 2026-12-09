"use strict";
const assert=require("node:assert/strict");
const {parseContract,review}=require("../cast_desk/canon-review.js");
const cases=require("./fixtures/canon_contract_conformance.json");
for(const {name,contract,draft,checked,findings,error} of cases){
  if(error)assert.throws(()=>review(contract,draft),new Error(error),name);
  else assert.deepEqual(review(contract,draft),{version:1,rules_total:contract.rules.length,rules_checked:checked,
    findings,verdict:findings.length?"human_review_needed":"no_literal_flags",semantic_verdict:"not_assessed"},name);
}
assert.throws(()=>parseContract('{"version":1,"version":1,"rules":[]}'),/Duplicate/);
assert.throws(()=>parseContract('{"version":1,"rules":[{"kind":"require","ki\\u006ed":"avoid","phrases":["a"]}]}'),/Duplicate/);
assert.throws(()=>parseContract('{"version":1.0,"rules":[]}'),/version 1/);
assert.throws(()=>parseContract('{"version":1e0,"rules":[]}'),/version 1/);
assert.throws(()=>parseContract(" ".repeat(65537)),/64 KiB/);
assert.throws(()=>review(cases[0].contract,"a".repeat(16385)),/16,384/);
assert.throws(()=>review(cases[0].contract,"😀".repeat(16385)),/16,384/);
assert.equal(review(cases[0].contract,"😀".repeat(16384)).rules_checked,2);
console.log("PASS: browser/CLI shared canon fixtures and strict JSON contract limits.");
