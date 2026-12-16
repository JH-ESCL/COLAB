"""ADDi+ 저장소: 설정(config.json), 대화(SQLite), 첨부·생성 파일, 앱(HTML 탭)."""
from __future__ import annotations

import hashlib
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
VERSION = "1.5.0"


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


# 앱이 자기 폴더에 쓸 수 없는 파일: 앱 본체·정보 파일과 실행될 수 있는 형식
RUNNABLE_EXT = {".exe", ".com", ".scr", ".pif", ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse",
                ".wsf", ".wsh", ".hta", ".lnk", ".url", ".msi", ".msp", ".cpl", ".reg", ".jar", ".dll", ".inf",
                ".scf", ".msc", ".application", ".appref-ms", ".gadget", ".chm", ".iso", ".img", ".vhd", ".vhdx",
                ".settingcontent-ms", ".library-ms", ".search-ms"}
APP_ID_RE = re.compile(r"[A-Za-z0-9_\-]+")
APP_FILE_MAX = 20 * 1024 * 1024        # 앱이 읽는 파일 하나
APP_WRITE_MAX = 10 * 1024 * 1024       # 앱이 쓰는 파일 하나
APP_FILES_MAX = 500                    # 목록에 보이는 파일 수


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Apps:
    """사용자 HTML 앱. apps/<id>/index.html + manifest.json. 탭 순서·숨김은 tabs.json.

    앱 폴더(apps/<id>/)에 넣은 설정 파일 등은 앱이 addi.files로 읽는다.
    index.html을 직접 고치면 탭이 다시 불러오고, 폴더에 index.html만 넣어도 새 앱으로 잡힌다."""

    def __init__(self, home: Path):
        self.dir = home / "apps"
        self.dir.mkdir(exist_ok=True)
        self.tabs_path = home / "tabs.json"
        self._hash_cache: dict[str, tuple] = {}
        self._install_bundled()

    def _bundled_src(self) -> dict[str, Path]:
        src = resource_dir() / "builtin_apps"
        return {f.stem: f for f in sorted(src.glob("*.html"))} if src.is_dir() else {}

    def _install_bundled(self):
        """기본 제공 앱(메일 다듬기 등)을 설치·갱신한다.
        - 처음 실행: 설치. 사용자가 지운 앱은 다시 깔지 않는다.
        - ADDi+가 새 버전이면: 사용자가 고치지 않은 앱만 새 버전으로 바꾼다. 고친 앱은 그대로 둔다."""
        state = self._tabs_state()
        for app_id, f in self._bundled_src().items():
            data = f.read_bytes()
            src_hash = _sha(data)
            if app_id not in state.get("installed_bundled", []):
                text = data.decode("utf-8")
                meta = _html_meta(text)
                self.add(meta.get("name") or app_id, text, meta.get("icon") or "🧩", app_id=app_id, bundled=True)
                self._set_manifest(app_id, bundled_hash=src_hash)
                state.setdefault("installed_bundled", []).append(app_id)
                continue
            d = self.dir / app_id
            idx, man_p = d / "index.html", d / "manifest.json"
            if not idx.is_file() or not man_p.is_file():
                continue                       # 사용자가 지운 앱
            try:
                man = json.loads(man_p.read_text(encoding="utf-8"))
            except ValueError:
                continue
            cur = _sha(idx.read_bytes())
            base = man.get("bundled_hash")
            if base is None:                   # 이 기능 전에 설치된 앱: 설치 뒤 index.html을 건드리지 않았으면 원본으로 본다
                same_time = abs(idx.stat().st_mtime - man_p.stat().st_mtime) < 5
                base = cur if (cur == src_hash or same_time) else ""
                self._set_manifest(app_id, bundled_hash=base)
            if cur == base and base != src_hash:
                idx.write_bytes(data)
                self._set_manifest(app_id, bundled_hash=src_hash, size=len(data))
        self._save_tabs_state(state)

    def _set_manifest(self, app_id: str, **kw):
        m = self.dir / app_id / "manifest.json"
        man = json.loads(m.read_text(encoding="utf-8"))
        man.update(kw)
        m.write_text(json.dumps(man, ensure_ascii=False, indent=2), encoding="utf-8")

    def _file_hash(self, p: Path) -> str:
        st = p.stat()
        key = (st.st_mtime_ns, st.st_size)
        c = self._hash_cache.get(str(p))
        if c and c[0] == key:
            return c[1]
        h = _sha(p.read_bytes())
        self._hash_cache[str(p)] = (key, h)
        return h

    def is_modified(self, app_id: str) -> bool:
        """기본 제공 앱을 사용자가 고쳤는지(원본과 다른지)."""
        f = self._bundled_src().get(app_id)
        idx = self.dir / app_id / "index.html"
        if not f or not idx.is_file():
            return False
        return self._file_hash(idx) != self._file_hash(f)

    def restore_bundled(self, app_id: str) -> dict:
        """고친 기본 제공 앱을 ADDi+에 들어 있는 원본으로 되돌린다(같은 폴더의 다른 파일은 그대로)."""
        f = self._bundled_src().get(app_id)
        if not f:
            raise ValueError("기본 제공 앱이 아닙니다.")
        data = f.read_bytes()
        d = self.dir / app_id
        d.mkdir(exist_ok=True)
        (d / "index.html").write_bytes(data)
        if not (d / "manifest.json").is_file():
            meta = _html_meta(data.decode("utf-8"))
            return self.add(meta.get("name") or app_id, data.decode("utf-8"), meta.get("icon") or "🧩",
                            app_id=app_id, bundled=True) | {"bundled_hash": _sha(data)}
        self._set_manifest(app_id, bundled_hash=_sha(data), size=len(data))
        return json.loads((d / "manifest.json").read_text(encoding="utf-8"))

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
            if not d.is_dir() or not (d / "index.html").is_file():
                continue
            if not m.is_file():
                man = self._adopt(d)            # 사용자가 폴더째 넣은 앱
                if man:
                    out.append(man)
                continue
            try:
                man = json.loads(m.read_text(encoding="utf-8-sig"))
            except (ValueError, OSError):
                continue
            if not isinstance(man, dict):
                continue
            man["id"] = d.name                 # 폴더 이름이 곧 앱 ID(manifest를 복사해 와도 섞이지 않게)
            out.append(man)
        return out

    def _adopt(self, d: Path) -> dict | None:
        """apps/<폴더>/index.html만 있는 폴더를 앱으로 등록한다(manifest.json을 만든다)."""
        if not APP_ID_RE.fullmatch(d.name) or d.name.startswith(".") or d.name in {t["id"] for t in BUILTIN_TABS}:
            return None
        text = self.html(d.name)
        if text is None:
            return None
        meta = _html_meta(text)
        man = {"id": d.name, "name": (meta.get("name") or d.name)[:30], "icon": (meta.get("icon") or "🧩")[:4],
               "bundled": False, "added": time.strftime("%Y-%m-%d %H:%M"), "size": len(text.encode("utf-8")),
               "adopted": True}
        try:
            (d / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            return None
        return man

    def folder(self, app_id: str) -> Path:
        d = self.dir / app_id
        if not APP_ID_RE.fullmatch(app_id or "") or not (d / "index.html").is_file():
            raise ValueError("없는 앱입니다.")
        return d

    # ------------------------------------------------ 앱 폴더의 파일(설정 파일 등)
    def _app_path(self, app_id: str, name: str) -> tuple[Path, str]:
        d = self.folder(app_id)
        rel = str(name or "").replace("\\", "/").strip().strip("/")
        parts = [x for x in rel.split("/") if x not in ("", ".")]
        if not parts or any(x == ".." or ":" in x or x.startswith(".") for x in parts) or len(rel) > 260:
            raise ValueError(f"쓸 수 없는 파일 이름입니다: {name}")
        p = d.joinpath(*parts)
        root = d.resolve()
        if root not in p.resolve().parents:
            raise ValueError(f"앱 폴더 밖의 파일입니다: {name}")
        return p, "/".join(parts)

    def files(self, app_id: str) -> list[dict]:
        """앱 폴더의 파일 목록(manifest.json 제외, 숨김 파일 제외)."""
        d = self.folder(app_id)
        root = d.resolve()
        out = []
        for p in sorted(d.rglob("*")):
            rel = p.relative_to(d)
            if any(x.startswith(".") for x in rel.parts) or not p.is_file() or rel.as_posix() == "manifest.json":
                continue
            if root not in p.resolve().parents:
                continue
            st = p.stat()
            out.append({"name": rel.as_posix(), "size": st.st_size, "mtime": int(st.st_mtime)})
            if len(out) >= APP_FILES_MAX:
                break
        return out

    def read_file(self, app_id: str, name: str) -> bytes:
        p, rel = self._app_path(app_id, name)
        if rel.lower() == "manifest.json" or not p.is_file():
            raise ValueError(f"앱 폴더에 ‘{rel}’ 파일이 없습니다.")
        if p.stat().st_size > APP_FILE_MAX:
            raise ValueError("파일이 너무 큽니다(최대 20MB).")
        return p.read_bytes()

    def write_file(self, app_id: str, name: str, data: bytes) -> dict:
        p, rel = self._app_path(app_id, name)
        if rel.lower() in ("index.html", "manifest.json"):
            raise ValueError("앱이 자기 index.html·manifest.json을 바꿀 수는 없습니다.")
        if p.suffix.lower() in RUNNABLE_EXT:
            raise ValueError(f"실행 파일 형식({p.suffix})은 쓸 수 없습니다.")
        if len(data) > APP_WRITE_MAX:
            raise ValueError("파일이 너무 큽니다(최대 10MB).")
        if p.is_dir():
            raise ValueError(f"‘{rel}’은(는) 폴더입니다.")
        if not p.exists() and len(self.files(app_id)) >= APP_FILES_MAX:
            raise ValueError("앱 폴더에 파일이 너무 많습니다.")
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".addi-tmp")
        tmp.write_bytes(data)
        os.replace(tmp, p)
        return {"name": rel, "size": len(data)}

    def delete_file(self, app_id: str, name: str):
        p, rel = self._app_path(app_id, name)
        if rel.lower() in ("index.html", "manifest.json"):
            raise ValueError("앱이 자기 index.html·manifest.json을 지울 수는 없습니다.")
        if not p.is_file():
            raise ValueError(f"앱 폴더에 ‘{rel}’ 파일이 없습니다.")
        p.unlink()

    def watch(self, app_id: str = "") -> dict:
        """바뀐 것을 화면이 알아채도록 짧은 지문을 돌려준다.
        apps: 앱 폴더가 생기거나 지워지거나 이름·아이콘이 바뀜 / html: 그 앱의 index.html / files: 그 앱 폴더의 나머지 파일."""
        acc = []
        for d in sorted(self.dir.iterdir()):
            if d.is_dir() and (d / "index.html").is_file():
                m = d / "manifest.json"
                acc.append(f"{d.name}:{m.stat().st_mtime_ns if m.is_file() else 0}")
        out = {"apps": _sha("|".join(acc).encode())[:16], "html": "", "files": ""}
        if app_id:
            try:
                d = self.folder(app_id)
            except ValueError:
                return out
            st = (d / "index.html").stat()
            out["html"] = f"{st.st_mtime_ns}:{st.st_size}"
            out["files"] = _sha("|".join(f"{f['name']}:{f['size']}:{f['mtime']}" for f in self.files(app_id)
                                         if f["name"] != "index.html").encode())[:16]
        return out


    def tabs(self) -> list[dict]:
        st = self._tabs_state()
        items = [dict(t) for t in BUILTIN_TABS] + [dict(a, builtin=False) for a in self.list()]
        for t in items:
            t["hidden"] = t["id"] in st.get("hidden", [])
            if not t["builtin"]:
                t["dir"] = str(self.dir / t["id"])
                if t.get("bundled"):
                    t["modified"] = self.is_modified(t["id"])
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
        try:
            return p.read_text(encoding="utf-8-sig")       # 메모장이 붙이는 BOM도 읽는다
        except UnicodeDecodeError:
            return p.read_text(encoding="cp949", errors="replace")  # ANSI(한글 윈도우)로 저장한 경우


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
