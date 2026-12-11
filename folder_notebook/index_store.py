"""폴더 색인 DB(SQLite): 파일 목록, 텍스트 조각, 임베딩, DRM/미디어 파일 메모."""
from __future__ import annotations

import base64
import hashlib
import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

import llm_client as llm
import loaders
from chunker import chunk_segments

STATUS_LABEL = {
    loaders.OK: "색인됨", loaders.DRM: "DRM", loaders.IMAGE: "이미지", loaders.VIDEO: "동영상",
    loaders.EMPTY: "글자 없음", loaders.UNSUPPORTED: "미지원",
}
SKIP_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}


@dataclass
class Conn:
    base_url: str = ""
    api_key: str = ""
    chat_model: str = ""
    embed_model: str = ""
    vision_model: str = ""
    context_tokens: int = 32768


def app_home() -> Path:
    env = os.environ.get("FOLDER_NOTEBOOK_HOME")
    if env:
        return Path(env)
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "FolderNotebook"
    return Path.home() / ".local" / "share" / "folder_notebook"


def db_path_for(folder: Path) -> Path:
    key = hashlib.sha1(str(Path(folder).resolve()).lower().encode("utf-8")).hexdigest()[:16]
    d = app_home() / "indexes"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{Path(folder).name or 'root'}_{key}.db"


SCHEMA = """
CREATE TABLE IF NOT EXISTS files(rel TEXT PRIMARY KEY, name TEXT, ext TEXT, kind TEXT, size INTEGER, mtime REAL,
    status TEXT, reason TEXT, n_chunks INTEGER DEFAULT 0, caption TEXT DEFAULT '', indexed_at REAL);
CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY AUTOINCREMENT, rel TEXT, loc TEXT, text TEXT, src TEXT, emb BLOB);
CREATE INDEX IF NOT EXISTS chunks_rel ON chunks(rel);
CREATE TABLE IF NOT EXISTS memos(rel TEXT PRIMARY KEY, name TEXT, size INTEGER, mtime REAL, memo TEXT, updated REAL);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


class Notebook:
    def __init__(self, folder: str | Path, db_path: str | Path | None = None):
        self.folder = Path(folder).resolve()
        self.db_path = Path(db_path) if db_path else db_path_for(self.folder)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.lock:
            self.db.executescript(SCHEMA)
            self.db.commit()

    def close(self):
        with self.lock:
            self.db.close()

    # ---------------------------------------------------------- 조회
    def files(self) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute(
                "SELECT f.*, m.memo, m.size AS memo_size, m.mtime AS memo_mtime FROM files f "
                "LEFT JOIN memos m ON m.rel=f.rel ORDER BY f.rel").fetchall()

    def file(self, rel: str):
        with self.lock:
            return self.db.execute(
                "SELECT f.*, m.memo, m.size AS memo_size, m.mtime AS memo_mtime FROM files f "
                "LEFT JOIN memos m ON m.rel=f.rel WHERE f.rel=?", (rel,)).fetchone()

    def chunks(self) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute(
                "SELECT c.id, c.rel, c.loc, c.text, c.src, c.emb, f.name, f.status FROM chunks c "
                "JOIN files f ON f.rel=c.rel").fetchall()

    def file_chunks(self, rel: str) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute("SELECT id, loc, text, src FROM chunks WHERE rel=? ORDER BY id", (rel,)).fetchall()

    def abspath(self, rel: str) -> Path:
        return self.folder / rel

    def get_meta(self, k: str, default: str = "") -> str:
        with self.lock:
            r = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return r["v"] if r else default

    def set_meta(self, k: str, v: str):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO meta(k, v) VALUES(?, ?)", (k, v))
            self.db.commit()

    # ---------------------------------------------------------- 메모
    @staticmethod
    def memo_is_stale(row) -> bool:
        return bool(row["memo"]) and (row["memo_size"] != row["size"] or abs((row["memo_mtime"] or 0) - row["mtime"]) > 1)

    def set_memo(self, rel: str, memo: str):
        memo = memo.strip()
        with self.lock:
            f = self.db.execute("SELECT * FROM files WHERE rel=?", (rel,)).fetchone()
            if f is None:
                raise KeyError(rel)
            self.db.execute("DELETE FROM chunks WHERE rel=? AND src='memo'", (rel,))
            if memo:
                self.db.execute("INSERT OR REPLACE INTO memos(rel, name, size, mtime, memo, updated) VALUES(?,?,?,?,?,?)",
                                (rel, f["name"], f["size"], f["mtime"], memo, time.time()))
                self.db.execute("INSERT INTO chunks(rel, loc, text, src) VALUES(?,?,?,?)", (rel, "사용자 메모", memo, "memo"))
            else:
                self.db.execute("DELETE FROM memos WHERE rel=?", (rel,))
            self.db.commit()

    def _migrate_memo(self, rel: str, name: str, size: int):
        """이름 변경/이동된 파일: 원래 경로가 사라진 메모 중 이름·크기가 같은 것을 새 경로로 옮긴다."""
        existing = self.db.execute("SELECT 1 FROM memos WHERE rel=?", (rel,)).fetchone()
        if existing:
            return
        orphans = self.db.execute(
            "SELECT m.rel FROM memos m LEFT JOIN files f ON f.rel=m.rel WHERE f.rel IS NULL AND m.size=? "
            "ORDER BY (m.name=?) DESC", (size, name)).fetchall()
        ext = Path(name).suffix.lower()
        orphans = [o for o in orphans if Path(o["rel"]).suffix.lower() == ext]
        if orphans:
            self.db.execute("UPDATE memos SET rel=? WHERE rel=?", (rel, orphans[0]["rel"]))

    # ---------------------------------------------------------- 스캔/색인
    def _walk(self):
        for root, dirs, names in os.walk(self.folder):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not d.startswith("~"))
            for n in sorted(names):
                if n.startswith((".", "~$")) or n.lower() in SKIP_NAMES:
                    continue
                p = Path(root) / n
                if p.suffix.lower() not in loaders.SUPPORTED_EXT:
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                yield p.relative_to(self.folder).as_posix(), p, st.st_size, st.st_mtime

    def scan(self, conn: Conn | None = None, progress: Callable[[int, int, str], None] | None = None,
             stop: threading.Event | None = None) -> dict:
        """폴더를 훑어 새로 생기거나 바뀐 파일만 다시 색인한다. 결과 통계를 돌려준다."""
        conn = conn or Conn()
        progress = progress or (lambda *a: None)
        stop = stop or threading.Event()
        current = {rel: (p, size, mtime) for rel, p, size, mtime in self._walk()}
        with self.lock:
            known = {r["rel"]: (r["size"], r["mtime"]) for r in self.db.execute("SELECT rel, size, mtime FROM files")}
            removed = set(known) - set(current)
            for rel in removed:
                self.db.execute("DELETE FROM files WHERE rel=?", (rel,))
                self.db.execute("DELETE FROM chunks WHERE rel=?", (rel,))
            self.db.commit()
        todo = [rel for rel, (_, size, mtime) in current.items()
                if rel not in known or known[rel][0] != size or abs(known[rel][1] - mtime) > 1]
        stats = {"total": len(current), "updated": 0, "removed": len(removed), "drm": 0, "errors": []}
        for i, rel in enumerate(todo, 1):
            if stop.is_set():
                break
            p, size, mtime = current[rel]
            progress(i, len(todo), f"읽는 중: {rel}")
            self._index_file(rel, p, size, mtime, conn)
            stats["updated"] += 1
        # 미디어 설명(비전 모델) → 임베딩 순서로 처리
        if conn.vision_model and not stop.is_set():
            try:
                self.describe_media(conn, progress, stop)
            except llm.LLMError as e:
                stats["errors"].append(str(e)[:200])
        if conn.embed_model and not stop.is_set():
            try:
                self.embed_pending(conn, progress, stop)
            except llm.LLMError as e:
                stats["errors"].append(f"임베딩 실패(키워드 검색만 사용): {e}")
        with self.lock:
            stats["drm"] = self.db.execute("SELECT COUNT(*) FROM files WHERE status='drm'").fetchone()[0]
        return stats

    def _index_file(self, rel: str, p: Path, size: int, mtime: float, conn: Conn):
        res = loaders.load(p)
        chunks = chunk_segments(res.segments) if res.status == loaders.OK else []
        name = p.name
        with self.lock:
            self.db.execute("DELETE FROM chunks WHERE rel=?", (rel,))
            self.db.execute(
                "INSERT OR REPLACE INTO files(rel, name, ext, kind, size, mtime, status, reason, n_chunks, caption, indexed_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,'',?)",
                (rel, name, p.suffix.lower(), loaders.kind_of(p), size, mtime, res.status, res.reason, len(chunks), time.time()))
            self.db.executemany("INSERT INTO chunks(rel, loc, text, src) VALUES(?,?,?,'text')",
                                [(rel, loc, t) for loc, t in chunks])
            if res.status != loaders.OK:
                # 내용을 못 읽는 파일은 제목(파일명/경로)으로라도 찾을 수 있게 한다
                label = STATUS_LABEL.get(res.status, res.status)
                self.db.execute("INSERT INTO chunks(rel, loc, text, src) VALUES(?,?,?,'title')",
                                (rel, "파일 제목", f"파일명: {name}\n경로: {rel}\n상태: {label} — 내용은 읽을 수 없음"))
            self._migrate_memo(rel, name, size)
            m = self.db.execute("SELECT memo FROM memos WHERE rel=?", (rel,)).fetchone()
            if m and m["memo"]:
                self.db.execute("INSERT INTO chunks(rel, loc, text, src) VALUES(?,?,?,'memo')", (rel, "사용자 메모", m["memo"]))
            self.db.commit()

    def describe_media(self, conn: Conn, progress=None, stop=None):
        """비전 모델로 이미지(동영상은 ffmpeg가 있을 때 대표 프레임)를 설명해 검색 가능하게 만든다."""
        with self.lock:
            rows = self.db.execute("SELECT rel FROM files WHERE status IN ('image','video') AND caption=''").fetchall()
        for i, r in enumerate(rows, 1):
            if stop is not None and stop.is_set():
                return
            rel = r["rel"]
            if progress:
                progress(i, len(rows), f"이미지 설명 생성: {rel}")
            p = self.abspath(rel)
            if p.suffix.lower() in loaders.IMAGE_EXT:
                img = loaders.image_for_vision(p)
                images = [img] if img else []
            else:
                images = loaders.extract_video_frames(p)
            if not images:
                continue
            content = [{"type": "text", "text": (
                "이 이미지(동영상이면 대표 장면들)에 무엇이 있는지 한국어로 3~6문장으로 설명하세요. "
                "보이는 글자, 숫자, 표, 도표 내용은 그대로 적으세요.")}]
            for b in images:
                content.append({"type": "image_url",
                                "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(b).decode()}})
            try:
                cap = llm.strip_think(llm.chat(conn.base_url, conn.api_key, conn.vision_model,
                                               [{"role": "user", "content": content}], stream=False, timeout=600,
                                               num_ctx=min(conn.context_tokens, 16384)))
            except llm.LLMError as e:
                if i == 1 or "image" in str(e).lower() or "vision" in str(e).lower() or "multimodal" in str(e).lower():
                    raise llm.LLMError(f"비전 모델이 이미지를 처리하지 못했습니다(이미지는 메모로 대신): {e}") from e
                continue
            if cap:
                with self.lock:
                    self.db.execute("UPDATE files SET caption=? WHERE rel=?", (cap, rel))
                    self.db.execute("DELETE FROM chunks WHERE rel=? AND src='caption'", (rel,))
                    self.db.execute("INSERT INTO chunks(rel, loc, text, src) VALUES(?,?,?,'caption')",
                                    (rel, "AI 이미지 설명", cap))
                    self.db.commit()

    def embed_pending(self, conn: Conn, progress=None, stop=None, batch: int = 16):
        if not conn.embed_model:
            return
        with self.lock:
            if self.get_meta("embed_model") != conn.embed_model:
                self.db.execute("UPDATE chunks SET emb=NULL")
                self.db.commit()
                self.set_meta("embed_model", conn.embed_model)
            rows = self.db.execute("SELECT c.id, c.text, c.loc, f.name FROM chunks c JOIN files f ON f.rel=c.rel "
                                   "WHERE c.emb IS NULL").fetchall()
        for s in range(0, len(rows), batch):
            if stop is not None and stop.is_set():
                return
            part = rows[s:s + batch]
            if progress:
                progress(s + len(part), len(rows), "임베딩 계산 중")
            vecs = llm.embed(conn.base_url, conn.api_key, conn.embed_model,
                             [f"{r['name']} {r['loc']}\n{r['text']}"[:2000] for r in part])
            with self.lock:
                self.db.executemany("UPDATE chunks SET emb=? WHERE id=?",
                                    [(np.asarray(v, dtype=np.float32).tobytes(), r["id"]) for v, r in zip(vecs, part)])
                self.db.commit()
