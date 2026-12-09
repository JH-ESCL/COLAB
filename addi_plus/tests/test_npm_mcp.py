"""실제 npm MCP 서버(공식 @modelcontextprotocol 패키지)를 npx로 띄워 ADDi+에 붙여 본다.

npx로 패키지를 내려받아 실행하므로 평소에는 건너뛰고, ADDI_NPM_MCP=1일 때만 돈다(Windows CI에서 실행).
Windows에서는 npx가 npx.cmd(배치 파일)라서, 한글·공백 경로 인자 전달과 프로세스 트리 종료까지 확인한다.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import mcp  # noqa: E402
from test_api import Base  # noqa: E402

FS_PKG = "@modelcontextprotocol/server-filesystem@2.4.2"
EV_PKG = "@modelcontextprotocol/server-everything@2.4.1"
ENABLED = os.environ.get("ADDI_NPM_MCP") == "1" and bool(shutil.which("npx"))


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def kill_tree(proc):
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.kill()
    proc.wait(10)


@unittest.skipUnless(ENABLED, "ADDI_NPM_MCP=1 이고 npx가 있을 때만 실행")
class TestNpmMcp(Base):
    def wait_on(self, name, timeout=240):
        end = time.time() + timeout
        while time.time() < end:
            s = {x["name"]: x for x in self.call("/api/mcp")["servers"]}.get(name)
            if s and s["status"] in ("on", "error"):
                return s
            time.sleep(0.5)
        self.fail(f"{name}: 연결 시간 초과")

    def test_filesystem_stdio(self):
        """공식 파일시스템 서버: Claude Desktop JSON 그대로 등록, 한글·공백 폴더, 읽기·쓰기·폴더 밖 거부."""
        root = Path(tempfile.mkdtemp()) / "테스트 폴더 (한글)"
        root.mkdir()
        (root / "메모.txt").write_text("회의는 목요일 3시", encoding="utf-8")
        outside = root.parent / "밖.txt"
        outside.write_text("보이면 안 됨", encoding="utf-8")
        cfg = {"mcpServers": {"files": {"command": "npx", "args": ["-y", FS_PKG, str(root)]}}}
        self.assertEqual(self.call("/api/mcp", {"json": json.dumps(cfg, ensure_ascii=False)})["added"], ["files"])
        s = self.wait_on("files")
        self.assertEqual(s["status"], "on", s["error"] + "\n" + s["log"])
        names = {t["name"] for t in s["tools"]}
        self.assertTrue({"read_text_file", "list_directory", "write_file"} <= names, names)
        m = self.core.mcp
        ok, out = m.call("mcp_files_list_directory", {"path": str(root)})
        self.assertTrue(ok, out)
        self.assertIn("메모.txt", out)
        ok, out = m.call("mcp_files_read_text_file", {"path": str(root / "메모.txt")})
        self.assertEqual((ok, out.strip()), (True, "회의는 목요일 3시"))
        ok, out = m.call("mcp_files_write_file", {"path": str(root / "새 파일.txt"), "content": "ADDi+가 씀"})
        self.assertTrue(ok, out)
        self.assertEqual((root / "새 파일.txt").read_text(encoding="utf-8"), "ADDi+가 씀")
        ok, out = m.call("mcp_files_read_text_file", {"path": str(outside)})
        self.assertFalse(ok and "보이면 안 됨" in out, out)          # 허용 폴더 밖은 거부
        c = m.clients["files"]
        proc = c.t.proc
        self.call("/api/mcp/files", method="DELETE")
        self.assertIsNotNone(proc.poll(), "삭제 후에도 npx 프로세스가 남음")

    def test_everything_stdio(self):
        """공식 예제 서버: 한글 echo, 숫자, 이미지·구조화 결과 처리."""
        self.call("/api/mcp", {"name": "every", "command": "npx", "args": ["-y", EV_PKG, "stdio"]})
        s = self.wait_on("every")
        self.assertEqual(s["status"], "on", s["error"] + "\n" + s["log"])
        m = self.core.mcp
        ok, out = m.call("mcp_every_echo", {"message": "안녕 ADDi+"})
        self.assertTrue(ok and "안녕 ADDi+" in out, out)
        ok, out = m.call("mcp_every_get-sum", {"a": 7, "b": 8})
        self.assertTrue(ok and "15" in out, out)
        ok, out = m.call("mcp_every_get-tiny-image", {})
        self.assertTrue(ok and "[이미지 image/png" in out, out)
        defs, _ = m.tool_defs()
        self.assertTrue(all(len(d["function"]["name"]) <= 64 for d in defs))
        self.call("/api/mcp/every", method="DELETE")

    def test_everything_streamable_http(self):
        """같은 서버를 Streamable HTTP(세션 ID 사용)로 띄워 URL형 등록."""
        port = free_port()
        npx = shutil.which("npx")
        proc = subprocess.Popen([npx, "-y", EV_PKG, "streamableHttp"], env={**os.environ, "PORT": str(port)},
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            end = time.time() + 240
            while time.time() < end:
                try:
                    socket.create_connection(("127.0.0.1", port), 1).close()
                    break
                except OSError:
                    self.assertIsNone(proc.poll(), "HTTP 서버가 바로 종료됨")
                    time.sleep(0.5)
            self.call("/api/mcp", {"name": "every_http", "url": f"http://127.0.0.1:{port}/mcp"})
            s = self.wait_on("every_http", 60)
            self.assertEqual(s["status"], "on", s["error"])
            self.assertEqual(s["type"], "http")
            ok, out = self.core.mcp.call("mcp_every_http_get-sum", {"a": 20, "b": 22})
            self.assertTrue(ok and "42" in out, out)
            ok, out = self.core.mcp.call("mcp_every_http_echo", {"message": "세션 유지"})
            self.assertTrue(ok and "세션 유지" in out, out)
            self.call("/api/mcp/every_http", method="DELETE")
        finally:
            kill_tree(proc)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(ENABLED, "ADDI_NPM_MCP=1 이고 npx가 있을 때만 실행")
class TestNpmEasySetup(unittest.TestCase):
    """추천 목록의 '파일 탐색'과, 안내 페이지 명령줄 붙여넣기가 실제 npx 서버로 연결되는지."""

    def _connect(self, name, cfg):
        c = mcp.Client(name, cfg).start(300)
        try:
            self.assertEqual(c.status, "on", c.error + "\n" + c.log)
            self.assertIn("read_text_file", [t["name"] for t in c.tools])
        finally:
            c.closed = True
            c.close()

    def test_catalog_filesystem(self):
        root = Path(tempfile.mkdtemp()) / "추천 폴더"
        root.mkdir()
        name, cfg = mcp.CAT.build("filesystem", {"folder": str(root)})
        self.assertEqual(cfg["args"][-1], str(root))
        self._connect(name, cfg)

    def test_pasted_command_line(self):
        root = Path(tempfile.mkdtemp()) / "붙여 넣기 폴더"
        root.mkdir()
        servers = mcp.CAT.parse_any(f'npx -y {FS_PKG} "{root}"')
        (name, cfg), = servers.items()
        self.assertEqual(name, "filesystem")
        self.assertEqual(cfg["args"][-1], str(root))           # 윈도우 역슬래시·공백 유지
        self._connect(name, cfg)
