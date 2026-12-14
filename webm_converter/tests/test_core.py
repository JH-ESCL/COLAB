import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core  # noqa: E402

VP9 = """Input #0, matroska,webm, from 'a.webm':
  Duration: 00:01:02.50, start: 0.000000, bitrate: 900 kb/s
  Stream #0:0(eng): Video: vp9 (Profile 0), yuv420p(tv, bt709, progressive), 1920x1080, SAR 1:1 DAR 16:9, 30 fps
  Stream #0:1(eng): Audio: opus, 48000 Hz, stereo, fltp (default)
"""
FULL = """  Duration: N/A, start: 0.000000, bitrate: N/A
  Stream #0:0: Video: vp9 (Profile 0), yuv420p(pc, progressive), 320x240, SAR 1:1 DAR 4:3, 30 fps
"""
H264 = """  Duration: 01:00:00.00, start: 0.000000, bitrate: 1 kb/s
  Stream #0:0: Video: h264 (High), yuv420p(progressive), 640x360 [SAR 1:1 DAR 16:9], 30 fps
  Stream #0:1: Audio: aac (LC), 44100 Hz, mono, fltp
"""
COVER = """  Duration: 00:00:03.00, start: 0.000000, bitrate: 1 kb/s
  Stream #0:0: Audio: opus, 48000 Hz, stereo, fltp
  Stream #0:1: Video: mjpeg, yuvj420p(pc), 500x500, 90k tbr (attached pic)
"""


class ParseInfo(unittest.TestCase):
    def test_vp9(self):
        i = core.parse_info(VP9)
        self.assertAlmostEqual(i.duration, 62.5)
        self.assertEqual((i.vcodec, i.pix_fmt, i.width, i.height, i.acodec), ("vp9", "yuv420p", 1920, 1080, "opus"))
        self.assertFalse(i.full_range)
        self.assertFalse(core.can_copy_video(i))

    def test_full_range_no_duration(self):
        i = core.parse_info(FULL)
        self.assertIsNone(i.duration)
        self.assertTrue(i.full_range)
        self.assertFalse(i.has_audio)

    def test_h264_copy(self):
        i = core.parse_info(H264)
        self.assertEqual(i.duration, 3600)
        self.assertTrue(core.can_copy_video(i))
        self.assertTrue(core.can_copy_audio(i))

    def test_cover_art_ignored(self):
        i = core.parse_info(COVER)
        self.assertFalse(i.has_video)
        self.assertEqual(i.acodec, "opus")


class Command(unittest.TestCase):
    def test_encode(self):
        cmd = core.build_command("ff", "a.webm", "a.mp4", core.parse_info(VP9), "최고 (큰 용량)")
        s = " ".join(cmd)
        self.assertIn("-c:v libx264", s)
        self.assertIn("-crf 17", s)
        self.assertIn("trunc(iw/2)*2", s)
        self.assertIn("-c:a aac", s)
        self.assertIn("+faststart", s)
        self.assertEqual(cmd[-1], "a.mp4")

    def test_copy(self):
        s = " ".join(core.build_command("ff", "a.mkv", "a.mp4", core.parse_info(H264)))
        self.assertIn("-c:v copy", s)
        self.assertIn("-c:a copy", s)
        self.assertNotIn("-vf", s)

    def test_no_audio(self):
        s = " ".join(core.build_command("ff", "a.webm", "a.mp4", core.parse_info(FULL)))
        self.assertNotIn("0:a", s)
        self.assertNotIn("-c:a", s)

    def test_unknown_quality_falls_back(self):
        s = " ".join(core.build_command("ff", "a", "b", core.parse_info(VP9), "???"))
        self.assertIn("-crf 21", s)


class Progress(unittest.TestCase):
    def test_lines(self):
        self.assertEqual(core.parse_progress("out_time_us=2500000\n"), 2.5)
        self.assertEqual(core.parse_progress("out_time_ms=1000000"), 1.0)
        self.assertAlmostEqual(core.parse_progress("out_time=00:01:02.500000"), 62.5)
        self.assertIsNone(core.parse_progress("out_time_us=N/A"))
        self.assertIsNone(core.parse_progress("out_time=-577014:32:22.77"))
        self.assertIsNone(core.parse_progress("frame=10"))


class Names(unittest.TestCase):
    def test_unique(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "clip.webm"
            src.write_bytes(b"x")
            self.assertEqual(core.output_path(src).name, "clip.mp4")
            (Path(d) / "clip.mp4").write_bytes(b"x")
            self.assertEqual(core.output_path(src).name, "clip (1).mp4")
            (Path(d) / "clip (1).mp4").write_bytes(b"x")
            self.assertEqual(core.output_path(src).name, "clip (2).mp4")
            out = Path(d) / "out"
            self.assertEqual(core.output_path(src, out), out / "clip.mp4")

    def test_mp4_source_not_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "v.mp4"
            src.write_bytes(b"x")
            self.assertEqual(core.output_path(src).name, "v (1).mp4")

    def test_format(self):
        self.assertEqual(core.format_time(62.4), "1:02")
        self.assertEqual(core.format_time(3725), "1:02:05")
        self.assertEqual(core.format_time(None), "-")
        self.assertEqual(core.format_size(500), "500 B")
        self.assertEqual(core.format_size(1536 * 1024), "1.5 MB")


if __name__ == "__main__":
    unittest.main()
