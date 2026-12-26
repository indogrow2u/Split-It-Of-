"""Return the render status for an SIO trailer started in Resolve."""

import json
import os
import re
from pathlib import Path


DEFAULT_SIO_ROOT = r"%USERPROFILE%\OneDrive\Documents\ChatGPT\split it of"
SIO_ROOT = Path(os.path.expandvars(os.environ.get("SIO_PACKAGE_DIR", DEFAULT_SIO_ROOT))).resolve()
JOB_ID = str(globals().get("SIO_JOB_ID", "")).strip()


def set_result_error(message, **extra):
    global result
    result = {"status": "error", "message": message, **extra}


try:
    if not JOB_ID or not re.fullmatch(r"[0-9a-fA-F-]{1,80}", JOB_ID):
        set_result_error("Set SIO_JOB_ID to the jobId returned by the SIO analysis helper.")
    else:
        job_dir = SIO_ROOT / "output" / "resolve-jobs" / JOB_ID
        render_path = job_dir / "trailer-render.json"
        if not render_path.is_file():
            set_result_error("No trailer render is recorded for this SIO job. Create the trailer first.", jobId=JOB_ID)
        else:
            record = json.loads(render_path.read_text(encoding="utf-8"))
            status = project.GetRenderJobStatus(str(record["renderJobId"])) or {}
            job_status = str(status.get("JobStatus", "Unknown"))
            output_file = Path(record["outputPath"])
            output_exists = output_file.is_file()
            failed_statuses = {"Failed", "Cancelled", "Background Render Cancelled", "Remote Render Cancelled"}
            restored_context = {}
            if job_status == "Complete" or job_status in failed_statuses:
                source_timeline_name = record.get("sourceTimelineName")
                if source_timeline_name:
                    source_timeline = next(
                        (
                            project.GetTimelineByIndex(index)
                            for index in range(1, project.GetTimelineCount() + 1)
                            if project.GetTimelineByIndex(index)
                            and project.GetTimelineByIndex(index).GetName() == source_timeline_name
                        ),
                        None,
                    )
                    if source_timeline:
                        restored_context["timeline"] = bool(project.SetCurrentTimeline(source_timeline))
                source_page = record.get("sourcePage")
                if source_page:
                    restored_context["page"] = bool(resolve.OpenPage(source_page))
            if job_status == "Complete" and output_exists:
                public_status = "completed"
            elif job_status in failed_statuses or job_status == "Complete":
                public_status = "failed"
            else:
                public_status = "rendering"
            result = {
                "status": public_status,
                "jobId": JOB_ID,
                "timelineName": record.get("timelineName"),
                "renderJobId": record.get("renderJobId"),
                "renderStatus": job_status,
                "completionPercentage": status.get("CompletionPercentage"),
                "estimatedTimeRemainingInMs": status.get("EstimatedTimeRemainingInMs"),
                "outputPath": str(output_file),
                "outputExists": output_exists,
                "outputSizeBytes": output_file.stat().st_size if output_exists else None,
                "error": status.get("Error"),
                "restoredContext": restored_context,
            }
            if job_status == "Complete" and not output_exists:
                result["message"] = "Resolve reports the render is complete, but the expected MP4 file is missing. Check the Resolve render queue and destination folder."
except Exception as error:
    set_result_error("Could not check the SIO trailer render: %s" % error, jobId=JOB_ID or None)
