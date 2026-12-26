import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import ffmpeg from 'ffmpeg-static';
import { extractCandidates, mergeDuplicateDescriptions, removeNearDuplicateCandidates } from '../src/video-reader.js';
import { notesForPrompt } from '../src/summary-notes.js';

test('merge repeated captions while preserving returns, actions and changed text', () => {
  const note = (time, visualDescription, visibleText = '') => ({ time, visualDescription, visibleText });
  const notes = mergeDuplicateDescriptions([
    note('00:00', 'A dancer sits.'),
    note('00:01', 'A dancer stands.'),
    { ...note('00:02', 'The dancer sits!'), repeatedAt: ['00:03'] },
    note('00:04', 'A dancer sits.', '+1'),
    note('00:05', 'A dancer sits.', '-1'),
  ]);
  assert.equal(notes.length, 4);
  assert.deepEqual(notes[0].sameDescriptionAt, ['00:02', '00:03']);
  const prompt = notesForPrompt({ videoPath: 'test.mp4', notes });
  assert.match(prompt, /Same caption at 00:02, 00:03/);
  assert.match(prompt, /dancer stands/);
});

test('long static shot, brief cut, return and true end are covered without extra captions', async t => {
  const dir = await mkdtemp(path.join(tmpdir(), 'sio-coverage-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const video = path.join(dir, 'test.mp4');
  execFileSync(ffmpeg, ['-loglevel', 'error', '-f', 'lavfi', '-i',
    "color=black:s=320x180:r=10:d=15,drawbox=color=white:t=fill:enable='eq(n,72)'",
    '-c:v', 'libx264', '-crf', '0', video]);
  const result = await extractCandidates(video, { outputRoot: dir, maxVisualFrames: 3 });
  assert.equal(result.candidates.at(-1).time, '00:00:14.900');
  assert.ok(result.maxObservedGapSeconds <= 5.1);
  const unique = await removeNearDuplicateCandidates(result.candidates, result.framesDir);
  assert.equal(unique.length, 2);
  assert.equal(unique[1].time, '00:00:07.200');
  assert.ok(unique[0].repeatedAt.includes('00:00:14.900'));
  assert.match(notesForPrompt({ videoPath: video, notes: unique }), /Similar image at .*14\.900/);
});

test('streaming FFmpeg candidates leaves the final selection and last frame unchanged', async t => {
  const dir = await mkdtemp(path.join(tmpdir(), 'sio-stream-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const video = path.join(dir, 'test.mp4');
  execFileSync(ffmpeg, ['-loglevel', 'error', '-f', 'lavfi', '-i',
    "color=black:s=320x180:r=2:d=65,drawbox=color=white:t=fill:enable='eq(n,72)'",
    '-c:v', 'libx264', '-crf', '0', video]);
  const offered = [];
  const reference = await extractCandidates(video, { outputRoot: dir });
  const result = await extractCandidates(video, { outputRoot: dir,
    earlyVision: { offer: item => offered.push(item.time) } });
  const times = reference.candidates.map(f => f.time);
  assert.deepEqual(result.candidates.map(f => f.time), times);
  assert.ok(offered.length > 5);
  assert.deepEqual(offered, times.slice(0, offered.length));
  assert.ok(offered.includes('00:00:36.000'));
});
