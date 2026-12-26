#!/usr/bin/env node

import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { analyzeFrames, analyzeVideo } from './index.js';

async function main() {
  const args = process.argv.slice(2);
  const inputPath = args[0];
  if (!inputPath) {
    throw new Error('Give the path to a video file. Example: npm start -- "C:\\Videos\\movie.mp4"');
  }

  const options = {};
  for (let index = 1; index < args.length; index += 1) {
    const option = args[index];
    const value = args[index + 1];
    if (option === '--no-grouping') {
      options.eventGrouping = false;
    } else if (option === '--sample-seconds') {
      options.sampleSeconds = Number(value);
      index += 1;
    } else if (option === '--scene-threshold') {
      options.sceneThreshold = Number(value);
      index += 1;
    } else if (option === '--frame-width') {
      options.frameWidth = Number(value);
      index += 1;
    } else if (option === '--max-visual-frames') {
      options.maxVisualFrames = Number(value);
      index += 1;
    } else if (option === '--max-visual-frames-per-hour') {
      options.maxVisualFramesPerHour = Number(value);
      index += 1;
    } else if (option === '--vision-model') {
      options.localVisionModel = value;
      index += 1;
    } else if (option === '--vision-url') {
      options.localVisionUrl = value;
      index += 1;
    } else if (option === '--output-root') {
      options.outputRoot = value;
      index += 1;
    } else if (option === '--vision-batch-size') {
      options.visionBatchSize = Number(value);
      index += 1;
    } else if (option === '--vision-concurrency') {
      options.visionConcurrency = Number(value);
      index += 1;
    } else if (option === '--ocr-workers') {
      options.ocrWorkers = Number(value);
      index += 1;
    } else {
      throw new Error(`Unknown option: ${option}`);
    }
  }

  let result;
  if (path.extname(inputPath).toLowerCase() === '.json') {
    const manifestText = await readFile(inputPath, 'utf8');
    const manifest = JSON.parse(manifestText);
    if (!Array.isArray(manifest.frames) || manifest.frames.length === 0) {
      throw new Error('A frame manifest must contain a non-empty "frames" array.');
    }
    result = { frames: await analyzeFrames(manifest.frames, options) };
  } else {
    result = await analyzeVideo(inputPath, options);
  }

  process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
}

main().catch((error) => {
  console.error(`SIO could not finish: ${error.message}`);
  process.exitCode = 1;
});
