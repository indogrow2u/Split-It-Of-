---
name: sio-davinci-summary
description: Analyze a video on the active DaVinci Resolve timeline with SIO, summarize it, or draft a timestamped trailer plan from the user's instructions.
---

# SIO analysis and trailer planning for DaVinci Resolve

When the user asks to summarize or plan a trailer for the video currently open in DaVinci Resolve:

1. Use the user's existing DaVinci Resolve connector. Do not create or install an SIO MCP server.
2. Use the Resolve connector's run_script_unsafe tool to load and execute integrations/davinci/start_analysis.py from the SIO package. This script checks local VLM readiness, reads the active timeline's source path, and starts the local SIO CLI in the background.
   - If the user asks for a fresh run, a local-model test, or says not to reuse notes, always start a new analysis job even if notes exist for the same file. Never substitute an older job's notes for that request.
   - If the result has status `setup_required`, tell the user: “One-time setup required: install the video analyzer and download the local vision model.” Include the returned Ollama download link and exact `ollama pull ...` command. Do not claim that a job started, do not poll for a jobId, and do not continue until setup is complete and the user asks again.
3. If the start script reports more than one source video, show the listed filenames and ask which one to summarize. Do not choose one arbitrarily.
4. Save the returned jobId. Use run_script_unsafe to execute integrations/davinci/check_analysis.py, setting SIO_JOB_ID to that value in the script environment before executing the file. When complete, report the vision provider/model and processing timings when present so the user can verify which model ran.
5. If the status is running, tell the user it is still processing and check again later. If it is completed, use its timestamped notes as the visual evidence for the requested summary or trailer plan. Report `selectedFrameCount`, `nearDuplicateFrameCount`, `uniqueFrameCount` (frames actually sent to the VLM), `localVisionRequestCount`, and the largest coverage gap when present. If any candidate frames were budgeted out, say that the VLM did not describe every detected candidate; never claim that every moment or detail was analyzed. Repeated visual descriptions may carry `repeatedAt` or `sameDescriptionAt` timestamps; preserve those when summarizing.
6. If it returns error, report that error and the next required setup action.
7. For summary requests, do not edit the Resolve timeline or export a video.

If preflight returns `setup_required`, show the setup instructions in chat. This is an assistant message, not a custom modal popup; a skill cannot create a Claude UI dialog. The user installs Ollama and downloads the model, then asks for the summary again.

## Writing a summary

- Describe the events shown in the notes in timestamp order. Keep meaningful changes and actions; merge repeated descriptions but preserve all their timestamps.
- The notes describe selected still frames, not every frame or spoken dialogue. Do not claim to know an action or dialogue that the notes do not support.
- Treat uncertain or low-resolution visual descriptions cautiously. Prefer a short neutral statement and say when a detail is unclear; do not turn questionable model guesses into confident story facts. The local vision model can still make mistakes.

## Drafting a trailer plan

When the user asks for a trailer, use their instructions (target length, moments to include, topics or endings to exclude, mood, titles, and music) to select and order moments from the notes. Return a plan containing:

- target trailer length and a short creative direction;
- an ordered list of source timestamp anchors, each with the matching visual description, intended trailer role, suggested screen duration, and source start/end seconds;
- requested exclusions with relevant timestamps when available;
- the estimated total duration.

Use only anchor timestamps present in `time`, `sameDescriptionAt`, or `repeatedAt` in the notes. Each source range must contain its anchor and remain inside the video's duration. A timestamp is a sampled frame, not an exact shot boundary, so choose a short context window around it and do not claim frame-perfect action boundaries. Keep distinct actions even when they happen in a similar-looking scene. A repeated description may be represented once in the plan with its occurrence timestamps retained.

If the user explicitly asks you to make or export the trailer, create `SIO_TRAILER_PLAN` as a Python dictionary with this structure:

~~~python
SIO_TRAILER_PLAN = {
    "title": "Trailer title",
    "targetDurationSeconds": 60,
    "clips": [
        {
            "anchorTime": "00:12:34.000",
            "startSeconds": 752.5,
            "endSeconds": 755.5,
            "description": "What the SIO note shows",
            "role": "opening hook",
        }
    ],
}
~~~

Set `SIO_JOB_ID` to the analysis job ID and run `integrations/davinci/render_trailer.py` through `run_script_unsafe`, with the plan dictionary in the script globals. This creates a new Resolve timeline from the selected source ranges and starts an MP4/H.264 render; it does not overwrite the original timeline. Then run `integrations/davinci/check_trailer_render.py` with the same `SIO_JOB_ID` to report progress and the export path. Keep checking while status is `rendering`; report `outputPath` only when status is `completed` and the file exists. The status helper also restores the source timeline and page when rendering ends. For summary-only requests, never edit the timeline or export a video.

If trailer creation returns an error, report the error and stop. Do not delete a partial timeline or retry repeatedly. The helper verifies that all selected clips were appended before export and uses a unique timeline name on a later retry, so a previous partial timeline can be left untouched.

## Loading the helper in the Resolve tool

The Resolve tool accepts Python source code, so use it to read and execute the helper file. For the start call, the Python source is:

~~~python
import os
from pathlib import Path
root = Path(os.path.expandvars(os.environ.get("SIO_PACKAGE_DIR", r"%USERPROFILE%\OneDrive\Documents\ChatGPT\split it of")))
helper = root / "integrations" / "davinci" / "start_analysis.py"
exec(compile(helper.read_text(encoding="utf-8"), str(helper), "exec"), globals())
~~~

For the status call, set SIO_JOB_ID to the jobId from the start result, then load check_analysis.py the same way:

~~~python
import os
from pathlib import Path
SIO_JOB_ID = "jobId-from-start-result"
root = Path(os.path.expandvars(os.environ.get("SIO_PACKAGE_DIR", r"%USERPROFILE%\OneDrive\Documents\ChatGPT\split it of")))
helper = root / "integrations" / "davinci" / "check_analysis.py"
exec(compile(helper.read_text(encoding="utf-8"), str(helper), "exec"), globals())
~~~

For trailer creation, set both SIO_JOB_ID and SIO_TRAILER_PLAN, then load render_trailer.py using the same `exec(compile(...))` pattern. Example:

~~~python
SIO_JOB_ID = "jobId-from-analysis"
SIO_TRAILER_PLAN = {
    "title": "My Trailer",
    "targetDurationSeconds": 30,
    "clips": [
        {
            "anchorTime": "00:00:03.000",
            "startSeconds": 2.0,
            "endSeconds": 4.0,
            "description": "Description from the matching SIO note",
            "role": "opening hook",
        }
    ],
}
root = Path(os.path.expandvars(os.environ.get("SIO_PACKAGE_DIR", r"%USERPROFILE%\OneDrive\Documents\ChatGPT\split it of")))
helper = root / "integrations" / "davinci" / "render_trailer.py"
exec(compile(helper.read_text(encoding="utf-8"), str(helper), "exec"), globals())
~~~

The example time and description are placeholders: the actual plan must use a timestamp and note from the completed analysis. For render status, set SIO_JOB_ID and load check_trailer_render.py the same way. Poll while it reports `rendering`; give the export link only after it says `completed` and confirms the MP4 exists. This first version joins selected ranges and exports a basic trailer; it does not add title cards, transitions, or music.
