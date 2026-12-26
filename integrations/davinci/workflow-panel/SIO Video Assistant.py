"""SIO Resolve panel: local analysis plus a signed-in assistant CLI adapter."""

import json
import ctypes
import re
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_SIO_ROOT = r"%USERPROFILE%\OneDrive\Documents\ChatGPT\split it of"
INSTALLED_ROOT = Path(os.path.expandvars(r"%LOCALAPPDATA%\SIO Video Assistant"))
if (INSTALLED_ROOT / ".sio-install").is_file():
    DEFAULT_SIO_ROOT = str(INSTALLED_ROOT)
SIO_ROOT = Path(os.path.expandvars(os.environ.get("SIO_PACKAGE_DIR", DEFAULT_SIO_ROOT))).resolve()
START_HELPER = SIO_ROOT / "integrations" / "davinci" / "start_analysis.py"
RETRY_SUMMARY_HELPER = SIO_ROOT / "integrations" / "davinci" / "retry_summary.py"
PLAN_HELPER = SIO_ROOT / "integrations" / "davinci" / "start_edit_plan.py"
ASSISTANT_SETUP_HELPER = (
    Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    / "Blackmagic Design"
    / "DaVinci Resolve"
    / "Support"
    / "Workflow Integration Plugins"
    / "open-ai-assistant-setup.ps1"
)
JOBS_DIR = SIO_ROOT / "output" / "resolve-jobs"
PREFERENCES_PATH = JOBS_DIR / "preferences.json"
PROVIDER_COMMANDS = {"Claude Code": "claude", "Codex": "codex", "Google Antigravity": "agy"}
ACTIVE_JOB_ID = ""
LAST_REFRESH = 0
DISPLAYED_JOB = None
SHOW_DETAILS = False
DETAIL_TEXT = ""
SUMMARY_TEXT = ""
INTEGRATED = False
CURRENT_PROVIDER = ""
INTEGRATION_PROCESS = None
INTEGRATION_STARTED_AT = 0.0
SETUP_STATE = None
CHOICE_CONTROLS = ("choiceTitle", "choiceInfo", "useClaude", "useCodex", "useAgy",
                   "choiceStatus", "cancelChoice", "choiceSpace")
MAIN_CONTROLS = ("toolbar", "job", "progress", "status", "tabs", "summary", "plan",
                 "presetRow", "requestRow", "decisionRow", "deliveryRow")
PRESETS = {
    "highlights": ("Highlights", "Keep the strongest distinct moments in story order."),
    "teaser": ("30s teaser", "Make a 30-second teaser with a strong opening and no spoilers."),
    "trailer": ("60s trailer", "Make a 60-second trailer with a hook, rising action and a memorable finish."),
}
SETUP_ACTIONS = ("integrate", "start", "pauseResume", "summaryTab", "toggleDetails", "planTab",
                 "instruction", "editPlan", "approve", "reject", "preview", "export", "destination") + tuple(PRESETS)
DELIVERING = False
PLAYER = None
PLAYER_PATH = None
PANEL_HANDLE = 0
PANEL_PID = 0
OUTPUT_FILE = None


def panel_handle():
    # Resolve may host Fusion UI and the Python interpreter in different processes.
    user = ctypes.windll.user32
    user.FindWindowW.restype = ctypes.c_void_p
    handle = user.FindWindowW(None, "SIO Video Assistant")
    pid = ctypes.c_ulong()
    if not handle or not user.GetWindowThreadProcessId(ctypes.c_void_p(handle), ctypes.byref(pid)):
        raise RuntimeError("Could not locate the SIO playback window.")
    return handle, pid.value


def delivery_controls(busy):
    global DELIVERING
    DELIVERING = busy
    for key in ("preview", "export", "destination", "editPlan", "start", "integrate"):
        items[key].Enabled = not busy
    items["start"].Enabled = not busy and INTEGRATED


def delivery_call(mode, directory=""):
    return run_helper(PLAN_HELPER.with_name("delivery.py"), {
        "SIO_DELIVERY": mode, "SIO_DIRECTORY": directory, "SIO_FOLDER": job_directory(),
    })


def start_delivery(mode):
    global PANEL_HANDLE, PANEL_PID
    if DELIVERING or PLAYER is not None:
        return
    try:
        directory = ""
        if mode == "preview":
            PANEL_HANDLE, PANEL_PID = panel_handle()
        else:
            directory = fusion.RequestDir()
            if not directory:
                return
        delivery_controls(True)
        items["status"].Text = "Preparing the edited timeline..."
        result = delivery_call(mode, str(directory))
        if result.get("status") != "rendering":
            raise RuntimeError(result.get("message", "Render could not start."))
    except Exception as error:
        delivery_controls(False)
        output_message(str(error))


def output_message(text):
    show_view("summary")
    items["status"].Text = text[:72]
    items["summary"].PlainText = text
    items["summary"].Hidden = False
    items["plan"].Hidden = True
    items["summaryTab"].Enabled = True
    items["planTab"].Enabled = True
    items["toggleDetails"].Enabled = bool(DETAIL_TEXT)


def poll_delivery():
    global PLAYER, OUTPUT_FILE, PLAYER_PATH
    if PLAYER is not None:
        code = PLAYER.poll()
        if code is None:
            return
        PLAYER = None
        if PLAYER_PATH:
            try:
                PLAYER_PATH.unlink()
            except OSError:
                pass
            PLAYER_PATH = None
        delivery_controls(False)
        if code:
            output_message("Preview player could not open. See preview.log in the SIO job folder.")
        else:
            items["status"].Text = "Preview closed. Export MP4 when ready."
        return
    result = delivery_call("poll")
    status = result.get("status")
    if status == "away":
        items["status"].Text = result["message"]
        return
    if status == "rendering":
        label = "Preparing preview" if result["mode"] == "preview" else "Exporting MP4"
        items["status"].Text = "{}   {}%".format(label, result.get("percent", 0))
        return
    delivery_controls(False)
    if status != "complete":
        output_message(result.get("message", "Render failed."))
    elif result["mode"] == "export":
        OUTPUT_FILE = Path(result["path"])
        items["destination"].Hidden = False
        items["destination"].Enabled = True
        output_message("MP4 exported.\n\n" + str(OUTPUT_FILE))
    else:
        try:
            if not PANEL_HANDLE:
                raise RuntimeError("Preview prepared. Click Preview again to reopen the player.")
            script = PLAN_HELPER.with_name("preview.ps1")
            with (job_directory() / "preview.log").open("w") as log:
                PLAYER = subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-STA",
                    "-ExecutionPolicy", "Bypass", "-File", str(script), str(PANEL_HANDLE),
                    str(PANEL_PID), result["path"]], stdout=log, stderr=log,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            delivery_controls(True)
            PLAYER_PATH = Path(result["path"])
            items["status"].Text = "Playing preview..."
        except Exception as error:
            output_message(str(error))


def open_destination(_event):
    if OUTPUT_FILE and OUTPUT_FILE.is_file():
        os.startfile(str(OUTPUT_FILE.parent))
    else:
        items["status"].Text = "Export an MP4 first."


def read_json(file_path):
    try:
        return json.loads(Path(file_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def run_helper(helper_path, extra_globals):
    if not helper_path.is_file():
        return {"status": "setup_required", "message": "SIO helper is missing: " + str(helper_path)}
    helper_globals = {"resolve": resolve, "SIO_PANEL_ROOT": str(SIO_ROOT), **extra_globals}
    try:
        source = helper_path.read_text(encoding="utf-8")
        exec(compile(source, str(helper_path), "exec"), helper_globals)
        return helper_globals.get("result", {"status": "error", "message": "SIO returned no result."})
    except Exception as error:
        return {"status": "error", "message": str(error)}


def selected_provider():
    return CURRENT_PROVIDER


APPX_CODEX_CACHE = {"checked": False, "path": None}


def find_codex_app_cli():
    if APPX_CODEX_CACHE["checked"]:
        return APPX_CODEX_CACHE["path"]
    APPX_CODEX_CACHE["checked"] = True
    if os.name != "nt":
        return None
    try:
        completed = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-AppxPackage -Name 'OpenAI.Codex' -ErrorAction SilentlyContinue | "
                "ForEach-Object { Join-Path $_.InstallLocation 'app\\resources\\codex.exe' }",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for line in completed.stdout.splitlines():
            candidate = line.strip()
            if candidate and Path(candidate).is_file():
                APPX_CODEX_CACHE["path"] = candidate
                return candidate
    except Exception:
        pass
    return None


def provider_command(name):
    preferences = read_json(PREFERENCES_PATH) or {}
    saved = preferences.get("commands", {}).get(name)
    if preferences.get("provider") == name:
        saved = preferences.get("commandPath") or saved
    command = PROVIDER_COMMANDS[name]
    candidates = [saved, shutil.which(command + ".exe"), shutil.which(command + ".cmd"),
                  Path.home() / ".local" / "bin" / (command + ".exe"),
                  Path.home() / "AppData" / "Local" / "agy" / "bin" / (command + ".exe"),
                  Path.home() / "AppData" / "Roaming" / "npm" / (command + ".cmd")]
    found = next((str(path) for path in candidates if path and Path(path).is_file()), None)
    if found:
        return found
    if name == "Codex":
        return find_codex_app_cli()
    return None


def show_choices(exit_code):
    # Switch pages inside this window. Never insert a row into the live toolbar.
    for key in MAIN_CONTROLS:
        items[key].Hidden = True
    for key in CHOICE_CONTROLS:
        items[key].Hidden = False
    items["choiceInfo"].Text = (
        "Choose the assistant that will write summaries and edit plans."
        if exit_code == 0 else
        "Resolve setup could not be verified. You can still choose an installed assistant."
        if exit_code != 2 else
        "Choose a signed-in assistant for summaries and edit plans.")
    items["choiceStatus"].Text = "Current assistant: " + (CURRENT_PROVIDER or "None")
    for key, name in (("useClaude", "Claude Code"), ("useCodex", "Codex"), ("useAgy", "Google Antigravity")):
        items[key].Text = name if provider_command(name) else name + " (CLI unavailable)"
    refresh_layout()


def pick_assistant(name):
    global INTEGRATED, CURRENT_PROVIDER
    command = provider_command(name)
    if not command:
        items["choiceStatus"].Text = "Install and sign in to " + name + " CLI, then choose it again."
        return
    try:
        preferences = read_json(PREFERENCES_PATH) or {}
        commands = preferences.setdefault("commands", {})
        if preferences.get("provider") and preferences.get("commandPath"):
            commands[preferences["provider"]] = preferences["commandPath"]
        commands[name] = command
        preferences.update(provider=name, commandPath=command)
        JOBS_DIR.mkdir(parents=True, exist_ok=True)
        temp = PREFERENCES_PATH.with_suffix("." + str(time.time_ns()) + ".tmp")
        temp.write_text(json.dumps(preferences, indent=2), encoding="utf-8")
        os.replace(temp, PREFERENCES_PATH)
    except OSError as error:
        items["choiceStatus"].Text = "Could not save assistant choice: " + str(error)
        return
    CURRENT_PROVIDER = name
    INTEGRATED = True
    finish_selection(name + " will write new summaries and edit plans.")


def finish_selection(message):
    global SETUP_STATE
    if SETUP_STATE is None:
        return
    for key in CHOICE_CONTROLS:
        items[key].Hidden = True
    visibility, actions = SETUP_STATE
    for key, hidden in visibility.items():
        items[key].Hidden = hidden
    for key, enabled in actions.items():
        items[key].Enabled = enabled
    SETUP_STATE = None
    items["connection"].Text = CURRENT_PROVIDER or "No assistant"
    items["status"].Text = message
    items["integrate"].Enabled = True
    items["start"].Enabled = INTEGRATED
    items["editPlan"].Enabled = INTEGRATED and bool(ACTIVE_JOB_ID) and (read_json(job_directory() / "job.json") or {}).get("status") in ("completed", "review_required")
    items["pauseResume"].Enabled = items["pauseResume"].Text == "Retry Summary" and INTEGRATED
    refresh_layout()


def on_integrate_clicked(_event):
    global INTEGRATION_PROCESS, INTEGRATION_STARTED_AT, SETUP_STATE
    if SETUP_STATE is not None or DELIVERING:
        return
    SETUP_STATE = ({key: items[key].Hidden for key in MAIN_CONTROLS},
                   {key: items[key].Enabled for key in SETUP_ACTIONS})
    if not ASSISTANT_SETUP_HELPER.is_file():
        show_choices(1)
        items["choiceInfo"].Text = "Resolve setup helper missing. Choose an installed assistant or cancel."
        return
    try:
        INTEGRATION_PROCESS = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ASSISTANT_SETUP_HELPER), str(SIO_ROOT)],
            cwd=str(SIO_ROOT),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        INTEGRATION_STARTED_AT = time.time()
        for key in SETUP_ACTIONS:
            items[key].Enabled = False
        items["connection"].Text = "Setup"
        items["status"].Text = "Opening Resolve setup. Click OK there, then choose your assistant here."
    except Exception as error:
        INTEGRATION_PROCESS = None
        INTEGRATION_STARTED_AT = 0.0
        show_choices(1)
        items["choiceInfo"].Text = "Could not open Resolve setup. " + str(error)[:95]


def on_start_clicked(_event, retry=False):
    global ACTIVE_JOB_ID, LAST_REFRESH
    requested_at = datetime.now(timezone.utc).isoformat()
    if not INTEGRATED:
        items["status"].Text = "Choose and sign in to a supported assistant CLI, then restart Resolve so SIO can use it for the written summary."
        return
    provider = selected_provider()
    existing_folder = job_directory()
    existing_state = read_json(existing_folder / "job.json") if existing_folder else None
    existing_notes = existing_state.get("notesPath") if existing_state else None
    if retry and existing_state and existing_state.get("status") == "failed" and existing_notes and Path(existing_notes).is_file():
        items["start"].Enabled = False
        items["pauseResume"].Enabled = False
        items["status"].Text = "Retrying the AI summary from the saved SIO notes."
        result = run_helper(RETRY_SUMMARY_HELPER, {
            "SIO_JOB_ID": ACTIVE_JOB_ID,
            "SIO_REQUESTED_AT": requested_at,
            "SIO_ASSISTANT_PROVIDER": provider,
        })
        if result.get("status") == "running":
            show_summary("Retrying the AI summary from saved timestamped observations.")
            LAST_REFRESH = 0
            refresh_job()
        else:
            items["start"].Enabled = True
            items["pauseResume"].Enabled = True
            items["status"].Text = result.get("message", "SIO could not retry the assistant summary.")
        return
    items["start"].Text = "Start Analysis"
    items["start"].Enabled = False
    items["status"].Text = "Starting local SIO analysis..."
    result = run_helper(START_HELPER, {"SIO_ASSISTANT_PROVIDER": provider, "SIO_REQUESTED_AT": requested_at})
    if result.get("status") == "running":
        ACTIVE_JOB_ID = str(result.get("jobId", ""))
        items["instruction"].Text = ""
        hide_controls("deliveryRow")
        set_video_label(Path(result["videoPath"]).name)
        items["pauseResume"].Text = "Pause"
        items["status"].Text = result.get("message", "Analysis started.")
        items["pauseResume"].Enabled = True
        items["editPlan"].Enabled = False
        hide_controls("decisionRow")
        items["plan"].PlainText = ""
        display_notes(None)
        show_summary("Analysis is running. Progress and results will appear here.")
        LAST_REFRESH = 0
        refresh_job()
    else:
        items["status"].Text = result.get("message", "SIO could not start.")
        items["start"].Enabled = True


def job_directory():
    if not ACTIVE_JOB_ID:
        return None
    return JOBS_DIR / ACTIVE_JOB_ID


def on_pause_resume_clicked(_event):
    folder = job_directory()
    if folder is None:
        return
    if items["pauseResume"].Text == "Retry Summary":
        on_start_clicked(_event, retry=True)
        return
    pause_file = folder / "pause.requested"
    try:
        if pause_file.exists():
            pause_file.unlink()
            items["pauseResume"].Text = "Pause"
            items["status"].Text = "Resume requested. SIO will continue at its next safe checkpoint."
        else:
            pause_file.write_text("pause requested", encoding="utf-8")
            items["pauseResume"].Text = "Resume"
            items["status"].Text = "Pause requested. Current frame/model operation will finish before pausing."
    except OSError as error:
        items["status"].Text = "Could not change pause state: " + str(error)


def instruction_changed(_event=None):
    if REVIEW_TOKEN and SETUP_STATE is None:
        unchanged = str(items["instruction"].Text or "").strip() == REVIEW_INSTRUCTION
        items["approve"].Enabled = unchanged
        items["editPlan"].Text = "Get Edit Plan" if unchanged else "Revise plan"
        items["status"].Text = ("Review the cuts before creating a new timeline." if unchanged else
                                "Instructions changed. Revise the plan before approving it.")


def choose_preset(key):
    if SETUP_STATE is not None or DELIVERING or not items["editPlan"].Enabled:
        return
    draft = str(items["instruction"].Text or "").strip()
    for _, prefix in PRESETS.values():
        if draft == prefix or draft.startswith(prefix + " "):
            draft = draft[len(prefix):].strip()
            break
    items["instruction"].Text = (PRESETS[key][1] + " " + draft).strip()
    if not REVIEW_TOKEN:
        items["status"].Text = "Customize the instructions below, then click Get Edit Plan."
    instruction_changed()


def on_edit_plan_clicked(_event):
    global REVIEW_TOKEN
    folder = job_directory()
    if folder is None:
        return
    items["editPlan"].Enabled = False
    items["status"].Text = "Starting edit-plan request..."
    result = run_helper(PLAN_HELPER, {
        "SIO_JOB_ID": ACTIVE_JOB_ID,
        "SIO_ASSISTANT_PROVIDER": selected_provider(),
        "SIO_EDIT_INSTRUCTION": str(items["instruction"].Text or "").strip(),
    })
    items["status"].Text = result.get("message", "Edit-plan request did not start.")
    items["editPlan"].Enabled = result.get("status") != "planning"
    if result.get("status") == "planning":
        REVIEW_TOKEN = ""
        items["editPlan"].Text = "Get Edit Plan"
        hide_controls("deliveryRow")
        show_view("plan")
        hide_controls("decisionRow")
        items["start"].Enabled = False
        items["instruction"].Enabled = False
        items["plan"].PlainText = "Drafting source cuts from your saved analysis..."


REVIEW_TOKEN = ""
REVIEW_INSTRUCTION = ""


def plan_action(action):
    return run_helper(PLAN_HELPER.with_name("edit_timeline.py"), {
        "SIO_JOB_FOLDER": job_directory(), "SIO_PLAN_ACTION": action,
        "SIO_TOKEN": REVIEW_TOKEN, "SIO_INSTRUCTION": str(items["instruction"].Text or ""),
    })


def decide_plan(action):
    global LAST_REFRESH, DISPLAYED_JOB
    if not REVIEW_TOKEN:
        return
    items["approve"].Enabled = items["reject"].Enabled = False
    items["status"].Text = "Building a new timeline..." if action == "approve" else "Rejecting plan..."
    response = plan_action(action)
    if response.get("status") in ("edit_applied", "edit_failed", "plan_rejected"):
        LAST_REFRESH = 0
        DISPLAYED_JOB = None
        refresh_job()
    else:
        items["approve"].Enabled = items["reject"].Enabled = True
        items["status"].Text = response.get("message", "Review the plan again.")


def on_approve_clicked(_event):
    decide_plan("approve")


def on_reject_clicked(_event):
    decide_plan("reject")


def refresh_job(_event=None):
    global REVIEW_TOKEN, REVIEW_INSTRUCTION, OUTPUT_FILE
    global LAST_REFRESH, INTEGRATION_PROCESS, INTEGRATION_STARTED_AT, DISPLAYED_JOB
    now = time.time()
    if now - LAST_REFRESH < 0.8:
        return
    LAST_REFRESH = now
    if DELIVERING:
        poll_delivery()
        return
    if INTEGRATION_PROCESS is not None:
        exit_code = INTEGRATION_PROCESS.poll()
        if exit_code is None:
            if now - INTEGRATION_STARTED_AT >= 18:
                items["status"].Text = "Waiting for Resolve. Close its setup dialog to continue."
            return
        INTEGRATION_PROCESS = None
        show_choices(exit_code)
        return
    if SETUP_STATE is not None:
        return
    folder = job_directory()
    if folder is None:
        return
    state = read_json(folder / "job.json")
    if not state:
        return
    status = state.get("status", "running")
    progress = state.get("progress", 0)
    stage = state.get("stage", "working")
    message = state.get("message", stage)
    counts = ""
    if state.get("completedFrames") is not None and state.get("totalFrames"):
        counts = " ({}/{})".format(state["completedFrames"], state["totalFrames"])
    key = (ACTIVE_JOB_ID, state.get("updatedAt"), status)
    busy = status in ("running", "paused", "summarizing", "planning")
    if not busy and key == DISPLAYED_JOB:
        return
    REVIEW_TOKEN = ""
    REVIEW_INSTRUCTION = ""
    items["editPlan"].Text = "Get Edit Plan"
    hide_controls("decisionRow")
    items["approve"].Enabled = items["reject"].Enabled = False
    items["instruction"].Enabled = status != "planning"
    if busy:
        items["editPlan"].Enabled = False
    filename = Path(state.get("videoPath") or "Video").name
    applied = stage == "edit_applied"
    items["deliveryRow"].Hidden = not applied
    if not applied:
        items["destination"].Hidden = True
    items["pauseResume"].Hidden = status not in ("paused", "running", "failed")
    items["progress"].Hidden = applied
    items["start"].Hidden = busy
    items["integrate"].Enabled = not busy
    hide_controls("requestRow", "presetRow")
    items["planTab"].Enabled = status in ("completed", "review_required")
    set_video_label(filename, state["planId"][:8] if applied else "")

    timing = ""
    start = state.get("retryStartedAt") or state.get("startedAt")
    if start and status not in ("planning", "review_required"):
        try:
            started = datetime.fromisoformat(start.replace("Z", "+00:00")).timestamp()
            end = now if busy else datetime.fromisoformat((state.get("analysisEndedAt") or state["updatedAt"]).replace("Z", "+00:00")).timestamp()
            seconds = max(0, round(end - started))
            label = "Summary retry" if state.get("retryStartedAt") else "Elapsed"
            timing = "    |    {} {}:{:02d}".format(label, seconds // 60, seconds % 60)
        except (KeyError, ValueError, TypeError):
            pass
    items["progress"].Text = "Progress: {}% — {}{}{}".format(progress, stage.replace("_", " "), counts, timing)
    items["status"].Text = "Ready to preview or export" if applied else message.split("\n")[0][:95]
    items["start"].Enabled = INTEGRATED and not busy
    if status == "paused":
        items["pauseResume"].Text = "Resume"
        items["pauseResume"].Enabled = True
    elif status in ("running", "summarizing", "planning"):
        items["pauseResume"].Text = "Pause"
        items["pauseResume"].Enabled = status == "running"
        if status == "summarizing" and key != DISPLAYED_JOB:
            display_notes(state.get("notesPath"))
            show_summary("Frame descriptions are ready. {} is writing the summary.".format(state.get("provider", "Your assistant")))
    elif status in ("completed", "review_required"):
        items["start"].Text = "Start Analysis"
        items["pauseResume"].Enabled = False
        items["editPlan"].Enabled = INTEGRATED
        if state.get("summaryPath"):
            try:
                show_summary(Path(state["summaryPath"]).read_text(encoding="utf-8"))
            except OSError:
                show_summary("Summary unavailable. Review the timestamped observations.")
        display_notes(state.get("notesPath"))
        items["plan"].PlainText = state.get("planError") or state.get("planResult") or "The edit plan will appear here for review."
        if status == "review_required":
            review = plan_action("preview")
            if review.get("status") == "ready":
                REVIEW_TOKEN = review["token"]
                REVIEW_INSTRUCTION = review["instruction"].strip()
                items["instruction"].Text = REVIEW_INSTRUCTION
                items["plan"].PlainText = review["text"]
                items["approve"].Enabled = items["reject"].Enabled = True
                show_view("plan")
                instruction_changed()
            else:
                items["plan"].PlainText = review.get("message", "Request a new plan.")
                show_view("plan")
        elif stage in ("edit_failed", "plan_failed", "plan_rejected"):
            show_view("plan")
        elif stage == "edit_applied":
            delivery = read_json(folder / "delivery.json") or {}
            OUTPUT_FILE = None
            if delivery.get("plan") == state.get("planId"):
                if delivery.get("status") == "rendering":
                    delivery_controls(True)
                elif delivery.get("mode") == "export" and delivery.get("status") == "complete":
                    OUTPUT_FILE = Path(delivery["path"])
            items["destination"].Hidden = not OUTPUT_FILE
            items["destination"].Enabled = bool(OUTPUT_FILE)
            review = plan_action("preview")
            if review.get("status") == "ready":
                items["plan"].PlainText = review["text"]
    elif status == "failed":
        notes_path = state.get("notesPath")
        notes_available = display_notes(notes_path)
        items["pauseResume"].Text = "Retry Summary" if notes_available else "Pause"
        items["pauseResume"].Enabled = INTEGRATED and notes_available
        items["editPlan"].Enabled = False
        if notes_available:
            show_summary("Retry Summary reuses the saved notes. Start Analysis scans the active source again.\n\n" + message.strip().split("\n")[-1])
        else:
            show_summary("SIO could not finish this analysis. " + message)
        items["status"].Text = "Summary failed. Your frame observations are saved." if notes_available else "Analysis failed."
    DISPLAYED_JOB = key
    refresh_layout()


def latest_job_id():
    """Restore the most recently updated SIO job when Resolve reloads the panel."""
    try:
        folders = [folder for folder in JOBS_DIR.iterdir() if folder.is_dir()]
    except OSError:
        return ""
    candidates = []
    for folder in folders:
        state = read_json(folder / "job.json")
        if state and state.get("jobId"):
            candidates.append((str(state.get("updatedAt", "")), folder.stat().st_mtime, str(state["jobId"])))
    return max(candidates)[2] if candidates else ""


ui = fusion.UIManager
if ui is None:
    raise RuntimeError("Resolve did not provide Fusion UIManager. Confirm DaVinci Resolve Studio is running.")
dispatcher = bmd.UIDispatcher(ui)

def hide_controls(*keys):
    for key in keys:
        items[key].Hidden = True


def set_video_label(filename, edit_id=""):
    prefix = "SIO Edit " + edit_id + "   /   " if edit_id else ""
    limit = 58 - len(prefix)
    label = filename if len(filename) <= limit else filename[:limit-22] + "..." + filename[-19:]
    items["job"].Text = prefix + label
    items["job"].ToolTip = filename


def button(key, label, enabled=True, weight=1):
    return ui.Button({"ID": key, "Text": label, "Enabled": enabled, "Weight": weight,
                      "MinimumSize": [0, 28]})


def row(key, *children):
    # Height comes from the row. Leave the width of every child flexible.
    return ui.HGroup({"ID": key, "Weight": 0, "Spacing": 8,
                      "MinimumSize": [0, 32]}, list(children))


def line(key, label):
    return ui.Label({"ID": key, "Text": label, "Weight": 0, "WordWrap": True,
                     "MinimumSize": [0, 21]})


PANEL_MINIMUM = (540, 510)
PANEL_MAXIMUM = (16384, 16384)


def refresh_layout():
    # Resolve recomputes the window's size constraints along with its child
    # layouts. Keep the horizontal resize range open after every page change.
    # Do not assign Geometry here. Windows manages the maximized work area.
    window.RecalcLayout()
    window.MaximumSize = list(PANEL_MAXIMUM)
    window.MinimumSize = list(PANEL_MINIMUM)


STYLE = """
QPushButton { background: #343840; color: #eef1f5; border: 1px solid #484e59; border-radius: 6px; padding: 3px 8px; }
QPushButton:hover { background: #424957; }
QPushButton:disabled { color: #979eac; background: #292d33; }
QPushButton#export, QPushButton#approve, QPushButton#editPlan { background: #17625b; color: white; }
QPushButton#summaryTab:disabled, QPushButton#toggleDetails:disabled, QPushButton#planTab:disabled { background: #334e68; color: white; }
QTextEdit, QLineEdit { background: #191c22; color: #e2e6ed; border: 1px solid #424752; border-radius: 6px; padding: 4px 8px; }
QLabel { color: #c5cbd6; }
QLabel#connection, QLabel#choiceTitle { color: white; font-weight: bold; }
QLabel#choiceTitle { font-size: 18px; }
"""


window = dispatcher.AddWindow(
    {"ID": "SIOVideoAssistant", "WindowTitle": "SIO Video Assistant",
     "Geometry": [80, 42, 740, 620], "MinimumSize": list(PANEL_MINIMUM),
     "MaximumSize": list(PANEL_MAXIMUM), "StyleSheet": STYLE},
    [ui.VGroup({"Spacing": 8, "Weight": 1}, [
        line("choiceTitle", "Choose an assistant for SIO"),
        line("choiceInfo", ""),
        button("useClaude", "Claude Code", weight=0),
        button("useCodex", "Codex", weight=0),
        button("useAgy", "Google Antigravity", weight=0),
        line("choiceStatus", ""),
        button("cancelChoice", "Cancel", weight=0),
        ui.Label({"ID": "choiceSpace", "Text": "", "Weight": 1}),
        row("toolbar", ui.Label({"ID": "connection", "Text": "No assistant", "Weight": 2,
                      "WordWrap": False, "MinimumSize": [145, 24]}), button("integrate", "Integrate"),
            button("start", "Start Analysis", False), button("pauseResume", "Pause", False)),
        line("job", "No video selected"),
        line("progress", "Waiting for analysis"),
        line("status", "Ready."),
        row("tabs", button("summaryTab", "Summary"), button("toggleDetails", "Timestamps", False),
            button("planTab", "Edit plan")),
        ui.TextEdit({"ID": "summary", "ReadOnly": True, "Weight": 1, "MinimumSize": [0, 98]}),
        ui.TextEdit({"ID": "plan", "ReadOnly": True, "Weight": 1, "MinimumSize": [0, 98],
                     "Text": "Analyze the source video to create a plan."}),
        row("presetRow", *(button(key, label) for key, (label, _) in PRESETS.items())),
        row("requestRow", ui.LineEdit({"ID": "instruction", "MinimumSize": [0, 28], "Weight": 3,
                         "Events": {"TextEdited": True},
                         "PlaceholderText": "Add instructions or leave blank for automatic highlights"}),
            button("editPlan", "Get Edit Plan", False)),
        row("decisionRow", button("approve", "Approve and create timeline", False),
            button("reject", "Reject plan", False)),
        row("deliveryRow", button("preview", "Preview"), button("export", "Export MP4"),
            button("destination", "Open folder", False)),
        ui.Label({"ID": "bottomMargin", "Text": "", "Weight": 0, "MinimumSize": [0, 8]}),
    ])],
)

items = window.GetItems()
hide_controls(*CHOICE_CONTROLS)
hide_controls("deliveryRow", "destination", "requestRow", "presetRow", "pauseResume", "plan")
items["summaryTab"].Enabled = False
items["status"].Text = "Click Integrate to choose an assistant."
items["summary"].PlainText = (
    "Start with a single source video on the active timeline.\n\n"
    "1. Click Integrate and choose a signed-in assistant.\n"
    "2. Click Start Analysis to scan the original footage locally.\n"
    "3. Review the summary and timestamps, then open Edit plan.\n\n"
    "Your chosen assistant receives text notes and may use an online service. "
    "SIO creates a new timeline only after you approve the plan."
)
preferences = read_json(PREFERENCES_PATH)
if preferences and preferences.get("provider") in PROVIDER_COMMANDS:
    saved_provider = preferences["provider"]
    saved_command = str(preferences.get("commandPath", "")).strip()
    command_available = bool(
        shutil.which(PROVIDER_COMMANDS[saved_provider])
        or (saved_command and Path(saved_command).is_file())
    )
    if command_available or provider_command(saved_provider):
        CURRENT_PROVIDER = saved_provider
        INTEGRATED = True
        items["status"].Text = "Ready. Start Analysis scans the active video from the beginning."
        items["start"].Enabled = True
        items["connection"].Text = saved_provider
    else:
        items["status"].Text = "Saved assistant unavailable. Click Integrate to choose another."
items["approve"].Enabled = False
items["reject"].Enabled = False
hide_controls("decisionRow")
ACTIVE_JOB_ID = latest_job_id()
if ACTIVE_JOB_ID:
    items["job"].Text = "Job: " + ACTIVE_JOB_ID


def show_view(view):
    global SHOW_DETAILS
    SHOW_DETAILS = view == "details"
    planning = view == "plan"
    items["decisionRow"].Hidden = not (planning and REVIEW_TOKEN)
    items["requestRow"].Hidden = not (planning and items["editPlan"].Enabled)
    items["presetRow"].Hidden = items["requestRow"].Hidden
    items["plan"].Hidden = view != "plan"
    items["summary"].Hidden = view == "plan"
    items["summaryTab"].Enabled = view != "summary"
    items["toggleDetails"].Enabled = bool(DETAIL_TEXT) and view != "details"
    items["planTab"].Enabled = not planning and items["editPlan"].Enabled
    items["planTab"].Text = "Edit plan" if not items["deliveryRow"].Hidden or REVIEW_TOKEN else "Create edit plan"
    if view != "plan":
        items["summary"].PlainText = DETAIL_TEXT if SHOW_DETAILS else SUMMARY_TEXT
    # Fusion can leave newly shown widgets at (0, 0) until the next resize.
    refresh_layout()


def show_summary(text):
    global SUMMARY_TEXT
    # Keep each timestamp above its paragraph when the panel is narrow.
    SUMMARY_TEXT = re.sub(r"(?m)^(\d\d:\d\d:\d\d(?:\.\d+)?\s*[–-]\s*\d\d:\d\d:\d\d(?:\.\d+)?)[ \t]+", r"\1\n", text)
    show_view("summary")


def display_notes(notes_path):
    global DETAIL_TEXT
    notes = read_json(notes_path) if notes_path else None
    items["toggleDetails"].Enabled = bool(notes and notes.get("notes"))
    DETAIL_TEXT = ""
    if not notes:
        return False
    lines = []
    for note in notes.get("notes", []):
        text = note.get("visualDescription", "").strip()
        visible = note.get("visibleText", "").strip()
        lines.append("{}  {}{}".format(note.get("time", ""), text, ("\n  On-screen text: " + visible) if visible else ""))
        repeats = sorted(set(note.get("repeatedAt", []) + note.get("sameDescriptionAt", [])))
        if repeats:
            lines[-1] += "\n  Also observed at " + ", ".join(repeats)
    DETAIL_TEXT = "\n\n".join(lines)
    return True

window.On.useClaude.Clicked = lambda _event: pick_assistant("Claude Code")
window.On.useCodex.Clicked = lambda _event: pick_assistant("Codex")
window.On.useAgy.Clicked = lambda _event: pick_assistant("Google Antigravity")
window.On.cancelChoice.Clicked = lambda _event: finish_selection("Assistant selection cancelled.")
window.On.integrate.Clicked = on_integrate_clicked
window.On.start.Clicked = on_start_clicked
window.On.pauseResume.Clicked = on_pause_resume_clicked
window.On.editPlan.Clicked = on_edit_plan_clicked
window.On.instruction.TextEdited = instruction_changed
window.On.highlights.Clicked = lambda _event: choose_preset("highlights")
window.On.teaser.Clicked = lambda _event: choose_preset("teaser")
window.On.trailer.Clicked = lambda _event: choose_preset("trailer")
window.On.approve.Clicked = on_approve_clicked
window.On.reject.Clicked = on_reject_clicked
window.On.toggleDetails.Clicked = lambda _event: show_view("details")
window.On.summaryTab.Clicked = lambda _event: show_view("summary")
window.On.planTab.Clicked = lambda _event: show_view("plan")
window.On.preview.Clicked = lambda _event: start_delivery("preview")
window.On.export.Clicked = lambda _event: start_delivery("export")
window.On.destination.Clicked = open_destination
window.On.SIOVideoAssistant.Close = lambda _event: dispatcher.ExitLoop()

try:
    # A Fusion UITimer is separate from the dispatcher and needs Start().
    # Without starting it, job.json changes never reach the visible panel.
    poll_timer = ui.Timer({"ID": "SIOPollTimer", "Interval": 1000, "SingleShot": False})
    dispatcher.On.Timeout = refresh_job
    poll_timer.Start()
except Exception:
    poll_timer = None

window.Show()
refresh_layout()
if ACTIVE_JOB_ID:
    LAST_REFRESH = 0
    refresh_job()
dispatcher.RunLoop()
