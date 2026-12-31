"""Start a provider-backed edit-plan request for a completed SIO job."""

import json
import os
import shutil
import subprocess
import sys
import uuid
import runpy
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_SIO_ROOT = r"%USERPROFILE%\OneDrive\Documents\ChatGPT\split it of"
SIO_ROOT = Path(globals().get("SIO_PANEL_ROOT") or os.path.expandvars(
    os.environ.get("SIO_PACKAGE_DIR", DEFAULT_SIO_ROOT))).resolve()
JOB_ID = str(globals().get("SIO_JOB_ID", "")).strip()
PROVIDER = str(globals().get("SIO_ASSISTANT_PROVIDER", "")).strip()
USER_INSTRUCTION = str(globals().get("SIO_EDIT_INSTRUCTION", "")).strip()

try:
    job_dir = SIO_ROOT / "output" / "resolve-jobs" / JOB_ID
    metadata_path = job_dir / "job.json"
    if not JOB_ID or not metadata_path.is_file():
        result = {"status": "error", "message": "SIO job data was not found. Run analysis first."}
    else:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        notes_path = Path(metadata.get("notesPath", job_dir / "sio-notes.json"))
        provider_commands = {"Claude Code": "claude", "Codex": "codex", "Google Antigravity": "agy"}
        preferences_path = SIO_ROOT / "output" / "resolve-jobs" / "preferences.json"
        preferences = {}
        try:
            preferences = json.loads(preferences_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
        saved_command = (
            preferences.get("commands", {}).get(PROVIDER)
            or (preferences.get("commandPath") if preferences.get("provider") == PROVIDER else "")
            or ""
        ).strip()
        cli_name = provider_commands.get(PROVIDER, "")
        fallback_candidates = [
            saved_command,
            shutil.which(cli_name + ".exe") if cli_name else None,
            shutil.which(cli_name + ".cmd") if cli_name else None,
            shutil.which(cli_name) if cli_name else None,
            str(Path.home() / "AppData" / "Local" / "agy" / "bin" / "agy.exe") if PROVIDER == "Google Antigravity" else None,
            str(Path.home() / ".local" / "bin" / (cli_name + ".exe")) if cli_name else None,
            str(Path.home() / "AppData" / "Roaming" / "npm" / (cli_name + ".cmd")) if cli_name else None,
        ]
        command_path = next((p for p in fallback_candidates if p and Path(p).is_file()), None)
        if metadata.get("status") not in ("completed", "review_required") or not notes_path.is_file():
            result = {"status": "error", "message": "Wait until SIO analysis and its AI summary are complete before requesting an edit plan."}
        elif PROVIDER not in provider_commands or not command_path:
            result = {"status": "setup_required", "message": "Integrate an installed AI assistant in the SIO panel first."}
        else:
            runtime = SIO_ROOT / "runtime" / "node.exe"
            node_path = str(runtime) if runtime.is_file() else shutil.which("node") or str(Path(os.path.expandvars(r"%ProgramFiles%\nodejs\node.exe")))
            if not Path(node_path).is_file() and not shutil.which("node"):
                result = {"status": "setup_required", "message": "Node.js was not found. Install Node.js and reopen Resolve."}
            else:
                engine = runpy.run_path(str(SIO_ROOT / "integrations" / "davinci" / "edit_timeline.py"))
                identity = engine["source"](resolve, metadata, auto_switch=True)[3]
                if metadata.get("planId") and metadata.get("stage") in ("plan_review", "plan_rejected", "edit_failed"):
                    last = job_dir / ("edit-" + metadata["planId"] + ".json")
                    if last.is_file():
                        metadata["previousPlan"] = json.loads(last.read_text(encoding="utf-8"))
                elif metadata.get("stage") == "edit_applied":
                    metadata.pop("previousPlan", None)
                metadata.update(planSource=identity, planInstruction=USER_INSTRUCTION, planId=uuid.uuid4().hex,
                                planPath=None, planError="", planResult="",
                                analysisEndedAt=metadata.get("analysisEndedAt") or metadata.get("updatedAt"))
                (job_dir / "edit-instructions.txt").write_text(USER_INSTRUCTION, encoding="utf-8")
                metadata.update({"status": "planning", "stage": "edit_plan", "message": "The selected assistant is drafting an edit plan.", "assistantCommand": command_path, "updatedAt": datetime.now(timezone.utc).isoformat()})
                engine["save"](metadata_path, metadata)
                command = [node_path, "--env-file-if-exists=.env", str(SIO_ROOT / "src" / "workflow-worker.js"), "--plan", PROVIDER, str(notes_path), str(job_dir)]
                flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
                with (job_dir / "edit-plan.log").open("w", encoding="utf-8") as log_file:
                    child_env = os.environ.copy()
                    command_key = "SIO_{}_COMMAND".format(
                        PROVIDER.upper().replace(" ", "_")
                    )
                    child_env[command_key] = command_path
                    child = subprocess.Popen(command, cwd=str(SIO_ROOT), env=child_env, stdin=subprocess.DEVNULL, stdout=log_file, stderr=subprocess.STDOUT, close_fds=True, creationflags=flags, start_new_session=(sys.platform != "win32"))
                result = {"status": "planning", "jobId": JOB_ID, "pid": child.pid, "message": "Edit plan generation started."}
except Exception as error:
    if globals().get("metadata", {}).get("status") == "planning" and "engine" in globals():
        metadata.update(status="completed", stage="plan_failed", message="Planning could not start.", planError=str(error))
        engine["save"](metadata_path, metadata)
    result = {"status": "error", "message": "Could not start the edit plan: " + str(error)}
