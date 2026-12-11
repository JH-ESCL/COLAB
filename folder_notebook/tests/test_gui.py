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
os.environ["FOLDER_NOTEBOOK_OUTPUT"] = str(TMP / "out")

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
        # 사내 기본값: 대화 Qwen36 · 임베딩 BGE-M3 · 비전(이미지 설명) Gemma
        self.assertEqual((a.chat_var.get(), a.embed_var.get(), a.vision_var.get()),
                         ("qwen36-35b-a3b", "bge-m3", "gemma4-31b-it"))
        self.assertTrue(self.pump(lambda: "131,072" in a.ctx_info.get()))
        a.chat_var.set("gemma4-31b-it")
        a._detect_ctx()
        self.assertTrue(self.pump(lambda: "확인하지 못함" in a.ctx_info.get()))
        a.chat_var.set("qwen36-35b-a3b")
        a._detect_ctx()
        self.assertTrue(self.pump(lambda: "131,072" in a.ctx_info.get()))
        a.vision_var.set(appmod.SAME)
        shot("1_login.png", self.root)
        a.start()
        self.assertEqual((a.conn.context_tokens, a.conn.vision_model), (131072, "qwen36-35b-a3b"))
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
        self.assertIn("회의록.txt", {h.rel for h in a.answer_hits})  # 전체 모드: 모든 문서가 자료로 들어감
        chat = a.chat.get("1.0", "end")
        self.assertIn("만료돼?\n", chat)  # 질문과 답변이 다른 줄
        self.assertNotIn("<think>", chat)
        shot("3_answer.png", self.root)

        # 다크 모드 전환: 이미 만든 위젯도 다시 칠해지고, 설정에 저장된다
        import theme
        before = theme.MODE
        a.toggle_theme()
        self.assertNotEqual(theme.MODE, before)
        self.assertEqual(str(a.chat.cget("background")).lower(), theme.SUBTLE.lower())
        self.assertEqual(str(a.chat.tag_cget("a", "foreground")).lower(), theme.TEXT.lower())
        self.assertEqual(appmod.load_config()["theme"], theme.MODE)
        if theme.MODE == "dark":
            shot("3_answer_dark.png", self.root)
            a.toggle_theme()
            self.assertEqual(theme.MODE, "light")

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
        a._toggle("회의록.txt")

        # NotebookLM처럼: 폴더가 작으면 문서 전체를 한 번에 본다
        self.assertIn("문서 전체(14개 파일)", a.status.get())  # 회의록.txt 해제 상태로 답한 직후

        # 여는 태그 없이 </think>만 오는 Qwen 출력 + [1, 2] 형식 출처
        a.input.insert("1.0", "생각태그 테스트")
        a.ask()
        self.assertTrue(self.pump(lambda: str(a.ask_btn.cget("state")) == "normal" and len(a.history) == 4, 20))
        chat = a.chat.get("1.0", "end")
        self.assertNotIn("질문을 분석하는 중", chat)
        self.assertIn("태그 처리 확인 답변입니다 [1][2].", chat)

        # 서버 컨텍스트가 실제로는 작을 때: 줄여서 재시도
        mock_server.Handler.max_chars = 1800
        try:
            a.input.insert("1.0", "3분기 총 예산은 얼마로 확정됐어?")
            a.ask()
            self.assertTrue(self.pump(lambda: str(a.ask_btn.cget("state")) == "normal" and len(a.history) == 5, 20))
            self.assertIn("관련 조각", a.status.get())
        finally:
            mock_server.Handler.max_chars = 10 ** 9

        # 대화로 만들기 요청 → 마인드맵
        a.input.insert("1.0", "이 문서들 마인드맵으로 만들어줘")
        a.ask()
        self.assertTrue(self.pump(lambda: str(a.ask_btn.cget("state")) == "normal" and getattr(a, "last_artifact", None), 20))
        self.assertEqual(a.last_artifact.suffix, ".html")
        self.assertIn("마인드맵을(를) 만들었습니다", a.chat.get("1.0", "end"))
        self.assertEqual(len(a.history), 5)  # 만들기는 질문 기록에 넣지 않음

        # 버튼 → 대화상자 → 슬라이드
        a.studio_dialog("slides")
        if os.environ.get("SCREENSHOT_DIR"):
            a.studio_window.geometry("+420+240")
            self.pump(lambda: False, 0.4)
            subprocess.run(["import", "-window", "root", "-crop", "1280x800+0+0",
                            str(Path(os.environ["SCREENSHOT_DIR"]) / "4_studio.png")], check=True)
        a.studio_go()
        self.assertTrue(self.pump(lambda: str(a.ask_btn.cget("state")) == "normal" and a.last_artifact.suffix == ".pptx", 20))
        for kind in ("infographic", "report"):
            a.generate_artifact(kind, "")
            ext = ".html" if kind == "infographic" else ".docx"
            self.assertTrue(self.pump(lambda: str(a.ask_btn.cget("state")) == "normal" and a.last_artifact.suffix == ext, 20))
        self.assertEqual(len(list((TMP / "out").iterdir())), 4)
        shot("5_studio_result.png", self.root)


if __name__ == "__main__":
    unittest.main()
