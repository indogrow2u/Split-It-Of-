"""Exercise the panel callbacks without launching assistants or editing Resolve."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


PANEL = Path(__file__).resolve().parents[1] / "integrations/davinci/workflow-panel/SIO Video Assistant.py"


class PanelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        jobs = root / "output/resolve-jobs"
        folder = jobs / "example"
        folder.mkdir(parents=True)
        (jobs / "preferences.json").write_text(json.dumps({"provider": "Codex", "commandPath": str(PANEL)}))
        (folder / "summary.txt").write_text("00:00:00-00:00:02 Opening shot")
        (folder / "job.json").write_text(json.dumps({
            "jobId": "example", "status": "completed", "stage": "edit_applied",
            "planId": "ab123456", "videoPath": "a"*92 + ".mp4", "progress": 100,
            "summaryPath": str(folder / "summary.txt")
        }))
        self.items = {}

        def widget(options):
            obj = SimpleNamespace(**dict({"Hidden": False, "Enabled": True, "Text": ""}, **options))
            self.items[options["ID"]] = obj
            return obj

        ui = MagicMock()
        ui.HGroup.side_effect = lambda options, children: widget(options)
        for name in ("Button", "TextEdit", "Label", "LineEdit"):
            getattr(ui, name).side_effect = widget
        bmd = MagicMock()
        bmd.UIDispatcher.return_value.AddWindow.return_value.GetItems.return_value = self.items
        self.scope = dict(fusion=SimpleNamespace(UIManager=ui), bmd=bmd, resolve=MagicMock())
        with patch.dict(os.environ, {"SIO_PACKAGE_DIR": str(root)}):
            exec(compile(PANEL.read_text(encoding="utf-8"), str(PANEL), "exec"), self.scope)
        self.scope["ASSISTANT_SETUP_HELPER"] = PANEL
        self.scope["provider_command"] = lambda name: str(PANEL) if name != "Google Antigravity" else None
        self.process = MagicMock()
        self.scope["subprocess"] = SimpleNamespace(Popen=MagicMock(return_value=self.process))

    def tick(self, code):
        self.process.poll.return_value = code
        self.scope["LAST_REFRESH"] = 0
        self.scope["refresh_job"]()

    def test_repeated_setup_and_cancel_restore_edit(self):
        s = self.scope
        self.assertFalse(self.items["deliveryRow"].Hidden)
        self.assertLessEqual(len(self.items["job"].Text), 58)
        for code in (1, 0, 2):
            s["on_integrate_clicked"](None)
            s["on_integrate_clicked"](None)
            s["INTEGRATION_STARTED_AT"] = 0
            self.tick(None)
            self.assertIs(s["INTEGRATION_PROCESS"], self.process)
            self.tick(code)
            self.assertTrue(all(self.items[k].Hidden for k in s["MAIN_CONTROLS"]))
            self.assertTrue(all(not self.items[k].Hidden for k in s["CHOICE_CONTROLS"]))
            s["finish_selection"]("Cancelled")
            self.assertTrue(self.items["integrate"].Enabled)
            self.assertTrue(self.items["cancelChoice"].Hidden)
            self.assertFalse(self.items["job"].Hidden)
            self.assertFalse(self.items["deliveryRow"].Hidden)
            self.assertTrue(self.items["destination"].Hidden)
            self.assertIn("Opening shot", self.items["summary"].PlainText)
        self.assertEqual(s["subprocess"].Popen.call_count, 3)

    def test_provider_and_plan_survive_page_change(self):
        s = self.scope
        s["show_view"]("plan")
        self.items["instruction"].Text = "Save my draft"
        s["on_integrate_clicked"](None)
        self.tick(0)
        s["pick_assistant"]("Google Antigravity")
        self.assertIn("Install", self.items["choiceStatus"].Text)
        self.assertEqual(s["selected_provider"](), "Codex")
        s["pick_assistant"]("Claude Code")
        self.assertEqual(s["selected_provider"](), "Claude Code")
        self.assertFalse(self.items["requestRow"].Hidden)
        self.assertEqual(self.items["instruction"].Text, "Save my draft")
        self.assertTrue(self.items["summary"].Hidden)
        self.assertFalse(self.items["plan"].Hidden)

    def test_helper_start_failure_still_allows_cancel(self):
        s = self.scope
        s["subprocess"].Popen.side_effect = OSError("unavailable")
        s["on_integrate_clicked"](None)
        self.assertFalse(self.items["cancelChoice"].Hidden)
        s["finish_selection"]("Cancelled")
        self.assertTrue(self.items["start"].Enabled)
        self.assertTrue(self.items["integrate"].Enabled)

    def test_window_can_expand_after_relayout(self):
        s = self.scope
        window = s["window"]
        window.Geometry = [0, 0, 1536, 816]

        def constrained_layout():
            # Simulate Fusion imposing the minimum width as the maximum.
            window.MaximumSize = [540, 16384]

        def check_size():
            self.assertGreaterEqual(window.MaximumSize[0], 1536)
            self.assertGreaterEqual(window.MaximumSize[1], 816)
            self.assertEqual(window.Geometry, [0, 0, 1536, 816])

        window.RecalcLayout.side_effect = constrained_layout
        for view in ("plan", "summary", "details"):
            s["show_view"](view)
            check_size()
        s["on_integrate_clicked"](None)
        self.tick(0)
        check_size()
        s["finish_selection"]("Cancelled")
        check_size()
        for control in ("start", "integrate", "preview", "export", "destination"):
            self.assertFalse(hasattr(self.items[control], "MaximumSize"))

    def test_preset_preserves_draft_and_requires_review(self):
        s = self.scope
        self.assertTrue(self.items["presetRow"].Hidden)
        s["show_view"]("plan")
        self.assertFalse(self.items["presetRow"].Hidden)
        s["REVIEW_TOKEN"] = "pending"
        s["REVIEW_INSTRUCTION"] = "Keep the ending"
        self.items["instruction"].Text = "Keep the ending"
        s["choose_preset"]("teaser")
        self.assertFalse(self.items["approve"].Enabled)
        self.assertEqual(self.items["editPlan"].Text, "Revise plan")
        s["choose_preset"]("trailer")
        draft = self.items["instruction"].Text
        self.assertIn("60-second", draft)
        self.assertNotIn("30-second", draft)
        self.assertTrue(draft.endswith("Keep the ending"))
        self.items["instruction"].Text = "Keep the ending"
        s["instruction_changed"]()
        self.assertTrue(self.items["approve"].Enabled)
        s["show_view"]("summary")
        self.assertTrue(self.items["presetRow"].Hidden)
