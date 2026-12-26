# SIO Video Analyzer

## Windows test release for Resolve Studio

Download [SIO Setup.exe](site/downloads/SIO-Setup.exe) or the [Windows ZIP with instructions](dist/SIO-Video-Assistant-Windows.zip). If you downloaded the ZIP, select **Extract All** first. Save your project, close Resolve Studio, open the executable and select **Install**. Setup reuses compatible Node.js with npm, or installs a private x64 Node.js 24 runtime. It installs the analyzer and its dependencies, installs or starts Ollama, retrieves the missing Qwen model and verifies the Resolve panel. Only the shared panel copy needs administrator access. The smaller workflow panel ZIP only updates an existing development installation.

The analyzer uses local Ollama vision and English OCR. Summaries and proposed cuts use the selected assistant, which may send text notes and instructions to its online service. The release includes no personal settings or saved jobs.

To rebuild on Windows, run `python scripts/build-windows.py` with the .NET Framework x64 C# compiler available. The builder embeds an allowlisted payload with a file manifest. Use `SIO Setup.exe --check` to verify extraction and file integrity without installing anything. Run `test/windows-setup.ps1` in Windows PowerShell to simulate downloads, first installation, repeat setup, and rejection of a corrupt download or unexpected publisher. The build is unsigned. Test fresh installation and upgrades on a clean Windows PC before public release.

SIO's analysis core accepts a local video path. The core does not depend on a particular video editor. An editor integration only needs to pass the source file path to SIO.

## Fast local captions on Windows

With `SIO_FAST_LOCAL=1`, the default local endpoint, single JPEG inputs and
`qwen3-vl:2b-instruct`, SIO starts Ollama's bundled llama-server on a temporary
authenticated loopback port using the installed weights and CUDA 12 backend.
Ollama still needs to be running for the model check. SIO closes its own
worker when captioning finishes. Unsupported installations fall back to the
normal Ollama endpoint. Set `SIO_FAST_LOCAL=0` for standard processing.

The fast runner uses a 144-token minimum and 1024-token maximum for vision.
This avoids upscaling small frames as much as the standard 1024-token minimum
observed on the test machine. Frame selection is unchanged. Captions can
differ, especially for small text, identifiers and fine details. The first
ten seconds and final selection use a prompt that emphasizes visible titles.

Fast captions are stored as plain text in `output/.sio-captions` under the
configured output root. Identical JPEG bytes, model digest and prompt variant
can reuse a caption. OCR and selection run again. Use `captionCache: false`
in analyzeVideo for a fresh benchmark. Look at `processing.exactCaptionCacheHits`,
`processing.localVisionRequestCount` and `analysisSettings.visionProvider` in
the JSON to distinguish repeated runs from fresh ones. A reused caption can
also repeat an earlier mistake.

## Grouping and event detection

SIO scores every decoded frame. After duplicate checks, clips under one
minute keep all distinct candidates. Auto grouping evaluates each stretch
independently. A candidate stays if skipping it would exceed the local
coverage interval. In denser stretches SIO compares color distributions,
changes across 48 small regions and image sharpness. It measures unusual
changes against the median of nearby changes within two sampling intervals.
It also protects isolated views in the first minute and checks omitted
spans against both retained neighbors to recover distinct short inserts.
The opening, ending, returns, abrupt transitions and short visual excursions
get priority. When a protected transition is blurry, SIO also looks for a
clearer neighbor within half a second. These rules measure visual change,
not whether a person or event matters to the story.

Between these points SIO favors clear, visually different frames, constraining
the gap to the sampling interval plus 50 ms where candidates exist. The
default interval is at most six seconds. This is not a fixed image budget.
Representatives and protected changes use the same captioning model.
An extra OCR pass checks the bottom center of grouped-out images for bright
English text while vision runs. It can miss faint, non-English or off-center
text. SIO labels these observations as unverified on-screen text, separately
from visual descriptions. Neither step analyzes audio.

Each output folder contains a selection.json audit for every candidate.
The reason grouped_out means the frame was not visually described. It does
not mean it was a duplicate. The JSON notes include the actual gap between
observations, group counts and a groupedText field with OCR results or errors.
The OCR pass overlaps vision, so its duration is not additive.

Set SIO_EVENT_GROUPING=off, use --no-grouping, or pass eventGrouping: false to analyze all distinct
candidates. An explicit sampleSeconds also disables auto grouping. Set
SIO_CAPTION_CACHE=off in the workflow worker for a fresh timing test.
Run node --test to exercise grouping, coverage and duplicate handling.

For a local review page, run `node src/coverage-report.js "path/to/completed/job"`
with the directory containing job.json. Open coverage.html beside selection.json.
Keep its frames subfolder in place. The page displays local stills, notes and
summary text without external requests.

## Current pipeline

1. FFmpeg checks the video duration.
2. FFmpeg scores every resized frame. SIO keeps the first and last decoded pictures, strong changes, moderate changes after a short gap and periodic samples. It leaves the source video unchanged.
3. SIO compares neighboring selections as 64×36 color thumbnails. It keeps a new sample if two pixels change by at least 32 levels in any color channel, even when the average difference is small. It records repeat timestamps for exact or near duplicates.
4. Ollama captions each retained still independently with the laptop settings below. SIO retries empty or truncated captions and pairs each description with the original timestamp. Processing multiple images in one request can cause the model to mix up subjects across frames.
5. Tesseract.js reads visible English text from the selected stills using parallel workers.
6. SIO merges matching normalized descriptions when their detected text also matches, while keeping the repeated timestamps. This keeps repeated content out of Claude's notes without erasing when it appeared.
7. SIO saves timestamped notes and processing times in `sio-notes.json`. Claude can turn those notes into the final written summary or edit plan.

The visual-change threshold, coverage interval, frame width, local model, vision batch size and worker counts can be changed in the `analyzeVideo` function options or CLI. The package does not create physical video clips; it records frame timestamps. It does not transcribe speech.

## Editor support design

The same public function is used for any editor:

```js
import { analyzeVideo } from 'sio-video-analyzer';

const notes = await analyzeVideo('C:/Videos/movie.mp4');
```

DaVinci Resolve, Premiere Pro, CapCut, Shotcut, or another editor can use the same core when its connector can pass the original video path. Editor-specific connection code belongs in an adapter and is kept separate from `src/video-reader.js`.

## DaVinci Resolve

The first editor adapter is in [integrations/davinci](integrations/davinci/README.md). It uses the existing Resolve connector to read the active timeline's source path and start the local SIO CLI. Analysis alone does not modify the timeline. When asked to make a trailer, Claude can use the timestamped notes to select clips; a Resolve helper builds a separate cut-and-join timeline and exports it as MP4/H.264. This first trailer version does not add titles, transitions, or music.

## Requirements

- Node.js 22 or newer
- [Ollama](https://ollama.com/download) installed and running on this computer
- A vision model downloaded once into Ollama (the default is `qwen3-vl:2b-instruct`, about 1.9 GB)
- Internet access for the one-time model download and, if not already cached, Tesseract's English language data

## Install dependencies

In VS Code's terminal, run:

```powershell
npm install
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

Download the default local vision model once:

```powershell
ollama pull qwen3-vl:2b-instruct
```

Ollama normally stays available as a local service. If your model or local URL differs, set these variables in `.env` (which is ignored by Git):

```env
SIO_LOCAL_VISION_URL=http://127.0.0.1:11434
SIO_LOCAL_VISION_MODEL=qwen3-vl:2b-instruct
SIO_LOCAL_VISION_CONTEXT=2048
SIO_LOCAL_VISION_BATCH_SIZE=1
SIO_LOCAL_VISION_CONCURRENCY=1
```

If `.env` already exists, add the SIO variables to it; do not replace the file.

## Analyze a video file

```powershell
npm start -- "C:\Users\Krishna\Downloads\video.mp4"
```

By default, FFmpeg scores frames at up to 512 pixels wide. SIO keeps scores of 0.10 or higher and also scores of 0.055 or higher after 1.5 seconds without a selection. An explicit scene threshold replaces both triggers. The default baseline is 600 frames per hour, with a minimum budget of 24 and a minimum interval of 2 seconds. This gives a target interval of 2 to 6 seconds, rounded to the next available frame. Actual model calls depend on visual changes and repeats. A tail seek checks the final video frame separately. The JSON coverage fields report the largest gap between selections, the last selected time and the remaining container duration. Denser sampling increases processing time.

For denser visual coverage, sample every 1 second and use a larger frame width:

```powershell
npm start -- "C:\Users\Krishna\Downloads\video.mp4" --sample-seconds 1 --frame-width 1024
```

For a faster, less detailed scan, sample every 10 seconds:

```powershell
npm start -- "C:\Users\Krishna\Downloads\video.mp4" --sample-seconds 10
```

Other tuning options are `--scene-threshold 0.10`, `--sample-seconds 30`, `--frame-width 512`, `--vision-batch-size 1`, `--vision-concurrency 2`, `--ocr-workers 4`, `--vision-model qwen3-vl:2b-instruct`, and `--vision-url http://127.0.0.1:11434`. In this version `--max-visual-frames` and `--max-visual-frames-per-hour` set the baseline coverage interval; they do not discard additional frames that pass the visual-change threshold. Lowering the threshold or tightening the coverage interval can increase the number of model requests and processing time.

You can also analyze a prepared list of stills by passing a JSON manifest, for example `frames.example.json`:

```powershell
npm start -- .\frames.example.json
```

## Important scope and limits

- This is an early implementation of the shared file-based core, not a finished editor connector for every application.
- SIO scores every decoded frame using FFmpeg's normalized scene-change metric on the resized image, and keeps scores at or above 0.10 plus periodic coverage frames. A normalized score of 0.10 is an algorithm score; it does not literally mean that exactly 10% of pixels changed. This is the initial threshold and should be tuned against representative videos.
- SIO checks exact image matches across the video and near matches between neighboring selections using 64x36 RGB thumbnails. It protects local changes and sends a distinct last image for analysis even if the difference is subtle. Exact repeats retain their timestamps.
- Text-level duplicate merging happens after frame descriptions are generated. It makes Claude's input shorter, but does not reduce the earlier VLM time by itself; pre-analysis image deduplication is what can reduce vision requests.
- The periodic coverage frames help represent gradual changes, while score-selected frames capture larger frame-to-frame changes. A brief action can still be missed if it is too subtle at the resized resolution or if the model misdescribes the selected still.
- Caption matching ignores a leading English article, capitalization and caption punctuation. Differences in retained OCR text keep notes separate. English OCR words below confidence 65 are filtered when word data is available. This can lose faint text. The assistant receives repeat times and groups related actions in its summary.
- Model descriptions and OCR can miss details. This method cannot guarantee that every tiny visual detail is captured, because it analyzes selected stills rather than every frame continuously.
- Local inference has no per-request API charge or hosted-model quota, but it still uses the computer's CPU/GPU, memory, electricity, and disk space. The earlier 5:54 one-hour measurement used the old 120-frame hard cap and does not predict this all-frame-scored selection flow. Benchmark the new flow on representative footage before claiming a one-hour processing time.
- Claude can automatically call the package only through a connector/adapter that can start local code and supply the video path. Editors do not all provide the same integration.
