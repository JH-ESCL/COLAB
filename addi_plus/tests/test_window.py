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


class TestNoWebView2(unittest.TestCase):
    """WebView2가 없는 PC: exe 옆 Fixed Version 폴더, Edge/Chrome 앱 창 대체."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="addi_wv2_"))
        self.old_env = {k: os.environ.get(k) for k in ("ADDI_WEBVIEW2", "ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")}
        self.old_exe_dir = main._exe_dir
        main._exe_dir = lambda: self.tmp / "app"
        (self.tmp / "app").mkdir()
        os.environ.pop("ADDI_WEBVIEW2", None)
        self.old_signed = main._microsoft_signed
        main._microsoft_signed = lambda exe: True     # 빈 가짜 exe: 서명 확인은 아래 테스트에서 따로

    def tearDown(self):
        main._exe_dir = self.old_exe_dir
        main._microsoft_signed = self.old_signed
        for k, v in self.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def touch(self, p: Path):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"")
        return p

    def test_no_bundled_runtime(self):
        self.assertEqual(main._bundled_webview2_folder(), "")

    def test_webview2_folder_next_to_exe(self):
        self.touch(self.tmp / "app" / "WebView2" / "msedgewebview2.exe")
        self.assertEqual(main._bundled_webview2_folder(), str(self.tmp / "app" / "WebView2"))

    def test_fixed_version_cab_layout(self):     # cab을 그대로 풀면 버전 이름 폴더가 하나 더 생김
        d = self.tmp / "app" / "WebView2" / "Microsoft.WebView2.FixedVersionRuntime.131.0.2903.112.x64"
        self.touch(d / "msedgewebview2.exe")
        self.assertEqual(main._bundled_webview2_folder(), str(d))
        d2 = self.tmp / "app" / "Microsoft.WebView2.FixedVersionRuntime.131.0.2903.112.x64"
        self.touch(d2 / "msedgewebview2.exe")
        self.assertIn("FixedVersionRuntime", main._bundled_webview2_folder())

    def test_unsigned_runtime_is_ignored(self):   # 누가 심어 둔 가짜 msedgewebview2.exe는 쓰지 않는다
        self.touch(self.tmp / "app" / "WebView2" / "msedgewebview2.exe")
        main._microsoft_signed = lambda exe: False
        self.assertEqual(main._bundled_webview2_folder(), "")

    @unittest.skipUnless(os.name == "nt", "Windows 서명 확인")
    def test_signature_check_rejects_empty_exe(self):
        exe = self.touch(self.tmp / "fake" / "msedgewebview2.exe")
        self.assertFalse(self.old_signed(exe))

    def test_env_override(self):
        d = self.tmp / "share" / "wv2"
        self.touch(d / "msedgewebview2.exe")
        os.environ["ADDI_WEBVIEW2"] = str(d)
        self.assertEqual(main._bundled_webview2_folder(), str(d))

    def set_bases(self):
        for k, sub in (("ProgramFiles(x86)", "pf86"), ("ProgramFiles", "pf"), ("LOCALAPPDATA", "local")):
            os.environ[k] = str(self.tmp / sub)

    def test_prefers_edge_then_chrome(self):
        self.set_bases()
        old_lookup = main._app_paths_lookup      # 실제 PC(CI 포함)의 App Paths 레지스트리는 보지 않음
        main._app_paths_lookup = lambda exe: ""
        self.addCleanup(setattr, main, "_app_paths_lookup", old_lookup)
        self.assertEqual(main.find_app_browser(), ("", ""))
        chrome = self.touch(self.tmp / "local" / "Google" / "Chrome" / "Application" / "chrome.exe")
        self.assertEqual(main.find_app_browser(), ("Chrome", str(chrome)))
        edge = self.touch(self.tmp / "pf86" / "Microsoft" / "Edge" / "Application" / "msedge.exe")
        self.assertEqual(main.find_app_browser(), ("Edge", str(edge)))

    def test_open_browser_uses_app_window(self):
        home = self.tmp / "home"
        home.mkdir()
        calls = []
        import subprocess
        old_popen, old_name, old_find = subprocess.Popen, main.os.name, main.find_app_browser
        subprocess.Popen = lambda args, **k: calls.append(args)
        main.find_app_browser = lambda: ("Edge", "C:/Edge/msedge.exe")
        opened = []
        old_wb = main.webbrowser.open
        main.webbrowser.open = lambda u: opened.append(u)
        try:
            main.os.name = "nt"
            self.assertEqual(main.open_browser(home, "http://127.0.0.1:1/"), "Edge")
        finally:
            main.os.name = old_name
            subprocess.Popen, main.find_app_browser, main.webbrowser.open = old_popen, old_find, old_wb
        self.assertEqual(opened, [])        # 기본 브라우저(IE일 수 있음)는 열지 않음
        self.assertEqual(calls[0][0], "C:/Edge/msedge.exe")
        self.assertIn("--app=http://127.0.0.1:1/", calls[0])

    def test_default_browser_only_as_last_resort(self):
        home = self.tmp / "home2"
        home.mkdir()
        opened = []
        old_wb, old_find = main.webbrowser.open, main.find_app_browser
        main.webbrowser.open = lambda u: opened.append(u)
        main.find_app_browser = lambda: ("", "")
        try:
            self.assertEqual(main.open_browser(home, "http://x/"), "default")
        finally:
            main.webbrowser.open, main.find_app_browser = old_wb, old_find
        self.assertEqual(opened, ["http://x/"])


if __name__ == "__main__":
    unittest.main()
