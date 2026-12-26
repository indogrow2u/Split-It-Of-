"""Start SIO analysis for the single source video on Resolve's active timeline.

Run this script through Resolve's existing run_script_unsafe integration. The
Resolve connector injects the resolve object. This script does not edit the
timeline or create an SIO MCP server.
"""

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path


DEFAULT_SIO_ROOT = r"%USERPROFILE%\OneDrive\Documents\ChatGPT\split it of"
SIO_ROOT = Path(globals().get("SIO_PANEL_ROOT") or os.path.expandvars(
    os.environ.get("SIO_PACKAGE_DIR", DEFAULT_SIO_ROOT))).resolve()
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_VLM_MODEL = "qwen3-vl:2b-instruct"
ASSISTANT_PROVIDER = str(globals().get("SIO_ASSISTANT_PROVIDER", "local")).strip()
REQUESTED_AT = globals().get("SIO_REQUESTED_AT") or datetime.now(timezone.utc).isoformat()


def package_setting(name, default):
    """Read a non-secret SIO setting from process environment or the package .env."""
    value = os.environ.get(name)
    if value:
        return value.strip().strip('"').strip("'")
    env_file = SIO_ROOT / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            key, separator, raw_value = line.partition("=")
            if separator and key.strip() == name:
                return raw_value.strip().strip('"').strip("'")
    return default


def ollama_setup_status(base_url, model):
    """Return None when ready, otherwise a user-readable one-time setup action."""
    try:
        request = urllib.request.Request(base_url.rstrip("/") + "/api/tags", method="GET")
        with urllib.request.urlopen(request, timeout=3) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, json.JSONDecodeError):
        ollama_path = shutil.which("ollama")
        if not ollama_path and sys.platform == "win32":
            usual_ollama = Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe"))
            if usual_ollama.is_file():
                ollama_path = str(usual_ollama)
        if ollama_path:
            try:
                flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
                subprocess.Popen(
                    [ollama_path, "serve"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    creationflags=flags,
                    start_new_session=(sys.platform != "win32"),
                )
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    time.sleep(0.5)
                    request = urllib.request.Request(base_url.rstrip("/") + "/api/tags", method="GET")
                    try:
                        with urllib.request.urlopen(request, timeout=1) as response:
                            payload = json.loads(response.read().decode("utf-8"))
                    except (OSError, urllib.error.URLError, json.JSONDecodeError):
                        continue
                    break
                else:
                    payload = None
            except (OSError, urllib.error.URLError, json.JSONDecodeError, subprocess.SubprocessError):
                payload = None
            if payload is not None:
                available = [item.get("name") or item.get("model") for item in payload.get("models", [])]
                if model not in available:
                    return {
                        "status": "setup_required",
                        "message": "Ollama started, but SIO's local vision model is not downloaded yet.",
                        "setup": {
                            "modelCommand": "ollama pull " + model,
                            "setupScript": str(SIO_ROOT / "integrations" / "davinci" / "setup-local-model.ps1"),
                            "retry": "After the one-time model download finishes, click Start Analysis again.",
                        },
                    }
                return None
        ollama_installed = bool(ollama_path)
        message = (
            "SIO could not start Ollama automatically. Open the Ollama app, then click Start Analysis again."
            if ollama_installed
            else "One-time setup required: install and start Ollama, then download the local vision model."
        )
        return {
            "status": "setup_required",
            "message": message,
            "setup": {
                **({} if ollama_installed else {"ollamaDownload": "https://ollama.com/download"}),
                "modelCommand": "ollama pull " + model,
                "setupScript": str(SIO_ROOT / "integrations" / "davinci" / "setup-local-model.ps1"),
                "retry": "After Ollama is running and the model download finishes, ask for the Resolve timeline summary again.",
            },
        }
    available = [item.get("name") or item.get("model") for item in payload.get("models", [])]
    if model not in available:
        return {
            "status": "setup_required",
            "message": "One-time setup required: the local vision model is not downloaded yet.",
            "setup": {
                "modelCommand": "ollama pull " + model,
                "setupScript": str(SIO_ROOT / "integrations" / "davinci" / "setup-local-model.ps1"),
                "retry": "After the download finishes, ask for the Resolve timeline summary again.",
            },
        }
    return None


def set_result_error(message, **extra):
    global result
    result = {"status": "error", "message": message, **extra}


try:
    timeline = resolve.GetCurrentTimeline()
    if timeline is None:
        set_result_error("Open the video on a DaVinci Resolve timeline, then try again.")
    elif not (SIO_ROOT / "package.json").is_file():
        result = {
            "status": "setup_required",
            "message": "One-time setup required: install the SIO video analyzer on this computer, then connect it to the Resolve integration.",
            "setup": {
                "expectedFolder": str(SIO_ROOT),
                "retry": "After the package is installed and SIO_PACKAGE_DIR points to it, ask for the summary again.",
            },
        }
    else:
        model = package_setting("SIO_LOCAL_VISION_MODEL", DEFAULT_VLM_MODEL)
        ollama_url = package_setting("SIO_LOCAL_VISION_URL", DEFAULT_OLLAMA_URL)
        setup_status = ollama_setup_status(ollama_url, model)
        if setup_status:
            result = setup_status
        else:
            source_files = {}
            for track_index in range(1, timeline.GetTrackCount("video") + 1):
                for item in timeline.GetItemListInTrack("video", track_index) or []:
                    media_item = item.GetMediaPoolItem()
                    properties = media_item.GetClipProperty() if media_item else {}
                    file_path = properties.get("File Path") if isinstance(properties, dict) else None
                    if file_path:
                        source_files[os.path.normcase(os.path.abspath(file_path))] = os.path.abspath(file_path)
    
            if len(source_files) == 0:
                set_result_error("No source video file was found on the active timeline.")
            elif len(source_files) > 1:
                set_result_error(
                    "The active timeline contains more than one source video. SIO stopped so it does not summarize the wrong file.",
                    sourceFiles=list(source_files.values()),
                )
            else:
                video_path = next(iter(source_files.values()))
                if not os.path.isfile(video_path):
                    set_result_error("Resolve returned a video path that cannot be found on this computer.", videoPath=video_path)
                else:
                    runtime = SIO_ROOT / "runtime" / "node.exe"
                    node_path = str(runtime) if runtime.is_file() else shutil.which("node")
                    if not node_path:
                        usual_node = Path(os.path.expandvars(r"%ProgramFiles%\nodejs\node.exe"))
                        if usual_node.is_file():
                            node_path = str(usual_node)
    
                    if not node_path:
                        result = {
                            "status": "setup_required",
                            "message": "One-time setup required: install Node.js 22 or newer so the local video analyzer can run.",
                            "setup": {
                                "download": "https://nodejs.org/en/download",
                                "retry": "After installing Node.js, restart the AI assistant and ask for the summary again.",
                            },
                        }
                    else:
                        node_major = 0
                        try:
                            version = subprocess.run([node_path, "--version"], capture_output=True, text=True, timeout=5)
                            node_major = int(version.stdout.strip().lstrip("v").split(".")[0])
                        except (OSError, ValueError, subprocess.SubprocessError):
                            pass
                        dependencies_ready = all(
                            (SIO_ROOT / "node_modules" / package / "package.json").is_file()
                            for package in ("ffmpeg-static", "tesseract.js")
                        )
                        if node_major < 22:
                            result = {
                                "status": "setup_required",
                                "message": "One-time setup required: SIO needs Node.js 22 or newer.",
                                "setup": {
                                    "download": "https://nodejs.org/en/download",
                                    "retry": "Install Node.js 22 or newer, restart the AI assistant, and ask again.",
                                },
                            }
                        elif not dependencies_ready:
                            result = {
                                "status": "setup_required",
                                "message": "One-time setup required: install the SIO analyzer dependencies.",
                                "setup": {
                                    "command": "npm install",
                                    "workingDirectory": str(SIO_ROOT),
                                    "retry": "After npm install completes, ask for the summary again.",
                                },
                            }
                        else:
                            assistant_commands = {
                                "Claude Code": "claude",
                                "Codex": "codex",
                                "Google Antigravity": "agy",
                            }
                            preferences_path = SIO_ROOT / "output" / "resolve-jobs" / "preferences.json"
                            preferences = {}
                            try:
                                preferences = json.loads(preferences_path.read_text(encoding="utf-8"))
                            except (OSError, json.JSONDecodeError):
                                pass
                            saved_command = str(preferences.get("commandPath", "")).strip() if preferences.get("provider") == ASSISTANT_PROVIDER else ""
                            command_path = saved_command if Path(saved_command).is_file() else shutil.which(
                                assistant_commands.get(ASSISTANT_PROVIDER, "")
                            )
                            if ASSISTANT_PROVIDER not in assistant_commands:
                                result = {
                                    "status": "setup_required",
                                    "message": "Choose a supported assistant in Resolve's AI Assistant setup, then connect its signed-in command-line app for SIO summaries.",
                                }
                            elif not command_path:
                                result = {
                                    "status": "setup_required",
                                    "message": f"{ASSISTANT_PROVIDER} command-line app was not found. Install and sign in to its CLI, then restart Resolve and integrate again.",
                                    "provider": ASSISTANT_PROVIDER,
                                }
                            else:
                                job_id = uuid.uuid4().hex
                                job_dir = SIO_ROOT / "output" / "resolve-jobs" / job_id
                                job_dir.mkdir(parents=True, exist_ok=False)
                                log_path = job_dir / "sio.log"
                                metadata_path = job_dir / "job.json"
                                command = [
                                    node_path,
                                    "--env-file-if-exists=.env",
                                    str(SIO_ROOT / "src" / "workflow-worker.js"),
                                    video_path,
                                    str(job_dir),
                                    ASSISTANT_PROVIDER,
                                ]
                                creation_flags = 0
                                if sys.platform == "win32":
                                    creation_flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP

                                metadata = {
                                    "jobId": job_id,
                                    "status": "running",
                                    "progress": 0,
                                    "stage": "starting",
                                    "message": "Starting the local SIO analyzer.",
                                    "provider": ASSISTANT_PROVIDER,
                                    "assistantCommand": command_path,
                                    "videoPath": video_path,
                                    "timeline": timeline.GetName(),
                                    "sourceTimelineId": timeline.GetUniqueId(),
                                    "sourceProjectId": resolve.GetCurrentProject().GetUniqueId(),
                                    "sourceSize": os.stat(video_path).st_size,
                                    "sourceModified": str(os.stat(video_path).st_mtime_ns),
                                    "startedAt": REQUESTED_AT,
                                    "logPath": str(log_path),
                                }
                                metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
                                child_env = os.environ.copy()
                                if command_path:
                                    command_key = "SIO_{}_COMMAND".format(
                                        ASSISTANT_PROVIDER.upper().replace(" ", "_")
                                    )
                                    child_env[command_key] = command_path
                                with log_path.open("w", encoding="utf-8") as log_file:
                                    child = subprocess.Popen(
                                        command,
                                        cwd=str(SIO_ROOT),
                                        env=child_env,
                                        stdin=subprocess.DEVNULL,
                                        stdout=log_file,
                                        stderr=subprocess.STDOUT,
                                        close_fds=True,
                                        creationflags=creation_flags,
                                        start_new_session=(sys.platform != "win32"),
                                    )

                                result = {
                                    "status": "running",
                                    "pid": child.pid,
                                    "jobId": job_id,
                                    "videoPath": video_path,
                                    "timeline": timeline.GetName(),
                                    "provider": ASSISTANT_PROVIDER,
                                    "message": "SIO is analyzing locally; the selected assistant will summarize the timestamped notes when visual analysis finishes.",
                                }
except Exception as error:
    set_result_error(f"Could not start SIO from DaVinci Resolve: {error}")
