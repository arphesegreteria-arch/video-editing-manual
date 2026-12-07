from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class BrollPlanTests(unittest.TestCase):
    def test_provided_broll_requires_explicit_asset_and_ranges(self):
        from bridge.vertical_social_broll import validate_provided_broll
        result = validate_provided_broll({
            "type": "B_ROLL_PROVIDED", "state": "APPROVED", "reason": "mostrare studio",
            "timeline_range": {"start_frame": 30, "end_frame": 90},
            "source_range": {"start_frame": 0, "end_frame": 60},
            "asset_path": "C:/allowed/studio.mov",
        }, 300)
        self.assertEqual((30, 90), result["timeline_range"])

    def test_generated_broll_stays_blocked_without_provider_gate(self):
        from bridge.vertical_social_broll import validate_generated_broll
        with self.assertRaisesRegex(Exception, "bloccato"):
            validate_generated_broll({"type": "B_ROLL_GENERATED"})

    def test_apply_provided_broll_writes_only_provisional_track_and_reads_duration(self):
        from bridge.vertical_social_broll import apply_provided_broll

        class Appended:
            def GetDuration(self): return 60

        class Timeline:
            def __init__(self): self.tracks = 1
            def GetName(self): return "__ARPHE_VERTICAL_PLAN"
            def AddTrack(self, kind): self.tracks += 1; return kind == "video"
            def GetTrackCount(self, kind): return self.tracks

        class Pool:
            def __init__(self): self.payload = None
            def AppendToTimeline(self, payload): self.payload = payload; return [Appended()]

        class Project:
            def __init__(self, pool): self.pool = pool
            def GetMediaPool(self): return self.pool

        action = {
            "type": "B_ROLL_PROVIDED", "state": "APPROVED", "reason": "mostrare studio",
            "timeline_range": {"start_frame": 30, "end_frame": 90},
            "source_range": {"start_frame": 0, "end_frame": 60},
            "asset_path": "C:/allowed/studio.mov",
        }
        pool = Pool()
        with tempfile.TemporaryDirectory() as raw, \
                patch("bridge.vertical_social_broll.allowed_media", return_value=Path(raw) / "studio.mov"), \
                patch("bridge.vertical_social_broll.import_media_item", return_value=object()):
            result = apply_provided_broll(object(), Project(pool), Timeline(), SimpleNamespace(), action, 300)
        self.assertTrue(result["ok"])
        self.assertEqual(2, result["track_index"])
        self.assertEqual(2, pool.payload[0]["trackIndex"])


class ArchiveBrollApplyTests(unittest.TestCase):
    def setUp(self):
        from fractions import Fraction
        from unittest.mock import Mock

        self.source = Path("archivio") / "laser.mov"
        self.fps = Fraction(25)
        self.action = {
            "type": "B_ROLL_PROVIDED", "state": "APPROVED", "reason": "Dettaglio manipolo",
            "archive_candidate_id": "laser-7", "asset_path": str(self.source),
            "source_range": {"start_frame": 100, "end_frame": 150},
            "source_fps_num": 25, "source_fps_den": 1,
            "timeline_range": {"start_frame": 15, "end_frame": 75},
        }
        self.track_count = 2
        self.timeline = Mock()
        self.timeline.GetName.return_value = "__ARPHE_VERTICAL_PLAN"
        self.timeline.GetStartFrame.return_value = 108000
        self.timeline.GetSetting.return_value = "30.0"
        self.timeline.GetTrackCount.side_effect = lambda kind: self.track_count
        self.timeline.AddTrack.side_effect = self.add_track
        self.timeline.DeleteTrack.side_effect = self.delete_track
        self.project = Mock()
        self.project.GetSetting.return_value = "30"
        self.pool = self.project.GetMediaPool.return_value
        self.placed = Mock()
        self.placed.GetDuration.return_value = 60
        self.placed.GetStart.return_value = 108015
        self.pool.AppendToTimeline.return_value = [self.placed]

    def add_track(self, kind):
        self.assertEqual("video", kind)
        self.track_count += 1
        return True

    def delete_track(self, kind, index):
        self.assertEqual(("video", 3), (kind, index))
        self.track_count -= 1
        return True

    def apply(self):
        from bridge.vertical_social_broll import apply_provided_broll
        with patch("bridge.vertical_social_broll.allowed_media", return_value=self.source), \
             patch("bridge.broll_search.get_broll_source", return_value=(self.source, self.fps)), \
             patch("bridge.vertical_social_broll.import_media_item", return_value=object()):
            return apply_provided_broll(object(), self.project, self.timeline,
                                        SimpleNamespace(), self.action, 200)

    def test_native_ranges_and_timeline_start_offset(self):
        from fractions import Fraction
        for num, den, native_frames in [(25, 1, 50), (50, 1, 100), (30000, 1001, 60), (60000, 1001, 120)]:
            with self.subTest(fps=(num, den)):
                self.track_count = 2
                self.fps = Fraction(num, den)
                self.action.update(source_fps_num=num, source_fps_den=den)
                self.action["source_range"]["end_frame"] = 100 + native_frames
                self.assertTrue(self.apply()["ok"])
                item = self.pool.AppendToTimeline.call_args.args[0][0]
                self.assertEqual((100, 100 + native_frames, 108015, 3, 1), (
                    item["startFrame"], item["endFrame"], item["recordFrame"], item["trackIndex"], item["mediaType"]))
        self.timeline.DeleteTrack.assert_not_called()

    def test_stale_rate_fails_before_creating_track(self):
        from fractions import Fraction
        from bridge.safety import ValidationError
        self.fps = Fraction(24)
        with self.assertRaisesRegex(ValidationError, "frequenza"):
            self.apply()
        self.timeline.AddTrack.assert_not_called()

    def test_timeline_rate_checked_even_with_matching_project_default(self):
        from bridge.safety import ValidationError
        self.timeline.GetSetting.return_value = "25"
        with self.assertRaisesRegex(ValidationError, "30 fps"):
            self.apply()
        self.timeline.AddTrack.assert_not_called()
        self.timeline.GetSetting.return_value = ""
        self.assertTrue(self.apply()["ok"])

    def test_rejects_wrong_duration_or_invalid_rate(self):
        from bridge.safety import ValidationError
        for key, value in [("source_fps_num", 20), ("source_fps_num", None),
                           ("source_fps_den", 0), ("source_fps_den", True)]:
            with self.subTest(key=key, value=value), patch.dict(self.action, {key: value}):
                with self.assertRaises(ValidationError):
                    self.apply()
        self.timeline.AddTrack.assert_not_called()

    def test_failures_remove_only_new_track_and_allow_clean_retry(self):
        from bridge.safety import ValidationError
        for duration, start, items in [(61, 108015, [self.placed]), (60, 15, [self.placed]),
                                       (60, 108015, []), (60, 108015, [self.placed, self.placed])]:
            with self.subTest(duration=duration, start=start, count=len(items)):
                self.placed.GetDuration.return_value = duration
                self.placed.GetStart.return_value = start
                self.pool.AppendToTimeline.return_value = items
                with self.assertRaisesRegex(ValidationError, "Read-back"):
                    self.apply()
                self.assertEqual(2, self.track_count)
        self.pool.AppendToTimeline.return_value = [self.placed]
        self.assertTrue(self.apply()["ok"])
        self.assertEqual(3, self.track_count)
