# DaVinci Resolve integration

This integration lets the existing DaVinci Resolve connector in Claude pass the active timeline's source video to the SIO package. SIO remains a normal local Node.js package; this folder does not add an SIO MCP server.

## Resolve workflow window

For new Windows users, see the [packaged installer](../../README.md#windows-test-release-for-resolve-studio). The [workflow panel](workflow-panel/README.md) opens from **Workspace > Workflow Integrations > SIO Video Assistant**. Start Analysis scans one source video. Pause and resume work at checkpoints. After the summary is ready, select Edit plan to request a proposal, revise it, reject it, or approve it to create a separate timeline.

## One-time setup

1. Keep the SIO package on the same computer as DaVinci Resolve.
2. Set SIO_PACKAGE_DIR to the folder containing package.json, or use the default folder in the helper scripts.
3. Install Ollama on the same computer. Run `setup-local-model.ps1`; it starts Ollama if needed and downloads SIO's default local vision model (`qwen3-vl:2b-instruct`, about 1.9 GB). The one-time download needs internet, but image analysis runs locally afterward.
4. Open the video on Resolve's active timeline. The first version accepts a timeline with exactly one unique source video file.

## Start from Claude

Install [sio-davinci-summary.zip](sio-davinci-summary.zip) as a custom Claude skill/plugin and enable it. Keep the existing DaVinci Resolve connector enabled.

Use Resolve's existing run_script_unsafe tool and execute the contents of start_analysis.py. Before starting, it checks whether Ollama is running and the model is downloaded. If not ready, the assistant returns a setup-required message with the download link or exact model command; no analysis job starts. After setup, ask again. When ready, the helper reads the active timeline, finds the source file path, and launches the existing SIO CLI in the background. It does not change the timeline.

The setup-required response is a chat message, not a custom modal popup. A Claude skill can guide the assistant's response, but it cannot create a new Claude UI dialog.

The tool returns a jobId once analysis starts. Save it for the status call.

## Collect the result

Use Resolve's existing run_script_unsafe tool again. Set a variable named SIO_JOB_ID to the returned jobId, then execute the contents of check_analysis.py. While analysis is running it returns running; when complete it returns timestamped visual notes and the path to sio-notes.json.

Claude can use those notes to write the final summary or create an ordered trailer plan from the user's request. For trailer creation, the plan supplies source start/end seconds around SIO timestamp anchors. Resolve creates a separate trailer timeline from those ranges, joins them in the requested order, and renders an MP4/H.264 file under `output/trailers`. The original timeline's clips stay intact. The first version is a basic cut-and-join trailer: it does not add title cards, transitions, or background music.

To start the trailer, Claude runs `render_trailer.py` through Resolve's existing `run_script_unsafe` tool, with `SIO_JOB_ID` and `SIO_TRAILER_PLAN` set in the script globals. The helper checks each planned timestamp and source range against SIO's notes, creates a separate empty timeline, appends clips one at a time, verifies the video clip count, adds an MP4/H.264 render job, and starts the export. It returns a Resolve render-job ID. Claude then runs `check_trailer_render.py` with the same job ID to check progress. The final MP4 is ready only when the helper reports `completed` and the output file exists. If a previous attempt left a partial timeline, the next run uses a unique name; it does not delete earlier timelines.

## Limits of this first integration

- It uses the source file behind the single video on the active timeline. It does not analyze an empty timeline or guess which file to use when several different videos are present.
- Progress is reported as running or completed; the current analyzer does not report a precise percentage.
- Each planned time range must contain a timestamp present in the SIO notes. The helper validates ranges and refuses out-of-bounds timestamps.
- Resolve creates a separate trailer timeline and MP4 export; it does not overwrite the source timeline. The helper tries to restore the source timeline and page after starting the render, and the status helper restores them again when the render reaches a terminal state. The prior render format/codec is restored, but Resolve's scripting API does not expose a complete snapshot of every render setting, so target folder/name and other render-setting fields may remain set to the trailer values.
- On the current Resolve setup, `VideoQuality: "Best"` returns `False` from `SetRenderSettings`; omitting that option lets the MP4/H.264 settings pass. The helper leaves quality at Resolve's default.
- Render time depends on the selected moments, effects, source format, and hardware. The package does not promise that the export will finish within a fixed number of minutes.
- The connector's script runner must allow local process access. If that connector cannot start Node.js, this handoff cannot run through it.
- SIO's current visual-analysis limits and timing limits are described in the main README.
