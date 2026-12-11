"""앱 창 열기: 실패하면 브라우저로 바꾸고 이유를 로그·화면 상태에 남기는지."""
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import main  # noqa: E402


class FakeCore:
    def __init__(self):
        self.home = Path(tempfile.mkdtemp(prefix="addi_win_"))
        self.last_ping = 0.0
        self.window_note = ""


class TestWindow(unittest.TestCase):
    def log(self, core):
        return (core.home / "logs" / "startup.log").read_text(encoding="utf-8")

    def test_saved_browser_choice(self):
        core = FakeCore()
        (core.home / "use_browser").write_text("x", encoding="utf-8")
        self.assertEqual(main.open_window(core, "http://x", "1.0"), "fallback")
        self.assertEqual(core.window_note, "browser_saved")
        self.assertIn("브라우저로 엽니다", self.log(core))

    def test_webview_error_falls_back(self):
        core = FakeCore()
        broken = types.ModuleType("webview")

        def boom(*a, **k):
            raise RuntimeError("WebView2 없음")
        broken.create_window = boom
        broken.settings = {}
        sys.modules["webview"] = broken
        try:
            if os.name == "nt":
                self.skipTest("윈도우에서는 실제 winforms를 불러옴")
            self.assertEqual(main.open_window(core, "http://x", "1.0"), "fallback")
        finally:
            sys.modules.pop("webview", None)
        self.assertEqual(core.window_note, "no_webview2")
        self.assertIn("WebView2 없음", self.log(core))

    def test_white_window_watchdog(self):
        core = FakeCore()
        fake = types.ModuleType("webview")
        destroyed = []

        class Win:
            def destroy(self):
                destroyed.append(1)
        fake.settings = {}
        fake.create_window = lambda *a, **k: Win()

        def start(**k):           # 창이 떠 있는 동안: 화면 신호가 오지 않음 → 감시가 창을 닫을 때까지 대기
            import time
            while not destroyed:
                time.sleep(0.05)
        fake.start = start
        sys.modules["webview"] = fake
        old = main.WATCH_SEC
        main.WATCH_SEC = 1
        try:
            if os.name == "nt":
                self.skipTest("윈도우에서는 실제 winforms를 불러옴")
            self.assertEqual(main.open_window(core, "http://x", "1.0"), "fallback")
        finally:
            main.WATCH_SEC = old
            sys.modules.pop("webview", None)
        self.assertEqual(core.window_note, "white_window")
        self.assertTrue((core.home / "use_browser").exists())
        self.assertIn("흰 창", self.log(core))


if __name__ == "__main__":
    unittest.main()
