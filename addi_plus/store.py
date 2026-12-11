"""ADDi+ 저장소: 설정(config.json), 대화(SQLite), 첨부·생성 파일, 앱(HTML 탭)."""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import sys
import threading
import time
import uuid
from pathlib import Path

AUTHOR = "송지훈 연구원"
VERSION = "1.3.0"


def app_home() -> Path:
    env = os.environ.get("ADDI_HOME")
    if env:
        p = Path(env)
    elif os.name == "nt":
        p = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ADDi+"
    else:
        p = Path.home() / ".addi_plus"
    p.mkdir(parents=True, exist_ok=True)
    return p


def resource_dir() -> Path:
    """exe 안(PyInstaller 임시 폴더) 또는 소스 폴더."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


# ---------------------------------------------------------------- 설정
DEFAULTS = {
    "base_url": "http://llm.add.ai", "api_key": "", "save_key": False, "theme": "system",
    "roles": {"chat": "", "vision": "", "ocr": "", "image": "", "embed": ""}, "context": 0,
    "tool_mode": "", "code_mode": "ask", "recent_folders": [], "suggest": True, "share_dir": "",
    "pip_index": "", "pip_links": "",
}


class Config:
    def __init__(self, home: Path):
        self.path = home / "config.json"
        self.data = json.loads(json.dumps(DEFAULTS))
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            self.data.update({k: v for k, v in saved.items() if k != "roles"})
            self.data["roles"].update(saved.get("roles") or {})
        except (OSError, ValueError):
            pass
        self.session_key = self.data.get("api_key", "")

    @property
    def api_key(self) -> str:
        return self.session_key

    def update(self, d: dict):
        for k in ("base_url", "save_key", "theme", "context", "tool_mode", "code_mode", "recent_folders", "suggest", "share_dir", "pip_index", "pip_links"):
            if k in d:
                self.data[k] = d[k]
        if "api_key" in d:
            self.session_key = d["api_key"] or ""
        if isinstance(d.get("roles"), dict):
            self.data["roles"].update({k: v for k, v in d["roles"].items() if k in DEFAULTS["roles"]})
        self.save()

    def save(self):
        out = dict(self.data)
        out["api_key"] = self.session_key if self.data.get("save_key") else ""
        try:
            self.path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def public(self) -> dict:
        d = {k: v for k, v in self.data.items() if k != "api_key"}
        d["has_key"] = bool(self.session_key)
        return d


# ---------------------------------------------------------------- 대화
SCHEMA = """
CREATE TABLE IF NOT EXISTS convs(id TEXT PRIMARY KEY, title TEXT, created REAL, updated REAL,
    pinned INTEGER DEFAULT 0, kind TEXT DEFAULT 'chat', meta TEXT DEFAULT '{}');
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT, conv_id TEXT, role TEXT,
    content TEXT, think TEXT DEFAULT '', files TEXT DEFAULT '[]', model TEXT DEFAULT '', created REAL,
    meta TEXT DEFAULT '{}');
CREATE INDEX IF NOT EXISTS msg_conv ON messages(conv_id, id);
CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, name TEXT, mime TEXT, kind TEXT, path TEXT,
    text TEXT DEFAULT '', size INTEGER, created REAL, note TEXT DEFAULT '');
"""


class Store:
    def __init__(self, home: Path, memory: bool = False, fallback: "Store | None" = None):
        self.home = home
        self.memory, self.fallback = memory, fallback
        # 시크릿(메모리) 저장소의 파일은 따로 두고, 시작할 때 남은 것을 지운다(비정상 종료 대비)
        self.files_dir = home / ("incognito" if memory else "files")
        if memory:
            shutil.rmtree(self.files_dir, ignore_errors=True)
        self.files_dir.mkdir(exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(":memory:" if memory else str(home / "addi.db"), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def _x(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    # 대화
    def convs(self, kind: str = "chat") -> list[dict]:
        rows = self._x("SELECT id,title,updated,pinned FROM convs WHERE kind=? ORDER BY pinned DESC, updated DESC",
                       (kind,)).fetchall()
        return [dict(r) for r in rows]

    def new_conv(self, title: str = "새 대화", kind: str = "chat", meta: dict | None = None) -> str:
        cid = uuid.uuid4().hex[:12]
        now = time.time()
        self._x("INSERT INTO convs(id,title,created,updated,kind,meta) VALUES(?,?,?,?,?,?)",
                (cid, title, now, now, kind, json.dumps(meta or {}, ensure_ascii=False)))
        return cid

    def conv(self, cid: str) -> dict | None:
        r = self._x("SELECT * FROM convs WHERE id=?", (cid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["meta"] = json.loads(d["meta"] or "{}")
        d["messages"] = self.messages(cid)
        return d

    def update_conv(self, cid: str, **kw):
        for k, v in kw.items():
            if k in ("title", "pinned"):
                self._x(f"UPDATE convs SET {k}=? WHERE id=?", (v, cid))
            elif k == "meta":
                self._x("UPDATE convs SET meta=? WHERE id=?", (json.dumps(v, ensure_ascii=False), cid))

    def touch(self, cid: str):
        self._x("UPDATE convs SET updated=? WHERE id=?", (time.time(), cid))

    def delete_conv(self, cid: str):
        self._x("DELETE FROM messages WHERE conv_id=?", (cid,))
        self._x("DELETE FROM convs WHERE id=?", (cid,))

    def messages(self, cid: str) -> list[dict]:
        rows = self._x("SELECT * FROM messages WHERE conv_id=? ORDER BY id", (cid,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["files"] = [self.file(f) for f in json.loads(d["files"] or "[]")]
            d["files"] = [f for f in d["files"] if f]
            d["meta"] = json.loads(d["meta"] or "{}")
            out.append(d)
        return out

    def add_message(self, cid: str, role: str, content: str, think: str = "", files: list[str] | None = None,
                    model: str = "", meta: dict | None = None) -> int:
        cur = self._x("INSERT INTO messages(conv_id,role,content,think,files,model,created,meta) VALUES(?,?,?,?,?,?,?,?)",
                      (cid, role, content, think, json.dumps(files or []), model, time.time(),
                       json.dumps(meta or {}, ensure_ascii=False)))
        self.touch(cid)
        return cur.lastrowid

    def set_meta(self, msg_id: int, meta: dict):
        self._x("UPDATE messages SET meta=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), msg_id))

    def truncate_from(self, cid: str, msg_id: int):
        """msg_id 이후(포함) 메시지를 지운다 — 질문 고치기·다시 생성에 사용."""
        self._x("DELETE FROM messages WHERE conv_id=? AND id>=?", (cid, msg_id))

    # 파일
    def delete_file(self, fid: str):
        """이 저장소에 있는 파일만 지운다(시크릿 저장소가 일반 파일을 지우지 않도록)."""
        r = self._x("SELECT path FROM files WHERE id=?", (fid,)).fetchone()
        if r:
            try:
                Path(r["path"]).unlink()
            except OSError:
                pass
            self._x("DELETE FROM files WHERE id=?", (fid,))

    def own_file_ids(self, cid: str) -> list[str]:
        ids = []
        for r in self._x("SELECT files, meta FROM messages WHERE conv_id=?", (cid,)).fetchall():
            ids += json.loads(r["files"] or "[]")
            art = json.loads(r["meta"] or "{}").get("artifact") or {}
            if art.get("file"):
                ids.append(art["file"])
        return ids

    def save_file(self, name: str, data: bytes, mime: str, kind: str, text: str = "", note: str = "") -> dict:
        fid = uuid.uuid4().hex[:16]
        safe = re.sub(r'[\\/:*?"<>|]+', "_", name)[-120:] or "file"
        p = self.files_dir / f"{fid}_{safe}"
        p.write_bytes(data)
        self._x("INSERT INTO files(id,name,mime,kind,path,text,size,created,note) VALUES(?,?,?,?,?,?,?,?,?)",
                (fid, name, mime, kind, str(p), text, len(data), time.time(), note))
        return self.file(fid)

    def file(self, fid: str) -> dict | None:
        r = self._x("SELECT * FROM files WHERE id=?", (fid,)).fetchone()
        if not r:
            return self.fallback.file(fid) if self.fallback else None
        d = dict(r)
        d["chars"] = len(d["text"] or "")
        return d


# ---------------------------------------------------------------- 앱(탭)
BUILTIN_TABS = [
    {"id": "chat", "name": "대화", "icon": "💬", "builtin": True},
    {"id": "code", "name": "코딩", "icon": "🧑‍💻", "builtin": True},
]


class Apps:
    """사용자 HTML 앱. apps/<id>/index.html + manifest.json. 탭 순서·숨김은 tabs.json."""

    def __init__(self, home: Path):
        self.dir = home / "apps"
        self.dir.mkdir(exist_ok=True)
        self.tabs_path = home / "tabs.json"
        self._install_bundled()

    def _install_bundled(self):
        """처음 실행할 때 기본 제공 앱(메일 다듬기 등)을 설치한다. 사용자가 지운 앱은 다시 깔지 않는다."""
        state = self._tabs_state()
        src = resource_dir() / "builtin_apps"
        for f in sorted(src.glob("*.html")) if src.is_dir() else []:
            app_id = f.stem
            if app_id in state.get("installed_bundled", []):
                continue
            meta = _html_meta(f.read_text(encoding="utf-8"))
            self.add(meta.get("name") or app_id, f.read_text(encoding="utf-8"), meta.get("icon") or "🧩",
                     app_id=app_id, bundled=True)
            state.setdefault("installed_bundled", []).append(app_id)
        self._save_tabs_state(state)

    def _tabs_state(self) -> dict:
        try:
            return json.loads(self.tabs_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"hidden": [], "order": [], "installed_bundled": []}

    def _save_tabs_state(self, st: dict):
        self.tabs_path.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")

    def list(self) -> list[dict]:
        out = []
        for d in sorted(self.dir.iterdir()):
            m = d / "manifest.json"
            if m.is_file() and (d / "index.html").is_file():
                try:
                    out.append(json.loads(m.read_text(encoding="utf-8")))
                except ValueError:
                    pass
        return out

    def tabs(self) -> list[dict]:
        st = self._tabs_state()
        items = [dict(t) for t in BUILTIN_TABS] + [dict(a, builtin=False) for a in self.list()]
        for t in items:
            t["hidden"] = t["id"] in st.get("hidden", [])
        order = {k: i for i, k in enumerate(st.get("order", []))}
        pos = {t["id"]: 1000 + i for i, t in enumerate(items)}
        items.sort(key=lambda t: order.get(t["id"], pos[t["id"]]))
        return items

    def set_tabs(self, order: list[str] | None = None, hidden: list[str] | None = None):
        st = self._tabs_state()
        if order is not None:
            st["order"] = order
        if hidden is not None:
            st["hidden"] = hidden
        self._save_tabs_state(st)

    def add(self, name: str, html_text: str, icon: str = "🧩", app_id: str | None = None,
            bundled: bool = False) -> dict:
        if not name.strip():
            raise ValueError("앱 이름을 입력하세요.")
        if "<" not in html_text:
            raise ValueError("HTML 파일이 아닙니다.")
        app_id = app_id or ("app_" + uuid.uuid4().hex[:8])
        if app_id in {t["id"] for t in BUILTIN_TABS}:
            raise ValueError("사용할 수 없는 앱 ID입니다.")
        d = self.dir / app_id
        d.mkdir(exist_ok=True)
        (d / "index.html").write_text(html_text, encoding="utf-8")
        manifest = {"id": app_id, "name": name.strip()[:30], "icon": (icon or "🧩")[:4], "bundled": bundled,
                    "added": time.strftime("%Y-%m-%d %H:%M"), "size": len(html_text.encode("utf-8"))}
        (d / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return manifest

    def update_meta(self, app_id: str, **kw) -> dict:
        """manifest에 배포 정보(share_id·version·author·description·requires)를 더한다."""
        m = self.dir / app_id / "manifest.json"
        if not re.fullmatch(r"[A-Za-z0-9_\-]+", app_id) or not m.is_file():
            raise ValueError("없는 앱입니다.")
        man = json.loads(m.read_text(encoding="utf-8"))
        man.update({k: v for k, v in kw.items() if v is not None})
        m.write_text(json.dumps(man, ensure_ascii=False, indent=2), encoding="utf-8")
        return man

    def remove(self, app_id: str):
        d = self.dir / app_id
        if not re.fullmatch(r"[A-Za-z0-9_\-]+", app_id) or not d.is_dir():
            raise ValueError("없는 앱입니다.")
        shutil.rmtree(d)
        st = self._tabs_state()
        st["order"] = [x for x in st.get("order", []) if x != app_id]
        self._save_tabs_state(st)

    def html(self, app_id: str) -> str | None:
        p = self.dir / app_id / "index.html"
        if not re.fullmatch(r"[A-Za-z0-9_\-]+", app_id) or not p.is_file():
            return None
        return p.read_text(encoding="utf-8")


def _html_meta(text: str) -> dict:
    """<title>과 <meta name="addi-icon" content="✉">에서 이름·아이콘을 읽는다."""
    out = {}
    m = re.search(r"<title>(.*?)</title>", text, re.S | re.I)
    if m:
        out["name"] = re.sub(r"\s+", " ", m.group(1)).strip()
    m = re.search(r'<meta\s+name=["\']addi-icon["\']\s+content=["\']([^"\']+)["\']', text, re.I)
    if m:
        out["icon"] = m.group(1)
    return out


html_meta = _html_meta
