# SIO Video Assistant for DaVinci Resolve Studio

The Resolve-hosted SIO window runs the local SIO analyzer on the source video in the active timeline. It sends SIO's timestamped observations to a selected, already signed-in AI command-line assistant for the written summary and optional edit plan. The assistant response is shown inside the SIO window. SIO returns it through a local job-status file that the panel polls; this does not need an internet webhook.

## One-time setup

New Windows users should use the [complete installer](../../../dist/SIO-Video-Assistant-Windows.zip). The instructions below are for an existing development checkout.

1. Install and sign in to one supported assistant CLI:
   - Claude Code CLI (`claude`)
   - Codex CLI (`codex`), signed in with a ChatGPT account or API key
   - Google Antigravity CLI (`agy`)
2. Confirm the local SIO prerequisites are installed: Node.js 22+, package dependencies (`npm install`), Ollama, and the configured vision model.
3. Double-click **Install SIO Video Assistant.vbs** and approve the Windows administrator prompt. The launcher runs the installer for you; you do not need to type PowerShell commands.
4. Restart DaVinci Resolve Studio.
5. Open **Workspace > Workflow Integrations > SIO Video Assistant**.
6. Click **Integrate**. When Resolve finishes setup, dismiss its dialog. Choose a signed-in assistant in SIO, or select **Cancel** to keep your previous choice. SIO remembers this choice for future summaries and edit plans.

On Windows the helper brings Resolve forward and reads the English **File** and **Setup AI Assistants** labels with local text recognition. SIO can move behind Resolve while setup is open. The same window returns at its previous size. If the setup dialog cannot be verified, the assistant page still lets you select an installed command-line assistant. Selecting one does not confirm that Resolve has configured its connection. The setup log is stored at `%TEMP%\sio-ai-assistant-setup.log`.

## Workflow

To measure a full run, click **Start Analysis**. The elapsed timer starts with the click and ends when the worker saves the result. It includes setup and any time spent paused. The panel checks for updates once per second. Keep the same source and model settings when comparing runs, and note whether the model is already loaded.

If a summary fails after the frame observations have been saved, **Retry Summary** runs just the writing step for the displayed file. Its timer measures that attempt only. **Start Analysis** remains available for a new scan of the current timeline source.

- **Start Analysis:** SIO starts Ollama locally if needed, scans the active timeline source, selects frames, removes near-identical samples, and describes selected frames with the configured local Ollama vision model. SIO sends only timestamped text notes (not the video or extracted images) to the selected signed-in assistant CLI for a chronological summary, which appears in this window. The assistant runs as a non-interactive local CLI process, so the user stays in Resolve.
- **Pause at next checkpoint / Resume:** writes a pause request. The current FFmpeg/model operation finishes first; the worker pauses at the next SIO stage or completed frame batch. Resume removes the request so the same worker continues. This is an in-process checkpoint, not crash recovery after a computer restart.
- **Timestamps** shows frame observations. Select **Summary** to return.
- **Edit plan** lets you choose Highlights, 30s teaser or 60s trailer. Each preset adds an editable instruction. You can also type your own or leave the field empty for automatic highlights.
- **Get Edit Plan** sends saved observations, optional instructions and any previous proposal for revision to your assistant. Check each range in the original source against its planned position in the new edit. Durations are estimates based on the source frame rate. Changed instructions require a revised proposal before approval.
- **Approve and create timeline** opens the approved cut in Resolve. **Reject plan** dismisses the proposal.
- **Preview** prepares an MP4 of the active approved timeline and plays it inside SIO. Use Play, Pause, the seek bar, and Back to SIO.
- **Export MP4** opens a folder picker and renders the entire approved timeline with its audio using Resolve's H.264 encoder. SIO shows progress and the saved path. **Open folder** opens the export location.
- **Summary**, **Timestamps** and **Edit plan** share one scrollable reading area. Resize the panel to fit your workspace.

You do this setup once per computer. After setup, open the panel from Resolve whenever you need it. You do not reinstall it for each video.

## Install an update

When you receive a new SIO version, close Resolve, double-click **Install SIO Video Assistant.vbs** from that version's folder, approve the administrator prompt, and restart Resolve. The installer replaces the installed panel script with the new version. A future signed installer can automate updates; this MVP currently uses a one-click updater rather than automatic updates.

## Current limitations

- The Resolve **Setup AI Assistants** dialog installs Resolve's MCP connection in the assistant app; SIO's panel separately launches the selected signed-in assistant CLI to request a summary. It does not send a message into an already-open Claude Desktop or ChatGPT chat. MCP lets the assistant call Resolve tools; it does not let the Resolve panel start a turn in an existing chat. A local status file carries the CLI response back into SIO.
- The analysis progress is stage-based. Frame-by-frame progress is shown while the local vision model is describing selected frames; FFmpeg's full-video scan currently reports its stage, not a precise live percentage.
- Pause takes effect at the next safe checkpoint, not in the middle of an FFmpeg decode or model request. Paused work resumes only while its worker process and machine remain running.
- AI descriptions and summaries can be wrong or omit events between sampled frames. The timestamped SIO observations remain visible for review.
