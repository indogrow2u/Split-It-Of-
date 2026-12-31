import test from 'node:test';
import assert from 'node:assert/strict';
import { parsePlan, planPrompt } from '../src/edit-plan.js';

test('custom revisions and playback order survive planning', () => {
  const plan = { clips: [{start: 4, end: 5, reason: 'Hook'}, {start:0,end:3,reason:'Opening'}], limitations:'' };
  assert.deepEqual(parsePlan(JSON.stringify(plan), 5),plan);
  const prompt = planPrompt('shorten this', plan);
  assert.match(prompt,/shorten this/);
  assert.match(prompt,/Hook/);
});

test('malformed, overlapping, invalid or unsupported edits fail closed', () => {
  const good = {start:0,end:3,reason:'Intro'};
  for (const clips of [[],[good,good],[{...good,end:7}],[{...good,start:-1}],[{...good,end:0}],[{...good,command:'execute'}]]) {
    assert.throws(()=>parsePlan(JSON.stringify({clips,limitations:''}),5));
  }
  assert.throws(()=>parsePlan('plain prose', 5));
  assert.throws(()=>parsePlan(JSON.stringify({clips:[good],format:'square',limitations:''}),5));
  assert.throws(()=>parsePlan(JSON.stringify({clips:[good],audioMode:'invalid',limitations:''}),5));
  assert.throws(()=>parsePlan(JSON.stringify({clips:[good],audioStart:10,limitations:''}),5));
});

test('accepts reel options and JSON wrapped in prose or fences', () => {
  const raw = 'Here is the plan:\n```json\n{"clips":[{"start":0.5,"end":3.5,"reason":"Hook"}],"format":"vertical_9_16","audioMode":"continuous_source","audioStart":0,"transition":"cross_dissolve","transitionFrames":8,"limitations":""}\n```';
  const parsed = parsePlan(raw, 10);
  assert.equal(parsed.format, 'vertical_9_16');
  assert.equal(parsed.audioMode, 'continuous_source');
  assert.equal(parsed.audioStart, 0);
  assert.equal(parsed.transitionFrames, 8);
});
