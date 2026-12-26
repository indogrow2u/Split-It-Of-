import { readFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { setTimeout as wait } from 'node:timers/promises';

// Speculate only during this scan. The final selector remains authoritative.
// Never match a speculative caption by filename or timestamp alone.
export function scanVision({ slots, start, promptFor, onProgress }) {
  const captions = new Map(), pending = new Set();
  const sparse = [], dense = [];
  let running, runner, stopped = false, failed = false, progressError;
  let lastReport = -Infinity, gate = Promise.resolve(), tasks = [];
  const stats = { requests: 0, matched: 0, seconds: 0, failed: false };
  let began;
  function report() {
    if (onProgress && performance.now() - lastReport > 1200) {
      lastReport = performance.now();
      gate = gate.then(() => onProgress({
        phase: 'scanning_video', percent: Math.min(24, 3 + Math.floor(21 * fraction)),
        message: `Scanning video and analyzing frames together. ${captions.size} preliminary captions ready.`,
      })).catch(err => { progressError = err; stopped = true; });
    }
    return gate;
  }
  let fraction = 0;
  async function work() {
    while (!stopped) {
      await report();
      if (stopped) return;
      const item = sparse.shift() ?? dense.shift();
      if (!item) { await wait(60); continue; }
      const bytes = await readFile(item.path).catch(() => null);
      // FFmpeg may still be writing. Unavailable images are handled after selection.
      if (!bytes || bytes.at(-2) !== 255 || bytes.at(-1) !== 217 || stopped) continue;
      const prompt = promptFor(item.time, false);
      const key = createHash('sha256').update(bytes).digest('hex') + prompt;
      if (pending.has(key) || captions.has(key)) continue;
      pending.add(key);
      running ??= start(slots);
      runner = await running;
      if (stopped) return;
      stats.requests++;
      const caption = await runner.caption(bytes, prompt);
      if (caption) captions.set(key, caption);
      pending.delete(key);
    }
  }
  return {
    stats, slots,
    offer(item, priority, progress) {
      if (stopped) return;
      fraction = progress;
      const list = priority ? sparse : dense;
      // Bound speculative work only. This never modifies the final frame list.
      if (list.length < 256) list.push(item);
      if (!tasks.length) {
        began = performance.now();
        tasks = Array.from({ length: slots }, () => work().catch(() => {
          failed = true;
          stopped = true;
        }));
      }
    },
    async finish() {
      stopped = true;
      await Promise.all(tasks);
      await gate;
      if (began) stats.seconds = (performance.now() - began) / 1000;
      if (failed) {
        stats.failed = true;
        this.close();
      }
      if (progressError) throw progressError;
    },
    takeRunner(width) {
      if (width !== slots) return;
      const instance = runner;
      runner = undefined;
      return instance;
    },
    lookup(hash, prompt) {
      const result = captions.get(hash + prompt);
      if (result) stats.matched++;
      return result;
    },
    close() {
      runner?.close();
      runner = undefined;
    },
  };
}
