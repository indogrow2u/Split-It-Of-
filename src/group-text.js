import { spawn } from 'node:child_process';
import { availableParallelism } from 'node:os';
import path from 'node:path';
import ffmpeg from 'ffmpeg-static';
import { createScheduler, createWorker, PSM } from 'tesseract.js';

// Fast second pass for burned-in, centered white text. Each image is an
// independent observation, never a transcript or evidence of a spoken line.
async function* strips(folder) {
  const child = spawn(ffmpeg, ['-v', 'error', '-start_number', '1',
    '-i', path.join(folder, 'frame_%06d.jpg'),
    '-vf', 'crop=iw/2:ih/9:iw/4:ih-oh,format=gray,scale=512:64:flags=bicubic,lut=y=if(gte(val\\,212)\\,0\\,255)',
    '-threads', '2', '-vcodec', 'png', '-f', 'image2pipe', 'pipe:1'],
  { windowsHide: true, stdio: ['ignore','pipe','ignore'] });
  const done = new Promise(resolve => {
    child.once('error', () => resolve(-1));
    child.once('close', resolve);
  });
  let pending = Buffer.alloc(0);
  const signature = Buffer.from('89504e470d0a1a0a','hex');
  try {
    for await (const data of child.stdout) {
      pending = Buffer.concat([pending, data]);
      let next;
      while ((next = pending.indexOf(signature, 1)) > 0) {
        yield pending.subarray(0,next);
        pending = pending.subarray(next);
      }
    }
    if (await done !== 0) throw new Error('Could not decode the text strips');
    if (pending.length) yield pending;
  } finally {
    if (child.exitCode === null) child.kill();
  }
}

export function filterText(results) {
  const text = [];
  let lastKey = '';
  for (const row of results) {
    const value = row.text.replace(/\s+/g,' ').trim();
    const key = value.toUpperCase().replace(/[^A-Z0-9]/g,'');
    if (row.confidence < 75 || key.length < 4 || !/[a-z]{3}/i.test(value)) continue;
    if (key === lastKey && row.index - text.at(-1).index <= 6) {
      text.at(-1).alsoAt = row.time;
      continue;
    }
    text.push({ ...row, text: value });
    lastKey = key;
  }
  return text.map(({index, ...row}) => row);
}

export async function readGroupedText(folder, audit) {
  const scheduler = createScheduler();
  const count = Math.min(3, Math.max(1, Math.floor(availableParallelism()/3)));
  const results = [];
  let index = 0;
  let batch = [];
  try {
    for (let i=0;i<count;i++) {
      const w = await createWorker('eng');
      scheduler.addWorker(w);
      await w.setParameters({ tessedit_pageseg_mode: PSM.SINGLE_LINE });
    }
    for await (const strip of strips(folder)) {
      const current = index++;
      const entry = audit[current];
      if (entry.reason !== 'grouped_out') continue;
      batch.push(scheduler.addJob('recognize',strip).then(({ data }) => ({
        index: current, time: entry.time, text: data.text, confidence: data.confidence,
      })));
      if (batch.length >= 12*count) {
        results.push(...await Promise.all(batch));
        batch = [];
      }
    }
    results.push(...await Promise.all(batch));
    if (index !== audit.length) throw new Error('Unexpected text strip count');
    return { checked: results.length, observations: filterText(results) };
  } finally {
    await scheduler.terminate();
  }
}
