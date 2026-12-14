"""ADDi+ 백엔드 테스트 (가짜 LLM 서버 사용). 실행: python -m unittest discover -s tests"""
import base64
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ["ADDI_HOME"] = tempfile.mkdtemp(prefix="addi_test_")

import llm  # noqa: E402
import mock_server  # noqa: E402
import roles  # noqa: E402
import server  # noqa: E402
from store import Apps  # noqa: E402

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mock, cls.mock_url = mock_server.start()
        home = Path(tempfile.mkdtemp(prefix="addi_home_"))
        cls.core = server.Core(home)
        cls.core.cfg.update({"base_url": cls.mock_url})
        cls.srv = server.make_server(cls.core)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.mock.shutdown()

    def call(self, path, body=None, method=None, token=True, raw=False):
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode() if body is not None else None,
                                     method=method or ("POST" if body is not None else "GET"),
                                     headers={"Content-Type": "application/json",
                                              **({"X-ADDi-Token": self.core.token} if token else {})})
        with OPENER.open(req, timeout=30) as r:
            data = r.read()
            if raw:
                return r, data
            if r.headers.get("Content-Type", "").startswith("text/event-stream"):
                return [json.loads(line[5:]) for line in data.decode().split("\n\n") if line.startswith("data:")]
            return json.loads(data)


class TestUnits(unittest.TestCase):
    def test_roles_company_models(self):
        d = roles.defaults(mock_server.MODELS)
        self.assertEqual(d, {"chat": "Qwen36-35B-A3B", "vision": "Gemma-4-31B-IT", "ocr": "GLM-OCR",
                             "image": "Z-Image-Server", "embed": "BGE-M3"})
        self.assertEqual(roles.route(d, "auto", True), "Gemma-4-31B-IT")
        self.assertEqual(roles.route(d, "auto", False), "Qwen36-35B-A3B")
        self.assertTrue(roles.wants_image("고양이 그림 그려줘"))
        self.assertFalse(roles.wants_image("그림 파일 설명해줘"))

    def test_think_splitter(self):
        s = llm.ThinkSplitter()
        out = []
        for tok in ["<thi", "nk>생각", "</th", "ink>답", "변"]:
            out += s.feed(tok)
        out += s.flush()
        think = "".join(v for k, v in out if k == "think")
        text = "".join(v for k, v in out if k == "text")
        self.assertEqual((think, text), ("생각", "답변"))
        s = llm.ThinkSplitter()
        out = s.feed("앞부분") + s.feed("</think>뒤") + s.flush()
        self.assertIn(("retro", ""), [(k, v if k != "retro" else "") for k, v in out])

    def test_apps_store(self):
        home = Path(tempfile.mkdtemp())
        a = Apps(home)
        ids = [t["id"] for t in a.tabs()]
        self.assertEqual(ids[:2], ["chat", "code"])
        self.assertIn("mail", ids)  # 기본 제공 메일 앱
        a.remove("mail")
        self.assertNotIn("mail", [t["id"] for t in Apps(home).tabs()])  # 지운 기본 앱은 다시 안 깔림
        m = a.add("계산기", "<html><body>x</body></html>", "🧮")
        self.assertIn(m["id"], [t["id"] for t in a.tabs()])
        with self.assertRaises(ValueError):
            a.add("", "<html>")
        with self.assertRaises(ValueError):
            a.remove("../etc")


class TestServer(Base):
    def test_01_auth_and_static(self):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.call("/api/state", token=False)
        self.assertEqual(cm.exception.code, 401)
        r, html = self.call("/", raw=True)
        self.assertIn(self.core.token.encode(), html)
        r, js = self.call("/static/app.js", raw=True)
        self.assertIn(b"ADDi+", js)
        with self.assertRaises(urllib.error.HTTPError):
            self.call("/static/../server.py", raw=True)
        # 다른 Host 헤더(DNS 리바인딩) 차단
        req = urllib.request.Request(self.url + "/", headers={"Host": "evil.com"})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            OPENER.open(req, timeout=5)
        self.assertEqual(cm.exception.code, 403)

    def test_02_connect_detects_server_and_roles(self):
        st = self.call("/api/connect", {})
        self.assertTrue(st["connected"])
        self.assertEqual(st["kind"], "vllm")
        self.assertEqual(st["roles"]["chat"], "Qwen36-35B-A3B")
        self.assertEqual(st["roles"]["vision"], "Gemma-4-31B-IT")
        self.assertNotIn("GLM-OCR", st["chat_models"])
        self.assertNotIn("Z-Image-Server", st["chat_models"])
        self.assertNotIn("BGE-M3", st["chat_models"])

    def test_03_chat_stream_and_history(self):
        self.call("/api/connect", {})
        evs = self.call("/api/chat", {"text": "안녕?", "model": "auto"})
        kinds = [e["t"] for e in evs]
        self.assertEqual(kinds[0], "meta")
        self.assertIn("think", kinds)
        self.assertEqual(kinds[-1], "done")
        text = "".join(e["v"] for e in evs if e["t"] == "text")
        self.assertIn("안녕하세요", text)
        self.assertNotIn("<think>", text)
        cid = evs[0]["conv_id"]
        conv = self.call(f"/api/convs/{cid}")
        self.assertEqual([m["role"] for m in conv["messages"]], ["user", "assistant"])
        self.assertEqual(conv["messages"][1]["think"], "질문을 이해함")
        self.assertEqual(conv["messages"][1]["model"], "Qwen36-35B-A3B")
        # 이어서 질문 → 이전 대화가 함께 전달된다
        self.call("/api/chat", {"conv_id": cid, "text": "코드 보여줘"})
        sent = mock_server.LOG[-1]["body"]["messages"]
        self.assertEqual([m["role"] for m in sent], ["system", "user", "assistant", "user"])
        # 다시 생성
        conv = self.call(f"/api/convs/{cid}")
        last = conv["messages"][-1]
        evs = self.call("/api/chat", {"conv_id": cid, "regen_from": last["id"]})
        self.assertEqual(evs[-1]["t"], "done")
        self.assertEqual(len(self.call(f"/api/convs/{cid}")["messages"]), 4)
        # 이름 바꾸기·삭제
        self.call(f"/api/convs/{cid}", {"title": "새 이름"}, method="PATCH")
        self.assertIn("새 이름", [c["title"] for c in self.call("/api/convs")])
        self.call(f"/api/convs/{cid}", method="DELETE")
        self.assertNotIn(cid, [c["id"] for c in self.call("/api/convs")])

    def test_04_attachments_route_to_vision_and_text(self):
        self.call("/api/connect", {})
        img = self.call("/api/upload", {"name": "사진.png", "b64": base64.b64encode(mock_server.png()).decode()})
        self.assertEqual(img["kind"], "image")
        txt = self.call("/api/upload", {"name": "메모.txt", "b64": base64.b64encode("3분기 예산은 1억 2천만 원".encode()).decode()})
        self.assertEqual(txt["kind"], "text")
        evs = self.call("/api/chat", {"text": "이 그림 무슨 색?", "files": [img["id"]]})
        self.assertIn({"t": "model", "v": "Gemma-4-31B-IT"}, evs)
        self.assertIn("빨간색", "".join(e["v"] for e in evs if e["t"] == "text"))
        evs = self.call("/api/chat", {"text": "첨부 요약해줘", "files": [txt["id"]]})
        self.assertIn("1억 2천만", "".join(e["v"] for e in evs if e["t"] == "text"))
        r, data = self.call(f"/api/files/{img['id']}?k={self.core.token}", raw=True)
        self.assertTrue(data.startswith(b"\xff\xd8") or data.startswith(b"\x89PNG"))

    def test_05_image_generation(self):
        self.call("/api/connect", {})
        evs = self.call("/api/chat", {"text": "귀여운 로봇 그려줘"})
        img = [e for e in evs if e["t"] == "image"]
        self.assertEqual(len(img), 1)
        gen = [x for x in mock_server.LOG if x["path"] == "/v1/images/generations"][-1]["body"]
        self.assertEqual(gen["model"], "Z-Image-Server")
        self.assertIn("robot", gen["prompt"])  # 영어 프롬프트로 다시 씀
        r, data = self.call(f"/api/files/{img[0]['file']['id']}?k={self.core.token}", raw=True)
        self.assertTrue(data.startswith(b"\x89PNG"))

    def test_06_stop(self):
        self.call("/api/connect", {})
        out = {}

        def run():
            out["evs"] = self.call("/api/chat", {"text": "느리게 답해"})
        t = threading.Thread(target=run)
        t.start()
        time.sleep(0.6)
        cid = self.call("/api/convs")[0]["id"]
        self.call("/api/stop", {"id": cid})
        t.join(10)
        self.assertEqual(out["evs"][-1].get("finish"), "stopped")

    def test_07_apps_api_and_sdk_injection(self):
        r = self.call("/api/apps", {"html": "<html><head><title>메모장</title><meta name='addi-icon' content='📝'></head><body>hi</body></html>"})
        app = r["app"]
        self.assertEqual((app["name"], app["icon"]), ("메모장", "📝"))
        _, page = self.call(f"/apps/{app['id']}/", raw=True)
        self.assertIn(b"window.addi", page)
        r = self.call("/api/tabs", {"hidden": [app["id"]]})
        self.assertTrue([t for t in r["tabs"] if t["id"] == app["id"]][0]["hidden"])
        r = self.call(f"/api/apps/{app['id']}", method="DELETE")
        self.assertNotIn(app["id"], [t["id"] for t in r["tabs"]])

    def test_08_bridge_chat(self):
        self.call("/api/connect", {})
        evs = self.call("/api/bridge/chat", {"system": "메일 도우미", "prompt": "메일 써줘", "model": "chat"})
        text = "".join(e["v"] for e in evs if e["t"] == "text")
        self.assertTrue(text.startswith("제목:"))
        self.assertEqual(mock_server.LOG[-1]["body"]["model"], "Qwen36-35B-A3B")
        r = self.call("/api/bridge/image", {"prompt": "robot"})
        self.assertTrue(base64.b64decode(r["b64"]).startswith(b"\x89PNG"))

    def test_08b_suggest_next(self):
        self.call("/api/connect", {})
        ev = self.call("/api/chat", {"text": "파이썬 리스트 정렬 방법"})
        cid = next(e for e in ev if e["t"] == "meta")["conv_id"]
        self.assertEqual(self.call("/api/suggest", {"conv_id": cid})["text"], "예시도 하나 보여줘")   # '사용자:'·따옴표 정리
        self.call("/api/chat", {"conv_id": cid, "text": "감사합니다"})
        self.assertEqual(self.call("/api/suggest", {"conv_id": cid})["text"], "")                    # 끝난 대화
        self.assertEqual(self.call("/api/suggest", {"conv_id": "없음"})["text"], "")
        self.call("/api/settings", {"suggest": False})
        try:
            self.call("/api/chat", {"conv_id": cid, "text": "다시"})
            self.assertEqual(self.call("/api/suggest", {"conv_id": cid})["text"], "")
        finally:
            self.call("/api/settings", {"suggest": True})

    def test_09_probe(self):
        r = self.call("/api/probe?full=1")
        names = {c["name"]: c for c in r["checks"]}
        for n in ("서버 연결", "대화", "도구 호출", "이미지 이해", "임베딩", "OCR", "그림 그리기"):
            self.assertTrue(names[n]["ok"], (n, names[n]))
        self.assertEqual(names["서버 종류"]["detail"], "vllm")

    def test_09b_litellm_image_params(self):
        """LiteLLM이 response_format을 거부해도(회사 서버 실제 오류) 빼고 다시 요청해 그림을 받는다."""
        mock_server.STATE["litellm"] = True
        try:
            self.assertEqual(llm.server_kind(self.mock_url), "litellm")
            img = llm.generate_image(self.mock_url, "", "Z-Image-Server", "robot", "512x512")
            self.assertTrue(img.startswith(b"\x89PNG"))
            sent = [x["body"] for x in mock_server.LOG if x["path"] == "/v1/images/generations"][-1]
            self.assertNotIn("response_format", sent)
            self.assertEqual(sent["size"], "512x512")
            r = self.call("/api/probe?full=1")
            names = {c["name"]: c for c in r["checks"]}
            self.assertTrue(names["그림 그리기"]["ok"], names["그림 그리기"])
            self.assertEqual(names["서버 종류"]["detail"], "litellm")
        finally:
            mock_server.STATE["litellm"] = False
            self.call("/api/connect", {})

    def test_10_save_download(self):
        old = Path.home
        tmp = Path(tempfile.mkdtemp())
        Path.home = staticmethod(lambda: tmp)
        try:
            p1 = server.save_download("a/b:c.txt", b"x")
            p2 = server.save_download("a/b:c.txt", b"y")
        finally:
            Path.home = old
        self.assertEqual(p1.parent, tmp / "Downloads")
        self.assertNotEqual(p1, p2)
        self.assertNotIn("/", p1.name)

    def test_11_bad_server_discovery_error(self):
        core = server.Core(Path(tempfile.mkdtemp()))
        # 흔한 포트 자동 시도는 이 PC에 켜 둔 Ollama(11434) 등을 찾아 버리므로 막는다.
        with mock.patch.object(server.Core, "_discover", staticmethod(lambda url, key: None)):
            st = core.connect("http://127.0.0.1:9", "")
        self.assertFalse(st["connected"])
        self.assertTrue(st["error"])


if __name__ == "__main__":
    unittest.main()


class TestSaveFile(Base):
    """앱의 파일 내보내기: 앱 창이면 '다른 이름으로 저장' 창, 한글 CSV는 엑셀용 BOM."""

    def test_save_dialog_and_bom(self):
        import base64
        d = Path(tempfile.mkdtemp())
        asked = []
        self.core.save_dialog = lambda name: (asked.append(name), str(d / name))[1]
        try:
            b64 = base64.b64encode("이름,값\n가,1".encode("utf-8")).decode()
            r = self.call("/api/save", {"name": "결과.csv", "b64": b64, "ask": True})
            self.assertEqual(Path(r["path"]), d / "결과.csv")
            self.assertTrue((d / "결과.csv").read_bytes().startswith(b"\xef\xbb\xbf"))
            r = self.call("/api/save", {"name": "a.csv", "b64": base64.b64encode(b"x,y").decode(), "ask": True})
            self.assertEqual((d / "a.csv").read_bytes(), b"x,y")          # 영문만이면 그대로
            self.core.save_dialog = lambda name: None                       # 취소
            r = self.call("/api/save", {"name": "c.csv", "b64": b64, "ask": True})
            self.assertTrue(r.get("cancelled"))
            self.assertEqual(asked, ["결과.csv", "a.csv"])
        finally:
            self.core.save_dialog = None

    def test_make_doc_from_app(self):
        """addi.makeDoc → /api/doc/build: 마크다운을 Word·PPT·PDF로 저장 창에 저장."""
        d = Path(tempfile.mkdtemp())
        asked = []
        self.core.save_dialog = lambda name: (asked.append(name), str(d / name))[1]
        md = "# 3분기 결과 보고\n## 1. 개요\n- 매출 112억 달성함\n## 2. 실적\n| 구분 | 목표 | 실적 |\n|---|---|---|\n| 서울 | 40 | 46 |"
        try:
            for fmt, magic in (("docx", b"PK"), ("pptx", b"PK"), ("pdf", b"%PDF")):
                r = self.call("/api/doc/build", {"markdown": md, "format": fmt})
                self.assertEqual(Path(r["path"]).name, f"3분기 결과 보고.{fmt}")
                self.assertTrue(Path(r["path"]).read_bytes().startswith(magic))
            r = self.call("/api/doc/build", {"markdown": md, "format": "docx", "name": "내 보고서.docx"})
            self.assertEqual(Path(r["path"]).name, "내 보고서.docx")
            self.core.save_dialog = lambda name: None
            self.assertTrue(self.call("/api/doc/build", {"markdown": md, "format": "docx"}).get("cancelled"))
            with self.assertRaises(Exception):
                self.call("/api/doc/build", {"markdown": md, "format": "exe"})
            with self.assertRaises(Exception):
                self.call("/api/doc/build", {"markdown": "  ", "format": "docx"})
        finally:
            self.core.save_dialog = None
