import { createWorker } from 'tesseract.js';
import { fileURLToPath } from 'node:url';
import { readFile } from 'node:fs/promises';
import { execFileSync } from 'node:child_process';
import ffmpeg from 'ffmpeg-static';

const root = fileURLToPath(new URL('../', import.meta.url));
const worker = await createWorker('eng', 1, {langPath: root, cachePath: root, gzip: false, cacheMethod: 'readOnly'});
const menu = process.argv[3] === 'file';

function findLabel(data) {
  const matches = [];
  for (const block of data.blocks ?? []) for (const paragraph of block.paragraphs) {
    for (const line of paragraph.lines) {
      const words = line.words;
      for (let i = 0; i < words.length; i++) {
        const text = words.slice(i, i + 3).map(w => w.text).join(' ');
        const match = menu
          ? /^file$/i.test(words[i].text) && /\b(edit|trim|timeline)\b/i.test(line.text)
          : /^setup\s*a[iIl1]\s*assistants\b/i.test(text);
        if (match) matches.push(words[i].bbox);
      }
    }
  }
  return matches.length === 1 ? matches[0] : null;
}

try {
  const original = await readFile(process.argv[2]);
  // Read the original first. A larger monochrome image helps with dim menu text.
  const passes = menu ? ['7','6','7'] : ['6','6','11'];
  let image = original;
  for (const [index, mode] of passes.entries()) {
    if (index === 1) {
      image = execFileSync(ffmpeg, ['-v','error','-i','pipe:0','-vf',
        'scale=iw*2:ih*2:flags=lanczos,format=gray,negate,eq=contrast=1.6',
        '-frames:v','1','-f','image2pipe','-c:v','png','pipe:1'],
        {input: original, windowsHide: true, maxBuffer: 16000000, timeout: 4000});
    }
    await worker.setParameters({tessedit_pageseg_mode: mode});
    const {data} = await worker.recognize(image, {}, {blocks: true});
    const box = findLabel(data);
    if (box) {
      if (index) for (const key of Object.keys(box)) box[key] /= 2;
      console.log(JSON.stringify(box));
      break;
    }
  }
} finally {
  await worker.terminate();
}

