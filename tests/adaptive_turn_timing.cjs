"use strict";
const assert=require("node:assert/strict");
const {createTurnTiming,turnTimingFrame,MAX_TURN_FRAMES}=require("../cast_desk/live.js");

function trace(mode,segments){
  const timing=createTurnTiming(mode);
  let total=5; // Capture starts after five voiced onset frames.
  for(const [voice,n] of segments){
    for(let i=1;i<=n;i++)if(turnTimingFrame(timing,voice,++total))return {total,quiet:timing.quiet};
  }
  return null;
}
for(const [mode,frames] of [["300",15],["560",28],["1000",50],[undefined,28],["invalid",28]]){
  assert.equal(trace(mode,[[true,12],[false,100]]).quiet,frames);
}
assert.equal(trace("adaptive",[[true,12],[false,100]]).quiet,32);
// A 600 ms mid-turn pause ends Balanced, but not Adaptive; three voiced
// frames after that pause establish a wait of 600 + 160 ms.
const hesitation=[[true,12],[false,30],[true,12],[false,100]];
assert.equal(trace("560",hesitation).total,45);
assert.equal(trace("adaptive",hesitation).total,97);
assert.equal(trace("adaptive",hesitation).quiet,38);
// A brief signal is not enough to establish a longer pause setting.
assert.equal(trace("adaptive",[[true,12],[false,31],[true,1],[false,100]]).quiet,32);
// Several real resumed pauses can extend the wait, but never above 1 second.
assert.equal(trace("adaptive",[[false,31],[true,3],[false,38],[true,3],[false,45],[true,3],[false,100]]).quiet,50);
for(const mode of ["560","adaptive"]){
  assert.equal(trace(mode,[[true,2000]]).total,MAX_TURN_FRAMES);
}
console.log("PASS: fixed modes unchanged; opt-in adaptive hesitations, noise rejection, reset, upper bound and hard turn cap.");
