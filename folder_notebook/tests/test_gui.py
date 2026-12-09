"""GUI 종단 테스트(디스플레이 필요: Linux는 xvfb-run). SCREENSHOT_DIR을 주면 화면을 캡처한다."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
TMP = Path(tempfile.mkdtemp())
os.environ["FOLDER_NOTEBOOK_HOME"] = str(TMP / "home")
os.environ["FOLDER_NOTEBOOK_CONFIG"] = str(TMP / "cfg.json")

import app as appmod  # noqa: E402
import make_corpus  # noqa: E402
import mock_server  # noqa: E402


def shot(name, root):
    d = os.environ.get("SCREENSHOT_DIR")
    if not d:
        return
    root.update()
    time.sleep(0.3)
    root.update()
    subprocess.run(["import", "-window", "root", "-crop", f"{root.winfo_width()}x{root.winfo_height()}+0+0",
                    str(Path(d) / name)], check=True)


class TestGUI(unittest.TestCase):
    def setUp(self):
        self.srv, self.url = mock_server.start()
        self.folder = make_corpus.make(TMP / f"docs{time.time_ns()}")
        self.root = tk.Tk()
        self.root.geometry("1280x800+0+0")
        self.app = appmod.App(self.root)
        self.errors = []
        appmod.messagebox.showerror = lambda t, m, **k: self.errors.append(m)

    def tearDown(self):
        self.app.on_close()
        self.srv.shutdown()
        self.srv.server_close()

    def pump(self, cond, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            self.root.update()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def login(self, key="test-key"):
        a = self.app
        a.url_var.set(self.url)
        a.key_var.set(key)
        a.connect()

    def test_wrong_key(self):
        self.login("bad")
        self.assertTrue(self.pump(lambda: "연결 실패" in self.app.login_status.get()))
        self.assertIn("인증 실패", self.app.login_status.get())
        self.assertEqual(str(self.app.start_btn.cget("state")), "disabled")

    def test_full_flow(self):
        a = self.app
        self.login()
        self.assertTrue(self.pump(lambda: str(a.start_btn.cget("state")) == "normal"))
        self.assertEqual((a.chat_var.get(), a.embed_var.get(), a.vision_var.get()), ("qwen3:8b", "bge-m3", "qwen2.5vl:7b"))
        shot("1_login.png", self.root)
        a.start()
        a.open_folder(str(self.folder))
        self.assertTrue(self.pump(lambda: a.retriever is not None and "색인 완료" in a.status.get(), 60), a.status.get())
        self.assertIn("의미+키워드", a.status.get())
        self.assertEqual(self.errors, [])

        item = "f:계약서_A사.pdf"
        self.assertTrue(a.tree.exists(item))
        self.assertEqual(a.tree.item(item, "values")[1], "DRM · 메모 없음")
        self.assertEqual(str(a.tree.item(item, "image")[0]), str(a.icons["drm"]))
        self.assertIn("DRM 6", a.summary.get())

        # DRM 파일 메모 작성
        a.tree.selection_set(item)
        win = a.open_memo("계약서_A사.pdf")
        a.memo_text.insert("1.0", "A사 유지보수 계약서. 월 300만 원, 2026년 12월 31일 만료. 담당: 구매팀 정대리")
        win.update()
        if os.environ.get("SCREENSHOT_DIR"):
            win.geometry("+360+180")
            self.pump(lambda: False, 0.4)
            subprocess.run(["import", "-window", "root", "-crop", "1280x800+0+0",
                            str(Path(os.environ["SCREENSHOT_DIR"]) / "2_memo.png")], check=True)
        a.memo_save()
        self.assertEqual(a.tree.item(item, "values")[1], "DRM · 메모 있음")
        self.assertTrue(self.pump(lambda: all(r["emb"] is not None for r in a.nb.chunks()), 10))
        self.pump(lambda: False, 0.5)

        # 메모 내용으로 질문
        a.input.insert("1.0", "A사 유지보수 계약 언제 만료돼?")
        a.ask()
        self.assertTrue(self.pump(lambda: str(a.ask_btn.cget("state")) == "normal" and a.history, 20))
        q, ans = a.history[-1]
        self.assertIn("[1]", ans)
        self.assertNotIn("<think>", a.chat.get("1.0", "end"))
        self.assertEqual(a.answer_hits[0].rel, "계약서_A사.pdf")
        self.assertEqual(a.answer_hits[0].src, "memo")
        self.assertIn("사용자 메모", a.src_title.get())
        self.assertIn("2026년 12월 31일", a.viewer.get("1.0", "end"))

        # 일반 문서 질문 + 후속 질문
        a.input.insert("1.0", "3분기 총 예산은 얼마로 확정됐어?")
        a.ask()
        self.assertTrue(self.pump(lambda: str(a.ask_btn.cget("state")) == "normal" and len(a.history) == 2, 20))
        self.assertEqual(a.answer_hits[0].rel, "회의록.txt")
        chat = a.chat.get("1.0", "end")
        self.assertIn("만료돼?\n", chat)  # 질문과 답변이 다른 줄
        self.assertNotIn("<think>", chat)
        shot("3_answer.png", self.root)

        # 필터: DRM 메모 없음
        a.filter_var.set("DRM · 메모 없음")
        a.refresh_tree()
        files = [i for i in a._all_items() if i.startswith("f:")]
        self.assertNotIn(item, files)
        self.assertIn("f:전략.docx", files)
        a.filter_var.set("전체")
        a.refresh_tree()

        # 파일 사용 해제 → 검색 대상에서 제외
        a._toggle("회의록.txt")
        self.assertEqual(a.tree.item("f:회의록.txt", "values")[0], "☐")
        a.input.insert("1.0", "3분기 총 예산은 얼마로 확정됐어?")
        a.ask()
        self.assertTrue(self.pump(lambda: str(a.ask_btn.cget("state")) == "normal" and len(a.history) == 3, 20))
        self.assertTrue(all(h.rel != "회의록.txt" for h in a.answer_hits))


if __name__ == "__main__":
    unittest.main()
