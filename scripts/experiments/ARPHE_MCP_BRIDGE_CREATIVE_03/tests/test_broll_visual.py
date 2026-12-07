from contextlib import closing
from fractions import Fraction
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import av
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from bridge import broll_visual as visual


def write_movie(path, *, discontinuity=False):
    with av.open(str(path), "w") as out:
        stream = out.add_stream("mpeg4", rate=6)
        stream.width = stream.height = 32
        stream.pix_fmt = "yuv420p"
        for i in range(31):
            array = np.zeros((32, 32, 3), dtype="uint8")
            array[:, :, int(i >= 24)] = 255
            frame = av.VideoFrame.from_ndarray(array, format="rgb24")
            frame.pts = i + int(discontinuity and i >= 25)
            frame.time_base = Fraction(1, 6)
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)


class TestVisualArchive(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.archive = base / "media" / "B-roll"
        self.archive.mkdir(parents=True)
        self.config = SimpleNamespace(state_path=base / "state" / "state.json", media_roots=[base / "media"])
        self.model = base / "model"
        self.model.mkdir()
        (self.model / "modules.json").write_text("[]")
        self.movie = self.archive / "C0001.mp4"
        write_movie(self.movie)
        self.db = self.config.state_path.parent / visual.DB_FILENAME

    def rows(self):
        with closing(sqlite3.connect(self.db)) as db:
            return db.execute("SELECT id,start_frame,end_frame,embedding FROM segments ORDER BY start_frame").fetchall()

    def build(self):
        return visual.build_index(self.config, self.archive, self.model, self.model)

    def test_decoded_frames_generate_searchable_ranges_independent_of_filename(self):
        class TestEncoder:
            def encode(self, batch, **kwargs):
                vectors = np.zeros((len(batch), 512), dtype="float32")
                for i, sample in enumerate(batch):
                    if isinstance(sample, str):
                        vectors[i, 0] = 1
                    else:
                        vectors[i, :3] = np.mean(sample, axis=(0, 1))
                return vectors

        with patch.object(visual, "_load_encoder", return_value=TestEncoder()):
            self.assertEqual(self.build()["segments"], 2)
            records = self.rows()
            self.assertEqual([r[1:3] for r in records], [(0, 24), (24, 31)])
            self.assertGreater(np.frombuffer(records[0][3], dtype="<f4")[0], .99)
            self.assertGreater(np.frombuffer(records[1][3], dtype="<f4")[1], .99)
            self.assertEqual(self.build()["reused"], 1)
            self.assertEqual(self.rows(), records)
            self.movie.rename(self.archive / "C0002.mp4")
            self.assertEqual(self.build()["indexed"], 1)
            self.assertTrue(set(r[0] for r in records).isdisjoint(r[0] for r in self.rows()))
            (self.archive / "C0002.mp4").unlink()
            self.assertEqual(self.build()["segments"], 0)

    def test_failed_model_run_preserves_previous_snapshot_and_changed_media_gets_new_ids(self):
        def vector(samples, **options):
            return np.ones((len(samples), 512), dtype="<f4")
        with patch.object(visual, "_load_encoder", return_value=SimpleNamespace(encode=vector)):
            self.build()
            old = self.rows()
            stat = self.movie.stat()
            os.utime(self.movie, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10000000))
            with patch.object(visual, "_encode_samples", side_effect=RuntimeError("encoder stopped")):
                with self.assertRaises(RuntimeError):
                    self.build()
            self.assertEqual(self.rows(), old)
            self.build()
            self.assertNotEqual(self.rows()[0][0], old[0][0])

    def test_variable_rate_and_out_of_scope_sources_are_not_indexed(self):
        write_movie(self.movie, discontinuity=True)
        with patch.object(visual, "_load_encoder"), patch.object(visual, "encode_query"):
            result = self.build()
        self.assertEqual(result["segments"], 0)
        self.assertIn("frame rate variabile", result["skipped"][0]["reason"])
        with self.assertRaisesRegex(ValueError, "media_roots"):
            visual.build_index(self.config, self.model, self.model, self.model)

    def test_symlink_target_outside_archive_is_not_followed(self):
        outside = self.archive.parent / "private.mp4"
        self.movie.rename(outside)
        try:
            self.movie.symlink_to(outside)
        except OSError:
            self.skipTest("symlinks unsupported by current user")
        with patch.object(visual, "_load_encoder"), patch.object(visual, "encode_query"):
            self.assertEqual(self.build()["segments"], 0)


if __name__ == "__main__":
    unittest.main()
