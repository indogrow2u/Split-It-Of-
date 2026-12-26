"""Validate, preview and apply source cuts. No model-generated code is executed."""
import hashlib
import json
import math
import os
import uuid
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path


def save(path, data):
    temp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(temp, path)


def same_modified(saved, current):
    # Old jobs passed nanosecond integers through JS Number during job updates.
    # Accept only the exact JS serialization for that legacy representation.
    if type(saved) is int and saved > 2**53:
        from decimal import Decimal
        return saved == int(current) or saved == int(Decimal(repr(float(current))))
    return saved == str(current)


def same_source(saved, current):
    return (saved[:5] == current[:5] and saved[6:] == current[6:] and
            same_modified(saved[5], current[5]))


def source(resolve, state):
    project = resolve.GetCurrentProject()
    timeline = project and project.GetCurrentTimeline()
    if not timeline or timeline.GetName() != state["timeline"]:
        raise ValueError("Open the analyzed source timeline: " + state["timeline"])
    path = Path(state["videoPath"]).resolve(strict=True)
    media = None
    for track in range(1, timeline.GetTrackCount("video") + 1):
        for item in timeline.GetItemListInTrack("video", track) or []:
            candidate = item.GetMediaPoolItem()
            name = candidate and candidate.GetClipProperty("File Path")
            if not name or Path(name).resolve() != path:
                raise ValueError("Open the single-source timeline used for this analysis.")
            media = candidate
    if not media:
        raise ValueError("No matching source video on this timeline.")
    props = media.GetClipProperty()
    fps = float(Fraction(str(props["FPS"])))
    fps = {23.976: 24000/1001, 29.97: 30000/1001, 59.94: 60000/1001}.get(fps, fps)
    count = int(props["Frames"])
    stat = path.stat()
    identity = [project.GetUniqueId(), timeline.GetUniqueId(), media.GetUniqueId(),
                str(path), stat.st_size, str(stat.st_mtime_ns), fps, count]
    if not all(identity[:3]) or fps <= 0 or count <= 0:
        raise ValueError("Resolve could not identify the source or its frame rate.")
    if (any(state.get(key, actual) != actual for key, actual in zip(
            ("sourceProjectId", "sourceTimelineId", "sourceSize"),
            [identity[0], identity[1], stat.st_size])) or
            not same_modified(state.get("sourceModified", identity[5]), identity[5])):
        raise ValueError("The analyzed source changed. Analyze the active video again.")
    return project, timeline, media, identity


def clock(frame, fps):
    seconds, ms = divmod(round(frame * 1000 / fps), 1000)
    return "%02d:%02d:%02d.%03d" % (seconds//3600, seconds//60%60, seconds%60, ms)


def preview(plan, identity, instruction):
    fps, count = identity[-2:]
    cuts, rows = [], []
    cursor = 0
    if set(plan) != {"clips", "limitations"} or not isinstance(plan["limitations"], str):
        raise ValueError("Invalid plan format.")
    if not isinstance(plan["clips"], list) or not 1 <= len(plan["clips"]) <= 100:
        raise ValueError("Expected 1 to 100 cuts.")
    for i, clip in enumerate(plan["clips"], 1):
        if set(clip) != {"start", "end", "reason"} or not isinstance(clip["reason"], str):
            raise ValueError("Unsupported edit operation.")
        a, b = clip["start"], clip["end"]
        if not all(type(v) in (int, float) and math.isfinite(v) for v in (a,b)) or not 0 <= a < b:
            raise ValueError("Invalid source time.")
        start, end = (math.floor(v * fps + 0.5) for v in (a,b))
        if not 0 <= start < end <= count or any(start < y and end > x for x,y in cuts):
            raise ValueError("Overlapping or out-of-bounds cut %d. Request a revision." % i)
        cuts.append((start, end))
        length = end - start
        rows.append("%02d   Edit %s - %s   (%s)\nSource %s - %s\n%s" % (
            i, clock(cursor, fps), clock(cursor + length, fps), clock(length, fps),
            clock(start, fps), clock(end, fps), " ".join(clip["reason"].split())))
        cursor += length
    header = ["%d %s   |   Planned length %s" % (len(cuts), "cut" if len(cuts) == 1 else "cuts", clock(cursor, fps)),
              "Source file   " + Path(identity[3]).name,
              "Only these ranges go into a new timeline with source audio where available.",
              "Times start at zero and exclude the end frame. Existing effects and edits are excluded."]
    if instruction:
        header.append("Requested: " + instruction)
    if plan["limitations"]:
        header.append("Limitations: " + " ".join(plan["limitations"].split()))
    return cuts, "\n".join(header) + "\n\n" + "\n\n".join(rows)


def assemble(project, original, media, cuts, name):
    pool = project.GetMediaPool()
    dest = pool.CreateEmptyTimeline(name)
    if not dest:
        raise RuntimeError("Could not create " + name)
    try:
        if not project.SetCurrentTimeline(dest) or project.GetCurrentTimeline().GetUniqueId() != dest.GetUniqueId():
            raise RuntimeError("Could not activate the new timeline")
        # Append one range at a time. Resolve can collapse repeated uses of a
        # media item in a single batch. Omit mediaType to keep embedded audio.
        for i, (start, end) in enumerate(cuts, 1):
            if project.GetCurrentTimeline().GetUniqueId() != dest.GetUniqueId():
                raise RuntimeError("Active timeline changed")
            if not pool.AppendToTimeline([{"mediaPoolItem": media, "startFrame": start, "endFrame": end}]):
                raise RuntimeError("Resolve rejected cut %d" % i)
        video = dest.GetItemListInTrack("video", 1) or []
        if len(video) != len(cuts):
            raise RuntimeError("Resolve placed %d of %d cuts" % (len(video), len(cuts)))
        if str(media.GetClipProperty().get("Audio Ch", "0")).isdigit() and int(media.GetClipProperty().get("Audio Ch", "0")):
            audio = [clip for track in range(1, dest.GetTrackCount("audio")+1)
                     for clip in dest.GetItemListInTrack("audio", track) or []]
            if any(not any(abs(sound.GetStart()-clip.GetStart()) <= 1 for sound in audio) for clip in video):
                raise RuntimeError("Resolve did not place source audio at every cut")
        for i, (item, (a,b)) in enumerate(zip(video, cuts), 1):
            if (item.GetMediaPoolItem().GetUniqueId() != media.GetUniqueId() or
                    abs(item.GetSourceStartFrame()-a) > 1 or abs(item.GetSourceEndFrame()-(b-1)) > 1 or
                    (i > 1 and item.GetStart() != video[i-2].GetEnd())):
                raise RuntimeError("Verify source timing at cut %d" % i)
        return dest.GetName()
    except Exception as error:
        cleaned = False
        try:
            if project.SetCurrentTimeline(original):
                cleaned = pool.DeleteTimelines([dest])
        except Exception:
            pass
        suffix = " New timeline removed." if cleaned else " Inspect incomplete timeline " + name
        raise RuntimeError(str(error) + "." + suffix) from error


def decide(resolve, folder, action, token="", instruction=""):
    file = folder / "job.json"
    state = json.loads(file.read_text(encoding="utf-8"))
    applied_preview = action == "preview" and state.get("stage") == "edit_applied"
    if (state["status"] != "review_required" and not applied_preview) or state["jobId"] != folder.name:
        raise ValueError("No pending plan for this job.")
    raw = (folder / ("edit-" + state["planId"] + ".json")).read_bytes()
    digest = hashlib.sha256(raw + json.dumps([state["planId"], state["planSource"], state["planInstruction"]]).encode()).hexdigest()
    cuts, text = preview(json.loads(raw), state["planSource"], state["planInstruction"])
    if action == "preview":
        return dict(status="ready", token=digest, text=text, instruction=state["planInstruction"])
    if token != digest or action not in ("approve", "reject"):
        raise ValueError("Plan changed. Reopen SIO and review the latest plan.")
    if action == "approve":
        if instruction.strip() != state["planInstruction"]:
            raise ValueError("Instructions changed. Click Get Edit Plan to revise before approval.")
        project, original, media, identity = source(resolve, state)
        if not same_source(state["planSource"], identity):
            raise ValueError("Project, timeline or video changed. Return to the original source.")
    marker = folder / ("decision-" + state["planId"] + ".json")
    decision = dict(action=action, digest=digest, timestamp=datetime.now(timezone.utc).isoformat())
    with marker.open("x", encoding="utf-8") as stream:
        json.dump(decision, stream)
    message, stage = "Rejected. Enter new instructions and request a revised plan.", "plan_rejected"
    if action == "approve":
        try:
            name = assemble(project, original, media, cuts, "SIO Edit " + state["planId"][:8])
            state["editedTimelineId"] = project.GetCurrentTimeline().GetUniqueId()
            message, stage = "Created %s with %d cuts. Original preserved." % (name, len(cuts)), "edit_applied"
        except Exception as error:
            message, stage = "Edit failed. " + str(error), "edit_failed"
    decision.update(result=stage, message=message)
    state.update(status="completed", stage=stage, message=message, planPath=None,
                 updatedAt=datetime.now(timezone.utc).isoformat(), planResult=message)
    save(file, state)
    save(marker, decision)
    return dict(status=stage, message=message)


if "SIO_PLAN_ACTION" in globals():
    result = decide(resolve, SIO_JOB_FOLDER, SIO_PLAN_ACTION, SIO_TOKEN, SIO_INSTRUCTION)
