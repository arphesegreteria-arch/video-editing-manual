from __future__ import annotations

from fractions import Fraction
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bridge.broll_preview import MAX_PREVIEW_BYTES, MAX_SAMPLES, MAX_SIDE, preview_gif
from bridge.safety import ValidationError


def write_fixture(path: Path, fps: Fraction, count: int, start_pts: int = 0):
    import av
    from PIL import Image

    with av.open(str(path), mode="w") as output:
        stream = output.add_stream("png", rate=fps)
        stream.width, stream.height, stream.pix_fmt = 320, 80, "rgb24"
        for index in range(count):
            image = Image.new("RGB", (320, 80), (index % 256, 20, 40))
            frame = av.VideoFrame.from_image(image)
            frame.pts = index + start_pts
            frame.time_base = 1 / fps
            for packet in stream.encode(frame):
                output.mux(packet)
        for packet in stream.encode():
            output.mux(packet)


class BrollPreviewTests(unittest.TestCase):
    def test_exact_bounds_of_animated_range_at_rational_rate_with_source_offset(self):
        from PIL import Image, ImageSequence
        fps = Fraction(30000, 1001)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "clip.mov"
            write_fixture(path, fps, 58, start_pts=30)
            data = preview_gif(path, 9, 54, fps)
        self.assertLessEqual(len(data), MAX_PREVIEW_BYTES)
        with Image.open(BytesIO(data)) as preview:
            self.assertEqual(preview.format, "GIF")
            self.assertEqual(preview.size, (MAX_SIDE, MAX_SIDE // 4))
            frames = [(f.convert("RGB").getpixel((0, 0))[0], f.info["duration"])
                      for f in ImageSequence.Iterator(preview)]
        self.assertGreater(len(frames), 2)
        self.assertLessEqual(len(frames), MAX_SAMPLES)
        self.assertEqual((frames[0][0], frames[-1][0]), (9, 53))
        self.assertTrue(all(9 <= n < 54 for n, _ in frames))
        self.assertAlmostEqual(sum(duration for _, duration in frames), 45 * 1000 / fps, delta=10)

    def test_single_frame_and_end_beyond_media(self):
        from PIL import Image
        fps = Fraction(30)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "breve.mov"
            write_fixture(path, fps, 7)
            with Image.open(BytesIO(preview_gif(path, 6, 7, fps))) as image:
                self.assertEqual((image.n_frames, image.convert("RGB").getpixel((0, 0))[0]), (1, 6))
            with self.assertRaises(ValidationError):
                preview_gif(path, 1, 8, fps)
            with self.assertRaises(ValidationError):
                preview_gif(path, 1, 3, Fraction(24))

    def test_invalid_or_unreadable_source(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "unreadable.mov"
            path.write_bytes(b"not a movie")
            for start, end in [(0, 1), (-1, 1), (12, 12), (True, 4)]:
                with self.subTest(start=start, end=end), self.assertRaises(ValidationError):
                    preview_gif(path, start, end, Fraction(30))


if __name__ == "__main__":
    unittest.main()
