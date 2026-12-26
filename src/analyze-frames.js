import { createHash } from 'node:crypto';
import { mkdir, readFile, writeFile, rename } from 'node:fs/promises';
import { startLocalRunner } from './local-runner.js';
import { runVisionQueue } from './vision-queue.js';
import { scanVision } from './scan-vision.js';
import { availableParallelism } from 'node:os';
import { performance } from 'node:perf_hooks';
import path from 'node:path';
import { createScheduler, createWorker } from 'tesseract.js';

const DEFAULT_LOCAL_VISION_URL = process.env.SIO_LOCAL_VISION_URL || 'http://127.0.0.1:11434';
const DEFAULT_LOCAL_VISION_MODEL = process.env.SIO_LOCAL_VISION_MODEL || 'qwen3-vl:2b-instruct';
const DEFAULT_LOCAL_VISION_CONTEXT = Number(process.env.SIO_LOCAL_VISION_CONTEXT || 8192);
const DEFAULT_VISION_BATCH_SIZE = Number(process.env.SIO_LOCAL_VISION_BATCH_SIZE || 1);
const DEFAULT_VISION_CONCURRENCY = Number(process.env.SIO_LOCAL_VISION_CONCURRENCY || 2);
const LOCAL_REQUEST_TIMEOUT_MS = Number(process.env.SIO_LOCAL_VISION_TIMEOUT_MS || 600000);
const DEFAULT_OCR_WORKERS = Math.max(1, Math.min(4, Math.floor(availableParallelism() / 2)));
let localVisionRequestCount = 0;
let localVisionFallbackFrameCount = 0;
let localVisionContextSplitCount = 0;
const IMAGE_TYPES = new Map([
  ['.jpg', 'image/jpeg'],
  ['.jpeg', 'image/jpeg'],
  ['.png', 'image/png'],
  ['.webp', 'image/webp'],
]);

function imageMimeType(filePath) {
  const mimeType = IMAGE_TYPES.get(path.extname(filePath).toLowerCase());
  if (!mimeType) {
    throw new Error('Unsupported image type for ' + filePath + '. Use JPG, PNG, or WEBP.');
  }
  return mimeType;
}

function sha256(bytes) {
  return createHash('sha256').update(bytes).digest('hex');
}

async function mapWithLimit(items, limit, callback) {
  const results = new Array(items.length);
  let nextIndex = 0;
  const workers = Array.from({ length: Math.min(limit, items.length) }, async () => {
    while (nextIndex < items.length) {
      const index = nextIndex;
      nextIndex += 1;
      results[index] = await callback(items[index], index);
    }
  });
  await Promise.all(workers);
  return results;
}

function extractJsonObject(text) {
  if (!text) return null;
  const start = text.indexOf('{');
  const end = text.lastIndexOf('}');
  if (start < 0 || end <= start) return null;
  try {
    return JSON.parse(text.slice(start, end + 1));
  } catch {
    return null;
  }
}

function descriptionRecords(text) {
  const parsed = extractJsonObject(text);
  if (!parsed) return [];
  if (Array.isArray(parsed)) return parsed;
  return Array.isArray(parsed.frames) ? parsed.frames : [];
}

function localApiUrl(baseUrl, endpoint) {
  const url = new URL(baseUrl);
  url.pathname = `/api/${endpoint}`;
  url.search = '';
  url.hash = '';
  return url;
}

async function requestLocalVision(baseUrl, model, messages, plainCaption = false) {
  localVisionRequestCount += 1;
  const response = await fetch(localApiUrl(baseUrl, 'chat'), {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({
      model,
      messages,
      stream: false,
      format: plainCaption ? undefined : 'json',
      keep_alive: '30m',
      options: { temperature: 0.1, num_ctx: DEFAULT_LOCAL_VISION_CONTEXT, ...(plainCaption ? { num_predict: 72 } : {}) },
    }),
    signal: AbortSignal.timeout(LOCAL_REQUEST_TIMEOUT_MS),
  });
  if (!response.ok) {
    const detail = (await response.text()).slice(0, 500);
    throw new Error(`Local vision service returned HTTP ${response.status}: ${detail}`);
  }
  return response.json();
}

async function createLocalChatWithRetry(baseUrl, model, messages, plainCaption = false) {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      return await requestLocalVision(baseUrl, model, messages, plainCaption);
    } catch (error) {
      const message = String(error?.message || error);
      const retryable = /500|502|503|504|ECONNRESET|ETIMEDOUT|fetch failed/i.test(message);
      if (!retryable || attempt === 2) throw error;
      await new Promise((resolve) => setTimeout(resolve, 700 * (2 ** attempt)));
    }
  }
  throw new Error('Local vision request did not complete.');
}

async function checkLocalVisionReady(baseUrl, model) {
  let response;
  try {
    response = await fetch(localApiUrl(baseUrl, 'tags'), { signal: AbortSignal.timeout(3000) });
  } catch {
    throw new Error(
      `Cannot reach Ollama at ${baseUrl}. Install/start Ollama, then download the model with: ollama pull ${model}`,
    );
  }
  if (!response.ok) {
    throw new Error(`Ollama is reachable at ${baseUrl}, but its model-list endpoint returned HTTP ${response.status}.`);
  }
  const data = await response.json();
  const models = Array.isArray(data.models) ? data.models : [];
  const installed = models.find((item) => item.name === model || item.model === model);
  if (!installed) {
    throw new Error(`Ollama does not have model "${model}" yet. Download it with: ollama pull ${model}`);
  }
  return installed.digest;
}

async function describeOneFrame(baseUrl, model, entry) {
  const response = await createLocalChatWithRetry(baseUrl, model, [{
    role: 'user',
    content: `Carefully inspect this one still from a video at ${entry.frame.time}. Report only details that are clearly visible in these pixels. Describe the overall composition, clearly visible people or objects, and an action only when the still directly shows it. Do not guess identities, relationships, emotions, locations, object names, colors, or what happened before/after. If a detail is too small, blurry, cropped, or ambiguous, say it is unclear or leave it out. For split screens, describe each visible panel separately. Use one or two concise factual sentences; do not invent detail to make the description sound complete. Do not transcribe text. Return JSON only: {"frames":[{"id":"${entry.id}","description":"..."}]}.`,
    images: [entry.bytes.toString('base64')],
  }]);
  const records = descriptionRecords(response.message?.content);
  const description = records.find((record) => record?.id === entry.id)?.description?.trim();
  if (!description) throw new Error(`Local vision model returned no description for ${entry.frame.time}.`);
  return description;
}

async function describeFrameBatch(baseUrl, model, frames, batchNumber) {
  const entries = await Promise.all(frames.map(async (frame, index) => ({
    id: 'batch' + batchNumber + '_frame' + String(index + 1).padStart(2, '0'),
    frame,
    bytes: frame.bytes ?? await readFile(frame.path),
    mimeType: imageMimeType(frame.path),
  })));

  if (entries.length === 1) {
    const [entry] = entries;
    const response = await createLocalChatWithRetry(baseUrl, model, [{
      role: 'user',
      content: 'Caption this still in one factual sentence of up to 28 words. Prioritize visible subjects, poses, actions and clear details. Separate foreground from background. Only say someone holds an object if a grip is clearly visible. Omit ambiguous details. Include each panel if split. Output only the sentence.',
      images: [entry.bytes.toString('base64')],
    }], true);
    let caption = response.message?.content?.trim();
    if (!caption || response.done_reason === 'length') {
      localVisionFallbackFrameCount++;
      caption = await describeOneFrame(baseUrl, model, entry);
    }
    return [{ time: entry.frame.time, visualDescription: caption }];
  }

  const imageIndex = entries.map((entry, index) => `${index + 1}. ID ${entry.id}, timestamp ${entry.frame.time}`).join('\n');
  const responseShape = JSON.stringify({
    frames: entries.map((entry) => ({ id: entry.id, description: 'description of this frame' })),
  });
  let response;
  try {
    response = await createLocalChatWithRetry(baseUrl, model, [{
      role: 'user',
      content: 'The attached images are in this exact order:\n' + imageIndex + '\n' +
        'Describe EACH still separately and only report details clearly visible in its pixels. Do not infer identities, relationships, emotions, places, exact object names, or actions not directly shown. Omit details that are too small, blurry, cropped, or ambiguous. For split screens, describe each panel separately. Do not merge images into one story or copy details from another image. Keep each description concise and factual. Return JSON only with one entry for every listed ID in this exact shape: ' + responseShape,
      images: entries.map((entry) => entry.bytes.toString('base64')),
    }]);
  } catch (error) {
    const message = String(error?.message || error);
    if (frames.length > 1 && /context size|context length|exceeds the available context/i.test(message)) {
      localVisionContextSplitCount += 1;
      const midpoint = Math.ceil(frames.length / 2);
      const firstHalf = await describeFrameBatch(baseUrl, model, frames.slice(0, midpoint), String(batchNumber) + 'a');
      const secondHalf = await describeFrameBatch(baseUrl, model, frames.slice(midpoint), String(batchNumber) + 'b');
      return [...firstHalf, ...secondHalf];
    }
    throw error;
  }
  const records = descriptionRecords(response.message?.content);
  const descriptionsById = new Map();
  for (const record of records) {
    const id = record?.id ?? record?.frameId ?? record?.frame_id;
    const description = record?.description ?? record?.visualDescription ?? record?.visual_description;
    if (typeof id === 'string' && typeof description === 'string' && description.trim()) {
      descriptionsById.set(id, description.trim());
    }
  }

  const missing = entries.filter((entry) => !descriptionsById.has(entry.id));
  if (missing.length > 0) {
    localVisionFallbackFrameCount += missing.length;
    const fallbackDescriptions = await mapWithLimit(missing, 1, async (entry) => ({
      id: entry.id,
      description: await describeOneFrame(baseUrl, model, entry),
    }));
    for (const item of fallbackDescriptions) descriptionsById.set(item.id, item.description);
  }

  return entries.map((entry) => ({
    time: entry.frame.time,
    visualDescription: descriptionsById.get(entry.id),
  }));
}

const fastPrompt = 'One factual shot caption under 22 words. Prioritize clothing, distinguishing features, pose or action, visible objects and setting. Include both panels if split. Avoid guesses.';
const titlePrompt = 'One factual shot caption. Prioritize the subjects, specific action or pose, key objects, setting and readable titles. Include both panels if split. Avoid guesses. Under 20 words.';

function promptFor(time, last) {
  return last || /^00:00:0[0-9]\./.test(time) ? titlePrompt : fastPrompt;
}

function fastSlots(defaultSlots) {
  const value = Number(process.env.SIO_FAST_SLOTS);
  return [1, 2, 3].includes(value) ? value : defaultSlots;
}

export function prepareScanVision(options) {
  if (process.platform !== 'win32' || process.env.SIO_FAST_LOCAL !== '1' ||
      process.env.SIO_SCAN_OVERLAP === '0' || options.captionCache !== false ||
      (options.localVisionModel ?? DEFAULT_LOCAL_VISION_MODEL) !== 'qwen3-vl:2b-instruct' ||
      (options.localVisionUrl ?? DEFAULT_LOCAL_VISION_URL) !== 'http://127.0.0.1:11434' ||
      (options.visionBatchSize ?? DEFAULT_VISION_BATCH_SIZE) !== 1) return;
  return scanVision({ slots: fastSlots(2), start: startLocalRunner, promptFor, onProgress: options.onProgress });
}

async function fastCaptions(frames, onProgress, cacheRoot, digest, timings, results, early) {
  const cache = cacheRoot && digest ? path.join(cacheRoot, sha256('v2-144-' + digest + fastPrompt + titlePrompt)) : null;
  if (cache) await mkdir(cache, { recursive: true }).catch(() => {});
  const slots = early?.stats.failed ? Math.max(1, early.slots - 1)
    : early?.stats.requests ? early.slots : Math.min(frames.length, fastSlots(2));
  const start = async width => early?.takeRunner(width) ?? startLocalRunner(width);
  let hits = 0;
  await runVisionQueue(frames, slots, start, async (frame, getRunner) => {
    const prompt = promptFor(frame.time, frame === frames.at(-1));
    const credits = prompt === titlePrompt;
    const prepared = early?.lookup(frame.hash, prompt);
    if (prepared) return { time: frame.time, caption: prepared, hit: false };
    const file = cache && path.join(cache, frame.hash + (credits ? '-title.txt' : '.txt'));
    let caption = file ? await readFile(file, 'utf8').catch(() => '') : '';
    const hit = Boolean(caption.trim());
    if (!hit) {
      const runner = await getRunner();
      localVisionRequestCount++;
      caption = await runner.caption(frame.bytes, prompt);
      if (!caption) {
        localVisionFallbackFrameCount++;
        localVisionRequestCount++;
        caption = await runner.caption(frame.bytes, credits ? fastPrompt : titlePrompt);
      }
      if (!caption) {
        localVisionRequestCount++;
        caption = await runner.caption(frame.bytes, 'Describe the main subject in five words.');
      }
      if (!caption) throw new Error('Incomplete vision result');
      if (file) {
        const temp = file + '.' + process.pid + '.tmp';
        await writeFile(temp, caption).then(() => rename(temp, file)).catch(() => {});
      }
    }
    return { time: frame.time, caption, hit };
  }, async ({ time, caption, hit }, width) => {
    if (hit) hits++;
    results.push({ time, visualDescription: caption });
    if (timings) Object.assign(timings, { cacheHits: hits, fastSlots: width,
      requestedFastSlots: early?.stats.failed ? early.slots : slots });
    if (onProgress) await onProgress({
      phase: 'visual_analysis', completedFrames: results.length, totalFrames: frames.length,
      percent: 35 + Math.round(results.length / frames.length * 55),
      message: `Local vision ${results.length}/${frames.length} (${width} slot${width === 1 ? '' : 's'}, ${hits} exact matches reused).`,
    });
  });
  if (timings) timings.runtime = 'local-llama-144';
  return results;
}

async function describeFrames(baseUrl, model, frames, batchSize, concurrency, onProgress, options, digest) {
  const finished = [];
  if (process.platform === 'win32' && process.env.SIO_FAST_LOCAL === '1' &&
      model === 'qwen3-vl:2b-instruct' && baseUrl === 'http://127.0.0.1:11434' &&
      batchSize === 1 && frames.every(f => /\.jpe?g$/i.test(f.path))) {
    let callbackError;
    try {
      return await fastCaptions(frames, onProgress && (async event => {
        try { await onProgress(event); } catch (err) { callbackError = err; throw err; }
      }), options.captionCache, digest, options.stageTimings, finished, options.earlyVision);
    } catch (err) {
      if (callbackError) throw callbackError;
      if (options.stageTimings) options.stageTimings.runtime = 'ollama-fallback';
      if (onProgress) await onProgress({ phase: 'visual_analysis',
        completedFrames: finished.length, totalFrames: frames.length,
        percent: 35 + Math.round(finished.length / frames.length * 55),
        message: 'Fast runtime unavailable. Continuing through regular Ollama.' });
    }
  }
  const batches = [];
  for (let index = finished.length; index < frames.length; index += batchSize) {
    batches.push(frames.slice(index, index + batchSize));
  }
  let completed = finished.length;
  const batchResults = await mapWithLimit(batches, concurrency, async (batch, index) => {
    const result = await describeFrameBatch(baseUrl, model, batch, index + 1);
    completed += batch.length;
    if (onProgress) await onProgress({
      phase: 'visual_analysis',
      completedFrames: completed,
      totalFrames: frames.length,
      percent: Math.min(90, 35 + Math.round((completed / frames.length) * 55)),
      message: `Describing frames with the local vision model (${completed}/${frames.length}).`,
    });
    return result;
  });
  return finished.concat(batchResults.flat());
}

async function recognizeFrameText(frames, workerCount) {
  const scheduler = createScheduler();
  const workers = [];
  try {
    const createdWorkers = await Promise.all(
      Array.from({ length: Math.min(workerCount, frames.length) }, () => createWorker('eng')),
    );
    for (const worker of createdWorkers) {
      workers.push(worker);
      scheduler.addWorker(worker);
    }
    const results = await mapWithLimit(frames, workers.length, async (frame) => {
      const imageBytes = frame.bytes ?? await readFile(frame.path);
      // Ignore low-confidence fragments from textures so they don't turn
      // otherwise identical descriptions into different observations.
      const { data } = await scheduler.addJob('recognize', imageBytes, {}, { blocks: true, text: true });
      if (!data.blocks) return data.text.trim();
      return data.blocks.flatMap(block => block.paragraphs)
        .flatMap(paragraph => paragraph.lines)
        .map(line => line.words.filter(word => word.confidence >= 65)
          .map(word => word.text.trim()).join(' '))
        .filter(line => /[\p{L}\p{N}]/u.test(line)).join('\n');
    });
    return results;
  } finally {
    await scheduler.terminate();
  }
}

/**
 * Describe timestamped stills and OCR visible words in them.
 * @param {Array<{time: string, path: string}>} frames
 * @param {{visionBatchSize?: number, visionConcurrency?: number, ocrWorkers?: number, localVisionModel?: string, localVisionUrl?: string}} options
 */
export async function analyzeFrames(frames, options = {}) {
  if (!Array.isArray(frames) || frames.length === 0) {
    throw new Error('Give SIO at least one timestamped frame to analyze.');
  }

  const batchSize = options.visionBatchSize ?? DEFAULT_VISION_BATCH_SIZE;
  const visionConcurrency = options.visionConcurrency ?? DEFAULT_VISION_CONCURRENCY;
  const ocrWorkers = options.ocrWorkers ?? DEFAULT_OCR_WORKERS;
  if (!Number.isInteger(batchSize) || batchSize < 1 || batchSize > 8) {
    throw new Error('visionBatchSize must be a whole number from 1 to 8.');
  }
  if (!Number.isInteger(visionConcurrency) || visionConcurrency < 1 || visionConcurrency > 2) {
    throw new Error('visionConcurrency must be a whole number from 1 to 2 for local vision analysis.');
  }
  if (!Number.isInteger(ocrWorkers) || ocrWorkers < 1 || ocrWorkers > 8) {
    throw new Error('ocrWorkers must be a whole number from 1 to 8.');
  }

  const baseUrl = options.localVisionUrl ?? DEFAULT_LOCAL_VISION_URL;
  const model = options.localVisionModel ?? DEFAULT_LOCAL_VISION_MODEL;
  localVisionRequestCount = options.earlyVision?.stats.requests ?? 0;
  localVisionFallbackFrameCount = 0;
  localVisionContextSplitCount = 0;
  const digest = await checkLocalVisionReady(baseUrl, model);
  const seen = new Map();
  const uniqueFrames = [];
  const originalOrder = [];

  for (const frame of frames) {
    if (!frame || typeof frame.time !== 'string' || typeof frame.path !== 'string') {
      throw new Error('Each frame needs a string time and a string path.');
    }

    const imageBytes = frame.bytes ?? await readFile(frame.path);
    const hash = frame.hash ?? sha256(imageBytes);
    const earlier = seen.get(hash);
    if (earlier) {
      earlier.repeatedAt.push(frame.time);
      originalOrder.push({ frame, record: earlier, repeated: true });
      continue;
    }

    const record = {
      ...frame,
      bytes: imageBytes,
      hash,
      visualDescription: '',
      visibleText: '',
      repeatedAt: [...(frame.repeatedAt ?? [])],
    };
    seen.set(hash, record);
    uniqueFrames.push(record);
    originalOrder.push({ frame, record, repeated: false });
  }

  const visionStartedAt = performance.now();
  const visionPromise = describeFrames(baseUrl, model, uniqueFrames, batchSize, visionConcurrency, options.onProgress, options, digest).finally(() => {
    if (options.stageTimings) {
      options.stageTimings.visionSeconds = (performance.now() - visionStartedAt) / 1000;
      options.stageTimings.visionRequestCount = localVisionRequestCount;
      options.stageTimings.visionFallbackFrameCount = localVisionFallbackFrameCount;
      options.stageTimings.visionContextSplitCount = localVisionContextSplitCount;
    }
  });
  const ocrStartedAt = performance.now();
  const ocrPromise = recognizeFrameText(uniqueFrames, ocrWorkers).finally(() => {
    if (options.stageTimings) {
      options.stageTimings.ocrSeconds = (performance.now() - ocrStartedAt) / 1000;
    }
  });
  const [visualResult, textResult] = await Promise.allSettled([visionPromise, ocrPromise]);
  if (visualResult.status === 'rejected') throw visualResult.reason;
  if (textResult.status === 'rejected') throw textResult.reason;
  const visualDescriptions = visualResult.value;
  const visibleTexts = textResult.value;

  uniqueFrames.forEach((frame, index) => {
    frame.visualDescription = visualDescriptions[index]?.visualDescription || '';
    frame.visibleText = visibleTexts[index] || '';
  });

  return originalOrder.map(({ frame, record, repeated }) => (repeated
    ? {
      time: frame.time,
      repeatedImageOf: record.time,
      visualDescription: record.visualDescription,
      visibleText: record.visibleText,
    }
    : {
      time: frame.time,
      visualDescription: record.visualDescription,
      visibleText: record.visibleText,
      repeatedAt: record.repeatedAt,
    }));
}
