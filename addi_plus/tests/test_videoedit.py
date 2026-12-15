"""동영상 편집 테스트: 파일 정보 읽기, ffmpeg 명령 만들기, 실제 MP4 내보내기, API(올리기·구간 요청·작업 상태).
실행: python -m unittest tests.test_videoedit"""
import base64
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("ADDI_HOME", tempfile.mkdtemp(prefix="addi_test_"))

import mock_server  # noqa: E402
import server  # noqa: E402
import videoedit as VE  # noqa: E402

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
FF = VE.ffmpeg_exe()

PROBE_MP4 = """Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'a.mp4':
  Duration: 00:01:05.52, start: 0.000000, bitrate: 1234 kb/s
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(progressive), 1920x1080 [SAR 1:1 DAR 16:9], 4000 kb/s, 29.97 fps, 29.97 tbr, 30k tbn (default)
  Stream #0:1[0x2](und): Audio: aac (LC) (mp4a / 0x6134706D), 48000 Hz, stereo, fltp, 128 kb/s (default)
"""
PROBE_PHONE = """  Duration: 00:00:10.00, start: 0.000000, bitrate: 9000 kb/s
  Stream #0:0[0x1](und): Video: hevc (Main) (hvc1 / 0x31637668), yuv420p(tv, bt709), 1920x1080, 9000 kb/s, 30 fps, 30 tbr, 600 tbn (default)
      Side data:
        displaymatrix: rotation of -90.00 degrees
  Stream #0:1[0x2](und): Audio: aac (LC) (mp4a / 0x6134706D), 44100 Hz, mono, fltp, 96 kb/s (default)
"""
PROBE_MP3 = """  Duration: 00:03:00.04, start: 0.025057, bitrate: 320 kb/s
  Stream #0:0: Audio: mp3 (mp3float), 44100 Hz, stereo, fltp, 320 kb/s
  Stream #0:1: Video: mjpeg (Baseline), yuvj420p(pc, bt470bg/unknown/unknown), 500x500 [SAR 1:1 DAR 1:1], 90k tbr, 90k tbn (attached pic)
"""


def png(w, h, rgba=(255, 255, 0, 255)) -> bytes:
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes(rgba) * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def make_media(d: Path) -> dict:
    """ffmpeg으로 시험용 동영상(소리 있음/없음)·음악·사진을 만든다."""
    q = ["-hide_banner", "-loglevel", "error", "-y"]
    subprocess.run([FF, *q, "-f", "lavfi", "-i", "testsrc=s=320x240:r=25:d=3", "-f", "lavfi", "-i", "sine=f=440:d=3",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(d / "영상.mp4")], check=True)
    subprocess.run([FF, *q, "-f", "lavfi", "-i", "testsrc2=s=240x320:r=30:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    str(d / "세로_무음.mp4")], check=True)
    subprocess.run([FF, *q, "-f", "lavfi", "-i", "sine=f=220:d=6", str(d / "음악.mp3")], check=True)
    (d / "사진.png").write_bytes(png(64, 48, (220, 40, 40, 255)))
    return {k: str(d / k) for k in ("영상.mp4", "세로_무음.mp4", "음악.mp3", "사진.png")}


def info(path: str) -> str:
    return subprocess.run([FF, "-hide_banner", "-i", path], capture_output=True, text=True, encoding="utf-8",
                          errors="replace").stderr


def wait_job(ed, job_id, limit=90):
    t0 = time.time()
    while ed.job_public(job_id)["state"] == "running" and time.time() - t0 < limit:
        time.sleep(0.2)
    return ed.job_public(job_id)


class TestProbeAndArgs(unittest.TestCase):
    def test_parse_probe_video(self):
        i = VE.parse_probe(PROBE_MP4, "a.mp4")
        self.assertEqual((i["kind"], i["width"], i["height"], i["fps"], i["has_audio"]), ("video", 1920, 1080, 29.97, True))
        self.assertAlmostEqual(i["duration"], 65.52)
        self.assertEqual(i["vcodec"], "h264")

    def test_parse_probe_phone_rotation_swaps_size(self):
        i = VE.parse_probe(PROBE_PHONE, "IMG_0001.MOV")
        self.assertEqual((i["width"], i["height"], i["vcodec"]), (1080, 1920, "hevc"))

    def test_parse_probe_mp3_cover_art_is_audio(self):
        i = VE.parse_probe(PROBE_MP3, "노래.mp3")
        self.assertEqual(i["kind"], "audio")
        self.assertFalse(i["has_video"])
        self.assertAlmostEqual(i["duration"], 180.04)

    def test_normalize_clamps_and_computes_durations(self):
        media = {"v": {"kind": "video", "duration": 10, "has_audio": True, "path": "/x/v.mp4"},
                 "i": {"kind": "image", "duration": 0, "has_audio": False, "path": "/x/i.png"},
                 "m": {"kind": "audio", "duration": 60, "has_audio": True, "path": "/x/m.mp3"}}
        p = VE.normalize_project({"width": 1281, "height": 99999, "fps": 500, "format": "exe", "clips": [
            {"media": "v", "in": -5, "out": 4, "speed": 2},
            {"media": "i", "out": 2.5, "speed": 3},
            {"media": "color:#abc", "out": 1},
            {"media": "m", "out": 5},                      # 음악 파일은 영상 트랙에 넣지 않는다
            {"media": "v", "in": 3, "out": 3.01}],          # 너무 짧은 조각은 뺀다
            "audio": [{"media": "m", "start": 1, "in": 2, "out": 99, "volume": 9}]}, media)
        self.assertEqual((p["width"], p["height"], p["fps"], p["format"]), (1280, 4096, 60, "mp4"))
        self.assertEqual([c["kind"] for c in p["clips"]], ["video", "image", "color"])
        self.assertEqual([round(c["dur"], 2) for c in p["clips"]], [2.0, 2.5, 1.0])
        self.assertEqual(p["clips"][2]["color"], "aabbcc")
        self.assertEqual((p["audio"][0]["out"], p["audio"][0]["volume"]), (60, 4))

    def test_missing_media_is_an_error(self):
        with self.assertRaises(VE.VideoError):
            VE.normalize_project({"clips": [{"media": "없음"}]}, {})

    def test_build_args_mp4(self):
        media = {"v": {"kind": "video", "duration": 10, "has_audio": True, "path": "/x/v.mp4"},
                 "n": {"kind": "video", "duration": 5, "has_audio": False, "path": "/x/n.mp4"},
                 "m": {"kind": "audio", "duration": 60, "has_audio": True, "path": "/x/m.mp3"}}
        p = VE.normalize_project({"clips": [{"media": "v", "in": 1, "out": 5, "speed": 4, "fade_in": 0.5},
                                            {"media": "n", "out": 5, "fit": "cover"}],
                                  "audio": [{"media": "m", "start": 1.5, "fade_out": 2}]}, media)
        args, total = VE.build_args(p, [{"path": "/t/ov0.png", "start": 1, "end": 3}], "/o/out.mp4")
        self.assertAlmostEqual(total, 6.0)
        fc = args[args.index("-filter_complex") + 1]
        self.assertIn("atempo=2.0,atempo=2,", fc)                    # 4배속 소리
        self.assertIn("aevalsrc=0", fc)                            # 소리 없는 조각은 무음으로 채움
        self.assertIn("concat=n=2:v=1:a=1", fc)
        self.assertIn("overlay=0:0:eof_action=pass:enable='between(t,1,3)'", fc)
        self.assertIn("adelay=1500:all=1", fc)
        self.assertIn("amix=inputs=2", fc)
        self.assertIn("crop=1280:720", fc)
        self.assertIn("libx264", args)
        self.assertIn("+faststart", args)
        self.assertEqual(args[-3:], ["-f", "mp4", "/o/out.mp4"])
        self.assertEqual(args[args.index("-ss") + 1], "1")

    def test_empty_timeline(self):
        with self.assertRaises(VE.VideoError):
            VE.build_args(VE.normalize_project({"clips": []}, {}), [], "/o/x.mp4")


@unittest.skipUnless(FF, "ffmpeg 없음")
class TestRender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp(prefix="addi_vid_"))
        cls.files = make_media(cls.dir)
        cls.ed = VE.VideoEditor(Path(tempfile.mkdtemp(prefix="addi_vhome_")))
        cls.ids = {k: cls.ed.add(v)["id"] for k, v in cls.files.items()}

    def project(self, fmt="mp4"):
        i = self.ids
        return {"width": 640, "height": 360, "fps": 25, "format": fmt, "quality": "low", "clips": [
            {"media": i["영상.mp4"], "in": 0.5, "out": 2.5, "speed": 2, "fade_in": 0.2},
            {"media": "color:#203040", "out": 1},
            {"media": i["사진.png"], "out": 1, "fit": "cover"},
            {"media": i["세로_무음.mp4"], "in": 0, "out": 2, "fade_out": 0.5}],
            "audio": [{"media": i["음악.mp3"], "start": 0.5, "in": 0, "out": 6, "volume": 0.5, "fade_out": 1}]}

    def test_probe_real_files(self):
        m = {x["name"]: x for x in self.ed.list()}
        self.assertEqual(m["영상.mp4"]["kind"], "video")
        self.assertTrue(m["영상.mp4"]["has_audio"])
        self.assertFalse(m["세로_무음.mp4"]["has_audio"])
        self.assertEqual((m["세로_무음.mp4"]["width"], m["세로_무음.mp4"]["height"]), (240, 320))
        self.assertEqual(m["음악.mp3"]["kind"], "audio")
        self.assertEqual(m["사진.png"]["kind"], "image")
        self.assertEqual(self.ed.add(self.files["영상.mp4"])["id"], self.ids["영상.mp4"])     # 같은 파일은 한 번만

    def test_render_mp4_with_text_and_music(self):
        out = self.dir / "결과 영상"
        ov = [{"b64": base64.b64encode(png(640, 360, (0, 0, 0, 0))).decode(), "start": 0.5, "end": 2}]
        job = self.ed.start_render(self.project(), ov, str(out))
        st = wait_job(self.ed, job["id"])
        self.assertEqual(st["state"], "done", st.get("error"))
        p = Path(st["path"])
        self.assertEqual(p.name, "결과 영상.mp4")                       # 확장자를 붙여 준다
        self.assertEqual(p.read_bytes()[4:8], b"ftyp")
        txt = info(str(p))
        self.assertIn("Video: h264", txt)
        self.assertIn("Audio: aac", txt)
        self.assertIn("640x360", txt)
        self.assertIn("Duration: 00:00:05.0", txt)                       # 1 + 1 + 1 + 2초
        self.assertFalse(list(self.dir.glob("*.addi-part*")))          # 임시 파일이 남지 않음

    def test_other_formats(self):
        for fmt, want in (("webm", "Video: vp9"), ("gif", "Video: gif"), ("mp3", "Audio: mp3")):
            job = self.ed.start_render(self.project(fmt), [], str(self.dir / f"형식.{fmt}"))
            st = wait_job(self.ed, job["id"])
            self.assertEqual(st["state"], "done", (fmt, st.get("error")))
            self.assertIn(want, info(st["path"]))

    def test_cancel(self):
        p = self.project()
        p["clips"] = [{"media": "color:#000000", "out": 600}]
        job = self.ed.start_render(p | {"width": 1920, "height": 1080, "quality": "high"}, [], str(self.dir / "긴 영상.mp4"))
        time.sleep(0.5)
        self.ed.cancel(job["id"])
        st = wait_job(self.ed, job["id"], 30)
        self.assertEqual(st["state"], "cancelled")
        self.assertFalse((self.dir / "긴 영상.mp4").exists())

    def test_thumb_and_wave_and_proxy(self):
        self.assertEqual(self.ed.thumb(self.ids["영상.mp4"], 1.0)[:2], b"\xff\xd8")
        self.assertIsNone(self.ed.thumb(self.ids["음악.mp3"], 0))
        self.assertEqual(self.ed.wave(self.ids["음악.mp3"])[:4], b"\x89PNG")
        self.ed.make_proxy(self.ids["영상.mp4"])
        t0 = time.time()
        while self.ed.media[self.ids["영상.mp4"]]["proxy"] == "working" and time.time() - t0 < 60:
            time.sleep(0.2)
        self.assertEqual(self.ed.media[self.ids["영상.mp4"]]["proxy"], "ready")
        self.assertTrue(self.ed.file_for(self.ids["영상.mp4"], True).is_file())

    def test_not_media(self):
        bad = self.dir / "메모.txt"
        bad.write_text("동영상이 아님", encoding="utf-8")
        with self.assertRaises(VE.VideoError):
            self.ed.add(str(bad))


@unittest.skipUnless(FF, "ffmpeg 없음")
class TestAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mock, cls.mock_url = mock_server.start()
        cls.core = server.Core(Path(tempfile.mkdtemp(prefix="addi_home_")))
        cls.core.cfg.update({"base_url": cls.mock_url})
        cls.srv = server.make_server(cls.core)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.dir = Path(tempfile.mkdtemp(prefix="addi_vid_"))
        cls.files = make_media(cls.dir)
        cls.out = Path(tempfile.mkdtemp(prefix="addi_out_"))
        cls.core.save_dialog = lambda name: str(cls.out / name)       # '다른 이름으로 저장' 창 대신

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.mock.shutdown()

    def call(self, path, body=None):
        req = urllib.request.Request(self.url + "/api/" + path, data=json.dumps(body).encode() if body is not None else None,
                                     method="POST" if body is not None else "GET",
                                     headers={"Content-Type": "application/json", "X-ADDi-Token": self.core.token})
        try:
            with OPENER.open(req, timeout=60) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            return {"status": e.code, **json.loads(e.read() or b"{}")}

    def get(self, path, headers=None):
        req = urllib.request.Request(self.url + path, headers=headers or {})
        try:
            with OPENER.open(req, timeout=30) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def test_videoedit_is_a_bundled_tab(self):
        self.assertTrue(any(t["id"] == "videoedit" and t["name"] == "동영상 편집" for t in self.core.apps.tabs()))

    def test_flow_add_preview_render_open(self):
        st = self.call("video/status")
        self.assertTrue(st["ffmpeg"])
        self.assertIn("mp4", [f["id"] for f in st["formats"]])
        r = self.call("video/add", {"paths": [self.files["영상.mp4"], self.files["음악.mp3"], str(self.dir / "없음.mp4")]})
        self.assertEqual(len(r["added"]), 2)
        self.assertEqual(len(r["errors"]), 1)
        vid = r["added"][0]["id"]
        base = st["media_base"]
        # 미리보기: 구간 요청(Range)
        code, hdr, body = self.get(base + vid, {"Range": "bytes=0-99"})
        self.assertEqual(code, 206)
        self.assertEqual(len(body), 100)
        self.assertTrue(hdr["Content-Range"].startswith("bytes 0-99/"))
        self.assertEqual(body[4:8], b"ftyp")
        code, _, body = self.get(base + vid + "/thumb?t=1&w=120")
        self.assertEqual((code, body[:2]), (200, b"\xff\xd8"))
        self.assertEqual(self.get(f"/vmedia/wrongkey123/{vid}")[0], 403)     # 열쇠가 틀리면 못 봄
        # 내보내기 → 작업 상태 → 열기는 내보낸 파일만
        proj = {"width": 320, "height": 180, "fps": 15, "format": "mp4", "quality": "low",
                "clips": [{"media": vid, "in": 0, "out": 2}, {"media": "color:#ff0000", "out": 1}]}
        job = self.call("video/render", {"project": proj, "name": "보고 영상", "overlays": []})
        self.assertEqual(job["state"], "running")
        t0 = time.time()
        while job["state"] == "running" and time.time() - t0 < 60:
            time.sleep(0.3)
            job = self.call("video/job?id=" + job["id"])
        self.assertEqual(job["state"], "done", job.get("error"))
        self.assertEqual(Path(job["path"]), self.out / "보고 영상.mp4")
        self.assertIn("Duration: 00:00:03.0", info(job["path"]))
        self.assertEqual(self.call("video/open", {"path": self.files["영상.mp4"]}).get("status"), 404)
        r = self.call("video/remove", {"id": vid})
        self.assertNotIn(vid, [m["id"] for m in r["media"]])

    def test_upload_in_chunks(self):
        data = Path(self.files["세로_무음.mp4"]).read_bytes()
        up = self.call("video/upload", {"op": "start", "name": "끌어다놓은.mp4"})
        half = len(data) // 2
        self.assertEqual(self.call("video/upload", {"op": "chunk", "id": up["id"], "offset": 0,
                                                    "b64": base64.b64encode(data[:half]).decode()})["size"], half)
        bad = self.call("video/upload", {"op": "chunk", "id": up["id"], "offset": 0, "b64": "AAAA"})
        self.assertEqual(bad.get("status"), 400)                       # 순서가 어긋나면 거절
        self.call("video/upload", {"op": "chunk", "id": up["id"], "offset": half, "b64": base64.b64encode(data[half:]).decode()})
        m = self.call("video/upload", {"op": "finish", "id": up["id"]})
        self.assertEqual((m["name"], m["kind"], m["has_audio"]), ("끌어다놓은.mp4", "video", False))

    def test_render_cancelled_save_dialog(self):
        old = self.core.save_dialog
        self.core.save_dialog = lambda name: None
        try:
            r = self.call("video/render", {"project": {"clips": [{"media": "color:#000", "out": 1}]}})
        finally:
            self.core.save_dialog = old
        self.assertTrue(r.get("cancelled"))

    def test_render_empty_is_400(self):
        r = self.call("video/render", {"project": {"clips": []}})
        self.assertEqual(r.get("status"), 400)
        self.assertIn("비어", r["error"])


if __name__ == "__main__":
    unittest.main()
