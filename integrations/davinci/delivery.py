"""Render only the approved SIO timeline. Called on Resolve's UI thread."""
import json
import os
from pathlib import Path
import time
import uuid


def target(resolve, state):
    project = resolve.GetCurrentProject()
    if not project or project.GetUniqueId() != state["planSource"][0]:
        raise ValueError("Open the project containing this SIO edit.")
    name = "SIO Edit " + state["planId"][:8]
    timeline = project.GetCurrentTimeline()
    if state.get("stage") != "edit_applied" or not timeline:
        raise ValueError("Approve an edit and open its timeline first.")
    if state.get("editedTimelineId"):
        matches = timeline.GetUniqueId() == state["editedTimelineId"]
    else:
        # Edits created before timeline IDs were stored.
        matches = timeline.GetName() == name and any(
            clip.GetMediaPoolItem() and clip.GetMediaPoolItem().GetUniqueId() == state["planSource"][2]
            for clip in timeline.GetItemListInTrack("video", 1) or [])
    if not matches or timeline.GetUniqueId() == state["planSource"][1]:
        raise ValueError("Select the edited timeline " + name + " in Resolve first.")
    if timeline.GetEndFrame() <= timeline.GetStartFrame():
        raise ValueError("The edited timeline is empty.")
    return project, timeline


def save(file, record):
    temp = file.with_suffix("." + uuid.uuid4().hex + ".tmp")
    temp.write_text(json.dumps(record, indent=2), encoding="utf-8")
    os.replace(temp, file)


def settings(project, timeline, directory, stem):
    codecs = project.GetRenderCodecs("mp4") or {}
    codec = next((v for k, v in codecs.items() if "h264" in
                  (str(k)+str(v)).lower().replace(".", "").replace("-", "")), None)
    if not codec:
        raise ValueError("Resolve has no H.264 encoder for MP4.")
    if project.GetCurrentRenderMode() != 1 and not project.SetCurrentRenderMode(1):
        raise ValueError("Resolve could not enable single-clip rendering.")
    if not project.SetCurrentRenderFormatAndCodec("mp4", codec):
        raise ValueError("Resolve rejected the MP4 encoder " + str(codec))
    audio = any(timeline.GetItemListInTrack("audio", n)
                for n in range(1, timeline.GetTrackCount("audio")+1))
    config = {"TargetDir": str(directory), "CustomName": stem, "SelectAllFrames": True,
              "ExportVideo": True, "ExportAudio": audio}
    for key, prop in (("FormatWidth","timelineResolutionWidth"),("FormatHeight","timelineResolutionHeight")):
        value = timeline.GetSetting(prop) or project.GetSetting(prop)
        if value:
            config[key] = int(value)
    # Isolate unsupported settings instead of silently rendering an old range.
    for key, value in config.items():
        if not project.SetRenderSettings({key: value}):
            raise ValueError("Resolve rejected the export setting " + key)
    return audio


def begin(resolve, folder, state, mode, directory):
    if mode not in ("preview", "export"):
        raise ValueError("Unknown output operation.")
    project, timeline = target(resolve, state)
    if project.IsRenderingInProgress():
        raise ValueError("Resolve is already rendering. Wait until it finishes.")
    file = folder / "delivery.json"
    if file.exists() and json.loads(file.read_text(encoding="utf-8")).get("status") == "rendering":
        raise ValueError("An SIO render is already pending.")
    if mode == "preview":
        directory = folder / "previews"
        if directory.is_dir():
            # A closed/crashed panel can leave its private preview behind.
            for old in directory.glob("SIO Edit " + state["planId"][:8] + " - *.mp4"):
                try:
                    old.unlink()
                except OSError:
                    pass
    elif not directory:
        raise ValueError("Choose an export folder first.")
    directory = Path(directory).expanduser().resolve()
    directory.mkdir(exist_ok=True, parents=True)
    stem = "SIO Edit " + state["planId"][:8] + " - " + uuid.uuid4().hex[:8]
    output = directory / (stem + ".mp4")
    if output.exists():
        raise ValueError("Output already exists. Try again.")
    previous = project.GetCurrentRenderFormatAndCodec() or {}
    old_mode = project.GetCurrentRenderMode()
    preset = "SIO_restore_" + uuid.uuid4().hex
    job = None
    if not project.SaveAsNewRenderPreset(preset):
        raise ValueError("Could not back up Resolve render settings. No export started.")
    try:
        try:
            audio = settings(project, timeline, directory, stem)
            if project.GetCurrentTimeline().GetUniqueId() != timeline.GetUniqueId():
                raise ValueError("Timeline changed while preparing the render.")
            job = project.AddRenderJob()
            if not job:
                raise ValueError("Resolve could not queue the edit.")
            info = next((r for r in project.GetRenderJobList() or [] if r.get("JobId") == job), {})
            if (info.get("TimelineName", timeline.GetName()) != timeline.GetName() or
                    not info.get("IsExportVideo", True) or (audio and not info.get("IsExportAudio", True)) or
                    Path(info.get("TargetDir") or directory).resolve() != directory):
                raise ValueError("Resolve queued different render settings. Export cancelled.")
            filename = info.get("OutputFilename")
            if filename and (Path(filename).name != output.name or
                             (Path(filename).is_absolute() and Path(filename).resolve() != output)):
                raise ValueError("Resolve queued an unexpected filename. Export cancelled.")
        finally:
            if old_mode in (0, 1) and old_mode != project.GetCurrentRenderMode():
                project.SetCurrentRenderMode(old_mode)
            if not project.LoadRenderPreset(preset):
                if previous.get("format") and previous.get("codec"):
                    project.SetCurrentRenderFormatAndCodec(previous["format"], previous["codec"])
                raise RuntimeError("Restore the saved preset in Resolve: " + preset)
            project.DeleteRenderPreset(preset)
        record = dict(status="rendering", mode=mode, project=project.GetUniqueId(),
                      plan=state["planId"], job=job, path=str(output), started=time.time())
        save(file, record)
        if not project.StartRendering([job], False):
            record.update(status="failed", message="Resolve could not start rendering.")
            save(file, record)
            raise ValueError(record["message"])
        return record
    except Exception:
        if job and not project.IsRenderingInProgress():
            project.DeleteRenderJob(job)
        raise


def poll(resolve, folder):
    file = folder / "delivery.json"
    record = json.loads(file.read_text(encoding="utf-8"))
    if record["status"] != "rendering":
        return record
    project = resolve.GetCurrentProject()
    if not project or project.GetUniqueId() != record["project"]:
        return dict(status="away", message="Return to the SIO project to check the render.")
    info = project.GetRenderJobStatus(record["job"]) or {}
    status = info.get("JobStatus", "")
    if status == "Complete":
        output = Path(record["path"])
        if output.is_file() and output.stat().st_size > 0:
            record.update(status="complete", message="Preview ready." if record["mode"] == "preview" else "MP4 exported.")
            if record["mode"] == "preview":
                project.DeleteRenderJob(record["job"])
        else:
            record.update(status="failed", message="Resolve finished but no MP4 was found at " + str(output))
    elif status == "Rendering" or (status in ("Ready", "", "Ready for background render") and
                                   (project.IsRenderingInProgress() or time.time()-record["started"] < 15)):
        return dict(record, percent=info.get("CompletionPercentage", 0))
    else:
        record.update(status="failed", message=info.get("Error") or status or "Render job unavailable.")
    save(file, record)
    return record


if "SIO_DELIVERY" in globals():
    if SIO_DELIVERY == "poll":
        result = poll(resolve, SIO_FOLDER)
    else:
        state = json.loads((SIO_FOLDER / "job.json").read_text(encoding="utf-8"))
        result = begin(resolve, SIO_FOLDER, state, SIO_DELIVERY, SIO_DIRECTORY)
