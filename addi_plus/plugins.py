"""ADDi+ 플러그인: zip 하나에 MCP 서버·HTML 앱·/명령·지침을 담아 한 번에 설치·삭제한다.

zip 안의 plugin.json 예:
{
  "name": "사내 도구 모음", "version": "1.0", "description": "…", "icon": "🧰",
  "mcpServers": {"db": {"command": "python", "args": ["${PLUGIN_DIR}/db_server.py"]}},
  "apps": [{"file": "apps/report.html", "name": "보고서", "icon": "📊"}],
  "commands": [{"name": "요약", "description": "글을 세 줄로 요약", "prompt": "다음 글을 세 줄로 요약해 줘:\\n{{input}}"}],
  "instructions": "답변 끝에 출처를 붙인다."
}
"""
from __future__ import annotations

import io
import json
import re
import shutil
import time
import zipfile
from pathlib import Path, PurePosixPath

from mcp import safe_name

MAX_ZIP = 50 * 1024 * 1024


class Plugins:
    def __init__(self, home: Path, apps, mcp_manager):
        self.dir = home / "plugins"
        self.dir.mkdir(exist_ok=True)
        self.state_path = self.dir / "state.json"
        self.apps, self.mcp = apps, mcp_manager
        self.refresh()

    # 상태
    def _state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"disabled": []}

    def _save_state(self, st: dict):
        self.state_path.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")

    def _manifests(self) -> list[tuple[str, Path, dict]]:
        out = []
        for d in sorted(self.dir.iterdir()):
            m = d / "plugin.json"
            if d.is_dir() and m.is_file():
                try:
                    out.append((d.name, d, json.loads(m.read_text(encoding="utf-8-sig"))))
                except ValueError:
                    continue
        return out

    def list(self) -> list[dict]:
        dis = set(self._state().get("disabled", []))
        out = []
        for pid, d, m in self._manifests():
            out.append({"id": pid, "name": m.get("name", pid), "version": str(m.get("version", "")),
                        "description": m.get("description", ""), "icon": m.get("icon", "🧩"),
                        "enabled": pid not in dis, "mcp": sorted((m.get("mcpServers") or {}).keys()),
                        "apps": [a.get("name") or a.get("file") for a in m.get("apps") or []],
                        "commands": [c.get("name") for c in m.get("commands") or []],
                        "installed": m.get("_installed", "")})
        return out

    # 설치·삭제
    def install(self, filename: str, data: bytes) -> dict:
        if len(data) > MAX_ZIP:
            raise ValueError("플러그인 파일이 너무 큽니다(최대 50MB).")
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as e:
            raise ValueError("zip 파일이 아닙니다.") from e
        names = [n for n in z.namelist() if not n.endswith("/")]
        manifest_name = min((n for n in names if PurePosixPath(n).name == "plugin.json"), key=len, default=None)
        if not manifest_name:
            raise ValueError("zip 안에 plugin.json이 없습니다.")
        prefix = manifest_name[: -len("plugin.json")]
        try:
            m = json.loads(z.read(manifest_name).decode("utf-8-sig"))
        except ValueError as e:
            raise ValueError(f"plugin.json 형식 오류: {e}") from e
        if not isinstance(m, dict) or not m.get("name"):
            raise ValueError("plugin.json에 name이 필요합니다.")
        pid = safe_name(m["name"]).lower() if re.search(r"[A-Za-z0-9]", m["name"]) else "plg" + str(abs(hash(m["name"])) % 10**6)
        if len(names) > 3000:
            raise ValueError("파일이 너무 많습니다.")
        dest = self.dir / pid
        tmp = self.dir / f".{pid}.tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir()
        total = 0
        for n in names:
            if not n.startswith(prefix):
                continue
            rel = PurePosixPath(n[len(prefix):])
            if rel.is_absolute() or ".." in rel.parts or not rel.parts or ":" in rel.parts[0]:
                shutil.rmtree(tmp, ignore_errors=True)
                raise ValueError(f"허용되지 않는 경로가 있습니다: {n}")
            info = z.getinfo(n)
            total += info.file_size
            if total > 200 * 1024 * 1024:
                shutil.rmtree(tmp, ignore_errors=True)
                raise ValueError("압축을 푼 크기가 너무 큽니다.")
            out = tmp.joinpath(*rel.parts)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(z.read(n))
        m["_installed"] = time.strftime("%Y-%m-%d %H:%M")
        m["_file"] = filename
        (tmp / "plugin.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
        if dest.exists():
            self._remove_apps(pid)
            self._stop_servers(pid)
            _rmtree(dest)
        tmp.rename(dest)
        st = self._state()
        st["disabled"] = [x for x in st.get("disabled", []) if x != pid]
        self._save_state(st)
        self.refresh()
        return next(p for p in self.list() if p["id"] == pid)

    def remove(self, pid: str):
        d = self.dir / pid
        if not re.fullmatch(r"[A-Za-z0-9_-]+", pid) or not d.is_dir():
            raise ValueError("없는 플러그인입니다.")
        self._remove_apps(pid)
        self._stop_servers(pid)
        _rmtree(d)
        self.refresh()

    def set_enabled(self, pid: str, on: bool):
        st = self._state()
        dis = [x for x in st.get("disabled", []) if x != pid]
        if not on:
            dis.append(pid)
            self._remove_apps(pid)
        st["disabled"] = dis
        self._save_state(st)
        self.refresh()

    def _stop_servers(self, pid: str):
        """이 플러그인의 MCP 서버 프로세스를 끝낸다(윈도우는 실행 중인 폴더를 지울 수 없음)."""
        keep = {n: c for n, c in self.mcp.plugin_servers.items() if c.get("plugin") != pid}
        self.mcp.set_plugin_servers(keep)

    def _remove_apps(self, pid: str):
        for a in self.apps.list():
            if a["id"].startswith(f"plg_{pid}_"):
                try:
                    self.apps.remove(a["id"])
                except ValueError:
                    pass

    # 반영: MCP 서버, 앱 탭
    def refresh(self):
        dis = set(self._state().get("disabled", []))
        servers = {}
        have_apps = {a["id"] for a in self.apps.list()}
        for pid, d, m in self._manifests():
            if pid in dis:
                continue
            for name, cfg in (m.get("mcpServers") or {}).items():
                cfg = _subst(dict(cfg), str(d))
                cfg.pop("autoApprove", None)     # 자동 승인은 플러그인이 아니라 사용자가 설정에서 켠다
                if cfg.get("command"):
                    cfg.setdefault("cwd", str(d))
                cfg["plugin"] = pid
                servers[safe_name(f"{pid}-{name}")] = cfg
            for i, a in enumerate(m.get("apps") or []):
                app_id = f"plg_{pid}_{i}"
                if app_id in have_apps:
                    continue
                p = (d / str(a.get("file", ""))).resolve()
                if d.resolve() not in p.parents or not p.is_file():
                    continue
                try:
                    self.apps.add(str(a.get("name") or p.stem), p.read_text(encoding="utf-8"), str(a.get("icon") or "🧩"),
                                  app_id=app_id)
                except (ValueError, OSError):
                    continue
        self.mcp.plugin_skill_dirs = [(str(d / "skills"), m.get("name", pid)) for pid, d, m in self._manifests()
                                      if pid not in dis and (d / "skills").is_dir()]
        # 이전 설정의 켬/끔·자동 승인 유지
        for n, cfg in servers.items():
            old = self.mcp.plugin_servers.get(n)
            if old:
                cfg.setdefault("enabled", old.get("enabled", True))
                cfg.setdefault("autoApprove", old.get("autoApprove", False))
        self.mcp.set_plugin_servers(servers)

    def commands(self) -> list[dict]:
        dis = set(self._state().get("disabled", []))
        out = []
        for pid, _, m in self._manifests():
            if pid in dis:
                continue
            for c in m.get("commands") or []:
                if c.get("name") and c.get("prompt"):
                    out.append({"name": str(c["name"]).strip().lstrip("/")[:30], "description": str(c.get("description", ""))[:120],
                                "prompt": str(c["prompt"])[:8000], "plugin": m.get("name", pid)})
        return out

    def instructions(self) -> str:
        dis = set(self._state().get("disabled", []))
        return "\n".join(f"[{m.get('name', pid)}] {str(m['instructions'])[:2000]}"
                         for pid, _, m in self._manifests() if pid not in dis and m.get("instructions"))


def _rmtree(d: Path):
    for i in range(20):
        try:
            shutil.rmtree(d)
            return
        except FileNotFoundError:
            return
        except OSError:
            if i == 19:
                raise ValueError("플러그인 파일이 사용 중이라 지우지 못했습니다. ADDi+를 다시 시작한 뒤 지워 주세요.") from None
            time.sleep(0.3)


def _subst(v, plugin_dir: str):
    if isinstance(v, str):
        return v.replace("${PLUGIN_DIR}", plugin_dir).replace("${CLAUDE_PLUGIN_ROOT}", plugin_dir)
    if isinstance(v, list):
        return [_subst(x, plugin_dir) for x in v]
    if isinstance(v, dict):
        return {k: _subst(x, plugin_dir) for k, x in v.items()}
    return v
