"""코딩 탭(에이전트) 테스트: 가짜 LLM이 도구를 부르는 순서대로 파일 만들기·실행·고치기·되돌리기·승인·거부."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ["ADDI_HOME"] = tempfile.mkdtemp(prefix="addi_code_")

import agent  # noqa: E402
import mock_server  # noqa: E402
import server  # noqa: E402

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class TestWorkspaceTools(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "src").mkdir()
        (self.dir / "src" / "a.py").write_text("def f():\n    return 1\n\ndef g():\n    return 1\n", encoding="utf-8")
        (self.dir / "한글.txt").write_bytes("가나다\r\n라마바\r\n".encode("cp949"))
        (self.dir / "node_modules").mkdir()
        (self.dir / "node_modules" / "x.js").write_text("return 1", encoding="utf-8")
        self.ws = agent.Workspace(self.dir)

    def test_sandbox(self):
        with self.assertRaises(agent.ToolError):
            self.ws.path("../x")
        with self.assertRaises(agent.ToolError):
            self.ws.path("/etc/passwd")
        self.assertEqual(self.ws.path("src/../src/a.py"), (self.dir / "src" / "a.py").resolve())

    def test_list_glob_grep_read(self):
        tree = self.ws.list_dir(".")
        self.assertIn("a.py", tree)
        self.assertIn("node_modules/ (생략)", tree)
        self.assertEqual(self.ws.glob("**/*.py"), "src/a.py")
        g = self.ws.grep("return 1")
        self.assertIn("src/a.py:2:", g)
        self.assertNotIn("node_modules", g)
        r = self.ws.read_file("src/a.py", offset=4, limit=1)
        self.assertIn("    4│def g():", r)
        self.assertNotIn("def f", r)
        self.assertIn("라마바", self.ws.read_file("한글.txt"))

    def test_edit_rules_and_encoding(self):
        with self.assertRaises(agent.ToolError) as cm:
            self.ws.plan_edit("src/a.py", "return 1", "return 2")
        self.assertIn("2곳", str(cm.exception))
        with self.assertRaises(agent.ToolError) as cm:
            self.ws.plan_edit("src/a.py", "def h():", "x")
        p, new, old, enc = self.ws.plan_edit("src/a.py", "def g():\n    return 1", "def g():\n    return 2")
        self.assertIn("return 2", new)
        # cp949 + CRLF 파일은 인코딩과 줄바꿈을 유지
        p, new, old, enc = self.ws.plan_edit("한글.txt", "라마바", "사아자")
        self.assertEqual(enc, "cp949")
        self.assertIn("\r\n", new)
        d = agent.make_diff("a.txt", "x\ny\n", "x\nz\n")
        self.assertIn("-y", d)
        self.assertIn("+z", d)

    def test_text_protocol_parse(self):
        calls = agent.parse_text_calls('좋아요\n<tool_call>\n{"name": "read_file", "arguments": {"path": "a.py"}}\n</tool_call>'
                                       '<tool_call>{"name":"rm_rf","arguments":{}}</tool_call>')
        self.assertEqual([c["name"] for c in calls], ["read_file"])
        self.assertEqual(json.loads(calls[0]["arguments"]), {"path": "a.py"})

    def test_run_shell(self):
        code, out = agent.run_shell("echo 안녕", self.dir, 20, "", lambda: False)
        self.assertEqual(code, 0)
        self.assertIn("안녕", out)
        cmd = "Start-Sleep 30" if os.name == "nt" else "sleep 30"
        t0 = time.time()
        code, out = agent.run_shell(cmd, self.dir, 2, "", lambda: False)
        self.assertLess(time.time() - t0, 15)
        self.assertIn("중단", out)


class TestAgentAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mock, murl = mock_server.start()
        cls.core = server.Core(Path(tempfile.mkdtemp()))
        cls.core.cfg.update({"base_url": murl})
        cls.core.connect()
        cls.srv = server.make_server(cls.core)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.mock.shutdown()

    def setUp(self):
        mock_server.STATE["no_tools"] = False
        self.core.cfg.update({"tool_mode": ""})
        self.ws = Path(tempfile.mkdtemp(prefix="ws_"))

    def call(self, path, body=None, method=None):
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode() if body is not None else None,
                                     method=method or ("POST" if body is not None else "GET"),
                                     headers={"Content-Type": "application/json", "X-ADDi-Token": self.core.token})
        with OPENER.open(req, timeout=60) as r:
            data = r.read().decode()
            if r.headers.get("Content-Type", "").startswith("text/event-stream"):
                return [json.loads(x[5:]) for x in data.split("\n\n") if x.startswith("data:")]
            return json.loads(data)

    def run_task(self, cid, text, mode, decide=None):
        """SSE를 따로 읽으며 승인 요청이 오면 decide(ev)로 답한다."""
        req = urllib.request.Request(self.url + "/api/code/run",
                                     data=json.dumps({"id": cid, "text": text, "mode": mode}).encode(),
                                     headers={"Content-Type": "application/json", "X-ADDi-Token": self.core.token})
        evs, run_id = [], ""
        with OPENER.open(req, timeout=60) as r:
            for raw in r:
                line = raw.decode().strip()
                if not line.startswith("data:"):
                    continue
                ev = json.loads(line[5:])
                evs.append(ev)
                if ev["t"] == "run":
                    run_id = ev["run_id"]
                if ev["t"] == "approve":
                    self.call("/api/code/approve", {"run_id": run_id, "call_id": ev["id"], "decision": decide(ev)})
        return evs

    def new(self):
        return self.call("/api/code/new", {"workspace": str(self.ws)})["id"]

    def test_01_create_run_edit_undo(self):
        cid = self.new()
        asked = []
        evs = self.run_task(cid, "hello.py 만들고 실행해줘", "ask", lambda ev: asked.append(ev["name"]) or "yes")
        self.assertEqual(asked, ["write_file", "run_command"])  # 읽기는 묻지 않음
        self.assertEqual((self.ws / "hello.py").read_text(encoding="utf-8"), 'print("안녕 ADDi+")\n')
        run = [e for e in evs if e["t"] == "tool" and e["name"] == "run_command"][0]
        self.assertTrue(run["ok"], run)
        self.assertIn("안녕 ADDi+", run["output"])
        self.assertEqual(evs[-1]["t"], "done")
        self.assertEqual(evs[-1]["changed"], ["hello.py"])
        # 두 번째 요청: 고치기 (파일 수정 자동 모드 → 묻지 않음)
        evs = self.run_task(cid, "인사말 고쳐줘", "edits", lambda ev: self.fail("묻지 않아야 함"))
        self.assertIn("반가워요", (self.ws / "hello.py").read_text(encoding="utf-8"))
        edit = [e for e in evs if e["t"] == "tool" and e["name"] == "edit_file"][0]
        self.assertIn('+print("반가워요")', edit["diff"])
        s = self.call(f"/api/code/{cid}")
        self.assertEqual(s["changed"], {"0": ["hello.py"], "1": ["hello.py"]})
        types = [u["type"] for u in s["ui"]]
        self.assertEqual(types.count("user"), 2)
        self.assertIn("text", types)
        # 두 번째 요청 되돌리기 → 원래 인사말, 첫 번째 되돌리기 → 파일 삭제
        self.call("/api/code/undo", {"id": cid, "turn": "1"})
        self.assertIn("안녕 ADDi+", (self.ws / "hello.py").read_text(encoding="utf-8"))
        self.call("/api/code/undo", {"id": cid, "turn": "0"})
        self.assertFalse((self.ws / "hello.py").exists())
        self.assertIn(cid, [c["id"] for c in self.call("/api/convs?kind=code")])

    def test_02_deny_and_always(self):
        cid = self.new()
        evs = self.run_task(cid, "hello.py 만들고 실행해줘", "ask", lambda ev: "no")
        self.assertFalse((self.ws / "hello.py").exists())
        denied = [e for e in evs if e["t"] == "tool" and e.get("denied")]
        self.assertTrue(denied)
        cid = self.new()
        asked = []
        self.run_task(cid, "hello.py 만들고 실행해줘", "ask", lambda ev: asked.append(ev["name"]) or "always")
        self.assertEqual(asked, ["write_file", "run_command"])
        self.assertEqual(sorted(self.call(f"/api/code/{cid}")["always"]), ["run_command", "write_file"])

    def test_03_text_mode_fallback(self):
        mock_server.STATE["no_tools"] = True
        cid = self.new()
        evs = self.run_task(cid, "hello.py 만들고 실행해줘", "auto")
        self.assertTrue(any(e["t"] == "notice" and "글 방식" in e["v"] for e in evs))
        self.assertTrue((self.ws / "hello.py").exists())
        self.assertEqual(self.core.cfg.data["tool_mode"], "text")
        s = self.call(f"/api/code/{cid}")
        self.assertFalse(any("<tool_call>" in u.get("text", "") for u in s["ui"] if u["type"] == "text"))

    def test_04_outside_workspace_blocked(self):
        cid = self.new()
        evs = self.run_task(cid, "폴더 밖 파일 읽어줘", "auto")
        t = [e for e in evs if e["t"] == "tool"][0]
        self.assertFalse(t["ok"])
        self.assertIn("작업 폴더 밖", t["output"])

    def test_06_preview_files_and_terminal(self):
        cid = self.new()
        (self.ws / "web").mkdir()
        (self.ws / "web" / "index.html").write_text("<link rel=stylesheet href='s.css'><h1>안녕</h1>", encoding="utf-8")
        (self.ws / "web" / "s.css").write_text("h1{color:red}", encoding="utf-8")
        s = self.call(f"/api/code/{cid}")
        base = self.url + s["preview"]
        with OPENER.open(base + "web/index.html") as r:
            self.assertIn("안녕", r.read().decode())
            self.assertIn("sandbox", r.headers["Content-Security-Policy"])
            self.assertTrue(r.headers["Content-Type"].startswith("text/html"))
        with OPENER.open(base + "web/s.css") as r:  # 상대 경로 자원도 열림
            self.assertTrue(r.headers["Content-Type"].startswith("text/css"))
        with self.assertRaises(urllib.error.HTTPError) as cm:
            OPENER.open(base + "..%2F..%2Fetc%2Fpasswd")
        self.assertIn(cm.exception.code, (403, 404))
        with self.assertRaises(urllib.error.HTTPError) as cm:
            OPENER.open(base.replace(self.core.preview_key, "wrongkey") + "web/index.html")
        self.assertEqual(cm.exception.code, 403)
        files = self.call(f"/api/code/files?id={cid}")["files"]
        self.assertEqual(files, ["web/index.html", "web/s.css"])
        # 터미널: 사용자가 직접 실행 → 출력과 새로 생긴 파일
        cmd = 'python -c "open(\'chart.svg\',\'w\').write(\'<svg xmlns=\\\'http://www.w3.org/2000/svg\\\'/>\'); print(\'만듦\')"'
        r = self.call("/api/code/exec", {"id": cid, "command": cmd})
        self.assertEqual(r["code"], 0, r)
        self.assertIn("만듦", r["output"])
        self.assertEqual(r["files"], ["chart.svg"])
        with OPENER.open(base + "chart.svg") as resp:
            self.assertTrue(resp.headers["Content-Type"].startswith("image/svg+xml"))
        s = self.call(f"/api/code/{cid}")
        self.assertEqual(s["ui"][-1]["files"], ["chart.svg"])

    def test_07_agent_reports_created_files(self):
        cid = self.new()
        evs = self.run_task(cid, "hello.py 만들고 실행해줘", "auto")
        w = [e for e in evs if e["t"] == "tool" and e["name"] == "write_file"][0]
        self.assertEqual(w["path"], "hello.py")

    def test_05_bad_folder(self):
        with self.assertRaises(urllib.error.HTTPError):
            self.call("/api/code/new", {"workspace": str(self.ws / "없는폴더")})


if __name__ == "__main__":
    unittest.main()
