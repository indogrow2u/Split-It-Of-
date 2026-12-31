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


def find_analyzed_timeline(project, state):
    """Find the analyzed source timeline by unique ID or name in the current project."""
    target_id = state.get("sourceTimelineId")
    target_name = state.get("timeline")
    count = project.GetTimelineCount() if hasattr(project, "GetTimelineCount") else 0
    for index in range(1, count + 1):
        candidate = project.GetTimelineByIndex(index)
        if not candidate:
            continue
        if target_id and candidate.GetUniqueId() == target_id:
            return candidate
        if target_name and candidate.GetName() == target_name:
            return candidate
    return None


def source(resolve, state, auto_switch=False):
    project = resolve.GetCurrentProject()
    timeline = project and project.GetCurrentTimeline()
    if project and (not timeline or timeline.GetName() != state["timeline"]) and auto_switch:
        found = find_analyzed_timeline(project, state)
        if found and project.SetCurrentTimeline(found):
            timeline = project.GetCurrentTimeline()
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
    allowed_keys = {"clips", "limitations", "format", "audioMode", "audioStart", "transition", "transitionFrames"}
    if not set(plan).issubset(allowed_keys) or "clips" not in plan or "limitations" not in plan or not isinstance(plan["limitations"], str):
        raise ValueError("Invalid plan format.")
    fmt = plan.get("format", "original")
    audio_mode = plan.get("audioMode", "clip_audio")
    audio_start = plan.get("audioStart", 0)
    if fmt not in ("original", "vertical_9_16"):
        raise ValueError("Unsupported format.")
    if audio_mode not in ("clip_audio", "continuous_source"):
        raise ValueError("Unsupported audio mode.")
    if not (type(audio_start) in (int, float) and math.isfinite(audio_start) and audio_start >= 0):
        raise ValueError("Invalid audio start time.")
    if not isinstance(plan["clips"], list) or not 1 <= len(plan["clips"]) <= 100:
        raise ValueError("Expected 1 to 100 cuts.")
    for i, clip in enumerate(plan["clips"], 1):
        if set(clip) != {"start", "end", "reason"} or not isinstance(clip["reason"], str):
            raise ValueError("Unsupported edit operation.")
        a, b = clip["start"], clip["end"]
        if not all(type(v) in (int, float) and math.isfinite(v) for v in (a,b)) or not 0 <= a < b:
            raise ValueError("Invalid source time.")
        start, end = (math.floor(v * fps + 0.5) for v in (a,b))
        # FFmpeg container duration can exceed Resolve's exact video frame count
        # by a few frames at the end of a file. Clamp tiny tail overshoot so a
        # valid final cut is never rejected for rounding drift.
        if end > count and end - count <= max(2, math.ceil(fps * 0.5)):
            end = count
        # With many rapid cuts, rounding float seconds to frames can cause a
        # 1-frame boundary touch against an adjacent cut even when the source
        # second ranges did not overlap. Nudge by 1 frame instead of failing.
        for x, y in cuts:
            if start < y and end > x:
                if y - start == 1 and end > y:
                    start = y
                elif end - x == 1 and start < x:
                    end = x
        if not 0 <= start < end <= count or any(start < y and end > x for x,y in cuts):
            raise ValueError("Overlapping or out-of-bounds cut %d. Request a revision." % i)
        cuts.append((start, end))
        length = end - start
        rows.append("%02d   Edit %s - %s   (%s)\nSource %s - %s\n%s" % (
            i, clock(cursor, fps), clock(cursor + length, fps), clock(length, fps),
            clock(start, fps), clock(end, fps), " ".join(clip["reason"].split())))
        cursor += length
    header = ["%d %s   |   Planned length %s" % (len(cuts), "cut" if len(cuts) == 1 else "cuts", clock(cursor, fps)),
              "Source file   " + Path(identity[3]).name]
    if fmt == "vertical_9_16":
        header.append("Format        9:16 Vertical (1080x1920, center-cropped)")
    if audio_mode == "continuous_source":
        header.append("Audio         Seamless continuous source track (from %s — no jump-cuts)" % clock(math.floor(audio_start * fps + 0.5), fps))
    else:
        header.append("Audio         Synced per-clip source audio where available")
    header.append("Times start at zero and exclude the end frame. Original timeline stays untouched.")
    if instruction:
        header.append("Requested: " + instruction)
    if plan["limitations"]:
        header.append("Limitations: " + " ".join(plan["limitations"].split()))
    return cuts, "\n".join(header) + "\n\n" + "\n\n".join(rows)


def assemble(project, original, media, cuts, name, plan=None, fps=None, count=None):
    plan = plan or {}
    fmt = plan.get("format", "original")
    audio_mode = plan.get("audioMode", "clip_audio")
    audio_start_sec = plan.get("audioStart", 0)
    has_audio = str(media.GetClipProperty().get("Audio Ch", "0")).isdigit() and int(media.GetClipProperty().get("Audio Ch", "0")) > 0
    use_continuous_audio = audio_mode == "continuous_source" and has_audio and fps and count

    pool = project.GetMediaPool()
    dest = pool.CreateEmptyTimeline(name)
    if not dest:
        raise RuntimeError("Could not create " + name)
    try:
        if not project.SetCurrentTimeline(dest) or project.GetCurrentTimeline().GetUniqueId() != dest.GetUniqueId():
            raise RuntimeError("Could not activate the new timeline")

        # Configure vertical 9:16 reel/short timeline when requested.
        if fmt == "vertical_9_16":
            try:
                dest.SetSetting("useCustomSettings", "1")
                dest.SetSetting("timelineResolutionWidth", "1080")
                dest.SetSetting("timelineResolutionHeight", "1920")
                dest.SetSetting("timelineInputResMismatchBehavior", "scaleToCrop")
            except Exception:
                pass

        # Append one range at a time. Resolve can collapse repeated uses of a
        # media item in a single batch. For continuous_source mode, place video
        # only on V1 and lay one uninterrupted audio track on A1 so there are
        # zero jarring audio jump-cuts between montage shots.
        total_length = 0
        for i, (start, end) in enumerate(cuts, 1):
            if project.GetCurrentTimeline().GetUniqueId() != dest.GetUniqueId():
                raise RuntimeError("Active timeline changed")
            entry = {"mediaPoolItem": media, "startFrame": start, "endFrame": end}
            if use_continuous_audio:
                entry["mediaType"] = 1
            if not pool.AppendToTimeline([entry]):
                raise RuntimeError("Resolve rejected cut %d" % i)
            total_length += (end - start)

        video = dest.GetItemListInTrack("video", 1) or []
        if len(video) != len(cuts):
            raise RuntimeError("Resolve placed %d of %d cuts" % (len(video), len(cuts)))

        if use_continuous_audio:
            a_start = max(0, min(count - 1, math.floor(audio_start_sec * fps + 0.5)))
            a_end = min(count, a_start + total_length)
            if a_end <= a_start:
                a_start = 0
                a_end = min(count, total_length)
            audio_entry = {
                "mediaPoolItem": media,
                "startFrame": a_start,
                "endFrame": a_end,
                "mediaType": 2,
                "trackIndex": 1,
                "recordFrame": video[0].GetStart() if video else 0,
            }
            if not pool.AppendToTimeline([audio_entry]):
                # Fallback gracefully to clip-level audio check if Resolve rejects mediaType=2
                raise RuntimeError("Resolve could not place the continuous audio track")
        elif has_audio:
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
    plan_data = json.loads(raw)
    digest = hashlib.sha256(raw + json.dumps([state["planId"], state["planSource"], state["planInstruction"]]).encode()).hexdigest()
    cuts, text = preview(plan_data, state["planSource"], state["planInstruction"])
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
            fps, count = state["planSource"][-2:]
            name = assemble(project, original, media, cuts, "SIO Edit " + state["planId"][:8], plan=plan_data, fps=fps, count=count)
            state["editedTimelineId"] = project.GetCurrentTimeline().GetUniqueId()
            extra = []
            if plan_data.get("format") == "vertical_9_16":
                extra.append("9:16 vertical")
            if plan_data.get("audioMode") == "continuous_source":
                extra.append("seamless audio")
            suffix = (" (" + ", ".join(extra) + ")") if extra else ""
            message, stage = "Created %s with %d cuts%s. Original preserved." % (name, len(cuts), suffix), "edit_applied"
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
