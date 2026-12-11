"""MCP 연결을 쉽게: 추천 서버 목록, 아무 형식 붙여넣기 해석, 필요한 프로그램(Node.js·uv) 확인·설치."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

IS_WIN = os.name == "nt"

# 필드 type: folder(폴더 고르기) · file · text · secret(비밀번호처럼 가림) · select
# 템플릿의 ${키}는 입력값으로 바뀌고, 값이 비어 있는 인자·환경 변수는 빠진다.
CATALOG = [
    {"id": "filesystem", "name": "파일 탐색", "icon": "📂", "needs": "node",
     "desc": "고른 폴더의 파일을 읽고, 찾고, 쓰기. 문서 폴더 정리·요약에 좋습니다.",
     "fields": [{"key": "folder", "label": "AI가 볼 수 있는 폴더", "type": "folder", "required": True}],
     "server": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "${folder}"]}},
    {"id": "fetch", "name": "웹 페이지 읽기", "icon": "🌐", "needs": "uv",
     "desc": "주소(URL)의 웹 페이지를 가져와 마크다운으로 읽습니다.",
     "fields": [],
     "server": {"command": "uvx", "args": ["mcp-server-fetch"]}},
    {"id": "git", "name": "Git 저장소", "icon": "🌿", "needs": "uv",
     "desc": "저장소의 변경 내역·차이(diff)·로그를 보고 커밋합니다.",
     "fields": [{"key": "repo", "label": "Git 저장소 폴더", "type": "folder", "required": True}],
     "server": {"command": "uvx", "args": ["mcp-server-git", "--repository", "${repo}"]}},
    {"id": "sqlite", "name": "SQLite DB", "icon": "🗄", "needs": "uv",
     "desc": "SQLite 데이터베이스 파일을 조회·분석합니다(없으면 새로 만듦).",
     "fields": [{"key": "db", "label": "DB 파일 경로", "type": "text", "required": True,
                 "placeholder": "C:\\data\\sample.db"}],
     "server": {"command": "uvx", "args": ["mcp-server-sqlite", "--db-path", "${db}"]}},
    {"id": "memory", "name": "기억(지식 그래프)", "icon": "🧠", "needs": "node",
     "desc": "대화에서 알려 준 사람·프로젝트·사실을 기억해 두고 다음에 꺼내 씁니다.",
     "fields": [{"key": "file", "label": "기억 저장 파일 (선택)", "type": "text",
                 "placeholder": "비워 두면 기본 위치"}],
     "server": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-memory"],
                "env": {"MEMORY_FILE_PATH": "${file}"}}},
    {"id": "time", "name": "시간·시간대", "icon": "🕒", "needs": "uv",
     "desc": "현재 시각과 시간대 변환(서울↔뉴욕 등).",
     "fields": [],
     "server": {"command": "uvx", "args": ["mcp-server-time", "--local-timezone=Asia/Seoul"]}},
    {"id": "thinking", "name": "단계별 생각", "icon": "🪜", "needs": "node",
     "desc": "복잡한 문제를 단계로 나눠 차근차근 생각하게 합니다.",
     "fields": [],
     "server": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-sequential-thinking"]}},
    {"id": "browser", "name": "웹 브라우저 조작", "icon": "🖱", "needs": "node",
     "desc": "Playwright로 브라우저를 열어 클릭·입력·스크린샷(PC에 Chrome/Edge 필요).",
     "fields": [],
     "server": {"command": "npx", "args": ["-y", "@playwright/mcp@latest"]}},
    {"id": "atlassian", "name": "Jira·Confluence", "icon": "🧾", "needs": "uv",
     "desc": "사내 Jira 이슈·Confluence 문서 검색과 작성. 개인 액세스 토큰(PAT)이 필요합니다.",
     "fields": [{"key": "jira_url", "label": "Jira 주소", "type": "text", "placeholder": "https://jira.회사.com"},
                {"key": "jira_token", "label": "Jira 개인 액세스 토큰", "type": "secret"},
                {"key": "conf_url", "label": "Confluence 주소", "type": "text", "placeholder": "https://wiki.회사.com"},
                {"key": "conf_token", "label": "Confluence 개인 액세스 토큰", "type": "secret"}],
     "server": {"command": "uvx", "args": ["mcp-atlassian"],
                "env": {"JIRA_URL": "${jira_url}", "JIRA_PERSONAL_TOKEN": "${jira_token}",
                        "CONFLUENCE_URL": "${conf_url}", "CONFLUENCE_PERSONAL_TOKEN": "${conf_token}"}}},
    {"id": "notion", "name": "Notion", "icon": "📝", "needs": "node",
     "desc": "Notion 페이지·데이터베이스 검색과 작성. Notion 통합 토큰이 필요합니다.",
     "fields": [{"key": "token", "label": "Notion 통합 토큰 (ntn_…)", "type": "secret", "required": True}],
     "server": {"command": "npx", "args": ["-y", "@notionhq/notion-mcp-server"], "env": {"NOTION_TOKEN": "${token}"}}},
]
BY_ID = {c["id"]: c for c in CATALOG}


def _fill(v: str, values: dict) -> str:
    return re.sub(r"\$\{(\w+)\}", lambda m: str(values.get(m.group(1), "") or "").strip(), v)


def build(cid: str, values: dict) -> tuple[str, dict]:
    """추천 항목 + 입력값 → (서버 이름, 설정)."""
    c = BY_ID.get(cid)
    if not c:
        raise ValueError("없는 추천 항목입니다.")
    for f in c["fields"]:
        if f.get("required") and not str(values.get(f["key"]) or "").strip():
            raise ValueError(f"'{f['label']}'을(를) 입력하세요.")
    t = c["server"]
    args = []
    for a in t.get("args", []):
        if "${" in a and not _fill(a, values) and not re.sub(r"\$\{\w+\}", "", a):
            continue                     # 값이 빈 자리표시 인자는 뺀다
        args.append(_fill(a, values))
    env = {k: _fill(v, values) for k, v in (t.get("env") or {}).items() if _fill(v, values)}
    if cid == "atlassian" and not env:
        raise ValueError("Jira나 Confluence 중 하나는 주소와 토큰을 넣으세요.")
    cfg = {"command": t["command"], "args": args}
    if env:
        cfg["env"] = env
    return cid, cfg


# ---------------------------------------------------------------- 붙여넣기 해석
def _name_from(cmd: str, args: list[str]) -> str:
    for a in args:
        if a.startswith("-"):
            continue
        n = a.split("/")[-1].split("@")[0] if a.startswith("@") else a.split("@")[0]
        n = re.sub(r"^(mcp-server-|server-|mcp-)|(-mcp-server|-mcp)$", "", Path(n).stem if "\\" in n or "/" in n[1:] else n)
        if n and not re.match(r"^[A-Za-z]:", a):
            return n
    return Path(cmd).stem or "server"


def _split(line: str) -> list[str]:
    try:
        if "\\" in line:                # 윈도우 경로: 역슬래시를 지키고 따옴표만 벗긴다
            return [p[1:-1] if len(p) > 1 and p[0] == p[-1] and p[0] in "\"'" else p
                    for p in shlex.split(line, posix=False)]
        return shlex.split(line, posix=True)
    except ValueError:
        return line.split()


def parse_any(text: str) -> dict[str, dict]:
    """여러 형식을 {"이름": 설정}으로 바꾼다.
    - Claude Desktop: {"mcpServers": {...}}      - VS Code: {"servers": {...}} 또는 {"mcp": {"servers": {...}}}
    - 서버 하나: {"command": ...} / {"url": ...}  - 이름 붙은 하나: {"이름": {"command": ...}}
    - 명령줄: npx -y @pkg/server 폴더            - Claude Code: claude mcp add [--transport http] 이름 [-e K=V] -- 명령 …
    - 주소만: https://…/mcp
    """
    text = (text or "").strip().strip("`").strip()
    if not text:
        raise ValueError("붙여 넣은 내용이 없습니다.")
    if text[:1] in "{[" or re.match(r'^"[^"]+"\s*:\s*\{', text):
        try:
            d = json.loads(text)
        except json.JSONDecodeError:
            try:                                          # 앞뒤가 잘린 "이름": {...} 조각
                d = json.loads("{" + text.strip().rstrip(",") + "}")
            except json.JSONDecodeError as e:
                raise ValueError(f"JSON 형식이 아닙니다: {e}") from e
        if isinstance(d, dict) and isinstance(d.get("mcp"), dict):
            d = d["mcp"]
        servers = d.get("mcpServers") or d.get("servers") or d.get("context_servers") if isinstance(d, dict) else None
        if servers is None and isinstance(d, dict):
            if d.get("command") or d.get("url") or d.get("serverUrl"):
                servers = {_name_from(d.get("command", ""), d.get("args") or []) if d.get("command")
                           else re.sub(r"[^A-Za-z0-9]+", "-", re.sub(r"https?://", "", d.get("url") or d.get("serverUrl")).split("/")[0]): d}
            elif d and all(isinstance(v, dict) for v in d.values()):
                servers = d
        if not servers:
            raise ValueError('MCP 서버 설정을 찾지 못했습니다("mcpServers" 등).')
        out = {}
        for n, c in servers.items():
            c = dict(c)
            if c.get("serverUrl") and not c.get("url"):
                c["url"] = c.pop("serverUrl")
            if isinstance(c.get("command"), dict):          # Zed 형식 {"command": {"path", "args"}}
                cc = c.pop("command")
                c["command"], c["args"] = cc.get("path", ""), cc.get("args", [])
            c.pop("type", None)
            out[n] = c
        return out
    # 한 줄(여러 줄이면 첫 줄)
    line = " ".join(text.replace("\\\n", " ").split("\n")[0].split())
    if re.match(r"https?://", line):
        host = re.sub(r"https?://", "", line).split("/")[0].split(":")[0]
        return {re.sub(r"[^A-Za-z0-9]+", "-", host).strip("-") or "server": {"url": line}}
    parts = _split(line)
    if parts[:3] == ["claude", "mcp", "add"] or parts[:3] == ["claude", "mcp", "add-json"]:
        if parts[2] == "add-json":
            return parse_any(json.dumps({parts[3]: json.loads(line.split(parts[3], 1)[1].strip().strip("'"))}))
        rest, env, transport, headers, name = parts[3:], {}, "stdio", {}, ""
        cmd = []
        if "--" in rest:
            i = rest.index("--")
            rest, cmd = rest[:i], rest[i + 1:]
        it = iter(rest)
        pos = []
        for a in it:
            if a in ("-e", "--env"):
                k, _, v = next(it, "").partition("=")
                env[k] = v
            elif a in ("-t", "--transport"):
                transport = next(it, "stdio")
            elif a.startswith("--transport="):
                transport = a.split("=", 1)[1]
            elif a in ("-H", "--header"):
                k, _, v = next(it, "").partition(":")
                headers[k.strip()] = v.strip()
            elif a in ("-s", "--scope"):
                next(it, None)
            else:
                pos.append(a)
        name = pos[0] if pos else ""
        if transport in ("http", "sse") and len(pos) > 1:
            c = {"url": pos[1]}
            if headers:
                c["headers"] = headers
            return {name or "server": c}
        if not cmd:
            cmd = pos[1:]
        if not cmd:
            raise ValueError("claude mcp add 명령에서 실행할 명령을 찾지 못했습니다.")
        c = {"command": cmd[0], "args": cmd[1:]}
        if env:
            c["env"] = env
        return {name or _name_from(cmd[0], cmd[1:]): c}
    env = {}
    while parts and re.match(r"^[A-Z_][A-Z0-9_]*=", parts[0]):    # KEY=값 npx …
        k, _, v = parts.pop(0).partition("=")
        env[k] = v
    if not parts:
        raise ValueError("실행할 명령이 없습니다.")
    c = {"command": parts[0], "args": parts[1:]}
    if env:
        c["env"] = env
    return {_name_from(parts[0], parts[1:]): c}


# ---------------------------------------------------------------- 필요한 프로그램
def extra_paths() -> list[str]:
    """설치 직후에도 찾을 수 있게: 흔한 설치 위치 + (윈도우) 레지스트리의 최신 PATH."""
    home = Path.home()
    cands = [home / ".local" / "bin", home / ".cargo" / "bin"]
    if IS_WIN:
        cands += [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs",
                  Path(os.environ.get("APPDATA", "")) / "npm",
                  Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "nodejs"]
        try:
            import winreg
            for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                              (winreg.HKEY_CURRENT_USER, "Environment")):
                try:
                    with winreg.OpenKey(root, key) as k:
                        v = winreg.QueryValueEx(k, "Path")[0]
                        cands += [Path(os.path.expandvars(p)) for p in v.split(";") if p.strip()]
                except OSError:
                    pass
        except ImportError:
            pass
    else:
        cands += [Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
    cur = set(os.environ.get("PATH", "").split(os.pathsep))
    return [str(p) for p in cands if str(p) not in cur and p.is_dir()]


def refresh_path():
    add = extra_paths()
    if add:
        os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + os.pathsep.join(add)


def _version(cmd: str) -> str:
    exe = shutil.which(cmd)
    if not exe:
        return ""
    try:
        r = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=15,
                           creationflags=0x08000000 if IS_WIN else 0)
        return (r.stdout or r.stderr).strip().splitlines()[0][:60] if (r.stdout or r.stderr).strip() else "?"
    except (OSError, subprocess.TimeoutExpired):
        return "?"


def prereqs() -> dict:
    refresh_path()
    return {"node": _version("node"), "npx": bool(shutil.which("npx")), "uv": _version("uv"),
            "uvx": bool(shutil.which("uvx")), "winget": bool(IS_WIN and shutil.which("winget")), "windows": IS_WIN}


INSTALL = {
    "node": {"winget": ["winget", "install", "-e", "--id", "OpenJS.NodeJS.LTS", "--silent",
                        "--accept-package-agreements", "--accept-source-agreements"],
             "page": "https://nodejs.org/ko/download"},
    "uv": {"winget": ["winget", "install", "-e", "--id", "astral-sh.uv", "--silent",
                      "--accept-package-agreements", "--accept-source-agreements"],
           "page": "https://docs.astral.sh/uv/getting-started/installation/"},
}


def install(tool: str) -> dict:
    """Node.js·uv를 winget으로 설치(윈도우). 사용자가 버튼을 눌렀을 때만 부른다."""
    spec = INSTALL.get(tool)
    if not spec:
        raise ValueError("설치할 수 없는 프로그램입니다.")
    if not (IS_WIN and shutil.which("winget")):
        return {"ok": False, "page": spec["page"],
                "output": "이 PC에서는 자동 설치를 할 수 없습니다(winget 없음). 안내 페이지에서 설치한 뒤 ADDi+를 다시 시작하세요."}
    try:
        r = subprocess.run(spec["winget"], capture_output=True, text=True, timeout=900, encoding="utf-8", errors="replace",
                           creationflags=0x08000000)
        out, code = (r.stdout + "\n" + r.stderr).strip(), r.returncode
    except subprocess.TimeoutExpired:
        return {"ok": False, "page": spec["page"], "output": "설치가 15분 안에 끝나지 않았습니다."}
    refresh_path()
    ok = bool(shutil.which("npx" if tool == "node" else "uvx"))
    return {"ok": ok, "code": code, "page": spec["page"], "output": out[-3000:], "prereqs": prereqs()}
