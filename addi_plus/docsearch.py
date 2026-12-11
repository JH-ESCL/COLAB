"""문서 검색(RAG): 폴더 색인, 한국어 하이브리드 검색, 출처가 붙은 답변용 프롬프트.

FolderNotebook(같은 저장소)의 색인·검색 방식을 ADDi+로 옮겨 여러 폴더를 한 DB에서 다룬다.
- 색인: loaders로 글자를 뽑고(PDF·Word·PPT·Excel·한글·텍스트) 700자 조각으로 나눈다.
  바뀐 파일만 다시 읽고(크기·수정 시각), 사라진 파일은 색인에서 뺀다.
- 임베딩: 서버의 '문서 검색(임베딩)' 역할 모델(bge-m3 등). 없거나 실패하면 키워드 검색만 쓴다.
- 검색: 한국어 2-gram BM25 + 벡터 유사도를 RRF로 합친다. 외부 DB 없이 SQLite + numpy로 동작한다.
"""
from __future__ import annotations

import fnmatch
import json
import math
import os
import re
import sqlite3
import threading
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

import llm
import loaders

STATUS_LABEL = {
    loaders.OK: "색인됨", loaders.DRM: "DRM", loaders.IMAGE: "이미지", loaders.VIDEO: "동영상",
    loaders.EMPTY: "글자 없음", loaders.UNSUPPORTED: "미지원",
}
SKIP_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}
DEFAULT_SETTINGS = {"exclude": ["node_modules", "__pycache__", "*.tmp"], "max_mb": 50}


# ================================================================ 조각 나누기
def _units(text: str, size: int) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n", text) if p.strip()]
    out = []
    for p in paras:
        if len(p) <= size:
            out.append(p)
            continue
        # 긴 문단은 문장 단위로(한국어 '다.'·'요.' 포함), 그래도 길면 글자 수로 자른다
        sents = re.split(r"(?<=[.!?。])\s+|(?<=다\.)\s*|(?<=요\.)\s*", p)
        buf = ""
        for s in sents:
            if not s:
                continue
            while len(s) > size:
                if buf:
                    out.append(buf)
                    buf = ""
                out.append(s[:size])
                s = s[size:]
            if len(buf) + len(s) + 1 > size and buf:
                out.append(buf)
                buf = s
            else:
                buf = (buf + " " + s).strip()
        if buf:
            out.append(buf)
    return out


def chunk_segments(segments: list[tuple[str, str]], size: int = 700, overlap: int = 120) -> list[tuple[str, str]]:
    """[(위치, 텍스트)] → [(위치, 조각)]. 조각 사이에 overlap 글자만큼 앞 내용을 겹친다."""
    chunks = []
    for loc, text in segments:
        buf = ""
        for u in _units(text, size):
            if buf and len(buf) + len(u) + 1 > size:
                chunks.append((loc, buf))
                tail = buf[-overlap:] if overlap else ""
                cut = tail.find(" ")
                tail = tail[cut + 1:] if 0 <= cut < len(tail) - 1 else tail
                buf = (tail + "\n" + u) if tail else u
            else:
                buf = (buf + "\n" + u) if buf else u
        if buf.strip():
            chunks.append((loc, buf))
    return chunks


# ================================================================ 검색
_WORD = re.compile(r"[0-9A-Za-z]+(?:[.,][0-9]+)*|[가-힣]+|[一-鿿぀-ヿ]+")


def tokenize(text: str) -> list[str]:
    """영문·숫자는 단어, 한글·한자는 2글자씩(조사가 붙어도 찾히게)."""
    toks = []
    for w in _WORD.findall(text.lower()):
        if w[0].isascii() or len(w) == 1:
            toks.append(w)
        else:
            toks.extend(w[i:i + 2] for i in range(len(w) - 1))
    return toks


@dataclass
class Hit:
    id: int
    path: str
    root: str
    name: str
    loc: str
    text: str
    src: str
    status: str
    score: float


class Retriever:
    def __init__(self, rows):
        self.rows = [dict(r) for r in rows]
        self.n = len(self.rows)
        self.postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        self.doclen = []
        for i, r in enumerate(self.rows):
            toks = tokenize(f"{r['name']} {r['loc']} {r['text']}")
            self.doclen.append(len(toks))
            for t, c in Counter(toks).items():
                self.postings[t].append((i, c))
        self.avgdl = (sum(self.doclen) / self.n) if self.n else 1.0
        self.matrix = None
        embs = [r.get("emb") for r in self.rows]
        dims = {len(e) // 4 for e in embs if e}
        if len(dims) == 1:              # 일부만 임베딩돼 있어도 있는 것끼리는 벡터 검색
            d = dims.pop()
            m = np.zeros((self.n, d), dtype=np.float32)
            for i, e in enumerate(embs):
                if e:
                    m[i] = np.frombuffer(e, dtype=np.float32)
            m /= np.linalg.norm(m, axis=1, keepdims=True) + 1e-9
            self.matrix = m
        self.has_vectors = self.matrix is not None

    def bm25(self, query: str, k1: float = 1.4, b: float = 0.75) -> dict[int, float]:
        scores: dict[int, float] = defaultdict(float)
        for t in set(tokenize(query)):
            plist = self.postings.get(t)
            if not plist:
                continue
            idf = math.log(1 + (self.n - len(plist) + 0.5) / (len(plist) + 0.5))
            for i, tf in plist:
                dl = self.doclen[i]
                scores[i] += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * dl / self.avgdl))
        return scores

    def _hit(self, i: int, score: float) -> Hit:
        r = self.rows[i]
        return Hit(r["id"], r["path"], r["root"], r["name"], r["loc"], r["text"], r["src"], r["status"], score)

    def search(self, query: str, k: int = 8, query_vec=None, roots: set[str] | None = None,
               per_file_cap: int | None = 4) -> list[Hit]:
        if not self.n:
            return []
        ok = (lambda i: self.rows[i]["root"] in roots) if roots is not None else (lambda i: True)
        pool = max(50, k * 2)
        kw = sorted(((s, i) for i, s in self.bm25(query).items() if ok(i)), reverse=True)[:pool]
        ranks: dict[int, float] = defaultdict(float)
        for r, (_, i) in enumerate(kw):
            ranks[i] += 1 / (60 + r)
        if query_vec is not None and self.matrix is not None and len(query_vec) == self.matrix.shape[1]:
            q = np.asarray(query_vec, dtype=np.float32)
            q /= np.linalg.norm(q) + 1e-9
            sims = self.matrix @ q
            order = [int(i) for i in np.argsort(-sims)[:pool * 4] if ok(int(i)) and sims[int(i)] > 0][:pool]
            for r, i in enumerate(order):
                ranks[i] += 1 / (60 + r)
        hits, per_file = [], defaultdict(int)
        for i, sc in sorted(ranks.items(), key=lambda x: -x[1]):
            path = self.rows[i]["path"]
            if per_file_cap and per_file[path] >= per_file_cap:   # 한 파일이 결과를 독차지하지 않게
                continue
            per_file[path] += 1
            hits.append(self._hit(i, sc))
            if len(hits) >= k:
                break
        return hits


# ================================================================ 색인 DB
@dataclass
class Conn:
    base_url: str = ""
    api_key: str = ""
    embed_model: str = ""


SCHEMA = """
CREATE TABLE IF NOT EXISTS roots(path TEXT PRIMARY KEY, added REAL, last_scan REAL DEFAULT 0, error TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, root TEXT, name TEXT, ext TEXT, size INTEGER, mtime REAL,
    status TEXT, reason TEXT, n_chunks INTEGER DEFAULT 0, indexed_at REAL);
CREATE INDEX IF NOT EXISTS files_root ON files(root);
CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT, loc TEXT, text TEXT, src TEXT, emb BLOB);
CREATE INDEX IF NOT EXISTS chunks_path ON chunks(path);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


def norm_path(p: str | Path) -> str:
    return str(Path(p).expanduser().resolve())


def _inside(child: str, parent: str) -> bool:
    c, p = os.path.normcase(child), os.path.normcase(parent)
    return c == p or c.startswith(p.rstrip("\\/") + os.sep)


class DocIndex:
    """여러 폴더의 문서를 한 SQLite 파일(docsearch.db)에 색인한다."""

    def __init__(self, home: Path):
        self.db_path = Path(home) / "docsearch.db"
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.lock:
            self.db.executescript(SCHEMA)
            self.db.commit()
        self.version = 0                # 색인이 바뀔 때마다 올라감 → 검색기 캐시 무효화
        self._ret: tuple[int, Retriever] | None = None
        self.job = {"running": False, "phase": "", "done": 0, "total": 0, "msg": "", "stats": None, "error": ""}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def close(self):
        self.stop()
        with self.lock:
            self.db.close()

    # ---------------------------------------------------------- 설정
    def get_meta(self, k: str, default: str = "") -> str:
        with self.lock:
            r = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return r["v"] if r else default

    def set_meta(self, k: str, v: str):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO meta(k, v) VALUES(?, ?)", (k, v))
            self.db.commit()

    def settings(self) -> dict:
        try:
            s = json.loads(self.get_meta("settings", "{}"))
        except ValueError:
            s = {}
        return {**DEFAULT_SETTINGS, **{k: v for k, v in s.items() if k in DEFAULT_SETTINGS}}

    def update_settings(self, d: dict) -> dict:
        s = self.settings()
        if "exclude" in d:
            ex = d["exclude"]
            if isinstance(ex, str):
                ex = re.split(r"[,\n]", ex)
            s["exclude"] = [x.strip() for x in ex if isinstance(x, str) and x.strip()][:50]
        if "max_mb" in d:
            s["max_mb"] = max(1, min(1000, int(d["max_mb"])))
        self.set_meta("settings", json.dumps(s, ensure_ascii=False))
        return s

    # ---------------------------------------------------------- 폴더
    def roots(self) -> list[dict]:
        with self.lock:
            rows = self.db.execute(
                "SELECT r.*, (SELECT COUNT(*) FROM files f WHERE f.root=r.path) AS n_files, "
                "(SELECT COUNT(*) FROM files f WHERE f.root=r.path AND f.status='ok') AS n_ok, "
                "(SELECT COUNT(*) FROM files f WHERE f.root=r.path AND f.status='drm') AS n_drm, "
                "(SELECT COALESCE(SUM(n_chunks),0) FROM files f WHERE f.root=r.path) AS n_chunks "
                "FROM roots r ORDER BY r.added").fetchall()
        return [dict(r, name=Path(r["path"]).name or r["path"], exists=Path(r["path"]).is_dir()) for r in rows]

    def add_root(self, path: str) -> dict:
        if not path or not str(path).strip():
            raise ValueError("폴더 경로를 입력하세요.")
        p = norm_path(str(path).strip().strip('"'))
        if not Path(p).is_dir():
            raise ValueError(f"폴더를 찾을 수 없습니다: {p}")
        for r in self.roots():
            if _inside(p, r["path"]):
                raise ValueError(f"이미 등록된 폴더 안에 있습니다: {r['path']}")
            if _inside(r["path"], p):
                raise ValueError(f"이 폴더 안에 이미 등록된 폴더가 있습니다: {r['path']} (먼저 빼고 추가하세요)")
        with self.lock:
            self.db.execute("INSERT INTO roots(path, added) VALUES(?, ?)", (p, time.time()))
            self.db.commit()
        return {"path": p}

    def remove_root(self, path: str):
        with self.lock:
            self.db.execute("DELETE FROM chunks WHERE path IN (SELECT path FROM files WHERE root=?)", (path,))
            self.db.execute("DELETE FROM files WHERE root=?", (path,))
            n = self.db.execute("DELETE FROM roots WHERE path=?", (path,)).rowcount
            self.db.commit()
            self.version += 1
        if not n:
            raise ValueError("등록되지 않은 폴더입니다.")

    # ---------------------------------------------------------- 스캔/색인
    def _walk(self, root: str, settings: dict):
        ex = settings["exclude"]
        max_bytes = settings["max_mb"] * 1024 * 1024
        base = Path(root)

        def excluded(name: str, rel: str) -> bool:
            return any(fnmatch.fnmatch(name.lower(), pat.lower()) or fnmatch.fnmatch(rel.lower(), pat.lower())
                       for pat in ex)
        for cur, dirs, names in os.walk(root):
            relcur = Path(cur).relative_to(base).as_posix()
            dirs[:] = sorted(d for d in dirs if not d.startswith((".", "~", "$"))
                             and not excluded(d, f"{relcur}/{d}".lstrip("./")))
            for n in sorted(names):
                if n.startswith((".", "~$")) or n.lower() in SKIP_NAMES:
                    continue
                p = Path(cur) / n
                if p.suffix.lower() not in loaders.SUPPORTED_EXT or excluded(n, p.relative_to(base).as_posix()):
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                if st.st_size > max_bytes:
                    continue
                yield str(p), p, st.st_size, st.st_mtime

    def start_scan(self, conn: Conn, roots: list[str] | None = None) -> bool:
        """백그라운드로 색인한다. 이미 돌고 있으면 False."""
        with self.lock:
            if self.job["running"]:
                return False
            self._stop.clear()
            self.job = {"running": True, "phase": "scan", "done": 0, "total": 0, "msg": "폴더를 살펴보는 중…",
                        "stats": None, "error": ""}

        def run():
            try:
                stats = self.scan(conn, roots, progress=self._progress, stop=self._stop)
                self.job.update(stats=stats, msg="중지됨" if self._stop.is_set() else "완료")
            except Exception as e:  # noqa: BLE001
                self.job.update(error=str(e)[:300], msg="오류")
            finally:
                self.job["running"] = False
        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()

    def wait(self, timeout: float = 60) -> bool:
        t = self._thread
        if t:
            t.join(timeout)
        return not self.job["running"]

    def _progress(self, phase: str, done: int, total: int, msg: str):
        self.job.update(phase=phase, done=done, total=total, msg=msg)

    def scan(self, conn: Conn | None = None, roots: list[str] | None = None,
             progress: Callable[[str, int, int, str], None] | None = None,
             stop: threading.Event | None = None) -> dict:
        """새로 생기거나 바뀐 파일만 다시 색인하고, 사라진 파일은 뺀다."""
        conn = conn or Conn()
        progress = progress or (lambda *a: None)
        stop = stop or threading.Event()
        settings = self.settings()
        targets = [r["path"] for r in self.roots() if roots is None or r["path"] in roots]
        stats = {"total": 0, "updated": 0, "removed": 0, "drm": 0, "missing_roots": [], "errors": []}
        for root in targets:
            if stop.is_set():
                break
            if not Path(root).is_dir():
                # 네트워크 드라이브가 끊겼거나 USB를 뺀 경우: 색인은 지우지 않고 그대로 둔다
                stats["missing_roots"].append(root)
                with self.lock:
                    self.db.execute("UPDATE roots SET error=? WHERE path=?", ("폴더를 찾을 수 없음", root))
                    self.db.commit()
                continue
            progress("scan", 0, 0, f"살펴보는 중: {Path(root).name}")
            current = {path: (p, size, mtime) for path, p, size, mtime in self._walk(root, settings)}
            with self.lock:
                known = {r["path"]: (r["size"], r["mtime"])
                         for r in self.db.execute("SELECT path, size, mtime FROM files WHERE root=?", (root,))}
                removed = set(known) - set(current)
                for path in removed:
                    self.db.execute("DELETE FROM files WHERE path=?", (path,))
                    self.db.execute("DELETE FROM chunks WHERE path=?", (path,))
                self.db.commit()
                if removed:
                    self.version += 1
            todo = [path for path, (_, size, mtime) in current.items()
                    if path not in known or known[path][0] != size or abs(known[path][1] - mtime) > 1]
            stats["total"] += len(current)
            stats["removed"] += len(removed)
            for i, path in enumerate(todo, 1):
                if stop.is_set():
                    break
                p, size, mtime = current[path]
                progress("read", i, len(todo), f"읽는 중: {p.name}")
                try:
                    self._index_file(root, path, p, size, mtime)
                except Exception as e:  # noqa: BLE001 — 한 파일 때문에 전체가 멈추지 않게
                    stats["errors"].append(f"{p.name}: {e}"[:200])
                    continue
                stats["updated"] += 1
            if not stop.is_set():
                with self.lock:
                    self.db.execute("UPDATE roots SET last_scan=?, error='' WHERE path=?", (time.time(), root))
                    self.db.commit()
        if conn.embed_model and not stop.is_set():
            try:
                self.embed_pending(conn, progress, stop)
            except llm.LLMError as e:
                stats["errors"].append(f"임베딩 실패(키워드 검색만 사용): {e}"[:300])
        with self.lock:
            stats["drm"] = self.db.execute("SELECT COUNT(*) FROM files WHERE status='drm'").fetchone()[0]
        return stats

    def _index_file(self, root: str, path: str, p: Path, size: int, mtime: float):
        res = loaders.load(p)
        chunks = chunk_segments(res.segments) if res.status == loaders.OK else []
        with self.lock:
            self.db.execute("DELETE FROM chunks WHERE path=?", (path,))
            self.db.execute(
                "INSERT OR REPLACE INTO files(path, root, name, ext, size, mtime, status, reason, n_chunks, indexed_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (path, root, p.name, p.suffix.lower(), size, mtime, res.status, res.reason, len(chunks), time.time()))
            self.db.executemany("INSERT INTO chunks(path, loc, text, src) VALUES(?,?,?,'text')",
                                [(path, loc, t) for loc, t in chunks])
            if res.status != loaders.OK:
                # 내용을 못 읽는 파일(DRM·이미지·스캔본)도 파일 이름으로는 찾을 수 있게 한다
                label = STATUS_LABEL.get(res.status, res.status)
                rel = Path(path).relative_to(root).as_posix()
                self.db.execute("INSERT INTO chunks(path, loc, text, src) VALUES(?,?,?,'title')",
                                (path, "파일 제목", f"파일명: {p.name}\n경로: {rel}\n상태: {label} — 내용은 읽을 수 없음"))
            self.db.commit()
            self.version += 1

    def embed_pending(self, conn: Conn, progress=None, stop=None, batch: int = 16):
        if not conn.embed_model:
            return
        with self.lock:
            if self.get_meta("embed_model") != conn.embed_model:   # 모델이 바뀌면 벡터만 다시 만든다
                self.db.execute("UPDATE chunks SET emb=NULL")
                self.db.commit()
                self.set_meta("embed_model", conn.embed_model)
                self.version += 1
            rows = self.db.execute("SELECT c.id, c.text, c.loc, f.name FROM chunks c JOIN files f ON f.path=c.path "
                                   "WHERE c.emb IS NULL").fetchall()
        for s in range(0, len(rows), batch):
            if stop is not None and stop.is_set():
                return
            part = rows[s:s + batch]
            if progress:
                progress("embed", s + len(part), len(rows), "의미 검색용 임베딩 계산 중")
            vecs = llm.embed(conn.base_url, conn.api_key, conn.embed_model,
                             [f"{r['name']} {r['loc']}\n{r['text']}"[:2000] for r in part])
            if len(vecs) != len(part):
                raise llm.LLMError("임베딩 서버 응답 개수가 맞지 않습니다.")
            with self.lock:
                self.db.executemany("UPDATE chunks SET emb=? WHERE id=?",
                                    [(np.asarray(v, dtype=np.float32).tobytes(), r["id"]) for v, r in zip(vecs, part)])
                self.db.commit()
                self.version += 1

    # ---------------------------------------------------------- 조회·검색
    def counts(self) -> dict:
        with self.lock:
            r = self.db.execute("SELECT (SELECT COUNT(*) FROM files) AS files, (SELECT COUNT(*) FROM chunks) AS chunks, "
                                "(SELECT COUNT(*) FROM chunks WHERE emb IS NOT NULL) AS embedded").fetchone()
        return dict(r)

    def retriever(self) -> Retriever:
        with self.lock:
            if self._ret and self._ret[0] == self.version:
                return self._ret[1]
            ver = self.version
            rows = self.db.execute(
                "SELECT c.id, c.path, c.loc, c.text, c.src, c.emb, f.name, f.status, f.root FROM chunks c "
                "JOIN files f ON f.path=c.path ORDER BY c.id").fetchall()
        ret = Retriever(rows)
        with self.lock:
            self._ret = (ver, ret)
        return ret

    def query_vec(self, conn: Conn, query: str):
        if not conn.embed_model or not self.retriever().has_vectors:
            return None
        try:
            return llm.embed(conn.base_url, conn.api_key, conn.embed_model, [query[:2000]], timeout=30)[0]
        except (llm.LLMError, IndexError):
            return None                   # 임베딩 서버가 안 되면 키워드 검색만

    def search(self, query: str, conn: Conn | None = None, k: int = 8, roots: list[str] | None = None) -> list[Hit]:
        conn = conn or Conn()
        return self.retriever().search(query, k=k, query_vec=self.query_vec(conn, query),
                                       roots=set(roots) if roots else None)

    def chunk(self, cid: int) -> dict | None:
        with self.lock:
            r = self.db.execute("SELECT c.id, c.path, c.loc, c.text, c.src, f.name, f.status, f.root FROM chunks c "
                                "JOIN files f ON f.path=c.path WHERE c.id=?", (cid,)).fetchone()
        return dict(r) if r else None

    def has_file(self, path: str) -> bool:
        with self.lock:
            return self.db.execute("SELECT 1 FROM files WHERE path=?", (path,)).fetchone() is not None


# ================================================================ 답변 프롬프트·출처
SYSTEM_PROMPT = """당신은 사용자가 등록한 폴더의 문서만을 근거로 답하는 문서 검색 도우미입니다.
[자료]에는 질문과 관련된 문서 조각들이 들어 있습니다(문서가 적으면 문서 전체).

규칙:
1. 반드시 [자료]에 있는 내용만 사용하세요. 자료에 없는 내용은 추측하거나 지어내지 마세요.
2. 문장마다 근거가 된 자료 번호를 [1], [2]처럼 붙이세요. 여러 개면 [1][3]처럼 붙이세요.
3. 자료에서 답을 찾을 수 없으면 "등록한 폴더의 문서에서 해당 내용을 찾을 수 없습니다."라고 답하세요.
4. '파일 제목' 자료는 DRM 등으로 내용을 읽을 수 없는 파일입니다. 관련 있어 보이면 "관련 파일로 '파일명'이 있지만 내용은 확인할 수 없습니다(직접 열어 확인 필요)."처럼 안내만 하세요.
5. 한국어로, 핵심부터 간결하고 논리적으로 답하세요. 필요하면 목록이나 표를 쓰세요."""

CHARS_PER_TOKEN = 1.3   # 한국어 위주 문서 기준의 보수적 추정
OUTPUT_RESERVE = 8192   # 답변(+생각 과정)용으로 남겨 둘 토큰
PROMPT_OVERHEAD = 1500


def source_label(h: Hit) -> str:
    parts = [h.name] + ([h.loc] if h.loc and h.src == "text" else [])
    tag = "DRM 파일 · 파일 제목" if h.status == "drm" else ("파일 제목" if h.src == "title" else "원문")
    return f"{' · '.join(parts)} ({tag})"


def context_budget(ctx_tokens: int, reserve: int = OUTPUT_RESERVE) -> int:
    """모델 컨텍스트(토큰) → 자료로 넣을 수 있는 글자 수."""
    usable = max(1500, ctx_tokens - reserve - PROMPT_OVERHEAD)
    return int(usable * CHARS_PER_TOKEN)


def build_context(retriever: Retriever, query: str, budget: int, roots: set[str] | None = None,
                  query_vec=None) -> tuple[list[Hit], str]:
    """고른 폴더 전체가 예산 안에 들어가면 통째로('전체'), 넘치면 관련도 높은 조각부터('관련')."""
    rows = [i for i, r in enumerate(retriever.rows) if roots is None or r["root"] in roots]
    total = sum(len(retriever.rows[i]["text"]) + 40 for i in rows)
    if total <= budget:
        return [retriever._hit(i, 0.0) for i in sorted(rows, key=lambda i: (retriever.rows[i]["path"], retriever.rows[i]["id"]))], "전체"
    cands = retriever.search(query, k=max(20, budget // 300), query_vec=query_vec, roots=roots, per_file_cap=None)
    picked, used = [], 0
    for h in cands:
        n = len(h.text) + 40
        if used + n > budget:
            continue
        picked.append(h)
        used += n
    order = {r["id"]: i for i, r in enumerate(retriever.rows)}
    picked.sort(key=lambda h: (h.path, order.get(h.id, 0)))   # 읽기 좋게 문서·위치 순으로
    return picked, "관련"


def build_messages(question: str, hits: list[Hit], history: list | None = None, max_history: int = 3) -> list[dict]:
    blocks = [f"[{n}] 출처: {source_label(h)}\n{h.text.strip()}" for n, h in enumerate(hits, 1)]
    context = "\n\n".join(blocks) if blocks else "(관련 자료를 찾지 못했습니다)"
    msgs = [{"role": "system", "content": SYSTEM_PROMPT}]
    for qa in (history or [])[-max_history:]:
        if isinstance(qa, (list, tuple)) and len(qa) == 2:
            msgs.append({"role": "user", "content": str(qa[0])[:2000]})
            msgs.append({"role": "assistant", "content": strip_citations(str(qa[1]))[:4000]})
    msgs.append({"role": "user", "content": f"[자료]\n{context}\n\n[질문]\n{question}"})
    return msgs


CITE_RE = re.compile(r"\[(\d{1,3})\]")
_MULTI = re.compile(r"\[(\d{1,3}(?:\s*[,，、]\s*\d{1,3})+)\]")
_RANGE = re.compile(r"\[(\d{1,3})\s*[-–~]\s*(\d{1,3})\]")


def normalize_citations(text: str) -> str:
    """'[1, 3]' → '[1][3]', '[2-4]' → '[2][3][4]' (모델마다 출처 표기가 달라도 클릭되게)."""
    text = _MULTI.sub(lambda m: "".join(f"[{x.strip()}]" for x in re.split(r"[,，、]", m.group(1))), text)
    return _RANGE.sub(lambda m: "".join(f"[{k}]" for k in range(int(m.group(1)), min(int(m.group(2)), int(m.group(1)) + 10) + 1))
                      if int(m.group(2)) >= int(m.group(1)) else m.group(0), text)


def strip_citations(text: str) -> str:
    return CITE_RE.sub("", text)


def cited_numbers(text: str, n_sources: int) -> list[int]:
    seen = []
    for m in CITE_RE.finditer(text):
        k = int(m.group(1))
        if 1 <= k <= n_sources and k not in seen:
            seen.append(k)
    return seen


def search_query(question: str, history: list | None) -> str:
    """후속 질문('그럼 4분기는?')도 검색되도록 직전 질문을 덧붙인다."""
    if history and len(question) < 40 and isinstance(history[-1], (list, tuple)) and history[-1]:
        return str(history[-1][0])[:300] + " " + question
    return question


def hit_json(h: Hit, n: int | None = None, snippet: int = 400) -> dict:
    d = {"id": h.id, "path": h.path, "root": h.root, "name": h.name, "loc": h.loc, "src": h.src,
         "status": h.status, "score": round(h.score, 5), "text": h.text[:snippet]}
    if n is not None:
        d["n"] = n
    return d
