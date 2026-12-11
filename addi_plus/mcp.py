"""ADDi+ MCP(Model Context Protocol) 클라이언트 — 표준 라이브러리만 사용.

지원: stdio(명령 실행형: npx, uvx, python, node, exe …)와 Streamable HTTP(URL형).
설정은 Claude Desktop과 같은 형식:
  {"mcpServers": {"이름": {"command": "npx", "args": ["-y", "패키지"], "env": {"KEY": "값"}},
                  "이름2": {"url": "https://…/mcp", "headers": {"Authorization": "Bearer …"}}}}
도구는 LLM에 mcp_<서버>_<도구> 이름으로 노출된다.
"""
from __future__ import annotations

import itertools
import json
import os
import queue
import re
import shlex
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path

import mcp_catalog as CAT
import skills as SK

PROTOCOL = "2025-06-18"
CLIENT = {"name": "ADDi+", "version": "1.0"}
IS_WIN = os.name == "nt"
_NO_WINDOW = 0x08000000 if IS_WIN else 0
NAME_RE = re.compile(r"[^A-Za-z0-9_-]+")


SKILL_SERVER = "__skills__"


class McpError(Exception):
    pass


def safe_name(s: str) -> str:
    return NAME_RE.sub("_", s).strip("_")[:40] or "server"


# ---------------------------------------------------------------- 연결 방식
class StdioTransport:
    def __init__(self, cfg: dict, env_path_add: str = ""):
        cmd = cfg.get("command") or ""
        args = cfg.get("args") or []
        if isinstance(args, str):
            args = shlex.split(args, posix=not IS_WIN)
        CAT.refresh_path()             # 방금 설치한 Node.js·uv도 다시 시작 없이 찾기
        env = dict(os.environ)
        env.update({k: str(v) for k, v in (cfg.get("env") or {}).items()})
        if env_path_add:
            env["PATH"] = env_path_add + os.pathsep + env.get("PATH", "")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        exe = shutil.which(cmd, path=env.get("PATH")) or cmd
        if not shutil.which(exe, path=env.get("PATH")) and not Path(exe).is_file():
            hint = {"npx": "Node.js", "node": "Node.js", "uvx": "uv(파이썬 도구)", "uv": "uv(파이썬 도구)",
                    "docker": "Docker Desktop"}.get(Path(cmd).stem.lower(), "")
            raise McpError(f"'{cmd}' 명령을 찾을 수 없습니다." +
                           (f" 이 MCP 서버는 {hint}가 필요합니다. 설치 후 ADDi+를 다시 시작하세요." if hint else ""))
        self.proc = subprocess.Popen([exe, *map(str, args)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, env=env, cwd=cfg.get("cwd") or None,
                                     creationflags=_NO_WINDOW)
        self.stderr = deque(maxlen=60)
        self.inbox: queue.Queue = queue.Queue()
        self.lock = threading.Lock()
        threading.Thread(target=self._read_out, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read_out(self):
        for raw in iter(self.proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                self.inbox.put(json.loads(line))
            except json.JSONDecodeError:
                self.stderr.append("[stdout] " + line[:300])
        self.inbox.put(None)  # 종료 신호

    def _read_err(self):
        for raw in iter(self.proc.stderr.readline, b""):
            self.stderr.append(raw.decode("utf-8", "replace").rstrip()[:400])

    def send(self, msg: dict):
        data = (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")
        with self.lock:
            try:
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
            except (OSError, ValueError) as e:
                raise McpError("MCP 서버 프로세스가 종료되었습니다." + self.tail()) from e

    def alive(self) -> bool:
        return self.proc.poll() is None

    def tail(self) -> str:
        t = "\n".join(list(self.stderr)[-8:])
        return f"\n[서버 출력]\n{t}" if t else ""

    def close(self):
        try:
            if IS_WIN:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.proc.pid)], capture_output=True,
                               creationflags=_NO_WINDOW)
            else:
                self.proc.kill()
        except OSError:
            pass
        try:
            self.proc.wait(5)          # 윈도우: 프로세스가 끝나야 폴더를 지울 수 있다
        except (subprocess.TimeoutExpired, OSError):
            pass
        for f in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            try:
                f.close()
            except OSError:
                pass


class HttpTransport:
    """Streamable HTTP: 요청마다 POST, 응답은 JSON 또는 SSE."""

    def __init__(self, cfg: dict):
        self.url = cfg["url"]
        self.headers = {str(k): str(v) for k, v in (cfg.get("headers") or {}).items()}
        self.session = ""
        self.inbox: queue.Queue = queue.Queue()
        self.stderr = deque(maxlen=20)

    def send(self, msg: dict):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "MCP-Protocol-Version": PROTOCOL, **self.headers}
        if self.session:
            h["Mcp-Session-Id"] = self.session
        req = urllib.request.Request(self.url, data=json.dumps(msg).encode("utf-8"), headers=h, method="POST")
        try:
            resp = urllib.request.urlopen(req, timeout=300)  # noqa: S310 — 사용자가 등록한 주소
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:300]
            if "id" in msg:
                self.inbox.put({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": e.code, "message": f"HTTP {e.code}: {body}"}})
            return
        except (urllib.error.URLError, OSError) as e:
            raise McpError(f"MCP 서버에 연결할 수 없습니다: {getattr(e, 'reason', e)}") from e
        with resp:
            sid = resp.headers.get("Mcp-Session-Id")
            if sid:
                self.session = sid
            ctype = resp.headers.get("Content-Type", "")
            if resp.status == 202 or "id" not in msg:
                resp.read()
                return
            if "text/event-stream" in ctype:
                data = []
                for raw in resp:
                    line = raw.decode("utf-8", "replace").rstrip("\r\n")
                    if line.startswith("data:"):
                        data.append(line[5:].strip())
                    elif not line and data:
                        try:
                            m = json.loads("\n".join(data))
                        except json.JSONDecodeError:
                            m = None
                        data = []
                        if m:
                            self.inbox.put(m)
                            if m.get("id") == msg.get("id") and ("result" in m or "error" in m):
                                return
            else:
                body = resp.read().decode("utf-8", "replace")
                try:
                    m = json.loads(body)
                except json.JSONDecodeError as e:
                    raise McpError(f"MCP 응답을 읽을 수 없습니다: {body[:200]}") from e
                for x in m if isinstance(m, list) else [m]:
                    self.inbox.put(x)

    def alive(self) -> bool:
        return True

    def tail(self) -> str:
        return ""

    def close(self):
        if self.session:
            try:
                req = urllib.request.Request(self.url, method="DELETE",
                                             headers={"Mcp-Session-Id": self.session, **self.headers})
                urllib.request.urlopen(req, timeout=5).read()  # noqa: S310
            except (urllib.error.URLError, OSError):
                pass


# ---------------------------------------------------------------- 서버 하나
class Client:
    def __init__(self, name: str, cfg: dict, env_path_add: str = ""):
        self.name, self.cfg, self.env_path_add = name, cfg, env_path_add
        self.t = None
        self.ids = itertools.count(1)
        self.tools: list[dict] = []
        self.info: dict = {}
        self.instructions = ""
        self.status, self.error = "off", ""
        self.log = ""                  # 실패했을 때 서버가 남긴 마지막 메시지
        self.lock = threading.Lock()
        self.closed = False            # Manager가 버린 클라이언트: 다시 켜지지 않게

    def start(self, timeout: float = 90):
        self.close()
        if self.closed:
            return self
        self.status, self.error, self.log = "connecting", "", ""
        if self.cfg.get("startTimeout"):
            timeout = float(self.cfg["startTimeout"])
        elif Path(str(self.cfg.get("command") or "")).stem.lower() in ("npx", "uvx", "docker", "bunx", "pnpm"):
            timeout = max(timeout, 300)        # 처음엔 패키지를 내려받느라 1~2분 걸릴 수 있음
        try:
            self.t = HttpTransport(self.cfg) if self.cfg.get("url") else StdioTransport(self.cfg, self.env_path_add)
            if self.closed:            # 연결하는 사이 삭제·중지됨
                raise McpError("중지됨")
            r = self.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {"roots": {"listChanged": False}},
                                            "clientInfo": CLIENT}, timeout)
            self.info = r.get("serverInfo") or {}
            self.instructions = (r.get("instructions") or "")[:2000]
            self.notify("notifications/initialized")
            tools, cursor = [], None
            for _ in range(20):
                r = self.request("tools/list", {"cursor": cursor} if cursor else {}, 60)
                tools += r.get("tools") or []
                cursor = r.get("nextCursor")
                if not cursor:
                    break
            self.tools = tools
            self.status = "on"
        except McpError as e:
            self.status, self.error = "error", str(e)
            self._fail()
        except Exception as e:  # noqa: BLE001
            self.status, self.error = "error", f"{type(e).__name__}: {e}"
            self._fail()
        return self

    def notify(self, method: str, params: dict | None = None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.t.send(msg)

    def request(self, method: str, params: dict, timeout: float = 120, should_stop=None) -> dict:
        if not self.t:
            raise McpError("연결되어 있지 않습니다.")
        with self.lock:
            rid = next(self.ids)
            self.t.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
            end = time.time() + timeout
            while True:
                if should_stop and should_stop():
                    try:
                        self.notify("notifications/cancelled", {"requestId": rid, "reason": "사용자가 멈춤"})
                    except McpError:
                        pass
                    raise McpError("사용자가 멈췄습니다.")
                left = end - time.time()
                if left <= 0:
                    raise McpError(f"MCP 서버가 {int(timeout)}초 동안 응답하지 않았습니다.{self.t.tail()}")
                try:
                    m = self.t.inbox.get(timeout=min(left, 0.5))
                except queue.Empty:
                    if not self.t.alive():
                        raise McpError("MCP 서버 프로세스가 종료되었습니다." + self.t.tail()) from None
                    continue
                if m is None:
                    raise McpError("MCP 서버 프로세스가 종료되었습니다." + self.t.tail())
                if "method" in m and "id" in m:      # 서버 → 클라이언트 요청
                    self._answer(m)
                    continue
                if m.get("id") != rid:
                    continue                          # 알림, 다른 응답
                if "error" in m:
                    err = m["error"] or {}
                    raise McpError(f"MCP 오류: {err.get('message') or err}")
                return m.get("result") or {}

    def _answer(self, m: dict):
        result = {"ping": {}, "roots/list": {"roots": []}}.get(m["method"])
        msg = {"jsonrpc": "2.0", "id": m["id"]}
        if result is None:
            msg["error"] = {"code": -32601, "message": "ADDi+에서 지원하지 않는 요청"}
        else:
            msg["result"] = result
        try:
            self.t.send(msg)
        except McpError:
            pass

    def call(self, tool: str, args: dict, timeout: float = 180, should_stop=None) -> tuple[bool, str]:
        if self.closed:
            raise McpError("이 MCP 서버는 중지되었습니다.")
        if self.status != "on" or not self.t or not self.t.alive():
            self.start()
            if self.status != "on":
                raise McpError(self.error)
        timeout = float(self.cfg.get("timeout") or timeout)
        r = self.request("tools/call", {"name": tool, "arguments": args or {}}, timeout, should_stop)
        return not r.get("isError"), content_text(r)

    def _fail(self):
        try:
            self.log = "\n".join(list(getattr(self.t, "stderr", []))[-15:])
        except Exception:  # noqa: BLE001
            self.log = ""
        self.close(keep_status=True)

    def close(self, keep_status: bool = False):
        if self.t:
            self.t.close()
        self.t = None
        if not keep_status:
            self.status = "off"


def content_text(r: dict) -> str:
    out = []
    for c in r.get("content") or []:
        t = c.get("type")
        if t == "text":
            out.append(c.get("text", ""))
        elif t == "image":
            out.append(f"[이미지 {c.get('mimeType', '')} {len(c.get('data', '')) * 3 // 4:,} bytes]")
        elif t == "resource":
            res = c.get("resource") or {}
            out.append(res.get("text") or f"[자료 {res.get('uri', '')}]")
        elif t == "resource_link":
            out.append(f"[링크 {c.get('name', '')} {c.get('uri', '')}]")
        else:
            out.append(json.dumps(c, ensure_ascii=False)[:2000])
    if not out and r.get("structuredContent") is not None:
        out.append(json.dumps(r["structuredContent"], ensure_ascii=False, indent=1))
    return "\n".join(out) or "(결과 없음)"


# ---------------------------------------------------------------- 여러 서버 관리
class Manager:
    """mcp.json(사용자) + 플러그인이 넣은 서버들을 관리한다."""

    def __init__(self, home: Path, env_path_add: str = ""):
        self.path = home / "mcp.json"
        self.env_path_add = env_path_add
        self.clients: dict[str, Client] = {}
        self.plugin_servers: dict[str, dict] = {}   # 이름 → 설정(+plugin)
        self.plugin_skill_dirs: list[tuple[str, str]] = []   # (폴더, 플러그인 이름)
        self.skills = SK.Skills(home)
        self.lock = threading.Lock()

    # 설정
    def user_servers(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d.get("mcpServers") or {}
        except (OSError, ValueError):
            return {}

    def _save_user(self, servers: dict):
        self.path.write_text(json.dumps({"mcpServers": servers}, ensure_ascii=False, indent=2), encoding="utf-8")

    def all_servers(self) -> dict:
        return {**self.plugin_servers, **self.user_servers()}

    def upsert(self, name: str, cfg: dict) -> str:
        name = safe_name(name)
        if name in self.plugin_servers:
            raise ValueError("플러그인이 넣은 서버는 플러그인에서 관리합니다.")
        if not (cfg.get("command") or cfg.get("url")):
            raise ValueError("command(실행 명령) 또는 url(주소)이 필요합니다.")
        servers = self.user_servers()
        old = servers.get(name, {})
        cfg = {k: v for k, v in cfg.items() if v not in (None, "", [], {})}
        cfg.setdefault("enabled", old.get("enabled", True))
        cfg.setdefault("autoApprove", old.get("autoApprove", False))
        servers[name] = cfg
        self._save_user(servers)
        self.stop(name)
        return name

    def import_json(self, text: str) -> list[str]:
        """Claude Desktop·VS Code JSON, 명령줄, claude mcp add, 주소 등 아무 형식이나."""
        return [self.upsert(n, c) for n, c in CAT.parse_any(text).items()]

    def remove(self, name: str):
        servers = self.user_servers()
        if name not in servers:
            raise ValueError("없는 서버입니다.")
        servers.pop(name)
        self._save_user(servers)
        self.stop(name)

    def set_flags(self, name: str, enabled=None, auto=None):
        if name in self.plugin_servers:
            cfg = self.plugin_servers[name]
        else:
            servers = self.user_servers()
            if name not in servers:
                raise ValueError("없는 서버입니다.")
            cfg = servers[name]
        if enabled is not None:
            cfg["enabled"] = bool(enabled)
        if auto is not None:
            cfg["autoApprove"] = bool(auto)
        if name not in self.plugin_servers:
            self._save_user(servers)
        if enabled is False:
            self.stop(name)

    def set_plugin_servers(self, servers: dict):
        for n in list(self.plugin_servers):
            if n not in servers:
                self.stop(n)
        self.plugin_servers = servers

    # 연결
    def client(self, name: str, start: bool = True) -> Client:
        with self.lock:
            c = self.clients.get(name)
            cfg = self.all_servers().get(name)
            if cfg is None:
                raise ValueError("없는 서버입니다.")
            if c is None or c.cfg != cfg:
                if c:
                    c.close()
                c = self.clients[name] = Client(name, cfg, self.env_path_add)
            go = start and c.status in ("off", "error") and cfg.get("enabled", True)
            if go:
                c.status = "connecting"
        if go:
            c.start()
        else:
            while start and c.status == "connecting":     # 다른 스레드가 연결 중이면 기다림
                time.sleep(0.2)
        return c

    def start_all(self):
        for name, cfg in self.all_servers().items():
            if cfg.get("enabled", True):
                threading.Thread(target=self.client, args=(name,), daemon=True).start()

    def stop(self, name: str):
        c = self.clients.pop(name, None)
        if c:
            c.closed = True
            c.close()

    def stop_all(self):
        for n in list(self.clients):
            self.stop(n)

    def status(self) -> list[dict]:
        out = []
        for name, cfg in self.all_servers().items():
            c = self.clients.get(name)
            out.append({"name": name, "config": {k: v for k, v in cfg.items() if k not in ("enabled", "autoApprove", "plugin")},
                        "enabled": cfg.get("enabled", True), "autoApprove": cfg.get("autoApprove", False),
                        "plugin": cfg.get("plugin", ""), "type": "http" if cfg.get("url") else "stdio",
                        "status": c.status if c else "off", "error": c.error if c else "",
                        "server": (c.info.get("name", "") + " " + c.info.get("version", "")).strip() if c else "",
                        "tools": [{"name": t["name"], "description": (t.get("description") or "")[:300]}
                                  for t in (c.tools if c else [])],
                        "skills": len([1 for d in self._skill_dirs(cfg) for _ in SK.scan(d)]),
                        "log": ("\n".join(list(c.t.stderr)[-15:]) if c.t and hasattr(c.t, "stderr") else c.log) if c else ""})
        return out

    # 스킬
    @staticmethod
    def _skill_dirs(cfg: dict) -> list[str]:
        v = cfg.get("skills") or []
        return [v] if isinstance(v, str) else [str(x) for x in v]

    def skill_list(self) -> list[dict]:
        extra = []
        for name, cfg in self.all_servers().items():
            if cfg.get("enabled", True):
                extra += [(d, name) for d in self._skill_dirs(cfg)]
        return self.skills.collect(extra + self.plugin_skill_dirs)

    # LLM 도구
    def tool_defs(self) -> tuple[list[dict], dict]:
        """(OpenAI tools 목록, LLM 도구 이름 → (서버, 원래 도구 이름, 자동 승인))"""
        defs, table = [], {}
        for name, cfg in self.all_servers().items():
            if not cfg.get("enabled", True):
                continue
            c = self.clients.get(name)
            if not c or c.status != "on":
                continue
            for t in c.tools:
                fn = f"mcp_{safe_name(name)}_{safe_name(t['name'])}"[:64]
                schema = t.get("inputSchema") or {"type": "object", "properties": {}}
                if schema.get("type") != "object":
                    schema = {"type": "object", "properties": {}}
                desc = (t.get("description") or t.get("title") or t["name"])[:1000]
                defs.append({"type": "function", "function": {"name": fn, "description": f"[{name}] {desc}",
                                                              "parameters": schema}})
                table[fn] = (name, t["name"], bool(cfg.get("autoApprove")))
        if self.skill_list():
            defs.append(SK.READ_SKILL)
            table["read_skill"] = (SKILL_SERVER, "read_skill", True)   # 읽기만 하므로 묻지 않음
        return defs, table

    def mcp_tool_count(self) -> int:
        return sum(1 for v in self.tool_defs()[1].values() if v[0] != SKILL_SERVER)

    def instructions(self) -> str:
        parts = []
        for name, c in self.clients.items():
            if c.status == "on" and c.instructions:
                parts.append(f"[{name}] {c.instructions}")
        sk = SK.prompt_list(self.skill_list())
        if sk:
            parts.append(sk)
        return "\n".join(parts)

    def call(self, fn: str, args: dict, should_stop=None) -> tuple[bool, str]:
        _, table = self.tool_defs()
        if fn not in table:
            raise McpError(f"없는 MCP 도구입니다: {fn}")
        server, tool, _ = table[fn]
        if server == SKILL_SERVER:
            return True, SK.read(self.skill_list(), str(args.get("name", "")), str(args.get("file") or ""))
        return self.client(server).call(tool, args, should_stop=should_stop)


# ---------------------------------------------------------------- MATLAB·Simulink Agentic Toolkit 찾기
def _ver_key(p: Path):
    m = re.search(r"R(\d{4})([ab])", p.name)
    return (int(m.group(1)), m.group(2)) if m else (0, "")


def detect_matlab(appdata: str | None = None, program_dirs: list[str] | None = None) -> dict:
    """MathWorks 설치 프로그램(agentic-toolkit-installer)이 깔아 둔 MATLAB MCP Server와
    Simulink/MATLAB Agentic Toolkit, 설치된 MATLAB 버전을 찾는다."""
    appdata = appdata if appdata is not None else os.environ.get("APPDATA", "")
    if program_dirs is None:
        program_dirs = ([os.environ.get("ProgramFiles", r"C:\Program Files")] if IS_WIN
                        else ["/usr/local", "/opt", "/Applications"])
    out = {"server": "", "storage": "", "tools": {}, "skills": [], "matlab_roots": [], "found": False}
    roots = []
    if appdata:
        roots = sorted((Path(appdata) / "MathWorks" / "Agentic Toolkits").glob("v*"), reverse=True)
    for st in roots:
        exe = st / "bin" / ("matlab-mcp-server.exe" if IS_WIN else "matlab-mcp-server")
        if exe.is_file():
            out["server"], out["storage"] = str(exe), str(st)
            for kit in ("simulink-agentic-toolkit", "matlab-agentic-toolkit"):
                tj = st / "toolkits" / kit / "tools" / "tools.json"
                if tj.is_file():
                    out["tools"][kit] = str(tj)
                sc = st / "toolkits" / kit / "skills-catalog"
                if sc.is_dir():
                    out["skills"].append(str(sc))
            break
    if not out["server"]:      # 설치 프로그램 없이 바이너리만 받은 경우
        for cand in ("matlab-mcp-server", "matlab-mcp-server-windows-x64"):
            w = shutil.which(cand)
            if w:
                out["server"] = w
                break
        else:
            dl = Path.home() / "Downloads"
            for cand in ("matlab-mcp-server-windows-x64.exe", "matlab-mcp-server.exe"):
                if (dl / cand).is_file():
                    out["server"] = str(dl / cand)
                    break
    seen = set()
    for base in program_dirs:
        for d in sorted((Path(base) / "MATLAB").glob("R20*"), key=_ver_key, reverse=True):
            if (d / "bin").is_dir() and str(d) not in seen:
                seen.add(str(d))
                out["matlab_roots"].append(str(d))
    w = shutil.which("matlab")
    if w:
        r = str(Path(w).resolve().parent.parent)
        if r not in seen:
            out["matlab_roots"].append(r)
    out["found"] = bool(out["server"])
    return out


def matlab_config(info: dict, matlab_root: str = "", work_folder: str = "", display: str = "desktop",
                  kits: list[str] | None = None, session: str = "auto") -> dict:
    """detect_matlab 결과로 mcpServers 설정 하나를 만든다(MathWorks 수동 설정 안내와 같은 인자)."""
    if not info.get("server"):
        raise ValueError("MATLAB MCP Server를 찾지 못했습니다. MathWorks 설치 프로그램으로 먼저 설치하세요.")
    kits = list(info.get("tools", {})) if kits is None else kits
    args = [f"--extension-file={info['tools'][k]}" for k in kits if k in info.get("tools", {})]
    if session == "existing":                      # 이미 열린 MATLAB(shareMATLABSession)에 붙기
        args.append("--matlab-session-mode=existing")
    else:
        if matlab_root:
            args.append(f"--matlab-root={matlab_root}")
        if work_folder:
            args.append(f"--initial-working-folder={work_folder}")
        if display in ("desktop", "nodesktop"):
            args.append(f"--matlab-display-mode={display}")
    skills = [d for d in info.get("skills", []) if any(k in d for k in kits)]
    return {"command": info["server"], "args": args, "skills": skills, "timeout": 900}
