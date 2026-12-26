"""Build a separate Resolve trailer timeline and start an MP4 render.

Run through DaVinci Resolve's existing run_script_unsafe connector. The caller
must provide SIO_JOB_ID and an SIO_TRAILER_PLAN dictionary in globals.
"""

import json
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path


DEFAULT_SIO_ROOT = r"%USERPROFILE%\OneDrive\Documents\ChatGPT\split it of"
SIO_ROOT = Path(os.path.expandvars(os.environ.get("SIO_PACKAGE_DIR", DEFAULT_SIO_ROOT))).resolve()
JOB_ID = str(globals().get("SIO_JOB_ID", "")).strip()
PLAN = globals().get("SIO_TRAILER_PLAN")
original_timeline = None
original_page = None


def restore_user_context():
    restored = {}
    try:
        if original_timeline is not None:
            restored["timeline"] = bool(project.SetCurrentTimeline(original_timeline))
        if original_page:
            restored["page"] = bool(resolve.OpenPage(original_page))
    except Exception:
        pass
    return restored


def set_result_error(message, **extra):
    global result
    restore_user_context()
    result = {"status": "error", "message": message, **extra}


def parse_timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Every clip needs an anchorTime from the SIO notes.")
    match = re.fullmatch(r"(\d{2,}):(\d{2}):(\d{2})(?:\.(\d{1,3}))?", value)
    if not match:
        raise ValueError("anchorTime must use HH:MM:SS.mmm format.")
    hours, minutes, seconds, millis = match.groups()
    fraction = float("0." + millis) if millis else 0.0
    return (int(hours) * 3600) + (int(minutes) * 60) + int(seconds) + fraction


def safe_name(value):
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", str(value or "SIO_Trailer")).strip("_-")
    return (name or "SIO_Trailer")[:64]


def video_item_count(timeline):
    return sum(
        len(timeline.GetItemListInTrack("video", track_index) or [])
        for track_index in range(1, timeline.GetTrackCount("video") + 1)
    )


try:
    original_page = resolve.GetCurrentPage()
    if not JOB_ID or not re.fullmatch(r"[0-9a-fA-F-]{1,80}", JOB_ID):
        set_result_error("Set SIO_JOB_ID to the jobId returned by the SIO analysis helper.")
    elif not isinstance(PLAN, dict):
        set_result_error("Set SIO_TRAILER_PLAN to the AI's trailer plan dictionary before running this helper.")
    else:
        job_dir = SIO_ROOT / "output" / "resolve-jobs" / JOB_ID
        metadata_path = job_dir / "job.json"
        log_path = job_dir / "sio.log"
        if not metadata_path.is_file() or not log_path.is_file():
            set_result_error("The SIO job is missing its metadata or notes log.", jobId=JOB_ID)
        else:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            analysis = json.loads(log_path.read_text(encoding="utf-8"))
            source_path = os.path.normcase(os.path.abspath(metadata["videoPath"]))
            duration_seconds = float(analysis["durationSeconds"])
            available_anchors = set()
            for note in analysis.get("notes", []):
                for key in ("time", "sameDescriptionAt", "repeatedAt"):
                    value = note.get(key)
                    values = value if isinstance(value, list) else [value]
                    for timestamp in values:
                        if isinstance(timestamp, str):
                            available_anchors.add(timestamp)

            clips = PLAN.get("clips")
            title = str(PLAN.get("title") or "SIO Trailer").strip()
            raw_target_duration = PLAN.get("targetDurationSeconds")
            requested_duration = None if raw_target_duration is None else float(raw_target_duration)
            if requested_duration is not None and (requested_duration <= 0 or not math.isfinite(requested_duration)):
                raise ValueError("targetDurationSeconds must be a positive number when supplied.")
            if not isinstance(clips, list) or not clips:
                set_result_error("The trailer plan must contain a non-empty clips array.", jobId=JOB_ID)
            elif len(clips) > 120:
                set_result_error("The trailer plan has over 120 clips. Shorten the plan before exporting.", jobId=JOB_ID)
            else:
                validated = []
                total_duration = 0.0
                for index, clip in enumerate(clips, start=1):
                    if not isinstance(clip, dict):
                        raise ValueError("Each trailer clip must be an object.")
                    anchor = clip.get("anchorTime")
                    if anchor not in available_anchors:
                        raise ValueError("Clip %d anchorTime %r is not present in the SIO notes." % (index, anchor))
                    anchor_seconds = parse_timestamp(anchor)
                    start_seconds = float(clip.get("startSeconds"))
                    end_seconds = float(clip.get("endSeconds"))
                    if not (math.isfinite(start_seconds) and math.isfinite(end_seconds)):
                        raise ValueError("Clip %d startSeconds/endSeconds must be finite numbers." % index)
                    if start_seconds < 0 or end_seconds <= start_seconds or end_seconds > duration_seconds:
                        raise ValueError("Clip %d has an invalid source range." % index)
                    if not (start_seconds <= anchor_seconds < end_seconds):
                        raise ValueError("Clip %d range must contain its anchorTime." % index)
                    validated.append({
                        "anchorTime": anchor,
                        "startSeconds": start_seconds,
                        "endSeconds": end_seconds,
                        "description": str(clip.get("description") or ""),
                        "role": str(clip.get("role") or ""),
                    })
                    total_duration += end_seconds - start_seconds

                timeline = project.GetCurrentTimeline()
                if timeline is None:
                    set_result_error("Open the source video on the active Resolve timeline first.", jobId=JOB_ID)
                else:
                    original_timeline = timeline
                    source_items = {}
                    for track_index in range(1, timeline.GetTrackCount("video") + 1):
                        for timeline_item in timeline.GetItemListInTrack("video", track_index) or []:
                            media_item = timeline_item.GetMediaPoolItem()
                            properties = media_item.GetClipProperty() if media_item else {}
                            media_path = properties.get("File Path") if isinstance(properties, dict) else None
                            if media_path:
                                normalized = os.path.normcase(os.path.abspath(media_path))
                                source_items[normalized] = (media_item, properties)

                    if set(source_items) != {source_path}:
                        set_result_error(
                            "The active Resolve timeline no longer matches the single source video used by SIO. Reopen that source timeline and retry.",
                            jobId=JOB_ID,
                            analyzedVideo=metadata.get("videoPath"),
                            activeVideoPaths=[item[1].get("File Path") for item in source_items.values()],
                        )
                    else:
                        media_item, properties = source_items[source_path]
                        source_fps = float(properties.get("FPS") or 0)
                        source_frame_count = int(properties.get("Frames") or 0)
                        if source_fps <= 0 or source_frame_count <= 0:
                            set_result_error("Resolve did not provide a valid source frame rate and frame count.", jobId=JOB_ID)
                        else:
                            clip_infos = []
                            for clip in validated:
                                start_frame = max(0, int(math.floor(clip["startSeconds"] * source_fps + 1e-9)))
                                end_frame = min(source_frame_count, int(math.ceil(clip["endSeconds"] * source_fps - 1e-9)))
                                if end_frame <= start_frame:
                                    raise ValueError("A selected source range is shorter than one source frame.")
                                clip_infos.append({
                                    "mediaPoolItem": media_item,
                                    "startFrame": start_frame,
                                    "endFrame": end_frame,
                                })

                            existing_names = {
                                project.GetTimelineByIndex(index).GetName()
                                for index in range(1, project.GetTimelineCount() + 1)
                                if project.GetTimelineByIndex(index) is not None
                            }
                            timeline_name = "SIO Trailer " + JOB_ID[:8]
                            name_suffix = 2
                            while timeline_name in existing_names:
                                timeline_name = "SIO Trailer " + JOB_ID[:8] + " " + str(name_suffix)
                                name_suffix += 1
                            media_pool = project.GetMediaPool()
                            trailer_timeline = media_pool.CreateEmptyTimeline(timeline_name)
                            if trailer_timeline is None:
                                set_result_error("Resolve could not create an empty trailer timeline.", jobId=JOB_ID)
                            elif not project.SetCurrentTimeline(trailer_timeline):
                                set_result_error("Resolve created the trailer timeline but could not make it active.", jobId=JOB_ID, timeline=timeline_name)
                            else:
                                append_error = None
                                for clip_index, clip_info in enumerate(clip_infos, start=1):
                                    before_count = video_item_count(trailer_timeline)
                                    media_pool.AppendToTimeline([clip_info])
                                    after_count = video_item_count(trailer_timeline)
                                    if after_count != before_count + 1:
                                        append_error = "Resolve added %d of %d selected video clips; export was stopped." % (after_count, len(clip_infos))
                                        break
                                actual_video_clip_count = video_item_count(trailer_timeline)
                                if append_error or actual_video_clip_count != len(clip_infos):
                                    set_result_error(
                                        append_error or "Resolve placed %d of %d selected clips on the trailer timeline; export was stopped." % (actual_video_clip_count, len(clip_infos)),
                                        jobId=JOB_ID,
                                        timeline=timeline_name,
                                        expectedVideoClipCount=len(clip_infos),
                                        actualVideoClipCount=actual_video_clip_count,
                                    )
                                else:
                                    output_dir = SIO_ROOT / "output" / "trailers"
                                    output_dir.mkdir(parents=True, exist_ok=True)
                                    file_stem = safe_name(title) + "_" + JOB_ID[:8]
                                    output_path = output_dir / (file_stem + ".mp4")
                                    suffix = 2
                                    while output_path.exists():
                                        output_path = output_dir / (file_stem + "_" + str(suffix) + ".mp4")
                                        suffix += 1
                                    render_stem = output_path.stem

                                    previous_format_codec = project.GetCurrentRenderFormatAndCodec()
                                    format_ok = project.SetCurrentRenderFormatAndCodec("mp4", "H264")
                                    render_settings = {
                                        "TargetDir": str(output_dir),
                                        "CustomName": render_stem,
                                        "SelectAllFrames": True,
                                        "ExportVideo": True,
                                        "ExportAudio": True,
                                        "FormatWidth": int(project.GetSetting("timelineResolutionWidth") or 1920),
                                        "FormatHeight": int(project.GetSetting("timelineResolutionHeight") or 1080),
                                        "FrameRate": float(project.GetSetting("timelineFrameRate") or 24),
                                        "NetworkOptimization": True,
                                    }
                                    settings_applied = bool(project.SetRenderSettings(render_settings)) if format_ok else False
                                    settings_ok = bool(format_ok and settings_applied)
                                    if not settings_ok:
                                        set_result_error(
                                            "Resolve rejected the MP4/H.264 format or the export settings (VideoQuality is intentionally omitted because this Resolve build rejects its 'Best' value).",
                                            jobId=JOB_ID,
                                            timeline=timeline_name,
                                            formatSelected=bool(format_ok),
                                            settingsApplied=settings_applied,
                                        )
                                    else:
                                        render_job_id = project.AddRenderJob()
                                        if isinstance(previous_format_codec, dict):
                                            old_format = previous_format_codec.get("format")
                                            old_codec = previous_format_codec.get("codec")
                                            if old_format and old_codec:
                                                project.SetCurrentRenderFormatAndCodec(old_format, old_codec)
                                        if not render_job_id:
                                            set_result_error("Resolve could not add the trailer to the render queue.", jobId=JOB_ID, timeline=timeline_name)
                                        elif not project.StartRendering([render_job_id], False):
                                            set_result_error("Resolve could not start the trailer render.", jobId=JOB_ID, timeline=timeline_name, renderJobId=render_job_id)
                                        else:
                                            render_record = {
                                                "jobId": JOB_ID,
                                                "renderJobId": render_job_id,
                                                "timelineName": timeline_name,
                                            "sourceTimelineName": timeline.GetName(),
                                            "sourcePage": original_page,
                                                "outputPath": str(output_path),
                                                "title": title,
                                                "clipCount": len(validated),
                                                "actualVideoClipCount": actual_video_clip_count,
                                                "plannedDurationSeconds": round(total_duration, 3),
                                                "targetDurationSeconds": requested_duration,
                                                "startedAt": datetime.now(timezone.utc).isoformat(),
                                            }
                                            render_record["restoredContext"] = restore_user_context()
                                            (job_dir / "trailer-plan.json").write_text(json.dumps({**PLAN, "validatedClips": validated}, indent=2), encoding="utf-8")
                                            (job_dir / "trailer-render.json").write_text(json.dumps(render_record, indent=2), encoding="utf-8")
                                            result = {
                                                "status": "rendering",
                                                **render_record,
                                                "message": "Resolve verified every selected clip, created a separate cut-and-join trailer timeline, and started MP4 export. This MVP does not add titles, transitions, or music. Poll check_trailer_render.py with the same SIO_JOB_ID.",
                                            }
except Exception as error:
    restore_user_context()
    set_result_error("Could not create or export the SIO trailer: %s" % error, jobId=JOB_ID or None)
