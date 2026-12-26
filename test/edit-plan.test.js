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
});
