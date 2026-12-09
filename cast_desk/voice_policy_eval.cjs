"use strict";
/* Offline comparison, not a Live Talk entry point. No audio devices or engines. */
const fs = require("node:fs");
const path = require("node:path");
const {createTurnTiming, turnTimingFrame, MAX_TURN_FRAMES} = require("./live.js");

const FRAME_MS = 20;
const COMPLETE_FRAMES = 20;
const PENDING_FRAMES = 44;
const HINT_TTL_FRAMES = 50;
const HEADPHONE_WINDOW = 10;
const HEADPHONE_MIN_VOICED = 8;
const HEADPHONE_CONFIRM_TRAILING = 3;
const NAME = /^[a-z\d-]{1,52}$/;
const HANGING_WORD = /\b(?:and|or|but|because|unless|until|with|after|before|if|when|while|that|than|of|to|from)\s*$/i;

function check(ok, message) {
  if (!ok) throw new Error(message);
}

function stockBargeRules(source = fs.readFileSync(path.join(__dirname, "live.js"), "utf8")) {
  // This branch is not exported by live.js. Read its current literals and
  // refuse unsupported structural changes rather than benchmark stale rules.
  const body = source.match(/function onSpeech\(s, frame\) \{([\s\S]+?)\n  function flush\(/)?.[1];
  check(body, "Cannot locate the stock microphone branch.");
  const loud = body.match(/const loud = rms > Math\.max\(playing \? (\.\d+) : (\.\d+), s\.floor \* (\d+(?:\.\d+)?)\);/);
  const floor = body.match(/if \(!loud\) s\.floor = s\.floor \* (\.\d+) \+ Math\.min\((\.\d+), rms\) \* (\.\d+);/);
  const initial = source.match(/\bfloor:(\.\d+),loud:0,turnTiming:null\b/);
  const gate = body.match(/if \(s\.loud < (\d+)\) return;/);
  const consecutive = body.includes("s.loud = loud ? s.loud + 1 : 0;");
  const speakers = body.includes("if (playing && !phones.checked) { s.loud = 0; s.pre = []; return; }");
  const phases = body.includes('if (playing || phase === "Thinking" || phase === "Transcribing") {');
  check(loud && floor && initial && gate && consecutive && speakers && phases,
    "Stock barge-in changed; update this benchmark before comparing it.");
  return {playing: Number(loud[1]), quiet: Number(loud[2]), gain: Number(loud[3]),
    decay: Number(floor[1]), noiseCap: Number(floor[2]), incoming: Number(floor[3]),
    initial: Number(initial[1]), consecutive: Number(gate[1])};
}

function hintThreshold(hint, quietFrames, balanced) {
  if (!hint || hint.language !== "en" || hint.stable !== true || quietFrames < hint.arrival ||
      quietFrames - hint.arrival >= HINT_TTL_FRAMES) return balanced;
  const words = hint.partial.trim();
  if (!words) return balanced;
  if (HANGING_WORD.test(words) || /(?:[,;:]|[—–-]|[.…]{2,})\s*$/.test(words)) return PENDING_FRAMES;
  if (/[A-Za-z].*[.!?]["'”’)\]]*$/.test(words)) return COMPLETE_FRAMES;
  return balanced;
}

function validateSegments(rows, endpoint) {
  check(Array.isArray(rows) && rows.length >= 1 && rows.length <= 20, "Invalid synthetic segments.");
  let frames = 0;
  for (const row of rows) {
    check(row && Number.isInteger(row.frames) && row.frames > 0, "Invalid synthetic frame count.");
    frames += row.frames;
    if (endpoint) {
      check(typeof row.voice === "boolean", "Invalid synthetic voice frame.");
      if (row.hint !== undefined) {
        const hint = row.hint;
        check(!row.voice && hint && typeof hint.partial === "string" && hint.partial.length <= 180 &&
              typeof hint.language === "string" && typeof hint.stable === "boolean" &&
              Number.isInteger(hint.arrival) && hint.arrival >= 1 && hint.arrival <= row.frames, "Invalid partial fixture.");
      }
    } else {
      check(Number.isFinite(row.rms) && row.rms >= 0 && row.rms <= 1, "Invalid microphone energy fixture.");
    }
  }
  check(frames <= 1000, "Synthetic trace exceeds 1000 frames.");
  return frames;
}

function endpoint(row, mode, onsetFrames) {
  validateSegments(row.segments, true);
  let capture = onsetFrames;
  let quiet = 0, hint = null, frame = 0, ended = null;
  const stock = createTurnTiming(mode === "hint" ? "560" : mode);
  const balanced = createTurnTiming().fixedFrames;
  for (const segment of row.segments) {
    for (let local = 1; local <= segment.frames; local++) {
      frame++; capture++;
      if (segment.voice) { quiet = 0; hint = null; }
      else {
        quiet++;
        if (segment.hint && local === segment.hint.arrival)
          hint = {...segment.hint, arrival: quiet};
      }
      const cap = capture >= MAX_TURN_FRAMES;
      const due = mode === "hint"
        ? cap || quiet >= hintThreshold(hint, quiet, balanced)
        : turnTimingFrame(stock, segment.voice, capture);
      if (due) {
        ended = {frame, cap};
        break;
      }
    }
    if (ended) break;
  }
  let position = 0, lastVoice = 0;
  for (const segment of row.segments) {
    position += segment.frames;
    if (segment.voice) lastVoice = position;
  }
  if (!ended) return {result: "miss", delay_ms: null, decision_ms: null};
  const outcome = ended.cap ? "hard_cap" : ended.frame < lastVoice ? "premature" : "ended";
  return {result: outcome, decision_ms: ended.frame * FRAME_MS,
    delay_ms: outcome === "ended" ? (ended.frame - lastVoice) * FRAME_MS : null};
}

function barge(row, mode, stock) {
  const total = validateSegments(row.segments, false);
  check(typeof row.headphones === "boolean" && ["speaking", "thinking", "transcribing"].includes(row.phase) &&
        (row.manual === undefined || Number.isInteger(row.manual) && row.manual > 0 && row.manual <= total),
        "Invalid interruption fixture.");
  const playing = row.phase === "speaking";
  let run = 0, frame = 0, floor = stock.initial;
  let last = [];
  for (const segment of row.segments) {
    for (let local = 1; local <= segment.frames; local++) {
      frame++;
      if (row.manual === frame) return {trigger_ms: frame * FRAME_MS, trigger: "manual"};
      if (playing && !row.headphones) continue;
      const loud = segment.rms > Math.max(playing ? stock.playing : stock.quiet, floor * stock.gain);
      run = loud ? run + 1 : 0;
      if (!loud) floor = floor * stock.decay + Math.min(stock.noiseCap, segment.rms) * stock.incoming;
      last.push(loud);
      if (last.length > HEADPHONE_WINDOW) last.shift();
      const trip = mode === "sustained" && playing
        ? run >= HEADPHONE_CONFIRM_TRAILING && last.filter(Boolean).length >= HEADPHONE_MIN_VOICED
        : run >= stock.consecutive;
      if (trip) return {trigger_ms: frame * FRAME_MS, trigger: "auto"};
    }
  }
  return {trigger_ms: null, trigger: null};
}

function evaluate(fixtures, stock = stockBargeRules()) {
  check(fixtures?.schema === 1 && Array.isArray(fixtures.endpoint) && Array.isArray(fixtures.barge) &&
        fixtures.endpoint.length > 0 && fixtures.barge.length > 0 &&
        fixtures.endpoint.length + fixtures.barge.length <= 40, "Invalid synthetic matrix.");
  const keys = new Set();
  for (const row of [...fixtures.endpoint, ...fixtures.barge]) {
    check(row && typeof row.id === "string" && NAME.test(row.id) && !keys.has(row.id), "Invalid or repeated fixture ID.");
    keys.add(row.id);
  }
  const endpoints = fixtures.endpoint.map(row => ({id: row.id, balanced: endpoint(row, "560", stock.consecutive),
    adaptive: endpoint(row, "adaptive", stock.consecutive), partial_hint: endpoint(row, "hint", stock.consecutive)}));
  const interruptions = fixtures.barge.map(row => {
    check(["wanted", "unwanted", "manual", "speaker-blocked"].includes(row.expect), "Invalid fixture label.");
    return {id: row.id, expect: row.expect, stock: barge(row, "stock", stock), sustained: barge(row, "sustained", stock)};
  });
  const endpoint_summary = Object.fromEntries(["balanced", "adaptive", "partial_hint"].map(key => {
    const outcomes = endpoints.map(row => row[key]);
    const delays = outcomes.map(row => row.delay_ms).filter(n => n !== null);
    return [key, {premature: outcomes.filter(row => row.result === "premature").length,
      missed: outcomes.filter(row => row.result === "miss").length,
      hard_caps: outcomes.filter(row => row.result === "hard_cap").length,
      correct_delay_range_ms: delays.length ? [Math.min(...delays), Math.max(...delays)] : null}];
  }));
  const interruption_summary = Object.fromEntries(["stock", "sustained"].map(key => {
    const wanted = interruptions.filter(row => row.expect === "wanted");
    const delays = wanted.map(row => row[key].trigger_ms).filter(n => n !== null);
    return [key, {false_trips: interruptions.filter(row => row.expect === "unwanted" && row[key].trigger).length,
      missed_interrupts: wanted.filter(row => !row[key].trigger).length,
      correct_delay_range_ms: delays.length ? [Math.min(...delays), Math.max(...delays)] : null}];
  }));
  return {schema: 1, source: "synthetic-policy-frames-only", default_changed: false,
    endpoint_summary, interruption_summary, endpoints, interruptions};
}

if (require.main === module) {
  try {
    const fixtures = require("../tests/voice_policy_synthetic.json");
    process.stdout.write(JSON.stringify(evaluate(fixtures), null, 2) + "\n");
  } catch (error) {
    process.stderr.write(error.message + "\n");
    process.exitCode = 1;
  }
}
module.exports = {evaluate, stockBargeRules};
