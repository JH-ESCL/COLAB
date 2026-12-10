"""ADDi+ 코딩 도우미: 작업 폴더 안에서 파일을 읽고·찾고·고치고, 명령을 실행하는 에이전트.

- 모든 경로는 작업 폴더 밖으로 나갈 수 없다.
- 파일 수정·명령 실행은 권한 모드에 따라 사용자 승인을 받는다.
- 고치기 전 원본을 보관해 두어 질문(턴) 단위로 되돌릴 수 있다.
- 서버가 도구 호출(function calling)을 지원하지 않으면 <tool_call> 글 형식으로 바꿔 동작한다.
"""
from __future__ import annotations

import difflib
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import llm

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "env", ".idea", ".vs", ".vscode", "dist", "build",
             "bin", "obj", ".mypy_cache", ".pytest_cache", ".next", "target", ".gradle"}
MAX_STEPS = 40
MAX_RESULT = 12_000
IS_WIN = os.name == "nt"

# ---------------------------------------------------------------- 도구 정의
def _fn(name, desc, props, required=()):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "properties": props, "required": list(required)}}}


TOOLS = [
    _fn("list_dir", "폴더 안의 파일·하위 폴더 목록(트리)을 본다.",
        {"path": {"type": "string", "description": "작업 폴더 기준 상대 경로. 기본 '.'"},
         "depth": {"type": "integer", "description": "몇 단계까지 볼지 (1~4, 기본 2)"}}),
    _fn("glob", "파일 이름 패턴으로 파일을 찾는다. 예: **/*.py, src/**/*.ts",
        {"pattern": {"type": "string"}}, ["pattern"]),
    _fn("grep", "파일 내용에서 정규식을 찾는다. 결과: 파일:줄번호: 내용",
        {"pattern": {"type": "string", "description": "정규식"},
         "path": {"type": "string", "description": "찾을 폴더/파일 (기본 '.')"},
         "include": {"type": "string", "description": "파일 이름 패턴 (예: *.py)"},
         "ignore_case": {"type": "boolean"}}, ["pattern"]),
    _fn("read_file", "파일 내용을 줄 번호와 함께 읽는다. 긴 파일은 offset/limit로 나눠 읽는다.",
        {"path": {"type": "string"}, "offset": {"type": "integer", "description": "시작 줄(1부터)"},
         "limit": {"type": "integer", "description": "읽을 줄 수 (기본 400)"}}, ["path"]),
    _fn("edit_file", "파일의 일부를 바꾼다. old_string은 파일에 정확히(공백·들여쓰기 포함) 한 번만 있어야 한다. "
        "고치기 전에 반드시 read_file로 확인한다.",
        {"path": {"type": "string"}, "old_string": {"type": "string"}, "new_string": {"type": "string"},
         "replace_all": {"type": "boolean", "description": "모든 곳을 바꿀지"}}, ["path", "old_string", "new_string"]),
    _fn("write_file", "새 파일을 만들거나 파일 전체를 새 내용으로 쓴다.",
        {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"]),
    _fn("run_command", "작업 폴더에서 셸 명령을 실행하고 출력을 받는다 (Windows: PowerShell). "
        "빌드·테스트·git·python 실행에 쓴다. 끝나지 않는 서버 실행은 피한다.",
        {"command": {"type": "string"}, "timeout": {"type": "integer", "description": "초 (기본 120, 최대 600)"}},
        ["command"]),
    _fn("add_app", "작업 폴더의 HTML 파일(CSS·JS 포함 한 파일)을 ADDi+ 왼쪽 탭에 앱으로 추가한다. 같은 파일을 다시 추가하면 "
        "그 앱이 새 내용으로 바뀐다. 사용자가 '앱/기능/도구를 만들어 달라'고 하면 HTML을 만든 뒤 이 도구로 추가한다.",
        {"path": {"type": "string", "description": "HTML 파일 경로 (예: app.html)"},
         "name": {"type": "string", "description": "탭에 보일 이름 (12자 이내)"},
         "icon": {"type": "string", "description": "이모지 하나"}}, ["path"]),
]
TOOL_NAMES = {t["function"]["name"] for t in TOOLS}
EDIT_TOOLS = {"edit_file", "write_file"}
ICON = {"list_dir": "📁", "glob": "🔎", "grep": "🔎", "read_file": "📄", "edit_file": "✏️", "write_file": "📝",
        "run_command": "▶", "add_app": "🧩"}


class ToolError(ValueError):
    pass


# ---------------------------------------------------------------- 파이썬 환경
def python_env(home: Path) -> dict:
    """명령 실행에 쓸 파이썬. PC에 없으면 ADDi+ 안의 파이썬을 python·pip 명령으로 쓸 수 있게 한다.
    pip으로 설치한 외부 라이브러리는 <home>/pylibs에 모이고, 어느 파이썬이든 거기서 불러온다."""
    lib = home / "pylibs"
    lib.mkdir(exist_ok=True)
    info = {"system": "", "bundled": False, "path_add": "", "exe": "", "pythonpath": str(lib)}
    for name in ("python", "python3", "py"):
        p = shutil.which(name)
        if not p or "WindowsApps" in p:  # 윈도우 스토어 안내용 가짜 python 제외
            continue
        try:
            r = subprocess.run([p, "--version"], capture_output=True, text=True, timeout=8,
                               creationflags=_NO_WINDOW)
            if r.returncode == 0:
                info.update(system=f"{(r.stdout or r.stderr).strip()} ({p})", exe=p)
                return info
        except (OSError, subprocess.SubprocessError):
            continue
    shim = home / "bin"
    shim.mkdir(exist_ok=True)
    exe = sys.executable
    frozen = getattr(sys, "frozen", False)
    main_py = Path(__file__).resolve().parent / "main.py"
    launch = f'"{exe}" --run-python' if frozen else f'"{exe}" "{main_py}" --run-python'
    if IS_WIN:
        (shim / "python.cmd").write_text(f"@echo off\r\n{launch} %*\r\n", encoding="utf-8")
        (shim / "pip.cmd").write_text(f"@echo off\r\n{launch} -m pip %*\r\n", encoding="utf-8")
    else:
        for n, extra in (("python", ""), ("pip", " -m pip")):
            sh = shim / n
            sh.write_text(f"#!/bin/sh\nexec {launch}{extra} \"$@\"\n", encoding="utf-8")
            sh.chmod(0o755)
    info.update(bundled=True, path_add=str(shim),
                system=f"PC에 Python 없음 → ADDi+ 내장 Python {sys.version.split()[0]} 사용 "
                       f"(pip install 가능 · 설정 → Python 라이브러리)")
    return info


_NO_WINDOW = 0x08000000 if IS_WIN else 0


# ---------------------------------------------------------------- 파일 도구
def read_text(p: Path) -> tuple[str, str]:
    raw = p.read_bytes()
    if b"\x00" in raw[:4096]:
        raise ToolError(f"{p.name}: 바이너리 파일이라 글자로 읽을 수 없습니다.")
    for enc in ("utf-8-sig", "cp949"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace"), "utf-8"


class Workspace:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            raise ToolError(f"작업 폴더가 없습니다: {root}")

    def path(self, rel: str | None) -> Path:
        rel = (rel or ".").strip().strip('"')
        p = Path(rel)
        p = (p if p.is_absolute() else self.root / p).resolve()
        if p != self.root and self.root not in p.parents:
            raise ToolError(f"작업 폴더 밖의 경로는 쓸 수 없습니다: {rel}")
        return p

    def rel(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix() or "."

    def _walk(self, base: Path):
        for dirpath, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith(".") or d == ".github")
            for f in sorted(files):
                yield Path(dirpath) / f

    # 도구들
    def list_dir(self, path=".", depth=2):
        base = self.path(path)
        if not base.is_dir():
            raise ToolError(f"폴더가 아닙니다: {path}")
        depth = max(1, min(int(depth or 2), 4))
        lines, count = [f"{self.rel(base)}/"], 0

        def walk(d: Path, level: int, prefix: str):
            nonlocal count
            try:
                items = sorted(d.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
            except OSError:
                return
            for it in items:
                if count >= 400:
                    return
                if it.is_dir() and (it.name in SKIP_DIRS):
                    lines.append(f"{prefix}{it.name}/ (생략)")
                    continue
                count += 1
                if it.is_dir():
                    lines.append(f"{prefix}{it.name}/")
                    if level < depth:
                        walk(it, level + 1, prefix + "  ")
                else:
                    try:
                        size = it.stat().st_size
                    except OSError:
                        size = 0
                    lines.append(f"{prefix}{it.name}  ({_size(size)})")
        walk(base, 1, "  ")
        if count >= 400:
            lines.append("… (400개까지만 표시)")
        return "\n".join(lines)

    def glob(self, pattern):
        pat = pattern.strip().lstrip("./")
        out = []
        for p in self._walk(self.root):
            r = self.rel(p)
            if fnmatch.fnmatch(r, pat) or (pat.startswith("**/") and fnmatch.fnmatch(r, pat[3:])) \
                    or ("/" not in pat and fnmatch.fnmatch(p.name, pat)):
                out.append(r)
                if len(out) >= 300:
                    break
        return "\n".join(out) if out else "일치하는 파일 없음"

    def grep(self, pattern, path=".", include=None, ignore_case=False):
        try:
            rx = re.compile(pattern, re.I if ignore_case else 0)
        except re.error as e:
            raise ToolError(f"정규식 오류: {e}") from e
        base = self.path(path)
        files = [base] if base.is_file() else self._walk(base)
        out = []
        for p in files:
            if include and not fnmatch.fnmatch(p.name, include):
                continue
            try:
                if p.stat().st_size > 2_000_000:
                    continue
                text, _ = read_text(p)
            except (OSError, ToolError):
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    out.append(f"{self.rel(p)}:{i}: {line.strip()[:200]}")
                    if len(out) >= 200:
                        return "\n".join(out) + "\n… (200개까지만 표시)"
        return "\n".join(out) if out else "찾지 못함"

    def read_file(self, path, offset=1, limit=400):
        p = self.path(path)
        if not p.is_file():
            raise ToolError(f"파일이 없습니다: {path}")
        ext = p.suffix.lower()
        if ext in {".pdf", ".docx", ".pptx", ".xlsx", ".hwp", ".hwpx"}:
            import loaders
            res = loaders.load(p)
            if res.status != loaders.OK:
                raise ToolError(f"{path}: 읽을 수 없음 ({res.reason or res.status})")
            text = "\n".join(f"[{loc}] {t}" for loc, t in res.segments)
        else:
            text, _ = read_text(p)
        lines = text.splitlines()
        offset = max(1, int(offset or 1))
        limit = max(1, min(int(limit or 400), 2000))
        chunk = lines[offset - 1: offset - 1 + limit]
        body = "\n".join(f"{i:>5}│{ln[:2000]}" for i, ln in enumerate(chunk, offset))
        more = len(lines) - (offset - 1 + len(chunk))
        tail = f"\n… 뒤에 {more}줄 더 있음 (offset={offset + len(chunk)})" if more > 0 else ""
        return f"{self.rel(p)} ({len(lines)}줄)\n{body}{tail}"

    def plan_edit(self, path, old_string, new_string, replace_all=False) -> tuple[Path, str, str, str]:
        """(경로, 새 내용, 원래 내용, 인코딩). 실제로 쓰지는 않는다."""
        p = self.path(path)
        if not p.is_file():
            raise ToolError(f"파일이 없습니다: {path} (새 파일은 write_file 사용)")
        raw = p.read_bytes()
        text, enc = read_text(p)
        crlf = b"\r\n" in raw
        norm = text.replace("\r\n", "\n")
        old, new = old_string.replace("\r\n", "\n"), new_string.replace("\r\n", "\n")
        if not old:
            raise ToolError("old_string이 비어 있습니다.")
        n = norm.count(old)
        if n == 0:
            hint = _closest(norm, old)
            raise ToolError("old_string을 파일에서 찾지 못했습니다. read_file로 정확한 내용을 다시 확인하세요."
                            + (f"\n가장 비슷한 부분:\n{hint}" if hint else ""))
        if n > 1 and not replace_all:
            raise ToolError(f"old_string이 {n}곳에 있습니다. 앞뒤 줄을 더 넣어 한 곳만 가리키거나 replace_all을 쓰세요.")
        out = norm.replace(old, new) if replace_all else norm.replace(old, new, 1)
        if crlf:
            out = out.replace("\n", "\r\n")
        return p, out, text, enc

    def plan_write(self, path, content) -> tuple[Path, str, str | None, str]:
        p = self.path(path)
        if p.is_dir():
            raise ToolError(f"폴더입니다: {path}")
        old, enc = (None, "utf-8")
        if p.is_file():
            try:
                old, enc = read_text(p)
            except ToolError:
                old = None
            if enc == "utf-8-sig":
                enc = "utf-8-sig"
        return p, content, old, enc


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f}{unit}"
        n /= 1024
    return f"{n:.1f}TB"


def _closest(text: str, old: str) -> str:
    first = old.strip().splitlines()[0].strip() if old.strip() else ""
    if len(first) < 4:
        return ""
    lines = text.splitlines()
    best = difflib.get_close_matches(first, [ln.strip() for ln in lines], n=1, cutoff=0.6)
    if not best:
        return ""
    i = [ln.strip() for ln in lines].index(best[0])
    return "\n".join(f"{j + 1:>5}│{lines[j]}" for j in range(max(0, i - 2), min(len(lines), i + 3)))


def make_diff(rel: str, old: str | None, new: str) -> str:
    a = (old or "").replace("\r\n", "\n").splitlines(keepends=True)
    b = new.replace("\r\n", "\n").splitlines(keepends=True)
    d = list(difflib.unified_diff(a, b, f"a/{rel}" if old is not None else "/dev/null", f"b/{rel}", n=3))
    if len(d) > 600:
        d = d[:600] + [f"… (변경이 길어 {len(d) - 600}줄 생략)\n"]
    return "".join(x if x.endswith("\n") else x + "\n" for x in d)


VIEWABLE = {".html", ".htm", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".md", ".csv", ".tsv", ".pdf"}


def snapshot(root: Path, limit: int = 8000) -> dict[str, float]:
    """작업 폴더 파일들의 수정 시각 (명령 실행 전후 비교용)."""
    out = {}
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for f in files:
            p = Path(dirpath) / f
            try:
                out[p.relative_to(root).as_posix()] = p.stat().st_mtime
            except OSError:
                continue
            if len(out) >= limit:
                return out
    return out


def changed_files(before: dict, after: dict) -> list[str]:
    ch = [k for k, t in after.items() if before.get(k) != t]
    order = {".html": 0, ".htm": 0, ".svg": 1, ".png": 1, ".jpg": 1, ".jpeg": 1, ".gif": 1, ".webp": 1, ".pdf": 2}
    ch.sort(key=lambda k: (order.get(Path(k).suffix.lower(), 3 if Path(k).suffix.lower() in VIEWABLE else 4), k))
    return ch[:30]


def run_shell(command: str, cwd: Path, timeout: int, env_add, should_stop) -> tuple[int, str]:
    """env_add: PATH 앞에 붙일 폴더(문자열) 또는 python_env()가 준 dict(path_add·pythonpath)."""
    env = dict(os.environ)
    if isinstance(env_add, dict):
        if env_add.get("pythonpath"):    # 설치한 외부 라이브러리(pylibs)를 PC 파이썬에서도 쓰게
            env["PYTHONPATH"] = env_add["pythonpath"] + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env_add = env_add.get("path_add", "")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env.setdefault("MPLBACKEND", "Agg")   # plt.show()가 창을 띄워 멈추지 않도록(그림은 파일로 저장)
    if env_add:
        env["PATH"] = env_add + os.pathsep + env.get("PATH", "")
    if IS_WIN:
        ps = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
        args = [ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $OutputEncoding=[Text.Encoding]::UTF8; " + command]
    else:
        args = ["/bin/bash", "-lc", command]
    proc = subprocess.Popen(args, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            env=env, creationflags=_NO_WINDOW)
    buf: list[bytes] = []
    t = threading.Thread(target=lambda: buf.extend(iter(lambda: proc.stdout.read(4096), b"")), daemon=True)
    t.start()
    t0, reason = time.time(), ""
    while proc.poll() is None:
        if should_stop():
            reason = "\n[사용자가 멈춤]"
        elif time.time() - t0 > timeout:
            reason = f"\n[{timeout}초가 지나 중단됨]"
        if reason:
            _kill(proc)
            break
        time.sleep(0.15)
    t.join(3)
    try:
        proc.wait(5)
        proc.stdout.close()
    except (OSError, subprocess.SubprocessError):
        pass
    raw = b"".join(buf)
    try:
        out = raw.decode("utf-8")
    except UnicodeDecodeError:
        out = raw.decode("cp949", "replace")
    return (proc.returncode if proc.returncode is not None else -1), out + reason


def _kill(proc):
    try:
        if IS_WIN:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, creationflags=_NO_WINDOW)
        else:
            proc.kill()
    except OSError:
        pass


def clip(text: str, n: int = MAX_RESULT) -> str:
    if len(text) <= n:
        return text
    half = n // 2
    return text[:half] + f"\n… ({len(text) - n:,}자 생략) …\n" + text[-half:]


# ---------------------------------------------------------------- 글 방식 도구 호출 (서버가 tools를 지원하지 않을 때)
TEXT_PROTOCOL = """
## 도구 사용법
도구를 쓰려면 아래 형식으로 출력하세요(여러 개 가능). 형식 밖의 설명은 짧게 쓰세요.
<tool_call>
{"name": "도구이름", "arguments": {...}}
</tool_call>
도구 결과는 다음 메시지에 <tool_result>로 전달됩니다. 결과를 보기 전에 결과를 추측해 쓰지 마세요.
사용할 수 있는 도구:
"""
_TC_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>|```(?:tool|json)\s*\n(\{\s*\"name\".*?\})\s*```", re.S)


def parse_text_calls(text: str, names=None) -> list[dict]:
    names = TOOL_NAMES if names is None else names
    calls = []
    for m in _TC_RE.finditer(text or ""):
        raw = m.group(1) or m.group(2)
        try:
            d = json.loads(raw)
        except json.JSONDecodeError:
            try:
                d = json.loads(re.sub(r",\s*}", "}", raw))
            except json.JSONDecodeError:
                continue
        name = d.get("name") or (d.get("function") or {}).get("name")
        args = d.get("arguments", d.get("parameters", {}))
        if name in names:
            calls.append({"id": f"t{uuid.uuid4().hex[:8]}", "name": name,
                          "arguments": args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)})
    return calls


def tools_text(tools=None) -> str:
    out = []
    for t in tools or TOOLS:
        f = t["function"]
        req = f["parameters"].get("required") or []
        props = ", ".join(f"{k}{'' if k in req else '?'}: {(v or {}).get('type', 'any')}"
                          for k, v in (f["parameters"].get("properties") or {}).items())
        out.append(f"- {f['name']}({props}) — {f['description']}")
    return "\n".join(out)


# ---------------------------------------------------------------- 세션
class Session:
    """코딩 대화 하나: 작업 폴더, LLM 메시지, 화면 기록, 되돌리기용 원본."""

    def __init__(self, home: Path, cid: str):
        self.path = home / "code" / f"{cid}.json"
        self.cid = cid
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        self.workspace = d.get("workspace", "")
        self.llm: list[dict] = d.get("llm", [])
        self.ui: list[dict] = d.get("ui", [])
        self.checkpoints: dict[str, dict] = d.get("checkpoints", {})  # 턴 → {상대경로: 원본 또는 None}
        self.always: list[str] = d.get("always", [])
        self.apps: dict[str, str] = d.get("apps", {})   # 작업 폴더 HTML 경로 → 추가한 앱 ID

    def save(self):
        self.path.parent.mkdir(exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"workspace": self.workspace, "llm": self.llm, "ui": self.ui,
                                   "checkpoints": self.checkpoints, "always": self.always,
                                   "apps": self.apps}, ensure_ascii=False),
                       encoding="utf-8")
        os.replace(tmp, self.path)

    def public(self) -> dict:
        turns_changed = {k: sorted(v) for k, v in self.checkpoints.items() if v}
        return {"id": self.cid, "workspace": self.workspace, "ui": self.ui, "changed": turns_changed,
                "always": self.always}

    def undo(self, turn: str) -> list[str]:
        ws = Workspace(self.workspace)
        files = self.checkpoints.get(str(turn)) or {}
        done = []
        for rel, orig in files.items():
            p = ws.path(rel)
            if orig is None:
                if p.is_file():
                    p.unlink()
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(orig["text"], encoding=orig["enc"], newline="")
            done.append(rel)
        self.checkpoints[str(turn)] = {}
        self.ui.append({"type": "undo", "turn": str(turn), "files": done})
        self.llm.append({"role": "user", "content": f"[알림] 사용자가 직전 작업의 파일 변경을 되돌렸습니다: {', '.join(done)}"})
        self.llm.append({"role": "assistant", "content": "알겠습니다. 변경 전 상태로 돌아간 것을 확인했습니다."})
        self.save()
        return done


def system_prompt(ws: Workspace, py: dict, text_mode: bool, extra_tools=None, extra: str = "") -> str:
    shell = "Windows PowerShell" if IS_WIN else "bash"
    rules = ""
    for name in ("ADDI.md", "AGENTS.md", "CLAUDE.md"):
        p = ws.root / name
        if p.is_file():
            try:
                rules = f"\n\n## 이 프로젝트의 규칙 ({name})\n" + read_text(p)[0][:6000]
            except (OSError, ToolError):
                pass
            break
    s = f"""당신은 ADDi+ 코딩 도우미입니다. 사용자의 작업 폴더에서 도구로 파일을 읽고, 찾고, 고치고, 명령을 실행해 요청을 끝까지 해결합니다.

작업 폴더: {ws.root}
운영체제 셸: {shell}
Python: {py.get('system') or '확인 안 됨'}
외부 파이썬 라이브러리: {"`pip install 이름`으로 설치하면" if py.get('bundled') else "`python -m pip install --target \"" + str(py.get('pythonpath') or '') + "\" 이름`으로 설치하면"} {py.get('pythonpath') or 'pylibs'} 폴더에 들어가 바로 import됩니다.
  (사내망에서 설치가 안 되면 사용자에게 설정 → Python 라이브러리에서 .whl 폴더나 사내 미러를 지정하라고 안내)
오늘 날짜: {time.strftime('%Y-%m-%d')}

## 일하는 방법
1. 먼저 list_dir·glob·grep·read_file로 관련 코드를 확인합니다. 추측으로 고치지 않습니다.
2. 파일 일부를 고칠 때는 edit_file(old_string은 read_file로 본 내용 그대로, 한 곳만 가리키게), 새 파일·전체 재작성은 write_file.
3. 고친 뒤에는 가능하면 run_command로 실행·테스트해서 확인합니다. 실패하면 원인을 찾아 다시 고칩니다.
4. 사용자가 거부한 작업은 다시 시도하지 말고 다른 방법을 묻거나 제안합니다.
5. 끝나면 무엇을 바꿨고 어떻게 확인했는지 한국어로 짧게 정리합니다. 확인하지 못한 것은 솔직히 말합니다.
6. 파일 삭제·git push·패키지 설치처럼 되돌리기 어려운 명령은 꼭 필요할 때만, 이유를 말하고 실행합니다.
7. 코드 설명이나 질문에는 도구 없이 바로 답해도 됩니다.
8. ADDi+ 화면 오른쪽 미리보기에서 HTML·이미지(png/svg)·마크다운·CSV·PDF 파일을 바로 볼 수 있습니다.
   결과를 보여 줄 때는 화면 창을 띄우지 말고 파일로 저장하세요 (matplotlib은 plt.savefig('chart.png'), 웹 화면은 index.html 하나에 CSS·JS 포함).
   input()처럼 키보드 입력을 기다리는 프로그램은 실행하지 마세요.
9. 사용자가 "○○ 앱/기능/도구를 만들어 줘"라고 하면: CSS·JS를 모두 넣은 HTML 파일 하나로 만들고 add_app으로 ADDi+ 탭에 추가합니다.
   이 앱은 샌드박스 iframe에서 돌아가므로 localStorage·alert·외부 CDN 대신 window.addi SDK를 씁니다:
   addi.store.get/set(저장), addi.toast(알림), addi.saveFile(이름, 내용), await addi.chat("질문")(회사 AI 모델), addi.image(그림).
   색은 var(--addi-bg), var(--addi-surface), var(--addi-text), var(--addi-muted), var(--addi-border), var(--addi-accent)를 쓰면
   밝은/어두운 테마가 자동 적용됩니다. <title>에 앱 이름, <meta name="addi-icon" content="이모지">를 넣습니다.{rules}"""
    if extra_tools:
        s += "\n10. 이름이 mcp_로 시작하는 도구는 연결된 MCP 서버(외부 도구)입니다. 필요할 때 사용하세요."
    if extra:
        s += "\n\n## 추가 지침 (플러그인·MCP)\n" + extra[:6000]
    if text_mode:
        s += "\n" + TEXT_PROTOCOL + tools_text(TOOLS + list(extra_tools or []))
    return s


def summarize(name: str, args: dict) -> str:
    a = args or {}
    if name == "list_dir":
        return f"폴더 보기 {a.get('path') or '.'}"
    if name == "glob":
        return f"파일 찾기 {a.get('pattern', '')}"
    if name == "grep":
        return f"내용 찾기 “{a.get('pattern', '')}”" + (f" ({a['include']})" if a.get("include") else "")
    if name == "read_file":
        rng = f" ({a.get('offset', 1)}~)" if a.get("offset") else ""
        return f"읽기 {a.get('path', '')}{rng}"
    if name == "edit_file":
        return f"고치기 {a.get('path', '')}"
    if name == "write_file":
        return f"쓰기 {a.get('path', '')}"
    if name == "run_command":
        return str(a.get("command", ""))[:200]
    if name == "add_app":
        return f"앱 탭 추가 {a.get('name') or ''} ({a.get('path', '')})"
    return name


# ---------------------------------------------------------------- 실행 (한 번의 질문)
class Run:
    def __init__(self, core, sess: Session, text: str, mode: str, model: str):
        self.core, self.sess, self.text = core, sess, text
        self.mode = mode if mode in ("ask", "edits", "auto") else "ask"
        self.model = model
        self.id = uuid.uuid4().hex[:12]
        self.stop = False
        self.waiting: dict[str, dict] = {}   # call_id → {"event", "decision", "note"}
        self.turn = str(sum(1 for u in sess.ui if u.get("type") == "user"))
        mgr = getattr(core, "mcp", None)
        self.mcp_defs, self.mcp_table = mgr.tool_defs() if mgr else ([], {})
        self.extra = getattr(core, "extra_instructions", lambda: "")()

    def decide(self, call_id: str, decision: str, note: str = ""):
        w = self.waiting.get(call_id)
        if w:
            w["decision"], w["note"] = decision, note
            w["event"].set()

    def needs_approval(self, name: str) -> bool:
        if name in self.mcp_table:
            return not (self.mcp_table[name][2] or self.mode == "auto" or name in self.sess.always)
        if name not in EDIT_TOOLS and name != "run_command":
            return False
        if name in self.sess.always or self.mode == "auto":
            return False
        if self.mode == "edits" and name in EDIT_TOOLS:
            return False
        return True

    def events(self):
        core, sess = self.core, self.sess
        ws = Workspace(sess.workspace)
        url, key = core.cfg.data["base_url"], core.cfg.api_key
        text_mode = core.cfg.data.get("tool_mode") == "text"
        sess.ui.append({"type": "user", "text": self.text, "turn": self.turn})
        sess.llm.append({"role": "user", "content": self.text})
        sess.save()
        yield {"t": "run", "run_id": self.id, "turn": self.turn, "model": self.model}
        steps = 0
        try:
            while steps < MAX_STEPS and not self.stop:
                steps += 1
                msgs = [{"role": "system", "content": system_prompt(ws, core.py_env, text_mode, self.mcp_defs, self.extra)}] \
                    + _compact(sess.llm)
                answer, think, calls, finish = [], [], [], "stop"
                yield {"t": "step", "n": steps}
                try:
                    for ev in llm.stream(url, key, self.model, msgs, tools=None if text_mode else TOOLS + self.mcp_defs,
                                         temperature=0.2, should_stop=lambda: self.stop,
                                         **core.stream_args(self.model)):
                        if ev["t"] == "text":
                            answer.append(ev["v"])
                            yield ev
                        elif ev["t"] == "think":
                            think.append(ev["v"])
                            yield ev
                        elif ev["t"] == "retro":
                            think, answer = think + answer, []
                            yield ev
                        elif ev["t"] == "tool_calls":
                            calls = ev["v"]
                        elif ev["t"] == "done":
                            finish = ev["finish"]
                except llm.LLMError as e:
                    msg = str(e).lower()
                    if not text_mode and steps == 1 and ("tool" in msg or "function" in msg) and not answer:
                        # 서버가 tools 인자를 받지 않음 → 글 방식으로 바꿔 다시 시도
                        text_mode = True
                        core.cfg.update({"tool_mode": "text"})
                        steps -= 1
                        yield {"t": "notice", "v": "이 서버는 도구 호출 기능이 꺼져 있어 글 방식으로 바꿔 진행합니다."}
                        continue
                    raise
                text = "".join(answer).strip()
                if not calls:
                    calls = parse_text_calls(text, TOOL_NAMES | set(self.mcp_table))
                if text or calls:
                    item = {"role": "assistant", "content": text}
                    if calls and not text_mode:
                        item["tool_calls"] = [{"id": c["id"], "type": "function",
                                               "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
                                              for c in calls]
                    sess.llm.append(item)
                shown = _TC_RE.sub("", text).strip()
                if shown:
                    sess.ui.append({"type": "text", "text": shown, "think": "".join(think).strip()})
                sess.save()
                yield {"t": "text_end"}
                if not calls:
                    if finish == "length":
                        yield {"t": "notice", "v": "답변이 길이 제한으로 잘렸습니다. ‘계속’이라고 보내면 이어서 합니다."}
                    break
                results = []
                for c in calls:
                    if self.stop:
                        break
                    out = yield from self._call(ws, c)
                    results.append((c, out))
                if text_mode:
                    sess.llm.append({"role": "user", "content": "\n\n".join(
                        f'<tool_result name="{c["name"]}">\n{out}\n</tool_result>' for c, out in results)})
                else:
                    for c, out in results:
                        sess.llm.append({"role": "tool", "tool_call_id": c["id"], "name": c["name"], "content": out})
                    for c in calls[len(results):]:  # 멈춰서 실행하지 못한 호출
                        sess.llm.append({"role": "tool", "tool_call_id": c["id"], "name": c["name"],
                                         "content": "사용자가 멈춰서 실행하지 않음"})
                sess.save()
            else:
                if not self.stop:
                    yield {"t": "notice", "v": f"한 번에 {MAX_STEPS}단계까지만 진행합니다. ‘계속’이라고 보내면 이어서 합니다."}
        except llm.ContextTooLong:
            sess.ui.append({"type": "error", "text": "대화가 너무 길어졌습니다. 새 작업을 시작해 주세요."})
            yield {"t": "error", "v": "대화가 너무 길어졌습니다. 새 작업을 시작해 주세요."}
        except llm.LLMError as e:
            sess.ui.append({"type": "error", "text": str(e)})
            yield {"t": "error", "v": str(e)}
        finally:
            if self.stop:
                sess.ui.append({"type": "notice", "text": "사용자가 멈췄습니다."})
            sess.save()
            core.store.touch(sess.cid)
        changed = sorted((sess.checkpoints.get(self.turn) or {}).keys())
        yield {"t": "done", "turn": self.turn, "changed": changed}

    def _call(self, ws: Workspace, c: dict):
        name = c["name"]
        try:
            args = json.loads(c["arguments"] or "{}") if isinstance(c["arguments"], str) else (c["arguments"] or {})
            if not isinstance(args, dict):
                raise ValueError
        except ValueError:
            args = {}
            out = f"도구 인자를 JSON으로 읽을 수 없습니다: {str(c['arguments'])[:300]}"
            yield {"t": "tool", "id": c["id"], "name": name, "summary": name, "ok": False, "output": out}
            self.sess.ui.append({"type": "tool", "name": name, "summary": name, "ok": False, "output": out})
            return out
        item = {"type": "tool", "id": c["id"], "name": name, "icon": ICON.get(name, "🔧"), "summary": summarize(name, args)}
        if name in self.mcp_table:
            return (yield from self._call_mcp(c, args, item))
        if name not in TOOL_NAMES:
            out = f"없는 도구입니다: {name}. 사용할 수 있는 도구: {', '.join(sorted(TOOL_NAMES))}"
            item.update(ok=False, output=out)
            self.sess.ui.append(item)
            yield dict(item, t="tool")
            return out
        try:
            plan = None
            if name == "edit_file":
                plan = ws.plan_edit(args.get("path", ""), args.get("old_string", ""), args.get("new_string", ""),
                                    bool(args.get("replace_all")))
            elif name == "write_file":
                plan = ws.plan_write(args.get("path", ""), args.get("content", ""))
            if plan:
                item["diff"] = make_diff(ws.rel(plan[0]), plan[2], plan[1])
                item["path"] = ws.rel(plan[0])
            if name == "run_command":
                item["command"] = str(args.get("command", ""))
            if name == "add_app":
                yield dict(item, t="tool_start")
                p = ws.path(args.get("path") or "")
                if not p.is_file() or p.suffix.lower() not in (".html", ".htm"):
                    raise ToolError(f"HTML 파일이 없습니다: {args.get('path')}")
                html = read_text(p)[0]
                from store import html_meta
                meta = html_meta(html)
                key = ws.rel(p)
                prev = self.sess.apps.get(key) if hasattr(self.sess, "apps") else None
                if prev and self.core.apps.html(prev) is None:
                    prev = None
                app = self.core.apps.add(str(args.get("name") or meta.get("name") or p.stem)[:30], html,
                                         str(args.get("icon") or meta.get("icon") or "🧩"), app_id=prev)
                self.sess.apps[key] = app["id"]
                out = f"'{app['name']}' 앱을 ADDi+ 탭에 {'업데이트' if prev else '추가'}했습니다 (id {app['id']})."
                item.update(ok=True, output=out, app={"id": app["id"], "name": app["name"], "icon": app["icon"],
                                                      "updated": bool(prev)})
                ui = dict(item)
                self.sess.ui.append(ui)
                self.sess.save()
                yield dict(ui, t="tool")
                return out
            if self.needs_approval(name):
                w = {"event": threading.Event(), "decision": "", "note": ""}
                self.waiting[c["id"]] = w
                yield dict(item, t="approve")
                while not w["event"].wait(0.5):
                    if self.stop:
                        w["decision"] = "no"
                        break
                self.waiting.pop(c["id"], None)
                if w["decision"] == "always":
                    if name not in self.sess.always:
                        self.sess.always.append(name)
                elif w["decision"] != "yes":
                    out = "사용자가 이 작업을 거부했습니다." + (f" 사용자 의견: {w['note']}" if w["note"] else
                                                       " 같은 작업을 다시 시도하지 말고, 어떻게 할지 사용자에게 물어보세요.")
                    item.update(ok=False, output="거부됨" + (f" — {w['note']}" if w["note"] else ""), denied=True)
                    self.sess.ui.append(item)
                    yield dict(item, t="tool")
                    return out
            yield dict(item, t="tool_start")
            if plan:
                p, new, old, enc = plan
                cp = self.sess.checkpoints.setdefault(self.turn, {})
                rel = ws.rel(p)
                if rel not in cp:
                    cp[rel] = None if old is None else {"text": old, "enc": enc}
                p.parent.mkdir(parents=True, exist_ok=True)
                try:
                    p.write_text(new, encoding=enc, newline="")
                except UnicodeEncodeError:
                    p.write_text(new, encoding="utf-8", newline="")
                added = sum(1 for ln in item["diff"].splitlines() if ln.startswith("+") and not ln.startswith("+++"))
                removed = sum(1 for ln in item["diff"].splitlines() if ln.startswith("-") and not ln.startswith("---"))
                out = f"{rel} 저장 완료 (+{added} −{removed}줄)"
                item.update(ok=True, output=out)
            elif name == "run_command":
                timeout = max(5, min(int(args.get("timeout") or 120), 600))
                before = snapshot(ws.root)
                code, text = run_shell(item["command"], ws.root, timeout, self.core.py_env,
                                       lambda: self.stop)
                made = changed_files(before, snapshot(ws.root))
                text = clip(text.strip() or "(출력 없음)")
                out = f"종료 코드 {code}\n{text}" + (f"\n\n[새로 생기거나 바뀐 파일] {', '.join(made)}" if made else "")
                item.update(ok=code == 0, output=out, code=code, files=made)
            else:
                fn = getattr(ws, name)
                out = clip(str(fn(**{k: v for k, v in args.items() if k in fn.__code__.co_varnames})))
                item.update(ok=True, output=out)
        except ToolError as e:
            out = str(e)
            item.update(ok=False, output=out)
        except (OSError, TypeError, ValueError) as e:
            out = f"{type(e).__name__}: {e}"
            item.update(ok=False, output=out)
        ui = dict(item)
        ui["output"] = clip(ui.get("output", ""), 6000)
        self.sess.ui.append(ui)
        self.sess.save()
        yield dict(ui, t="tool")
        return out


    def _call_mcp(self, c: dict, args: dict, item: dict):
        """MCP 도구 실행(승인 필요 시 묻고)."""
        out = yield from mcp_call(self, c, args, item, self.mcp_table, self.core.mcp, self.sess.always)
        ui = dict(item)
        ui["output"] = clip(ui.get("output", ""), 6000)
        self.sess.ui.append(ui)
        self.sess.save()
        yield dict(ui, t="tool")
        return out


def mcp_label(fn: str, table: dict, args: dict) -> str:
    server, tool, _ = table[fn]
    if fn == "read_skill":
        return f"스킬 읽기 {args.get('name', '')}" + (f" / {args['file']}" if args.get("file") else "")
    a = ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)[:60]}" for k, v in list((args or {}).items())[:4])
    return f"{server} · {tool}({a})"


def mcp_call(run, c: dict, args: dict, item: dict, table: dict, mgr, always: list):
    """채팅·코딩 공용: 승인 → MCP 도구 호출. item을 채우고 LLM에 돌려줄 글을 반환한다.
    run은 stop, waiting, needs_approval(name)을 가진다."""
    import mcp as M
    name = c["name"]
    item.update(icon="📘" if name == "read_skill" else "🔌", summary=mcp_label(name, table, args), mcp=True,
                args=json.dumps(args, ensure_ascii=False, indent=1)[:3000])
    if run.needs_approval(name):
        w = {"event": threading.Event(), "decision": "", "note": ""}
        run.waiting[c["id"]] = w
        yield dict(item, t="approve")
        while not w["event"].wait(0.5):
            if run.stop:
                w["decision"] = "no"
                break
        run.waiting.pop(c["id"], None)
        if w["decision"] == "always":
            if name not in always:
                always.append(name)
        elif w["decision"] != "yes":
            item.update(ok=False, output="거부됨" + (f" — {w['note']}" if w["note"] else ""), denied=True)
            return "사용자가 이 도구 사용을 거부했습니다." + (f" 사용자 의견: {w['note']}" if w["note"] else
                                                   " 같은 도구를 다시 시도하지 말고, 어떻게 할지 사용자에게 물어보세요.")
    yield dict(item, t="tool_start")
    try:
        ok, text = mgr.call(name, args, should_stop=lambda: run.stop)
        out = clip(text)
        item.update(ok=ok, output=out)
    except (M.McpError, ValueError, OSError) as e:
        out = f"MCP 도구 오류: {e}"
        item.update(ok=False, output=out)
    return out


def _compact(msgs: list[dict], budget: int = 120_000) -> list[dict]:
    """대화가 길면 오래된 도구 결과부터 줄인다(최근 것은 그대로)."""
    total = sum(len(str(m.get("content") or "")) for m in msgs)
    if total <= budget:
        return msgs
    out = [dict(m) for m in msgs]
    for m in out[:-8]:
        if total <= budget:
            break
        c = str(m.get("content") or "")
        if (m["role"] == "tool" or c.startswith("<tool_result")) and len(c) > 400:
            m["content"] = c[:300] + "\n…(오래된 결과라 생략)"
            total -= len(c) - len(m["content"])
    return out
