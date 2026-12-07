from contextlib import closing
from fractions import Fraction
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bridge.broll_search import get_broll_source, prepare_broll_selection, search_broll
from bridge.safety import ValidationError
from bridge.vertical_social_broll import validate_provided_broll
from bridge.vertical_social_workflow import prepare_vertical_social_plan


class BrollSearchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.media = self.root / "media"
        self.media.mkdir()
        self.config = SimpleNamespace(state_path=self.root / "state.json", media_roots=(self.media,))
        self.db_path = self.root / "broll_archive.sqlite3"
        self.model = self.root / "modello"
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT)")
            db.executemany("INSERT INTO metadata VALUES(?, ?)",
                           [("schema_version", "1"), ("text_model_path", str(self.model)),
                            ("archive_root", str(self.media)),
                            ("models_fingerprint", "test"), ("text_model_fingerprint", "model1")])
            db.execute("""CREATE TABLE segments(id TEXT PRIMARY KEY, path TEXT, size INTEGER,
                        mtime_ns INTEGER, fps_num INTEGER, fps_den INTEGER, start_frame INTEGER,
                        end_frame INTEGER, embedding BLOB)""")

    def index(self, segment_id, name="laser.mov", start=0, end=120, similarity=1.0, fps=(30, 1),
              root=None):
        path = (root or self.media) / name
        if not path.exists():
            path.write_bytes(b"fixture")
        stat = path.stat()
        vector = np.array([similarity, (1 - similarity**2)**0.5], dtype="<f4")
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("INSERT INTO segments VALUES (?,?,?,?,?,?,?,?,?)", (
                segment_id, str(path), stat.st_size, stat.st_mtime_ns, *fps, start, end, vector.tobytes()))
        return path

    def search(self, limit=3, duration=60):
        with patch("bridge.broll_visual.encode_query", return_value=np.array([1.0, 0.0], dtype="<f4")), \
                patch("bridge.broll_visual.snapshot_fingerprint", return_value="model1"):
            return search_broll(self.config, "dettaglio del manipolo", duration, limit)

    def test_selects_distinct_shots_and_produces_normal_plan(self):
        self.index("first")
        self.index("overlap", start=15, end=135, similarity=0.999)
        self.index("later-in-same-file", start=120, end=240, similarity=0.97)
        self.index("other-file", name="secondo.mp4", similarity=0.96)
        results = self.search()
        self.assertEqual(["first", "other-file", "later-in-same-file"],
                         [r["candidate_id"] for r in results])
        choice = results[1]
        self.assertEqual((30, 90), (choice["start_frame"], choice["end_frame"]))
        action = prepare_broll_selection(self.config, choice["candidate_id"], choice["start_frame"],
                                         choice["end_frame"], 150, "Dettaglio del manipolo")
        self.assertEqual(choice["candidate_id"], action["archive_candidate_id"])
        self.assertEqual({"start_frame": 150, "end_frame": 210}, action["timeline_range"])
        self.assertEqual((30, 90), validate_provided_broll(action, 250)["source_range"])
        plan = prepare_vertical_social_plan(self.root / "plans.json", "PC_PERSONALE",
                                            {"total_frames": 250}, [action])
        self.assertEqual("PROPOSED", plan.state)

    def test_filters_invalid_rate_short_removed_outside_and_modified_sources(self):
        self.index("wrong-rate", fps=(30, 0))
        self.index("short", end=25)
        self.index("removed", name="removed.mov").unlink()
        self.index("stale", name="changed.mov").write_bytes(b"replacement clip")
        self.index("outside", name="outside.mov", root=self.root)
        self.index("good", name="approved.mov")
        self.assertEqual(["good"], [r["candidate_id"] for r in self.search()])
        for bad in ("wrong-rate", "removed", "stale", "outside", "unknown"):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                get_broll_source(self.config, bad, 0, 15)

    def test_search_and_selection_convert_native_frames_to_exact_timeline_duration(self):
        for fps, frames in [(Fraction(25), 50), (Fraction(50), 100), (Fraction(60), 120),
                            (Fraction(30000, 1001), 60)]:
            with self.subTest(fps=fps):
                with closing(sqlite3.connect(self.db_path)) as db, db:
                    db.execute("DELETE FROM segments")
                self.index("hit", end=2 * frames, fps=(fps.numerator, fps.denominator))
                choice, = self.search(duration=60)
                self.assertEqual((str(fps), fps.numerator, fps.denominator),
                                 (choice["fps"], choice["fps_num"], choice["fps_den"]))
                self.assertEqual(frames, choice["end_frame"] - choice["start_frame"])
                self.assertEqual(60, choice["timeline_duration_frames"])
                action = prepare_broll_selection(self.config, "hit", choice["start_frame"],
                                                choice["end_frame"], 150, "Scelta seconda")
                self.assertEqual({"start_frame": 150, "end_frame": 210}, action["timeline_range"])
                self.assertEqual((fps.numerator, fps.denominator),
                                 (action["source_fps_num"], action["source_fps_den"]))
                validate_provided_broll(action, 250)

    def test_only_offers_native_ranges_mapping_back_to_requested_duration(self):
        self.index("lowfps", fps=(25, 1))
        self.index("highfps", name="high.mov", fps=(60, 1), end=5)
        # 3 requested timeline frames need 2.5 at 25fps: neither 2 nor 3 maps back to 3.
        # 60fps would need 6 native frames but this shot has just 5.
        self.assertEqual([], self.search(duration=3))
        self.assertEqual(2, len(self.search(duration=2)))
        with self.assertRaisesRegex(ValidationError, "deve durare"):
            prepare_broll_selection(self.config, "highfps", 0, 1, 150, "troppo breve")

    def test_refresh_or_change_of_source_invalidates_old_selection(self):
        path = self.index("hit")
        self.assertEqual((path, Fraction(30)), get_broll_source(self.config, "hit", 5, 65))
        path.write_bytes(b"replaced after preview")
        with self.assertRaisesRegex(ValidationError, "modificato"):
            prepare_broll_selection(self.config, "hit", 5, 65, 0, "approvato")
        self.assertEqual([], self.search())

    def test_bounds_and_empty_or_wrong_inputs(self):
        self.index("hit", start=30, end=90)
        for start, end in [(29, 90), (30, 91), (30, 30), (30, True)]:
            with self.subTest(start=start, end=end), self.assertRaises(ValidationError):
                get_broll_source(self.config, "hit", start, end)
        for limit, duration in [(0, 60), (4, 60), (True, 60), (1, 0), (1, 1.5), (1, 121)]:
            with self.subTest(limit=limit, duration=duration), self.assertRaises(ValidationError):
                self.search(limit, duration)
        with self.assertRaisesRegex(ValidationError, "Inizio"):
            prepare_broll_selection(self.config, "hit", 30, 90, False, "conferma")
        with self.assertRaisesRegex(ValidationError, "motivo"):
            prepare_broll_selection(self.config, "hit", 30, 90, 0, "  ")

    def test_changed_text_model_rejects_mixed_embeddings(self):
        self.index("hit")
        with patch("bridge.broll_visual.snapshot_fingerprint", return_value="other"), \
                self.assertRaisesRegex(ValidationError, "Modello B-roll cambiato"):
            search_broll(self.config, "manipolo", 60)

    def test_read_only_lookup_never_creates_a_missing_database(self):
        self.db_path.unlink()
        with self.assertRaisesRegex(ValidationError, "assente"):
            get_broll_source(self.config, "hit", 0, 60)
        self.assertFalse(self.db_path.exists())


if __name__ == "__main__":
    unittest.main()
