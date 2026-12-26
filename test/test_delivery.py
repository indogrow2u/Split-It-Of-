import unittest
from pathlib import Path
from unittest.mock import Mock
from tempfile import TemporaryDirectory
from integrations.davinci.delivery import begin, poll


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.resolve = Mock()
        self.project = self.resolve.GetCurrentProject.return_value
        self.project.GetUniqueId.return_value = "project"
        self.timeline = self.project.GetCurrentTimeline.return_value
        self.timeline.GetUniqueId.return_value = "cut"
        self.timeline.GetStartFrame.return_value = 100
        self.timeline.GetEndFrame.return_value = 1600
        self.timeline.GetTrackCount.return_value = 1
        self.timeline.GetItemListInTrack.return_value = [Mock()]
        self.timeline.GetSetting.return_value = "720"
        self.project.GetCurrentRenderMode.return_value = 1
        self.project.GetRenderCodecs.return_value = {"H.264":"H264"}
        self.project.GetCurrentRenderFormatAndCodec.return_value = {"format":"mov","codec":"abc"}
        self.project.IsRenderingInProgress.return_value = False
        self.project.AddRenderJob.return_value = "ours"
        self.project.GetRenderJobList.return_value = [{"JobId":"ours","TimelineName":"approved"}]
        self.timeline.GetName.return_value = "approved"
        self.state = dict(stage="edit_applied", planSource=["project","original","source"],editedTimelineId="cut",planId="12345678")

    def start(self, mode="export"):
        return begin(self.resolve,self.folder,self.state,mode,str(self.folder/"output"))

    def test_export(self):
        record = self.start()
        self.project.StartRendering.assert_called_once_with(["ours"],False)
        self.project.LoadRenderPreset.assert_called_once()
        self.project.SetRenderSettings.assert_any_call({"SelectAllFrames":True})
        self.project.SetRenderSettings.assert_any_call({"ExportAudio":True})
        self.project.GetRenderJobStatus.return_value = {"JobStatus":"Rendering","CompletionPercentage":45}
        self.assertEqual(poll(self.resolve,self.folder)["percent"],45)
        self.project.GetRenderJobStatus.return_value = {"JobStatus":"Complete"}
        Path(record["path"]).write_bytes(b"mock render")
        self.assertEqual(poll(self.resolve,self.folder)["status"],"complete")
        self.project.DeleteRenderJob.assert_not_called()

    def test_legacy_preview(self):
        del self.state["editedTimelineId"]
        self.timeline.GetName.return_value = "SIO Edit 12345678"
        self.timeline.GetItemListInTrack.return_value[0].GetMediaPoolItem.return_value.GetUniqueId.return_value = "source"
        self.project.GetRenderJobList.return_value = [{"JobId":"ours","TimelineName":"SIO Edit 12345678"}]
        record = self.start("preview")
        self.assertEqual(Path(record["path"]).parent,self.folder/"previews")
        self.project.GetRenderJobStatus.return_value = {"JobStatus":"Cancelled"}
        self.assertEqual(poll(self.resolve,self.folder)["status"],"failed")

    def test_no_file(self):
        self.start()
        self.project.GetRenderJobStatus.return_value = {"JobStatus":"Complete"}
        self.assertEqual(poll(self.resolve,self.folder)["status"],"failed")

    def test_guard(self):
        self.project.IsRenderingInProgress.return_value = True
        with self.assertRaises(ValueError):
            self.start()
        self.project.IsRenderingInProgress.return_value = False
        self.timeline.GetUniqueId.return_value = "original"
        with self.assertRaises(ValueError):
            self.start()
        self.project.StartRendering.assert_not_called()

    def test_rejected_setting(self):
        self.project.SetRenderSettings.return_value = False
        with self.assertRaisesRegex(ValueError,"TargetDir"):
            self.start()
        self.project.LoadRenderPreset.assert_called_once()
        self.project.AddRenderJob.assert_not_called()
