import { spawn } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { access, mkdir, readdir, readFile, rename, writeFile } from 'node:fs/promises';
import { performance } from 'node:perf_hooks';
import path from 'node:path';
import ffmpegPath from 'ffmpeg-static';
import { analyzeFrames, prepareScanVision } from './analyze-frames.js';
import { groupEvents } from './event-groups.js';
import { readGroupedText } from './group-text.js';

// FFmpeg's normalized scene-change score is evaluated on every resized frame.
// 0.10 is the initial threshold chosen for SIO; it must be tuned against real footage.
const DEFAULT_SCENE_THRESHOLD = 0.10;
const DEFAULT_SAMPLE_SECONDS = 2;
const DEFAULT_FRAME_WIDTH = 512;
const DEFAULT_MAX_VISUAL_FRAMES_PER_HOUR = 600;
const DUPLICATE_THUMBNAIL_SIZE = { width: 64, height: 36 };
const DEFAULT_NEAR_DUPLICATE_THRESHOLD = 0.005;

function secondsOf(frame) {
  const [hours, minutes, seconds] = frame.time.split(':').map(Number);
  return (hours * 3600) + (minutes * 60) + seconds;
}

function runFfmpeg(args, { allowNonZero = false, onLog } = {}) {
  return new Promise((resolve, reject) => {
    if (!ffmpegPath) {
      reject(new Error('The FFmpeg binary for this computer was not installed. Run npm install again.'));
      return;
    }

    const child = spawn(ffmpegPath, args, { windowsHide: true });
    let stderr = '';
    child.stderr.setEncoding('utf8');
    child.stderr.on('data', (chunk) => { stderr += chunk; onLog?.(chunk); });
    child.on('error', reject);
    child.on('close', (code) => {
      if (code !== 0 && !allowNonZero) {
        reject(new Error(`FFmpeg stopped with code ${code}. ${stderr.slice(-3000)}`));
        return;
      }
      resolve(stderr);
    });
  });
}

function runFfmpegBuffer(args) {
  return new Promise((resolve, reject) => {
    if (!ffmpegPath) {
      reject(new Error('The FFmpeg binary for this computer was not installed. Run npm install again.'));
      return;
    }

    const child = spawn(ffmpegPath, args, { windowsHide: true });
    const output = [];
    let stderr = '';
    child.stdout.on('data', (chunk) => output.push(chunk));
    child.stderr.setEncoding('utf8');
    child.stderr.on('data', (chunk) => { stderr += chunk; });
    child.on('error', reject);
    child.on('close', (code) => {
      if (code !== 0) {
        reject(new Error(`FFmpeg thumbnail comparison stopped with code ${code}. ${stderr.slice(-2000)}`));
        return;
      }
      resolve(Buffer.concat(output));
    });
  });
}

function timestampsFromShowInfo(stderr) {
  const times = new Map();
  const pattern = /\bn:\s*(\d+)\s+pts:\s*-?\d+\s+pts_time:([\d.]+)/g;
  let match = pattern.exec(stderr);
  while (match) {
    times.set(Number(match[1]) + 1, Number(match[2]));
    match = pattern.exec(stderr);
  }
  return times;
}

function formatTime(seconds) {
  const totalMilliseconds = Math.round(seconds * 1000);
  const hours = Math.floor(totalMilliseconds / 3_600_000);
  const minutes = Math.floor((totalMilliseconds % 3_600_000) / 60_000);
  const wholeSeconds = Math.floor((totalMilliseconds % 60_000) / 1000);
  const millis = totalMilliseconds % 1000;
  return `${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}:${String(wholeSeconds).padStart(2, '0')}.${String(millis).padStart(3, '0')}`;
}

async function listExtractedFrames(folder, prefix, timestampByNumber) {
  const names = (await readdir(folder))
    .filter((name) => name.startsWith(prefix) && name.toLowerCase().endsWith('.jpg'))
    .sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));

  return names.map((name) => {
    const number = Number(name.match(/_(\d+)\.jpg$/)?.[1]);
    const seconds = timestampByNumber.get(number);
    if (!Number.isFinite(seconds)) return null;
    return { time: formatTime(seconds), path: path.join(folder, name) };
  }).filter(Boolean);
}

function parseDuration(stderr) {
  const match = stderr.match(/Duration:\s*(\d+):(\d+):([\d.]+)/);
  if (!match) return null;
  return (Number(match[1]) * 3600) + (Number(match[2]) * 60) + Number(match[3]);
}

export async function extractCandidates(videoPath, options = {}) {
  const outputRoot = options.outputRoot ?? path.resolve('output');
  const sceneThreshold = options.sceneThreshold ?? DEFAULT_SCENE_THRESHOLD;
  const frameWidth = options.frameWidth ?? DEFAULT_FRAME_WIDTH;
  const requestedSampleSeconds = options.sampleSeconds;
  const maxVisualFrames = options.maxVisualFrames ?? null;
  const maxVisualFramesPerHour = options.maxVisualFramesPerHour ?? DEFAULT_MAX_VISUAL_FRAMES_PER_HOUR;
  if (requestedSampleSeconds !== undefined && (!Number.isFinite(requestedSampleSeconds) || requestedSampleSeconds <= 0)) {
    throw new Error('sampleSeconds must be a number greater than 0.');
  }
  if (!Number.isFinite(sceneThreshold) || sceneThreshold < 0 || sceneThreshold > 1) {
    throw new Error('sceneThreshold must be a number between 0 and 1.');
  }
  if (!Number.isInteger(frameWidth) || frameWidth < 320 || frameWidth > 1920) {
    throw new Error('frameWidth must be a whole number from 320 to 1920.');
  }
  if (maxVisualFrames !== null && (!Number.isInteger(maxVisualFrames) || maxVisualFrames < 1 || maxVisualFrames > 10000)) {
    throw new Error('maxVisualFrames must be a whole number from 1 to 10000.');
  }
  if (!Number.isFinite(maxVisualFramesPerHour) || maxVisualFramesPerHour < 1 || maxVisualFramesPerHour > 10000) {
    throw new Error('maxVisualFramesPerHour must be a number from 1 to 10000.');
  }

  await access(videoPath);
  const absoluteVideoPath = path.resolve(videoPath);
  const jobId = `${Date.now()}-${randomUUID().slice(0, 8)}`;
  const jobDir = path.join(path.resolve(outputRoot), jobId);
  const framesDir = path.join(jobDir, 'frames');
  await mkdir(framesDir, { recursive: true });

  const probeLog = await runFfmpeg(['-hide_banner', '-i', absoluteVideoPath], { allowNonZero: true });
  const durationSeconds = parseDuration(probeLog);
  if (!durationSeconds) throw new Error('FFmpeg could not read the video duration or video format.');
  const coverageFrameBudget = maxVisualFrames ?? Math.max(24, Math.ceil((durationSeconds / 3600) * maxVisualFramesPerHour));
  const sampleSeconds = requestedSampleSeconds ?? Math.max(DEFAULT_SAMPLE_SECONDS, durationSeconds / coverageFrameBudget);

  // FFmpeg decodes every source frame, resizes it, and evaluates its visual-change
  // score against the preceding resized frame. Keep frames that pass the score
  // threshold, plus an occasional coverage frame so gradual changes are represented.
  // The coverage rate is not a hard cap: score-selected event frames are never
  // discarded merely to meet the baseline coverage count.
  const scale = `scale=w='min(${frameWidth},iw)':h=-2`;
  const framePattern = path.join(framesDir, 'frame_%06d.jpg');
  // Catch smaller changes inside long shots while limiting repeated motion triggers.
  const motionThreshold = options.sceneThreshold === undefined ? 0.055 : sceneThreshold;
  let partial = '';
  const recent = [];
  function scanProgress(chunk) {
    const lines = (partial + chunk).split('\n');
    partial = lines.pop();
    for (const [number, seconds] of timestampsFromShowInfo(lines.join('\n'))) {
      recent.push({ number, seconds });
      // Wait for later frames before reading a JPEG. Favor frames whose
      // neighbors are too far apart for the grouping step to skip them.
      if (recent.length < 3) continue;
      const [prev, item, next] = recent;
      if (prev.number === 1) {
        options.earlyVision.offer({ time: formatTime(prev.seconds), path: path.join(framesDir, 'frame_000001.jpg') },
          true, seconds / durationSeconds);
      }
      const file = path.join(framesDir, 'frame_' + String(item.number).padStart(6, '0') + '.jpg');
      options.earlyVision.offer({ time: formatTime(item.seconds), path: file },
        next.seconds - prev.seconds > sampleSeconds + 0.05,
        seconds / durationSeconds);
      recent.shift();
    }
  }
  const scanLog = await runFfmpeg([
    '-hide_banner', '-nostats', '-loglevel', 'info', '-i', absoluteVideoPath, '-an',
    '-vf', `${scale},select='gte(scene,${sceneThreshold})+isnan(prev_selected_t)+gte(t-prev_selected_t,${sampleSeconds})+gte(scene,${motionThreshold})*gte(t-prev_selected_t,1.5)',showinfo`,
    '-fps_mode', 'passthrough', '-q:v', '4', framePattern,
  ], { onLog: options.earlyVision && durationSeconds >= 60 ? scanProgress : undefined });

  const rawCandidates = await listExtractedFrames(framesDir, 'frame_', timestampsFromShowInfo(scanLog));
  const candidates = rawCandidates.map(frame => ({ ...frame, reason: 'scene_change_or_coverage' }));
  // The container can end after the video track. Seek near EOF and retain
  // the last decoded picture with its actual presentation time.
  const tailPath = path.join(jobDir, 'tail.jpg');
  for (const offset of [2, 15, null]) {
    const seek = offset && durationSeconds > offset ? ['-sseof', String(-offset)] : [];
    const tailLog = await runFfmpeg([
      '-hide_banner', '-nostats', '-copyts', '-start_at_zero', ...seek, '-i', absoluteVideoPath,
      '-an', '-vf', `${scale},showinfo`, '-fps_mode', 'passthrough', '-q:v', '4', '-update', '1', '-y', tailPath,
    ]);
    const times = timestampsFromShowInfo(tailLog);
    const last = times.get(times.size);
    if (Number.isFinite(last)) {
      const time = formatTime(last);
      if (time !== candidates.at(-1)?.time && last > (candidates.length ? secondsOf(candidates.at(-1)) : -1)) {
        const file = path.join(framesDir, `frame_${String(candidates.length + 1).padStart(6, '0')}.jpg`);
        await rename(tailPath, file);
        candidates.push({ time, path: file, reason: 'last_frame' });
      } else if (candidates.length) {
        candidates.at(-1).reason = 'last_frame';
      }
      break;
    }
    if (!seek.length) throw new Error('Could not verify the final video frame.');
  }
  const candidateSeconds = candidates.map(secondsOf);
  let maxObservedGapSeconds = candidateSeconds[0] ?? 0;
  for (let index = 1; index < candidateSeconds.length; index += 1) {
    maxObservedGapSeconds = Math.max(maxObservedGapSeconds, candidateSeconds[index] - candidateSeconds[index - 1]);
  }

  return {
    jobId,
    jobDir,
    framesDir,
    videoPath: absoluteVideoPath,
    durationSeconds,
    rawCandidateCount: candidates.length,
    motionThreshold,
    coverageFrameBudget,
    sampleSeconds,
    maxObservedGapSeconds,
    candidates,
  };
}

function sha256(bytes) {
  return createHash('sha256').update(bytes).digest('hex');
}

function normalizeForDescriptionMatch(value) {
  return String(value ?? '')
    .normalize('NFKC')
    .toLocaleLowerCase('en')
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim();
}

export function mergeDuplicateDescriptions(descriptions) {
  const firstByDescription = new Map();
  const merged = [];

  for (const description of descriptions) {
    const visualKey = normalizeForDescriptionMatch(description.visualDescription)
      .replace(/^(?:a|an|the) /, '');
    // Preserve punctuation, case and signs in prices, dates and names.
    const textKey = String(description.visibleText ?? '').normalize('NFKC').replace(/\s+/g, ' ').trim();
    // Keep empty results separate; they do not prove the frames were duplicates.
    if (!visualKey) {
      merged.push({ ...description });
      continue;
    }

    const key = `${visualKey}\u0000${textKey}`;
    const earlier = firstByDescription.get(key);
    if (!earlier) {
      const record = { ...description };
      firstByDescription.set(key, record);
      merged.push(record);
      continue;
    }

    const matchingTimes = [
      description.time,
      ...(description.repeatedAt ?? []),
      ...(description.sameDescriptionAt ?? []),
    ].filter((time) => time && time !== earlier.time && !earlier.repeatedAt?.includes(time));
    earlier.sameDescriptionAt = [...new Set([
      ...(earlier.sameDescriptionAt ?? []),
      ...matchingTimes,
    ])].sort();
  }

  return merged;
}

export async function removeNearDuplicateCandidates(candidates, framesDir, similarityThreshold = DEFAULT_NEAR_DUPLICATE_THRESHOLD) {
  const frameSize = DUPLICATE_THUMBNAIL_SIZE.width * DUPLICATE_THUMBNAIL_SIZE.height * 3;
  const framePattern = path.join(framesDir, 'frame_%06d.jpg');
  const thumbnailBytes = await runFfmpegBuffer([
    '-hide_banner', '-loglevel', 'error', '-framerate', '1', '-start_number', '1', '-i', framePattern,
    '-vf', `scale=${DUPLICATE_THUMBNAIL_SIZE.width}:${DUPLICATE_THUMBNAIL_SIZE.height}:flags=area,format=rgb24`,
    '-f', 'rawvideo', '-pix_fmt', 'rgb24', 'pipe:1',
  ]);
  if (thumbnailBytes.length !== candidates.length * frameSize) {
    throw new Error(`SIO expected ${candidates.length} duplicate-check thumbnails but FFmpeg produced ${Math.floor(thumbnailBytes.length / frameSize)}.`);
  }

  const firstByHash = new Map();
  const unique = [];
  let previousUnique = null;

  for (let index = 0; index < candidates.length; index += 1) {
    const frame = candidates[index];
    const bytes = await readFile(frame.path);
    const hash = sha256(bytes);
    const previous = firstByHash.get(hash);
    if (previous) {
      previous.repeatedAt.push(frame.time);
      previousUnique = previous;
      continue;
    }

    const thumbnail = thumbnailBytes.subarray(index * frameSize, (index + 1) * frameSize);
    if (previousUnique && frame.reason !== 'last_frame') {
      let difference = 0;
      // A small foreground change can disappear in the full-image average.
      // Keep the sample if two thumbnail pixels change substantially in any channel.
      let changedPixels = 0;
      for (let pixel = 0; pixel < frameSize; pixel += 3) {
        let peak = 0;
        for (let i = pixel; i < pixel + 3; i++) {
          const delta = Math.abs(thumbnail[i] - previousUnique.thumbnail[i]);
          difference += delta;
          peak = Math.max(peak, delta);
        }
        if (peak >= 32) changedPixels++;
        if (changedPixels >= 2) break;
      }
      const normalizedDifference = difference / (frameSize * 255);
      if (changedPixels < 2 && normalizedDifference <= similarityThreshold) {
        previousUnique.repeatedAt.push(frame.time);
        continue;
      }
    }

    const record = { ...frame, bytes, hash, thumbnail, repeatedAt: [] };
    firstByHash.set(hash, record);
    unique.push(record);
    previousUnique = record;
  }

  return unique;
}

export async function analyzeVideo(videoPath, options = {}) {
  const earlyVision = prepareScanVision(options);
  try {
    return await analyzePipeline(videoPath, { ...options, earlyVision });
  } finally {
    earlyVision?.close();
  }
}

async function analyzePipeline(videoPath, options) {
  const totalStartedAt = performance.now();
  const scanStartedAt = performance.now();
  if (options.onProgress) await options.onProgress({ phase: 'scanning_video', percent: 3, message: 'Scanning video and selecting timestamped frames.' });
  const extracted = await extractCandidates(videoPath, options).finally(() => options.earlyVision?.finish());
  const scanSeconds = (performance.now() - scanStartedAt) / 1000;
  if (options.onProgress) await options.onProgress({ phase: 'frames_selected', percent: 25, selectedFrames: extracted.candidates.length, message: 'Frame selection finished.' });
  if (extracted.candidates.length === 0) {
    throw new Error('No candidate frames were extracted from the video.');
  }

  const dedupeStartedAt = performance.now();
  const nearDuplicateThreshold = options.nearDuplicateThreshold ?? DEFAULT_NEAR_DUPLICATE_THRESHOLD;
  if (!Number.isFinite(nearDuplicateThreshold) || nearDuplicateThreshold < 0 || nearDuplicateThreshold > 1) {
    throw new Error('nearDuplicateThreshold must be a number between 0 and 1.');
  }
  const distinct = await removeNearDuplicateCandidates(extracted.candidates, extracted.framesDir, nearDuplicateThreshold);
  const dedupeSeconds = (performance.now() - dedupeStartedAt) / 1000;
  const groupingStart = performance.now();
  const mode = options.eventGrouping ?? (options.sampleSeconds !== undefined || process.env.SIO_EVENT_GROUPING === 'off' ? false : 'auto');
  const uniqueCandidates = groupEvents(distinct, extracted.sampleSeconds, mode);
  const represented = uniqueCandidates.flatMap(f => [f.time, ...f.repeatedAt]).sort();
  const samples = represented.map(time => secondsOf({time}));
  const maxGap = samples.reduce((max,t,i) => Math.max(max,t-(samples[i-1] ?? 0)),0);
  const keep = new Map(uniqueCandidates.map(f => [f.time, f.reason]));
  const repeats = new Map(uniqueCandidates.flatMap(f => f.repeatedAt.map(t => [t, f.time])));
  const audit = extracted.candidates.map(({time,path: file}) => ({
    time, file: path.basename(file), reason: keep.get(time) ?? (repeats.has(time) ? 'repeat' : 'grouped_out'),
    ...(repeats.has(time) ? { similarTo: repeats.get(time) } : {}),
  }));
  await writeFile(path.join(extracted.jobDir, 'selection.json'), JSON.stringify(audit, null, 2));
  const groupingSeconds = (performance.now() - groupingStart) / 1000;
  if (options.onProgress) await options.onProgress({ phase: 'duplicate_filter', percent: 32, uniqueFrames: uniqueCandidates.length, message: `Selected ${uniqueCandidates.length} of ${extracted.candidates.length} candidates for local vision.` });
  const analysisStartedAt = performance.now();
  const analysisStages = {};
  if (options.onProgress) await options.onProgress({ phase: 'visual_analysis', percent: 35, totalFrames: uniqueCandidates.length, completedFrames: 0, message: 'Local vision model is describing selected frames.' });
  const captionCache = options.captionCache === false ? null : path.join(path.dirname(extracted.jobDir), '.sio-captions');
  const textStart = performance.now();
  const extraText = distinct.length > uniqueCandidates.length && options.groupText !== false
    ? readGroupedText(extracted.framesDir, audit)
      .then(data => ({ ...data, seconds: Number(((performance.now()-textStart)/1000).toFixed(2)) }))
      .catch(error => ({ checked: 0, observations: [], error: error.message }))
    : null;
  const captions = await analyzeFrames(uniqueCandidates, { ...options, captionCache, stageTimings: analysisStages });
  const groupedText = await extraText;
  const descriptions = captions.map((description, index) => ({ ...description, reason: uniqueCandidates[index].reason }));
  const analysisSeconds = (performance.now() - analysisStartedAt) / 1000;
  const descriptionDedupeStartedAt = performance.now();
  const uniqueDescriptions = mergeDuplicateDescriptions(descriptions);
  const descriptionDedupeSeconds = (performance.now() - descriptionDedupeStartedAt) / 1000;
  const early = options.earlyVision?.stats;
  const visionSeconds = (analysisStages.visionSeconds ?? 0) + (early?.seconds ?? 0);
  const result = {
    videoPath: extracted.videoPath,
    durationSeconds: extracted.durationSeconds,
    candidateFrameCount: extracted.rawCandidateCount,
    selectedFrameCount: represented.length,
    budgetedOutFrameCount: Math.max(0, extracted.rawCandidateCount - extracted.candidates.length),
    uniqueFrameCount: uniqueCandidates.length,
    nearDuplicateFrameCount: extracted.candidates.length - distinct.length,
    groupedOutFrameCount: distinct.length - uniqueCandidates.length,
    groupedText,
    selectionAuditPath: path.join(extracted.jobDir, 'selection.json'),
    eventGrouping: { mode, counts: uniqueCandidates.reduce((acc, frame) => {
      acc[frame.reason] = (acc[frame.reason] || 0) + 1;
      return acc;
    }, {}) },
    uniqueDescriptionCount: uniqueDescriptions.length,
    duplicateDescriptionCount: descriptions.length - uniqueDescriptions.length,
    sceneDetection: {
      method: 'Resize and score every decoded frame. Propose scene changes, moderate changes after 1.5s, periodic samples and the final frame. Group dense candidates before vision when enabled.',
      sceneThreshold: options.sceneThreshold ?? DEFAULT_SCENE_THRESHOLD,
      motionThreshold: extracted.motionThreshold,
      thresholdMeaning: 'Normalized FFmpeg scene-change score (0 to 1); 0.10 is the initial threshold, not a guarantee that 10% of pixels changed.',
      nearDuplicateThreshold,
      nearDuplicateComparison: '64x36 RGB comparison with a local change check. Two pixels changing by at least 32 in a channel keep a new frame. Repeated samples retain their timestamps.',
      sampleSeconds: extracted.sampleSeconds,
      coverageFrameBudget: extracted.coverageFrameBudget,
      maxVisualFrames: options.maxVisualFrames ?? null,
      frameWidth: options.frameWidth ?? DEFAULT_FRAME_WIDTH,
    },
    analysisSettings: {
      visionProvider: analysisStages.runtime ?? 'local Ollama',
      visionModel: options.localVisionModel ?? process.env.SIO_LOCAL_VISION_MODEL ?? 'qwen3-vl:2b-instruct',
      visionBatchSize: options.visionBatchSize ?? Number(process.env.SIO_LOCAL_VISION_BATCH_SIZE || 1),
      visionConcurrency: options.visionConcurrency ?? Number(process.env.SIO_LOCAL_VISION_CONCURRENCY || 2),
      ocrWorkers: options.ocrWorkers ?? 'automatic (up to 4)',
    },
    coverage: {
      lastSampleTime: extracted.candidates.at(-1).time,
      endGapSeconds: Math.max(0, Number((extracted.durationSeconds - secondsOf(extracted.candidates.at(-1))).toFixed(3))),
      targetMaximumGapSeconds: extracted.sampleSeconds,
      observedMaximumGapSeconds: Number(maxGap.toFixed(3)),
    },
    processing: {
      scanSeconds: Number(scanSeconds.toFixed(2)),
      groupingSeconds: Number(groupingSeconds.toFixed(2)),
      duplicateCheckSeconds: Number(dedupeSeconds.toFixed(2)),
      descriptionDedupeSeconds: Number(descriptionDedupeSeconds.toFixed(2)),
      visualAndTextAnalysisSeconds: Number(analysisSeconds.toFixed(2)),
      localVisionSeconds: Number(visionSeconds.toFixed(2)),
      scanVisionOverlapSeconds: Number((early?.seconds ?? 0).toFixed(2)),
      scanVisionRequests: early?.requests ?? 0,
      scanVisionFailed: early?.failed ?? false,
      scanVisionMatchedFrames: early?.matched ?? 0,
      postScanVisionSeconds: Number((analysisStages.visionSeconds ?? 0).toFixed(2)),
      requestedFastSlots: analysisStages.requestedFastSlots ?? null,
      lastFastSlots: analysisStages.fastSlots ?? null,
      visionFramesPerSecond: visionSeconds
        ? Number(((uniqueCandidates.length - (analysisStages.cacheHits ?? 0)) / visionSeconds).toFixed(3))
        : null,
      localVisionRequestCount: analysisStages.visionRequestCount ?? 0,
      exactCaptionCacheHits: analysisStages.cacheHits ?? 0,
      localVisionFallbackFrameCount: analysisStages.visionFallbackFrameCount ?? 0,
      localVisionContextSplitCount: analysisStages.visionContextSplitCount ?? 0,
      tesseractOcrSeconds: Number((analysisStages.ocrSeconds ?? 0).toFixed(2)),
      totalSeconds: Number(((performance.now() - totalStartedAt) / 1000).toFixed(2)),
    },
    notes: uniqueDescriptions,
  };

  if (options.onProgress) await options.onProgress({ phase: 'analysis_complete', percent: 92, message: 'SIO frame descriptions are ready.' });

  await writeFile(path.join(extracted.jobDir, 'sio-notes.json'), JSON.stringify(result, null, 2), 'utf8');
  return { ...result, outputPath: path.join(extracted.jobDir, 'sio-notes.json') };
}
