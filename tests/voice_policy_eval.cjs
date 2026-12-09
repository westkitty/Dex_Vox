"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {execFileSync} = require("node:child_process");
const {evaluate, stockBargeRules} = require("../cast_desk/voice_policy_eval.cjs");
const fixtures = require("./voice_policy_synthetic.json");

const stock = stockBargeRules();
assert.deepEqual(stock, {
  playing: .052, quiet: .018, gain: 3.6, decay: .97, noiseCap: .025, incoming: .03,
  initial: .004, consecutive: 5,
});
const live = fs.readFileSync(path.resolve(__dirname, "../cast_desk/live.js"), "utf8");
assert.throws(() => stockBargeRules(live.replace("s.loud = loud ? s.loud + 1 : 0;", "s.loud++;")), /changed/);
assert.throws(() => stockBargeRules(live.replace("if (playing && !phones.checked)", "if (playing)")), /changed/);

const report = evaluate(fixtures);
const end = Object.fromEntries(report.endpoints.map(row => [row.id, row]));
const stop = Object.fromEntries(report.interruptions.map(row => [row.id, row]));
assert.equal(report.source, "synthetic-policy-frames-only");
assert.equal(report.default_changed, false);
assert.equal(end["clean-english-question"].partial_hint.delay_ms, 400);
assert.equal(end["clean-english-question"].balanced.delay_ms, 560);
assert.equal(end["connective-then-680ms-pause"].balanced.result, "premature");
assert.equal(end["connective-then-680ms-pause"].adaptive.result, "premature");
assert.equal(end["connective-then-680ms-pause"].partial_hint.result, "ended");
assert.equal(end["misleading-period-before-480ms-pause"].partial_hint.result, "premature");
assert.equal(end["misleading-period-before-480ms-pause"].balanced.result, "ended");
assert.equal(end["speaker-actually-ended-on-a-connective"].partial_hint.delay_ms, 880);
for (const id of ["hint-arrives-after-balanced-deadline", "unsupported-language-partial",
  "no-partial-because-asr-is-not-streaming", "unstable-partial-is-ignored"])
  assert.deepEqual(end[id].partial_hint, end[id].balanced);
for (const key of ["balanced", "adaptive", "partial_hint"])
  assert.deepEqual(end["hard-turn-limit"][key], {result: "hard_cap", decision_ms: 14400, delay_ms: null});

for (const id of ["longer-cough", "paper-rattle"]) {
  assert.equal(stop[id].stock.trigger, "auto");
  assert.equal(stop[id].sustained.trigger, null);
}
assert.equal(stop["sustained-room-noise"].sustained.trigger, "auto");
assert.equal(stop["sustained-interruption"].stock.trigger_ms, 100);
assert.equal(stop["sustained-interruption"].sustained.trigger_ms, 160);
assert.equal(stop["short-intended-stop"].sustained.trigger, null);
assert.equal(stop["breathy-intended-interruption"].stock.trigger, null);
assert.equal(stop["breathy-intended-interruption"].sustained.trigger_ms, 180);
for (const id of ["speaker-mode-no-auto-interrupt", "interruption-during-thinking", "manual-override-is-unchanged"])
  assert.deepEqual(stop[id].stock, stop[id].sustained);

assert.deepEqual(report.interruption_summary, {
  stock: {false_trips: 3, missed_interrupts: 1, correct_delay_range_ms: [100, 100]},
  sustained: {false_trips: 1, missed_interrupts: 1, correct_delay_range_ms: [100, 180]},
});
assert.throws(() => evaluate({...fixtures, endpoint: [{id: "too-many-frames", segments: [{voice: true, frames: 1001}]}]}),
  /exceeds/);
const json = execFileSync(process.execPath, [path.resolve(__dirname, "../cast_desk/voice_policy_eval.cjs")], {encoding: "utf8"});
assert.deepEqual(JSON.parse(json), report);
assert.ok(!json.includes("Can you hear me?"), "CLI report must not echo fixture text");
console.log("PASS: exact current voice policy baselines, synthetic endpoint/barging tradeoffs, bounded inputs and redacted CLI report.");
