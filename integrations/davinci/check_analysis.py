"""Check a SIO job started from Resolve's existing run_script_unsafe tool."""

import json
import csv
import io
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path


DEFAULT_SIO_ROOT = r"%USERPROFILE%\OneDrive\Documents\ChatGPT\split it of"
SIO_ROOT = Path(os.path.expandvars(os.environ.get("SIO_PACKAGE_DIR", DEFAULT_SIO_ROOT))).resolve()
JOB_ID = str(globals().get("SIO_JOB_ID", "")).strip()


def set_result_error(message, **extra):
    global result
    result = {"status": "error", "message": message, **extra}


try:
    if not JOB_ID or any(character not in "0123456789abcdef-" for character in JOB_ID.lower()):
        set_result_error("Set SIO_JOB_ID to the jobId returned by the start helper.")
    else:
        job_dir = SIO_ROOT / "output" / "resolve-jobs" / JOB_ID
        metadata_path = job_dir / "job.json"
        log_path = job_dir / "sio.log"
        if not metadata_path.is_file():
            set_result_error("SIO job was not found. Check the jobId and SIO package folder.", jobId=JOB_ID)
        else:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            pid = int(metadata["pid"])
            process_list = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            process_rows = csv.reader(io.StringIO(process_list.stdout))
            running = any(len(row) > 1 and row[1].strip() == str(pid) for row in process_rows)

            if running:
                result = {
                    "status": "running",
                    "jobId": JOB_ID,
                    "videoPath": metadata.get("videoPath"),
                    "message": "SIO is still analyzing the video. Check this job again later.",
                }
            elif not log_path.is_file():
                set_result_error("The SIO job ended without creating its log file.", jobId=JOB_ID)
            else:
                log_text = log_path.read_text(encoding="utf-8", errors="replace").strip()
                try:
                    analysis = json.loads(log_text)
                    metadata["status"] = "completed"
                    metadata["finishedAt"] = datetime.now(timezone.utc).isoformat()
                    metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
                    result = {
                        "status": "completed",
                        "jobId": JOB_ID,
                        "videoPath": analysis.get("videoPath"),
                        "durationSeconds": analysis.get("durationSeconds"),
                        "candidateFrameCount": analysis.get("candidateFrameCount"),
                        "selectedFrameCount": analysis.get("selectedFrameCount"),
                        "budgetedOutFrameCount": analysis.get("budgetedOutFrameCount"),
                        "uniqueFrameCount": analysis.get("uniqueFrameCount"),
                        "nearDuplicateFrameCount": analysis.get("nearDuplicateFrameCount"),
                        "uniqueDescriptionCount": analysis.get("uniqueDescriptionCount"),
                        "duplicateDescriptionCount": analysis.get("duplicateDescriptionCount"),
                        "sceneDetection": analysis.get("sceneDetection"),
                        "coverage": analysis.get("coverage"),
                        "analysisSettings": analysis.get("analysisSettings"),
                        "processing": analysis.get("processing"),
                        "notes": analysis.get("notes", []),
                        "outputPath": analysis.get("outputPath"),
                    }
                except json.JSONDecodeError:
                    metadata["status"] = "failed"
                    metadata["finishedAt"] = datetime.now(timezone.utc).isoformat()
                    metadata["error"] = log_text[-1000:]
                    metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
                    set_result_error(
                        "SIO stopped before producing its notes. The log contains the error.",
                        jobId=JOB_ID,
                        log=log_text[-4000:],
                    )
except Exception as error:
    set_result_error(f"Could not check the SIO job: {error}")
