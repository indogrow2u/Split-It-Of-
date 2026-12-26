"""Build a shareable Windows installer using an explicit list of public files."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
SETUP = ROOT / "scripts" / "windows"
OUTPUT = ROOT / "dist" / "SIO-Video-Assistant-Windows.zip"
INSTALLER = OUTPUT.with_name("SIO Setup.exe")
PANEL = "integrations/davinci/workflow-panel/"
ENGINE = """analyze-frames assistant-provider cli coverage-report edit-plan event-groups
group-text index local-runner resolve-menu scan-vision summary-notes video-reader
vision-queue workflow-worker""".split()
FILES = [
    "package.json", "package-lock.json", ".env.example", "eng.traineddata",
    *("src/" + name + ".js" for name in ENGINE),
    *("integrations/davinci/" + name for name in (
        "start_analysis.py", "start_edit_plan.py", "retry_summary.py", "edit_timeline.py",
        "delivery.py", "preview.ps1", "setup-local-model.ps1")),
    *(PANEL + name for name in (
        "SIO Video Assistant.py", "open-ai-assistant-setup.ps1", "install-workflow-panel.ps1")),
]


def payload(name):
    data = (ROOT / name).read_bytes()
    if name.endswith((".py", ".ps1")):
        data = data.replace(rb"%USERPROFILE%\OneDrive\Documents\ChatGPT\split it of",
                            rb"%LOCALAPPDATA%\SIO Video Assistant")
    if b"Krishna" in data or b"split it of" in data:
        raise ValueError("Local path in " + name)
    return data


def build_payload(pending):
    manifest = {}
    with ZipFile(pending, "w", compression=ZIP_DEFLATED) as archive:
        for name in ("setup.ps1", "dependencies.ps1"):
            archive.writestr(name, (SETUP / name).read_text(encoding="utf-8").replace("\n", "\r\n"))
        for name in FILES:
            data = payload(name)
            archive.writestr("app/" + name, data)
            manifest[name] = sha256(data).hexdigest()
        archive.writestr("files.json", json.dumps(manifest, indent=2))
    with ZipFile(pending) as archive:
        if archive.testzip():
            raise ValueError("Invalid package")

def build():
    OUTPUT.parent.mkdir(exist_ok=True)
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    with tempfile.TemporaryDirectory(dir=OUTPUT.parent) as scratch:
        temp = Path(scratch)
        embedded = temp / "sio.zip"
        build_payload(embedded)
        exe = temp / INSTALLER.name
        subprocess.run([
            str(compiler), "/nologo", "/target:winexe", "/platform:x64", "/optimize+",
            "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll",
            "/reference:System.IO.Compression.dll", "/reference:System.IO.Compression.FileSystem.dll",
            "/resource:" + str(embedded) + ",sio.zip", "/out:" + str(exe), str(SETUP / "Setup.cs"),
        ], check=True)
        zipped = temp / OUTPUT.name
        with ZipFile(zipped, "w", compression=ZIP_DEFLATED) as archive:
            archive.write(exe, exe.name)
            archive.write(SETUP / "Start here.txt", "Start here.txt")
        exe.replace(INSTALLER)
        zipped.replace(OUTPUT)
    print(INSTALLER, OUTPUT, sep="\n")


if __name__ == "__main__":
    build()
