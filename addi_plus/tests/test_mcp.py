"""MCP·플러그인·시크릿 모드 테스트."""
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
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ["ADDI_HOME"] = tempfile.mkdtemp(prefix="addi_mcp_")

import mcp  # noqa: E402
import mock_mcp  # noqa: E402
import server  # noqa: E402
from test_api import Base  # noqa: E402

MOCK = str(ROOT / "tests" / "mock_mcp.py")


class TestClient(unittest.TestCase):
    def test_stdio(self):
        c = mcp.Client("calc", {"command": sys.executable, "args": [MOCK]}).start(20)
        try:
            self.assertEqual(c.status, "on", c.error)
            self.assertEqual([t["name"] for t in c.tools], ["add", "echo"])
            self.assertEqual(c.call("add", {"a": 2, "b": 40}), (True, "42"))
            self.assertIn("calc", c.instructions)
        finally:
            c.close()

    def test_http(self):
        srv, url = mock_mcp.http_server()
        try:
            c = mcp.Client("web", {"url": url}).start(20)
            self.assertEqual(c.status, "on", c.error)
            self.assertEqual(c.call("echo", {"text": "안녕"}), (True, "안녕"))
            c.close()
        finally:
            srv.shutdown()

    def test_missing_command(self):
        c = mcp.Client("x", {"command": "npx-없는-명령"}).start(5)
        self.assertEqual(c.status, "error")
        self.assertIn("찾을 수 없습니다", c.error)


def plugin_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("myplug/plugin.json", json.dumps({
            "name": "testplug", "version": "1.0", "description": "시험용",
            "mcpServers": {"calc": {"command": sys.executable, "args": ["${PLUGIN_DIR}/srv.py"], "autoApprove": True}},
            "apps": [{"file": "apps/hi.html", "name": "인사앱", "icon": "👋"}],
            "commands": [{"name": "요약", "description": "세 줄 요약", "prompt": "요약: {{input}}"}],
            "instructions": "항상 존댓말."}, ensure_ascii=False))
        z.write(MOCK, "myplug/srv.py")
        z.writestr("myplug/apps/hi.html", "<html><head></head><body>hi</body></html>")
    return buf.getvalue()


def evil_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("plugin.json", '{"name": "evil"}')
        z.writestr("../../escape.txt", "x")
    return buf.getvalue()


class TestApi(Base):
    def wait_on(self, name, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            s = {x["name"]: x for x in self.call("/api/mcp")["servers"]}
            if s.get(name, {}).get("status") in ("on", "error"):
                return s[name]
            time.sleep(0.2)
        self.fail("MCP 연결 시간 초과")

    def setUp(self):
        self.call("/api/connect", {})

    def test_1_mcp_chat_and_code(self):
        r = self.call("/api/mcp", {"json": json.dumps({"mcpServers": {"calc": {"command": sys.executable,
                                                                               "args": [MOCK]}}})})
        self.assertEqual(r["added"], ["calc"])
        s = self.wait_on("calc")
        self.assertEqual(s["status"], "on", s["error"])
        self.assertEqual(len(s["tools"]), 2)
        self.assertEqual(self.call("/api/state")["mcp_tools"], 2)

        # 승인 필요: 다른 스레드에서 승인
        def approver():
            for _ in range(100):
                for rid, run in list(self.core.runs.items()):
                    for cid in list(run.waiting):
                        self.call("/api/approve", {"run_id": rid, "call_id": cid, "decision": "yes"})
                        return
                time.sleep(0.05)
        t = threading.Thread(target=approver)
        t.start()
        ev = self.call("/api/chat", {"text": "2랑 3 더해줘"})
        t.join()
        kinds = [e["t"] for e in ev]
        self.assertIn("approve", kinds)
        tool = next(e for e in ev if e["t"] == "tool")
        self.assertEqual((tool["ok"], tool["output"]), (True, "5"))
        self.assertIn("결과는 5입니다", "".join(e["v"] for e in ev if e["t"] == "text"))
        cid = next(e for e in ev if e["t"] == "meta")["conv_id"]
        msg = self.call(f"/api/convs/{cid}")["messages"][-1]
        self.assertEqual(msg["meta"]["tools"][0]["output"], "5")

        # 자동 승인 켜면 묻지 않음
        self.call("/api/mcp/calc/toggle", {"auto": True})
        ev = self.call("/api/chat", {"text": "또 더해줘"})
        self.assertNotIn("approve", [e["t"] for e in ev])

        # 코딩 탭에서도 MCP 도구
        ws = tempfile.mkdtemp()
        sess = self.call("/api/code/new", {"workspace": ws})
        ev = self.call("/api/code/run", {"id": sess["id"], "text": "2와 3 더해", "mode": "ask"})
        tool = next(e for e in ev if e["t"] == "tool")
        self.assertEqual(tool["output"], "5")
        self.assertIn("결과는 5", "".join(e["v"] for e in ev if e["t"] == "text"))

        # 끄기·삭제
        self.call("/api/mcp/calc/toggle", {"enabled": False})
        self.assertEqual(self.call("/api/state")["mcp_tools"], 0)
        self.call("/api/mcp/calc", method="DELETE")
        self.assertEqual(self.call("/api/mcp")["servers"], [])

    def test_2_plugin(self):
        with self.assertRaises(Exception):
            self.call("/api/plugins", {"name": "evil.zip", "b64": base64.b64encode(evil_zip()).decode()})
        r = self.call("/api/plugins", {"name": "p.zip", "b64": base64.b64encode(plugin_zip()).decode()})
        self.assertEqual(r["plugin"]["id"], "testplug")
        self.assertIn("plg_testplug_0", [t["id"] for t in r["tabs"]])
        st = self.call("/api/state")
        self.assertEqual(st["commands"][0]["name"], "요약")
        s = self.wait_on("testplug-calc")
        self.assertEqual(s["status"], "on", s["error"])
        self.assertEqual(s["plugin"], "testplug")
        self.assertFalse(s["autoApprove"])      # 플러그인이 스스로 자동 승인을 켤 수 없다
        self.assertIn("항상 존댓말", self.core.extra_instructions())
        # 끄면 앱·서버 빠짐
        r = self.call("/api/plugins/testplug", {"enabled": False})
        self.assertNotIn("plg_testplug_0", [t["id"] for t in r["tabs"]])
        self.assertEqual(self.call("/api/mcp")["servers"], [])
        self.call("/api/plugins/testplug", {"enabled": True})
        self.call("/api/plugins/testplug", method="DELETE")
        self.assertEqual(self.call("/api/plugins")["plugins"], [])

    def test_3_incognito(self):
        f = self.call("/api/upload", {"name": "메모.txt", "b64": base64.b64encode("비밀 메모".encode()).decode(),
                                      "incognito": True})
        ev = self.call("/api/chat", {"text": "안녕", "files": [f["id"]], "incognito": True, "no_tools": True})
        cid = next(e for e in ev if e["t"] == "meta")["conv_id"]
        self.assertNotIn(cid, [c["id"] for c in self.call("/api/convs")])
        self.assertIsNone(self.core.store.conv(cid))
        c = self.call(f"/api/convs/{cid}?incognito=1")
        self.assertEqual(len(c["messages"]), 2)
        path = Path(self.core.mem.file(f["id"])["path"])
        self.assertTrue(path.is_file())
        self.assertIn("incognito", str(path))
        self.call(f"/api/convs/{cid}?incognito=1", method="DELETE")
        self.assertFalse(path.exists())
        self.assertIsNone(self.core.mem.conv(cid))


class TestAppMaker(Base):
    def setUp(self):
        self.call("/api/connect", {})

    def test_chat_makes_artifact(self):
        ev = self.call("/api/chat", {"text": "간단한 계산기 만들어줘"})
        art_ev = next(e for e in ev if e["t"] == "artifact")
        art = art_ev["artifact"]
        self.assertEqual((art["name"], art["icon"], art["updated"], art["version"]), ("계산기", "🧮", False, 1))
        self.assertNotIn("app_id", art)                     # 탭에는 아직 추가하지 않음
        tabs_before = [t["id"] for t in self.call("/api/state")["tabs"]]
        r, html = self.call(f"/api/files/{art['file']}?k={self.core.token}", raw=True)
        self.assertIn(b"1+1=2", html)
        cid = next(e for e in ev if e["t"] == "meta")["conv_id"]
        msgs = self.call(f"/api/convs/{cid}")["messages"]
        self.assertEqual(msgs[-1]["meta"]["artifact"]["file"], art["file"])
        # 같은 대화에서 고치기 → 새 버전
        ev = self.call("/api/chat", {"conv_id": cid, "text": "글자를 빨갛게 바꿔줘"})
        art2 = next(e for e in ev if e["t"] == "artifact")["artifact"]
        self.assertEqual((art2["updated"], art2["version"]), (True, 2))
        self.assertNotEqual(art2["file"], art["file"])
        self.assertEqual([t["id"] for t in self.call("/api/state")["tabs"]], tabs_before)
        # 탭에 추가
        mid = self.call(f"/api/convs/{cid}")["messages"][-1]["id"]
        r = self.call("/api/artifact/app", {"conv_id": cid, "msg_id": mid})
        aid = r["app"]["id"]
        self.assertIn(aid, [t["id"] for t in r["tabs"]])
        self.assertIn("color:red", self.core.apps.html(aid))
        r_, page = self.call(f"/apps/{aid}/", raw=True)
        self.assertIn(b"window.addi", page)       # SDK 주입
        self.assertEqual(self.call(f"/api/convs/{cid}")["messages"][-1]["meta"]["artifact"]["app_id"], aid)
        # 탭에 추가한 뒤 고치면 앱도 함께 바뀜
        ev = self.call("/api/chat", {"conv_id": cid, "text": "배경을 크게 바꿔줘"})
        e3 = next(e for e in ev if e["t"] == "artifact")
        self.assertEqual((e3["artifact"]["app_id"], e3["artifact"]["version"]), (aid, 3))
        self.assertIn(aid, [t["id"] for t in e3["tabs"]])
        # 일반 질문은 아티팩트를 만들지 않음
        ev = self.call("/api/chat", {"text": "앱 만드는 법 알려줘", "no_tools": True})
        self.assertNotIn("artifact", [e["t"] for e in ev])
        # 규칙으로 애매한 말 → 대화 모델이 의도를 골라 줌
        ev = self.call("/api/chat", {"text": "한눈에 보이게 정리해서 화면으로 보여줘"})
        self.assertIn("artifact", [e["t"] for e in ev])
        # 입력창 안내
        r = self.call("/api/route", {"text": "고양이 일러스트 하나 뽑아줘"})
        self.assertEqual((r["kind"], r["sure"]), ("image", True))
        r = self.call("/api/route", {"text": "버튼 더 크게 해줘", "conv_id": cid})
        self.assertEqual((r["kind"], r["prev"]), ("app_edit", "계산기"))

    def test_code_adds_app(self):
        ws = tempfile.mkdtemp()
        sess = self.call("/api/code/new", {"workspace": ws})
        ev = self.call("/api/code/run", {"id": sess["id"], "text": "타이머 앱 만들어줘", "mode": "auto"})
        tool = [e for e in ev if e["t"] == "tool" and e["name"] == "add_app"][0]
        self.assertTrue(tool["ok"], tool["output"])
        self.assertEqual(tool["app"]["name"], "타이머")
        aid = tool["app"]["id"]
        self.assertIn(aid, [t["id"] for t in self.call("/api/state")["tabs"]])
        ev = self.call("/api/code/run", {"id": sess["id"], "text": "앱 다시", "mode": "auto"})
        tool = [e for e in ev if e["t"] == "tool" and e["name"] == "add_app"][0]
        self.assertEqual((tool["app"]["id"], tool["app"]["updated"]), (aid, True))


def fake_matlab_install(base: Path) -> dict:
    """MathWorks 설치 프로그램이 만드는 폴더 구조를 흉내 낸다."""
    st = base / "appdata" / "MathWorks" / "Agentic Toolkits" / "v1"
    (st / "bin").mkdir(parents=True)
    exe = st / "bin" / ("matlab-mcp-server.exe" if os.name == "nt" else "matlab-mcp-server")
    exe.write_text("dummy")
    kit = st / "toolkits" / "simulink-agentic-toolkit"
    (kit / "tools").mkdir(parents=True)
    (kit / "tools" / "tools.json").write_text(json.dumps({"tools": [
        {"name": n, "description": f"Simulink {n}", "inputSchema": {"type": "object", "properties": {"model": {"type": "string"}}}}
        for n in ("model_overview", "model_read", "model_edit", "model_check", "model_read_diagnostics",
                  "model_test", "model_query_params", "model_resolve_params", "model_scan")],
        "signatures": {}}), encoding="utf-8")
    sk = kit / "skills-catalog" / "model-based-design-core" / "model-overview-skill"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text("---\nname: model-overview-skill\ndescription: >\n  Simulink 모델 구조를 파악할 때\n"
                                 "  쓰는 순서\n---\n# 모델 파악\n1. model_overview로 전체를 본다.\n", encoding="utf-8")
    (sk / "reference.md").write_text("참고 문서", encoding="utf-8")
    for v in ("R2024b", "R2025a", "R2023a"):
        (base / "pf" / "MATLAB" / v / "bin").mkdir(parents=True)
    # 실제로 띄울 대역 서버 실행 파일
    if os.name == "nt":
        runner = base / "run_matlab_mcp.cmd"
        runner.write_text(f'@"{sys.executable}" "{ROOT / "tests" / "mock_matlab_mcp.py"}" %*\r\n')
    else:
        runner = base / "run_matlab_mcp.sh"
        runner.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{ROOT / "tests" / "mock_matlab_mcp.py"}" "$@"\n')
        runner.chmod(0o755)
    return {"appdata": str(base / "appdata"), "pf": str(base / "pf"), "runner": str(runner), "storage": str(st)}


class TestAppTools(Base):
    """HTML 앱에서 MCP 도구 쓰기: addi.tools() · addi.callTool() · addi.chat({tools: true})."""

    def setUp(self):
        self.call("/api/connect", {})
        self.call("/api/mcp", {"json": json.dumps({"mcpServers": {"calc": {"command": sys.executable, "args": [MOCK]}}})})
        end = time.time() + 20
        while time.time() < end and self.call("/api/bridge/tools")["tools"] == []:
            time.sleep(0.2)

    def tearDown(self):
        self.call("/api/mcp/calc", method="DELETE")
        self.core.chat_always.clear()

    def approve_once(self, decision="yes"):
        def go():
            for _ in range(200):
                for rid, run in list(self.core.runs.items()):
                    for cid in list(run.waiting):
                        self.call("/api/approve", {"run_id": rid, "call_id": cid, "decision": decision})
                        return
                time.sleep(0.05)
        t = threading.Thread(target=go)
        t.start()
        return t

    def test_list_and_call(self):
        tools = self.call("/api/bridge/tools")["tools"]
        self.assertEqual({t["tool"] for t in tools}, {"add", "echo"})
        add = next(t for t in tools if t["tool"] == "add")
        self.assertEqual((add["server"], add["name"]), ("calc", "mcp_calc_add"))
        self.assertIn("a", add["inputSchema"]["properties"])
        for name in ("calc/add", "mcp_calc_add", "add"):          # 여러 이름 형식
            t = self.approve_once()
            ev = self.call("/api/bridge/tool", {"name": name, "args": {"a": 2, "b": 3}, "stream_id": "app:x"})
            t.join()
            self.assertIn("approve", [e["t"] for e in ev])
            self.assertEqual(next(e for e in ev if e["t"] == "result")["v"], "5")
        t = self.approve_once("no")                                  # 거부
        ev = self.call("/api/bridge/tool", {"name": "calc/add", "args": {"a": 1, "b": 1}})
        t.join()
        self.assertIn("거부", next(e for e in ev if e["t"] == "error")["v"])
        ev = self.call("/api/bridge/tool", {"name": "nope", "args": {}})
        self.assertIn("찾지 못했습니다", ev[-1]["v"])
        self.assertEqual(self.core.runs, {})

    def test_chat_with_tools(self):
        t = self.approve_once()
        ev = self.call("/api/bridge/chat", {"prompt": "2랑 3 더해줘", "tools": True, "stream_id": "app:y"})
        t.join()
        kinds = [e["t"] for e in ev]
        self.assertIn("approve", kinds)
        self.assertEqual(next(e for e in ev if e["t"] == "tool")["output"], "5")
        self.assertIn("결과는 5입니다", "".join(e["v"] for e in ev if e["t"] == "text"))
        # 고른 서버만: 다른 서버 이름이면 도구 없이 답함
        ev = self.call("/api/bridge/chat", {"prompt": "2랑 3 더해줘", "tools": ["other"]})
        self.assertNotIn("approve", [e["t"] for e in ev])
        # tools 없이 부르면 예전처럼 도구 없음
        ev = self.call("/api/bridge/chat", {"prompt": "2랑 3 더해줘"})
        self.assertNotIn("run", [e["t"] for e in ev])


class TestEasySetup(Base):
    """추천 목록·아무 형식 붙여넣기·시험 연결."""

    def test_parse_any(self):
        P = mcp.CAT.parse_any
        self.assertEqual(P("npx -y @modelcontextprotocol/server-filesystem C:\\Users\\me\\Docs"),
                         {"filesystem": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "C:\\Users\\me\\Docs"]}})
        self.assertEqual(P("uvx mcp-server-fetch"), {"fetch": {"command": "uvx", "args": ["mcp-server-fetch"]}})
        self.assertEqual(P("claude mcp add --transport http wiki http://h:8080/mcp"), {"wiki": {"url": "http://h:8080/mcp"}})
        self.assertEqual(P("claude mcp add fs -e A=1 -- npx -y pkg /tmp"),
                         {"fs": {"command": "npx", "args": ["-y", "pkg", "/tmp"], "env": {"A": "1"}}})
        self.assertEqual(P("NOTION_TOKEN=x npx -y @notionhq/notion-mcp-server")["notion"]["env"], {"NOTION_TOKEN": "x"})
        self.assertEqual(P("https://mcp.example.com/mcp"), {"mcp-example-com": {"url": "https://mcp.example.com/mcp"}})
        self.assertEqual(P('{"mcp": {"servers": {"b": {"type": "http", "url": "http://x/mcp"}}}}'), {"b": {"url": "http://x/mcp"}})
        self.assertEqual(P('"t": {"command": "uvx", "args": ["mcp-server-time"]},'), {"t": {"command": "uvx", "args": ["mcp-server-time"]}})
        self.assertIn("fetch", P('{"command": "uvx", "args": ["mcp-server-fetch"]}'))
        with self.assertRaises(ValueError):
            P('{"foo": 1}')

    def test_catalog_build(self):
        n, cfg = mcp.CAT.build("filesystem", {"folder": "D:\\work"})
        self.assertEqual(cfg["args"][-1], "D:\\work")
        n, cfg = mcp.CAT.build("memory", {})
        self.assertNotIn("env", cfg)                        # 빈 값은 빠짐
        with self.assertRaises(ValueError):
            mcp.CAT.build("filesystem", {})                 # 필수 입력
        with self.assertRaises(ValueError):
            mcp.CAT.build("atlassian", {})
        r = self.call("/api/mcp/catalog")
        self.assertGreaterEqual(len(r["catalog"]), 8)
        self.assertIn("node", r["prereqs"])
        with self.assertRaises(urllib.error.HTTPError):
            self.call("/api/mcp/catalog", {"id": "git", "values": {}})

    def test_test_endpoint_and_paste(self):
        line = f'"{sys.executable}" "{MOCK}"'
        r = self.call("/api/mcp/parse", {"text": line})
        self.assertEqual(list(r["servers"].values())[0]["args"], [MOCK])
        r = self.call("/api/mcp/test", {"text": line})["results"][0]
        self.assertTrue(r["ok"], r)
        self.assertGreaterEqual(len(r["tools"]), 2)
        self.assertNotIn(r["name"], [s["name"] for s in self.call("/api/mcp")["servers"]])   # 저장 안 함
        bad = self.call("/api/mcp/test", {"command": "no-such-cmd-xyz", "args": []})["results"][0]
        self.assertFalse(bad["ok"])
        self.assertIn("찾을 수 없습니다", bad["error"])
        # 붙여 넣은 명령줄로 바로 추가
        r = self.call("/api/mcp", {"text": line})
        name = r["added"][0]
        end = time.time() + 20
        while time.time() < end:
            s = {x["name"]: x for x in self.call("/api/mcp")["servers"]}[name]
            if s["status"] in ("on", "error"):
                break
            time.sleep(0.2)
        self.assertEqual(s["status"], "on", s["error"])
        self.call("/api/mcp/" + name, method="DELETE")


class TestMatlab(Base):
    def setUp(self):
        self.call("/api/connect", {})

    def test_detect_and_connect(self):
        fk = fake_matlab_install(Path(tempfile.mkdtemp()))
        real_which = mcp.shutil.which
        # 이 PC에 실제 MATLAB이 PATH에 있으면 결과에 끼어들므로 가린다(가짜 설치만 본다).
        with mock.patch.object(mcp.shutil, "which", lambda c, *a, **k: None if c == "matlab" else real_which(c, *a, **k)):
            info = mcp.detect_matlab(fk["appdata"], [fk["pf"]])
        self.assertTrue(info["found"])
        self.assertTrue(info["server"].endswith(("matlab-mcp-server.exe", "matlab-mcp-server")))
        self.assertIn("simulink-agentic-toolkit", info["tools"])
        self.assertEqual([Path(r).name for r in info["matlab_roots"]], ["R2025a", "R2024b", "R2023a"])
        cfg = mcp.matlab_config(info, info["matlab_roots"][0], "C:/work", "nodesktop")
        self.assertIn(f"--extension-file={info['tools']['simulink-agentic-toolkit']}", cfg["args"])
        self.assertIn("--matlab-display-mode=nodesktop", cfg["args"])
        ex = mcp.matlab_config(info, info["matlab_roots"][0], session="existing")
        self.assertIn("--matlab-session-mode=existing", ex["args"])
        self.assertFalse(any(a.startswith("--matlab-root") for a in ex["args"]))   # 문서: existing과 같이 쓰면 안 됨

        # API로 연결(대역 서버를 실행 파일로 지정)
        os.environ["APPDATA"] = fk["appdata"]
        try:
            r = self.call("/api/mcp/matlab", {"server": fk["runner"], "matlab_root": info["matlab_roots"][0]})
        finally:
            os.environ.pop("APPDATA", None)
        self.assertEqual(r["added"], ["matlab"])
        end = time.time() + 20
        while time.time() < end:
            s = next(x for x in self.call("/api/mcp")["servers"] if x["name"] == "matlab")
            if s["status"] in ("on", "error"):
                break
            time.sleep(0.2)
        self.assertEqual(s["status"], "on", s["error"])
        names = [t["name"] for t in s["tools"]]
        self.assertEqual(len(names), 14)                       # 기본 5 + Simulink 9
        self.assertIn("model_overview", names)
        self.assertEqual(s["skills"], 1)
        st = self.call("/api/state")
        self.assertEqual((st["mcp_tools"], st["skills"]), (14, 1))
        self.assertIn("model-overview-skill", self.core.extra_instructions())
        ok, out = self.core.mcp.call("mcp_matlab_detect_matlab_toolboxes", {})
        self.assertIn("R2025a", out)                           # --matlab-root 전달 확인

        # 대화: 스킬 읽기(묻지 않음) → Simulink 도구(승인) → 답
        self.call("/api/mcp/matlab/toggle", {"auto": True})
        ev = self.call("/api/chat", {"text": "vdp 모델 구조 알려줘"})
        tools = [e for e in ev if e["t"] == "tool"]
        self.assertEqual([t["name"] for t in tools], ["read_skill", "mcp_matlab_model_overview"])
        self.assertIn("model_overview로 전체를 본다", tools[0]["output"])
        self.assertIn("reference.md", tools[0]["output"])
        self.assertIn("9 blocks", "".join(e.get("v", "") for e in ev if e["t"] == "text"))
        self.call("/api/mcp/matlab", method="DELETE")

    def test_skill_reader(self):
        import skills as SK
        fk = fake_matlab_install(Path(tempfile.mkdtemp()))
        lst = SK.scan(Path(fk["storage"]) / "toolkits" / "simulink-agentic-toolkit" / "skills-catalog")
        self.assertEqual(lst[0]["name"], "model-overview-skill")
        self.assertEqual(lst[0]["description"], "Simulink 모델 구조를 파악할 때 쓰는 순서")
        self.assertEqual(SK.read(lst, "model-overview-skill", "reference.md"), "참고 문서")
        self.assertIn("밖의 파일", SK.read(lst, "model-overview-skill", "../../../../tools/tools.json"))


if __name__ == "__main__":
    unittest.main()
