"""GUI 종단 테스트: 가짜 LLM 서버로 실제 창을 띄워 버튼 동작까지 확인 (Xvfb 등 디스플레이 필요).

SCREENSHOT=경로 환경변수를 주면 결과 화면을 캡처합니다(ImageMagick 'import' 필요).
"""
import os
import subprocess
import sys
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["EMAIL_WRITER_CONFIG"] = os.path.join(tempfile.mkdtemp(), "cfg.json")

import mock_server  # noqa: E402
import app as appmod  # noqa: E402

DRAFT = ("김부장님께 다음주 목요일(12/5) 2시 프로젝트 회의 잡혔다고 알리기. "
         "안건은 예산 검토. 참석 여부 12/3까지 알려달라고")


class TestGUI(unittest.TestCase):
    def setUp(self):
        self.srv, self.url = mock_server.start()
        self.root = tk.Tk()
        self.app = appmod.EmailWriterApp(self.root)
        self.errors = []
        appmod.messagebox.showerror = lambda t, m: self.errors.append(m)

    def tearDown(self):
        self.root.destroy()
        self.srv.shutdown()
        self.srv.server_close()

    def pump(self, cond, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            self.root.update()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def test_full_flow(self):
        a = self.app
        a.url_var.set(self.url)
        a.key_var.set("test-key")
        a.fetch_models()
        self.assertTrue(self.pump(lambda: a.model_var.get() == "Qwen36-35B-A3B"))
        self.assertEqual(list(a.model_box.cget("values")), ["BGE-M3", "GLM-OCR", "Gemma-4-31B-IT", "Qwen36-35B-A3B"])

        a.recipient_var.set("김부장님")
        a.sender_var.set("홍길동")
        a.input_text.insert("1.0", DRAFT)
        a.generate()
        self.assertTrue(self.pump(lambda: str(a.gen_btn.cget("state")) == "normal" and a.subject_var.get()))
        self.assertEqual(a.subject_var.get(), "12월 5일 프로젝트 회의 일정 안내")
        body = a.output_text.get("1.0", "end")
        self.assertIn("참석 가능 여부", body)
        self.assertNotIn("<think>", body)
        self.assertEqual(self.errors, [])
        req = mock_server.Handler.last_request
        self.assertEqual(req["model"], "Qwen36-35B-A3B")
        self.assertIn("김부장님", req["messages"][1]["content"])

        a.copy_all()
        self.assertTrue(self.root.clipboard_get().startswith("제목: 12월 5일"))

        shot = os.environ.get("SCREENSHOT")
        if shot:
            self.root.geometry("1100x760+0+0")
            self.pump(lambda: False, 0.5)
            subprocess.run(["import", "-window", "root", "-crop", "1100x760+0+0", shot], check=True)

        # 다크 모드 전환: 이미 쓴 글 상자도 다시 칠해지고 설정에 저장된다
        import theme
        before = theme.MODE
        a.toggle_theme()
        self.assertNotEqual(theme.MODE, before)
        self.assertEqual(str(a.output_text.cget("background")).lower(), theme.SUBTLE.lower())
        self.assertEqual(appmod.load_config()["theme"], theme.MODE)
        if shot and theme.MODE == "dark":
            self.pump(lambda: False, 0.5)
            subprocess.run(["import", "-window", "root", "-crop", "1100x760+0+0",
                            shot.replace(".png", "_dark.png")], check=True)
        a.toggle_theme()
        self.assertEqual(theme.MODE, before)

    def test_wrong_key_shows_error(self):
        a = self.app
        a.url_var.set(self.url)
        a.key_var.set("bad")
        a.model_var.set("m")
        a.input_text.insert("1.0", "테스트")
        a.generate()
        self.assertTrue(self.pump(lambda: self.errors))
        self.assertIn("401", self.errors[0])
        self.assertEqual(str(a.gen_btn.cget("state")), "normal")


if __name__ == "__main__":
    unittest.main()
