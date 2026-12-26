"""Retry a failed assistant summary using the saved SIO notes, without rescanning video."""

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_SIO_ROOT = r"%USERPROFILE%\OneDrive\Documents\ChatGPT\split it of"
SIO_ROOT = Path(globals().get("SIO_PANEL_ROOT") or os.path.expandvars(
    os.environ.get("SIO_PACKAGE_DIR", DEFAULT_SIO_ROOT))).resolve()
JOB_ID = str(globals().get("SIO_JOB_ID", "")).strip()
PROVIDER = str(globals().get("SIO_ASSISTANT_PROVIDER", "")).strip()

try:
    job_dir = SIO_ROOT / "output" / "resolve-jobs" / JOB_ID
    metadata_path = job_dir / "job.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8")) if JOB_ID and metadata_path.is_file() else {}
    notes_path = Path(metadata.get("notesPath", job_dir / "sio-notes.json"))
    preferences_path = SIO_ROOT / "output" / "resolve-jobs" / "preferences.json"
    preferences = {}
    try:
        preferences = json.loads(preferences_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pass

    provider_commands = {"Claude Code": "claude", "Codex": "codex", "Google Antigravity": "agy"}
    if not metadata or not notes_path.is_file():
        result = {"status": "error", "message": "Saved SIO notes for this job were not found."}
    elif PROVIDER not in provider_commands:
        result = {"status": "setup_required", "message": "Choose a supported assistant in Resolve before retrying the summary."}
    elif metadata.get("status") != "failed":
        result = {"status": "error", "message": "This SIO job is not waiting for a summary retry."}
    else:
        saved_command = str(preferences.get("commandPath", "")).strip() if preferences.get("provider") == PROVIDER else ""
        command_path = saved_command if saved_command and Path(saved_command).is_file() else shutil.which(provider_commands[PROVIDER])
        runtime = SIO_ROOT / "runtime" / "node.exe"
        node_path = str(runtime) if runtime.is_file() else shutil.which("node") or str(Path(os.path.expandvars(r"%ProgramFiles%\nodejs\node.exe")))
        if not command_path:
            result = {"status": "setup_required", "message": PROVIDER + " command-line app was not found. Reconnect it, then retry."}
        elif not Path(node_path).is_file() and not shutil.which("node"):
            result = {"status": "setup_required", "message": "Node.js was not found. Reinstall the SIO package dependencies, then retry."}
        else:
            metadata.update({
                "status": "summarizing",
                "progress": 94,
                "stage": "ai_summary",
                "message": "Retrying the assistant summary from saved SIO notes.",
                "assistantCommand": command_path,
                "retryStartedAt": globals().get("SIO_REQUESTED_AT") or datetime.now(timezone.utc).isoformat(),
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            })
            metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
            command = [node_path, "--env-file-if-exists=.env", str(SIO_ROOT / "src" / "workflow-worker.js"), "--summary", PROVIDER, str(job_dir)]
            child_env = os.environ.copy()
            command_key = "SIO_{}_COMMAND".format(
                PROVIDER.upper().replace(" ", "_")
            )
            child_env[command_key] = command_path
            creation_flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
            with (job_dir / "summary-retry.log").open("a", encoding="utf-8") as log_file:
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
            result = {"status": "running", "jobId": JOB_ID, "pid": child.pid, "message": "Retrying the AI summary from saved SIO notes."}
except Exception as error:
    result = {"status": "error", "message": "Could not retry the SIO summary: " + str(error)}
