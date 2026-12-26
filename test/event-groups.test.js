import { test } from 'node:test';
import assert from 'node:assert/strict';
import { groupEvents } from '../src/event-groups.js';
import { filterText } from '../src/group-text.js';
import { notesForPrompt } from '../src/summary-notes.js';

function series(count, step = 1) {
  return Array.from({ length: count }, (_, i) => ({
    time: new Date(i*step*1000).toISOString().slice(11,23),
    thumbnail: Buffer.alloc(64*36*3, 40+i%3),
    repeatedAt: [],
    index: i,
  }));
}

test('protect a one-frame insert, small foreground event and repeated image', () => {
  const frames = series(120);
  frames[20].thumbnail.fill(248);
  for (let y=6; y<10; y++) {
    frames[32].thumbnail.fill(242, 3*(y*64+8), 3*(y*64+12));
  }
  frames[34].repeatedAt.push('00:02:02.000');
  const chosen = groupEvents(frames, 6);
  assert.ok(chosen.length < frames.length / 2);
  for (const i of [0,20,32,34,119]) assert.ok(chosen.some(f => f.index === i), String(i));
  assert.equal(chosen.find(f => f.index === 32).reason, 'brief_local_change');
  for (let i=1; i<chosen.length; i++) {
    assert.ok(chosen[i].index > chosen[i-1].index);
    assert.ok(chosen[i].index - chosen[i-1].index <= 6);
  }
});

test('protect a sustained abrupt scene change and respect the grouping override', () => {
  const frames = series(140);
  for (const frame of frames.slice(22)) frame.thumbnail.fill(230);
  const chosen = groupEvents(frames, 6);
  assert.equal(chosen.find(f => f.index === 22).reason, 'strong_transition');
  assert.equal(groupEvents(frames, 6, false), frames);
});

test('keep both a washed out transition and a neighboring sharp image', () => {
  const frames = series(200, 0.4);
  frames[31].thumbnail.fill(245);
  const buffer = frames[30].thumbnail;
  for (let k=0; k<buffer.length; k+=6) buffer.fill(10,k,k+3);
  const chosen = groupEvents(frames,6);
  assert.equal(chosen.find(f => f.index === 30)?.reason, 'clear_neighbor');
  assert.ok(chosen.find(f => f.index === 31));
});

test('keep reliable text from a skipped frame separate from visual evidence', () => {
  const observations = filterText([
    { index: 1, time: '00:00:01', text: 'CLOSE THE DOOR', confidence: 93 },
    { index: 2, time: '00:00:02', text: 'close the door!', confidence: 82 },
    { index: 3, time: '00:00:03', text: 'noise', confidence: 14 },
    { index: 4, time: '00:00:04', text: 'OPEN THE DOOR', confidence: 85 },
  ]);
  assert.equal(observations.length, 2);
  assert.equal(observations[0].alsoAt, '00:00:02');
  const prompt = notesForPrompt({videoPath:'test.mp4', groupedOutFrameCount:4, groupedText:{observations}});
  assert.match(prompt,/ON-SCREEN TEXT ONLY/);
  assert.match(prompt,/00:00:01 CLOSE THE DOOR/);
  assert.doesNotMatch(prompt,/noise/);
});

test('short and sparse inputs stay unchanged, including the 85-frame dance test density', () => {
  for (const frames of [[], series(2), series(90,0.1),series(85,4.8)]) {
    assert.equal(groupEvents(frames, 6), frames);
  }
});

test('auto groups a busy stretch even when most of the file is sparse', () => {
  const frames = series(600).filter(f => f.index%6 === 0 || (f.index>=240 && f.index<=270));
  const chosen = groupEvents(frames,6);
  assert.ok(chosen.length < frames.length - 10);
  for (const frame of frames.filter(f => f.index<240 || f.index>270)) {
    assert.ok(chosen.some(f => f.index === frame.index));
  }
});

test('auto restores a short two-frame insert and isolated opening detail', () => {
  const frames = series(62,2);
  frames[37].thumbnail.fill(88);
  frames[38].thumbnail.fill(89);
  const chosen = groupEvents(frames,6);
  assert.ok(chosen.some(f => f.index === 37 || f.index === 38));
  assert.ok(chosen.some(f => f.index === 19));
  assert.ok(chosen.length < frames.length);
});

test('preserves the chronological order and both sides of a gap with no source samples', () => {
  const frames = series(150).filter(f => f.index < 20 || f.index > 45);
  const chosen = groupEvents(frames, 6);
  assert.ok(chosen.some(f => f.index === 19));
  assert.ok(chosen.some(f => f.index === 46));
});
