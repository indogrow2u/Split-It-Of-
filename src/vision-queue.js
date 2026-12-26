// One model, independent requests. Commit only a chronological prefix so
// checkpoints and the regular Ollama fallback always agree on the next frame.
export async function runVisionQueue(frames, slots, start, describe, commit) {
  if (![1, 2, 3].includes(slots)) throw new RangeError('Invalid vision slot count');
  let next = 0;
  const ready = new Map();
  const widths = slots === 1 ? [1, 1] : slots === 2 ? [2, 1] : [3, 2, 1];
  for (const [attempt, width] of widths.entries()) {
    let opening;
    const getRunner = () => opening ??= start(width);
    const active = new Map();
    const failures = new Map();
    try {
      while (next < frames.length) {
        // Refill a free slot even if an earlier caption is taking longer.
        // Limit lookahead and always finish the checkpoint before refilling.
        const end = Math.min(next + width * 2, frames.length);
        for (let i = next; !ready.has(next) && !failures.size && active.size < width && i < end; i++) {
          if (active.has(i) || ready.has(i)) continue;
          // Handle rejection immediately, even if a prior request is still running.
          active.set(i, Promise.resolve().then(() => describe(frames[i], getRunner))
            .then(value => { ready.set(i, value); }, error => { failures.set(i, error); })
            .then(() => i));
        }
        if (failures.has(next)) {
          const error = failures.get(next);
          if (width > 1 || (attempt === 0 && ['TimeoutError', 'TypeError'].includes(error?.name))) break;
          throw error;
        }
        if (!ready.has(next)) {
          active.delete(await Promise.race(active.values()));
          continue;
        }
        active.delete(next);
        await commit(ready.get(next), width);
        ready.delete(next++);
      }
      if (next === frames.length) return;
    } finally {
      await Promise.all(active.values());
      if (opening) (await opening.catch(() => null))?.close();
    }
  }
}
