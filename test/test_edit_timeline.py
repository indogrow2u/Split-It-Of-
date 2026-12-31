import json
import unittest
from unittest.mock import Mock
from pathlib import Path
from tempfile import TemporaryDirectory
from integrations.davinci.edit_timeline import source, decide, save, same_modified


class PlanTest(unittest.TestCase):
    def test_js_timestamp_roundtrip(self):
        current = "1798091027874892700"
        self.assertTrue(same_modified(1798091027874892800, current))
        self.assertTrue(same_modified(current, current))
        self.assertFalse(same_modified("1798091027874892800", current))
        self.assertFalse(same_modified(1798091027874892800, "1798091027874893700"))

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        video = self.folder / "video.mp4"
        video.touch()
        self.resolve = Mock()
        self.project = self.resolve.GetCurrentProject.return_value
        self.project.GetUniqueId.return_value = "project"
        self.original = self.project.GetCurrentTimeline.return_value
        self.original.GetName.return_value = "Timeline 1"
        self.original.GetUniqueId.return_value = "original"
        self.original.GetTrackCount.return_value = 1
        source_item = Mock()
        self.original.GetItemListInTrack.return_value = [source_item]
        self.media = source_item.GetMediaPoolItem.return_value
        self.media.GetUniqueId.return_value = "media"
        self.media.GetClipProperty.side_effect = lambda key=None: str(video) if key else {"Frames":"50","FPS":10,"Audio Ch":"2"}
        self.pool = self.project.GetMediaPool.return_value
        self.dest = self.pool.CreateEmptyTimeline.return_value
        self.dest.GetName.return_value = "SIO Edit test"
        self.dest.GetUniqueId.return_value = "dest"
        self.dest.GetTrackCount.return_value = 1
        def activate(timeline):
            self.project.GetCurrentTimeline.return_value = timeline
            return True
        self.project.SetCurrentTimeline.side_effect = activate
        placed = []
        def append(infos):
            info, = infos
            item = Mock()
            item.GetMediaPoolItem.return_value = info["mediaPoolItem"]
            item.GetSourceStartFrame.return_value = info["startFrame"]
            item.GetSourceEndFrame.return_value = info["endFrame"] - 1
            item.GetStart.return_value = len(placed)*15
            item.GetEnd.return_value = item.GetStart()+15
            placed.append(item)
            return [item]
        self.pool.AppendToTimeline.side_effect = append
        self.dest.GetItemListInTrack.return_value = placed
        state = dict(jobId=self.folder.name, status="review_required", planId="test", planInstruction="teaser",
                     timeline="Timeline 1", videoPath=str(video))
        state["planSource"] = source(self.resolve,state)[3]
        save(self.folder / "job.json", state)
        self.plan = dict(clips=[dict(start=0.5,end=2,reason="A"),dict(start=2.5,end=4,reason="B")],limitations="")
        save(self.folder / "edit-test.json", self.plan)
        self.review = decide(self.resolve,self.folder,"preview")

    def apply(self, action="approve", instruction="teaser"):
        return decide(self.resolve,self.folder,action,self.review["token"],instruction)

    def test_approve(self):
        self.assertIn("00:00:03.000",self.review["text"])
        self.assertEqual(self.apply()["status"],"edit_applied")
        calls = self.pool.AppendToTimeline.call_args_list
        self.assertEqual([(c.args[0][0]["startFrame"],c.args[0][0]["endFrame"]) for c in calls],[(5,20),(25,40)])
        self.assertEqual(self.project.GetCurrentTimeline(),self.dest)
        with self.assertRaises(ValueError):
            self.apply()
        self.pool.CreateEmptyTimeline.assert_called_once()

    def test_review_shows_edit_time_separately_from_source(self):
        text = self.review["text"]
        self.assertIn("Planned length 00:00:03.000", text)
        self.assertIn("Edit 00:00:01.500 - 00:00:03.000", text)
        self.assertIn("Source 00:00:02.500 - 00:00:04.000", text)
        self.pool.CreateEmptyTimeline.assert_not_called()

    def test_reject(self):
        self.assertEqual(self.apply("reject")["status"],"plan_rejected")
        self.pool.CreateEmptyTimeline.assert_not_called()

    def test_stale(self):
        with self.assertRaises(ValueError):
            self.apply(instruction="changed")
        self.original.GetUniqueId.return_value = "changed"
        with self.assertRaises(ValueError):
            self.apply()
        self.plan["clips"][0]["end"] = 1
        save(self.folder / "edit-test.json", self.plan)
        with self.assertRaisesRegex(ValueError,"Plan changed"):
            self.apply()
        self.pool.CreateEmptyTimeline.assert_not_called()

    def test_partial(self):
        self.pool.AppendToTimeline.side_effect = [[Mock()], []]
        self.assertEqual(self.apply()["status"],"edit_failed")
        self.assertEqual(self.project.GetCurrentTimeline(),self.original)
        self.pool.DeleteTimelines.assert_called_once_with([self.dest])

    def test_auto_switch_source_timeline(self):
        other = Mock()
        other.GetName.return_value = "SIO Edit previous"
        other.GetUniqueId.return_value = "other"
        self.project.GetCurrentTimeline.return_value = other
        self.project.GetTimelineCount.return_value = 2
        self.project.GetTimelineByIndex.side_effect = lambda idx: self.original if idx == 1 else other
        state = json.loads((self.folder / "job.json").read_text(encoding="utf-8"))
        # Strict check without auto_switch still fails closed.
        with self.assertRaises(ValueError):
            source(self.resolve, state)
        # With auto_switch=True, start_edit_plan switches back to the analyzed source timeline.
        _, timeline, _, identity = source(self.resolve, state, auto_switch=True)
        self.assertEqual(timeline, self.original)
        self.assertEqual(identity[1], "original")

    def test_many_cuts_boundary_rounding(self):
        # 10 rapid back-to-back cuts across 5.0s (50 frames @ 10 fps) including
        # a tiny float tail overshoot and tight adjacent boundaries.
        clips = [dict(start=round(i * 0.5, 2), end=round((i + 1) * 0.5 + (0.04 if i == 9 else 0), 2), reason=f"C{i}")
                 for i in range(10)]
        save(self.folder / "edit-test.json", dict(clips=clips, limitations=""))
        review = decide(self.resolve, self.folder, "preview")
        self.assertEqual(review["status"], "ready")
        self.assertIn("10 cuts", review["text"])
        self.assertIn("Planned length 00:00:05.000", review["text"])

    def test_tail_rounding_clamp(self):
        # Video has 50 frames at 10 fps (5.0s). A tiny FFmpeg rounding overshoot
        # to 5.2s on the final cut should clamp cleanly to frame 50.
        plan = dict(clips=[dict(start=3.0, end=5.2, reason="End")], limitations="")
        save(self.folder / "edit-test.json", plan)
        review = decide(self.resolve, self.folder, "preview")
        self.assertEqual(review["status"], "ready")
        self.assertIn("Source 00:00:03.000 - 00:00:05.000", review["text"])

    def test_vertical_reel_with_continuous_audio(self):
        plan = dict(
            clips=[dict(start=0.5,end=2,reason="Hook"),dict(start=2.5,end=4,reason="Peak")],
            format="vertical_9_16",
            audioMode="continuous_source",
            audioStart=0.5,
            limitations="",
        )
        save(self.folder / "edit-test.json", plan)
        review = decide(self.resolve, self.folder, "preview")
        self.assertIn("9:16 Vertical", review["text"])
        self.assertIn("Seamless continuous source track", review["text"])
        result = decide(self.resolve, self.folder, "approve", review["token"], "teaser")
        self.assertEqual(result["status"], "edit_applied")
        self.assertIn("9:16 vertical", result["message"])
        self.assertIn("seamless audio", result["message"])
        appends = [c.args[0][0] for c in self.pool.AppendToTimeline.call_args_list]
        self.assertEqual(len(appends), 3)
        self.assertEqual(appends[0]["mediaType"], 1)
        self.assertEqual(appends[1]["mediaType"], 1)
        self.assertEqual(appends[2]["mediaType"], 2)
        self.assertEqual(appends[2]["startFrame"], 5)
        self.assertEqual(appends[2]["endFrame"], 35)
