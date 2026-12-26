import test from 'node:test';
import assert from 'node:assert/strict';
import { setImmediate as tick } from 'node:timers/promises';
import { runVisionQueue } from '../src/vision-queue.js';
import { scanVision } from '../src/scan-vision.js';
import { mkdtemp, writeFile, rm } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { tmpdir } from 'node:os';
import path from 'node:path';

test('in-flight captions require exact bytes and identical prompt, and share a runner', async t => {
  const dir = await mkdtemp(path.join(tmpdir(), 'sio-pipeline-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const file = path.join(dir, 'test.jpg');
  const bytes = Buffer.from([255,216,1,255,217]);
  await writeFile(file, bytes);
  let calls = 0;
  const done = Promise.withResolvers();
  const model = { caption: async () => { calls++; done.resolve(); return 'observation'; } };
  const early = scanVision({ slots: 3, start: async () => model, promptFor: () => 'standard' });
  for (let i = 0; i < 3; i++) early.offer({ path: file }, true, 0.2);
  try {
    await Promise.race([done.promise, new Promise((_, reject) => setTimeout(reject, 2000).unref())]);
  } finally {
    await early.finish();
  }
  const hash = createHash('sha256').update(bytes).digest('hex');
  assert.equal(calls, 1);
  assert.equal(early.lookup(hash, 'ending'), undefined);
  assert.equal(early.lookup('other', 'standard'), undefined);
  assert.equal(early.lookup(hash, 'standard'), 'observation');
  assert.equal(early.takeRunner(3), model);
  assert.equal(early.takeRunner(3), undefined);
});

test('three-slot memory failure retries on two slots in presentation order', async () => {
  const starts = [], output = [];
  await runVisionQueue([0,1,2,3], 3, async width => {
    starts.push(width);
    if (width === 3) throw new Error('GPU full');
    return { close() {} };
  }, async (frame, getRunner) => { await getRunner(); return frame; }, value => output.push(value));
  assert.deepEqual(starts, [3,2]);
  assert.deepEqual(output, [0,1,2,3]);
});

test('two overlapping requests preserve all 1036 timestamps in order', async () => {
  const frames = Array.from({ length: 1036 }, (_, i) => i);
  let busy = 0, peak = 0, opens = 0, closes = 0;
  const output = [];
  await runVisionQueue(frames, 2, async () => {
    opens++;
    return { close() { closes++; } };
  }, async (frame, getRunner) => {
    await getRunner();
    peak = Math.max(peak, ++busy);
    if (frame % 2 === 0) await tick();
    busy--;
    return frame;
  }, value => output.push(value));
  assert.deepEqual(output, frames);
  assert.deepEqual([peak, opens, closes], [2, 1, 1]);
});

test('retry only failed frame and keep completed neighbor after GPU error', async () => {
  const calls = [], output = [];
  await runVisionQueue([0, 1, 2, 3], 2, async width => ({ width, close() {} }),
    async (frame, getRunner) => {
      const { width } = await getRunner();
      calls.push([frame, width]);
      if (frame === 1 && width === 2) {
        await tick();
        throw new Error('GPU full');
      }
      return frame;
    }, value => output.push(value));
  // Frame 3 now finishes in the spare slot before frame 1's delayed error.
  assert.deepEqual(calls, [[0,2],[1,2],[2,2],[3,2],[1,1]]);
  assert.deepEqual(output, [0,1,2,3]);
});

test('failed startup falls back once to a shared serial runner', async () => {
  const starts = [], output = [];
  await runVisionQueue([0,1,2], 2, async width => {
    starts.push(width);
    if (width === 2) throw new Error('unsupported');
    return { close() {} };
  }, async (frame, getRunner) => { await getRunner(); return frame; }, value => output.push(value));
  assert.deepEqual(starts, [2,1]);
  assert.deepEqual(output, [0,1,2]);
});

test('checkpoint blocks new work and its errors propagate without restarting', async () => {
  const calls = [];
  await assert.rejects(runVisionQueue([0,1,2], 2, async () => assert.fail(),
    async frame => { calls.push(frame); return frame; }, async () => {
      await tick();
      assert.deepEqual(calls, [0,1]);
      throw new Error('checkpoint failed');
    }), /checkpoint failed/);
  assert.deepEqual(calls, [0,1]);
});
test('refills the second slot while the first caption is delayed', async () => {
  const output = [], started = [];
  const first = Promise.withResolvers();
  const job = runVisionQueue([0,1,2,3,4], 2, async () => assert.fail(),
    async frame => {
      started.push(frame);
      if (frame === 0) await first.promise;
      return frame;
    }, frame => output.push(frame));
  await tick();
  try {
    assert.deepEqual(started, [0,1,2,3]);
    assert.deepEqual(output, []);
  } finally {
    first.resolve();
    await job;
  }
  assert.deepEqual(output, [0,1,2,3,4]);
});
