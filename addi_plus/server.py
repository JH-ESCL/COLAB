"""ADDi+ 로컬 서버: 127.0.0.1에서만 열리는 JSON/SSE API + 웹 화면 제공.

모든 /api 요청은 X-ADDi-Token 헤더(또는 ?k=)가 맞아야 한다. 토큰은 index.html에만 심어 주므로
같은 PC의 다른 웹페이지나 앱 탭(샌드박스 iframe)은 API를 직접 부를 수 없다.
"""
from __future__ import annotations

import base64
import json
import mimetypes
import re
import secrets
import tempfile
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

import agent
import llm
import loaders
import roles as R
from store import AUTHOR, VERSION, Apps, Config, Store, app_home, html_meta, resource_dir

# 윈도우 레지스트리가 .js를 text/plain 등으로 잘못 알려 주는 경우가 있어 웹 형식은 직접 정한다(nosniff 때문에 중요)
for _ext, _type in ((".js", "application/javascript"), (".mjs", "application/javascript"), (".css", "text/css"),
                    (".html", "text/html"), (".htm", "text/html"), (".svg", "image/svg+xml"), (".json", "application/json"),
                    (".png", "image/png"), (".webp", "image/webp"), (".md", "text/markdown"), (".csv", "text/csv"),
                    (".wasm", "application/wasm"), (".woff2", "font/woff2")):
    mimetypes.add_type(_type, _ext)

MAX_UPLOAD = 60 * 1024 * 1024
MAX_FILE_CHARS = 120_000
SYSTEM_PROMPT = (
    "당신은 ADDi+ 사내 AI 도우미입니다. 사용자의 언어(기본 한국어)로 정확하고 간결하게 답하세요. "
    "모르는 내용은 지어내지 말고 모른다고 말하세요. 코드·표·목록은 마크다운으로 정리하세요. "
    "첨부 파일이 있으면 그 내용을 근거로 답하고, 파일에 없는 내용은 구분해서 말하세요.\n오늘 날짜: {today}"
)
IMAGE_PROMPT_REWRITE = (
    "다음 요청을 이미지 생성 모델용 영어 프롬프트 한 문단으로 바꿔 주세요. 장면, 주체, 스타일, 조명, 구도를 "
    "구체적으로 쓰고, 설명이나 따옴표 없이 프롬프트만 출력하세요.\n요청: {req}"
)


class Core:
    """서버 전역 상태: 설정, 저장소, 연결된 LLM 서버 정보."""

    def __init__(self, home: Path | None = None):
        self.home = home or app_home()
        self.cfg = Config(self.home)
        self.store = Store(self.home)
        self.apps = Apps(self.home)
        self.token = secrets.token_urlsafe(24)
        self.models: list[dict] = []
        self.kind = ""
        self.conn_error = ""
        self.stops: dict[str, bool] = {}
        self.lock = threading.Lock()
        self.last_ping = 0.0
        self.runs: dict[str, agent.Run] = {}
        self.py_env = agent.python_env(self.home)
        self.preview_key = secrets.token_urlsafe(12)
        self.execs: dict[str, bool] = {}

    # ------------------------------------------------------------ 연결
    def connect(self, base_url: str | None = None, api_key: str | None = None) -> dict:
        upd = {}
        if base_url is not None:
            upd["base_url"] = base_url.strip()
            if upd["base_url"] != self.cfg.data["base_url"]:
                upd["tool_mode"] = ""
        if api_key is not None:
            upd["api_key"] = api_key
        if upd:
            self.cfg.update(upd)
        url, key = self.cfg.data["base_url"], self.cfg.api_key
        try:
            models = llm.list_models(url, key)
        except llm.LLMError as e:
            found = self._discover(url, key)
            if not found:
                self.models, self.kind, self.conn_error = [], "", str(e)
                return self.state()
            url, models = found
            self.cfg.update({"base_url": url})
        self.models = models
        self.kind = llm.server_kind(url, key)
        self.conn_error = ""
        ids = [m["id"] for m in models]
        auto = R.defaults(ids)
        cur = self.cfg.data["roles"]
        self.cfg.update({"roles": {k: (cur.get(k) if cur.get(k) in ids else auto[k]) for k in auto}})
        return self.state()

    @staticmethod
    def _discover(url: str, key: str):
        """주소만 대충 알 때: 흔한 포트·경로를 차례로 시도한다."""
        u = urlparse(url if "://" in url else "http://" + url)
        host = u.hostname or ""
        if not host:
            return None
        tries = [f"http://{host}", f"https://{host}"] + [f"http://{host}:{p}" for p in (8000, 11434, 8080, 4000, 5000)]
        for cand in tries:
            if cand.rstrip("/") == url.rstrip("/"):
                continue
            try:
                models = llm.list_models(cand, key, timeout=3)
                if models:
                    return cand, models
            except llm.LLMError:
                continue
        return None

    def state(self) -> dict:
        return {"config": self.cfg.public(), "models": self.models, "kind": self.kind, "error": self.conn_error,
                "connected": bool(self.models), "roles": self.cfg.data["roles"], "role_labels": R.ROLE_LABEL,
                "chat_models": [m["id"] for m in self.models if not any(x in m["id"].lower() for x in R.NOT_CHAT)],
                "tabs": self.apps.tabs(), "python": self.py_env.get("system", ""), "author": AUTHOR, "version": VERSION, "home": str(self.home)}

    def ctx_for(self, model: str) -> int | None:
        if self.cfg.data.get("context"):
            return int(self.cfg.data["context"])
        for m in self.models:
            if m["id"] == model and m.get("ctx"):
                return m["ctx"]
        return 32768 if self.kind == "ollama" else None

    def stream_args(self, model: str) -> dict:
        return {"num_ctx": self.ctx_for(model) if self.kind == "ollama" else None, "kind": self.kind}

    # ------------------------------------------------------------ 파일
    def upload(self, name: str, data: bytes) -> dict:
        ext = Path(name).suffix.lower()
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / ("upload" + ext)
            p.write_bytes(data)
            res = loaders.load(p)
            kind = "image" if res.status == loaders.IMAGE else ("text" if res.status == loaders.OK else res.status)
            text, note = "", res.reason
            if res.status == loaders.OK:
                text = "\n\n".join(f"[{loc}]\n{t}" if loc else t for loc, t in res.segments)
                if len(text) > MAX_FILE_CHARS:
                    text = text[:MAX_FILE_CHARS]
                    note = f"앞부분 {MAX_FILE_CHARS:,}자만 사용"
            elif res.status == loaders.IMAGE:
                small = loaders.image_for_vision(p, 1280)
                if small:
                    data, mime = small, "image/jpeg"
                    name = Path(name).stem + ".jpg"
            elif res.status == loaders.EMPTY and ext == ".pdf":
                note = "글자가 없는 PDF(스캔본) — 페이지 이미지로 첨부하면 OCR로 읽을 수 있습니다"
        return self.store.save_file(name, data, mime, kind, text, note)


def public_file(f: dict | None) -> dict | None:
    if not f:
        return None
    return {k: f[k] for k in ("id", "name", "mime", "kind", "size", "note", "chars")}


# ================================================================ 대화 처리
def build_messages(core: Core, conv: dict, model: str) -> list[dict]:
    vision = model == core.cfg.data["roles"].get("vision") or any(x in model.lower() for x in R.ROLES["vision"])
    out = [{"role": "system", "content": SYSTEM_PROMPT.format(today=time.strftime("%Y-%m-%d"))}]
    msgs = conv["messages"]
    for i, m in enumerate(msgs):
        if m["role"] not in ("user", "assistant") or (m["role"] == "assistant" and not m["content"]):
            continue
        if m["role"] == "assistant":
            out.append({"role": "assistant", "content": m["content"]})
            continue
        text = m["content"]
        imgs = []
        for f in m["files"]:
            if f["kind"] == "text" and f.get("text"):
                text += f"\n\n<첨부 파일: {f['name']}>\n{f['text']}\n</첨부 파일>"
            elif f["kind"] == "image":
                try:
                    data = Path(f["path"]).read_bytes()
                except OSError:
                    continue
                if vision:
                    imgs.append(llm.image_part(data, f["mime"]))
                else:
                    text += f"\n\n<첨부 이미지: {f['name']} (이 모델은 이미지를 볼 수 없음)>"
            else:
                text += f"\n\n<첨부 파일: {f['name']} — 내용을 읽을 수 없음: {f.get('note') or f['kind']}>"
        if imgs:
            out.append({"role": "user", "content": imgs + [{"type": "text", "text": text}]})
        else:
            out.append({"role": "user", "content": text})
    return out


def _ocr_images(core: Core, conv: dict) -> None:
    """비전 모델이 없고 OCR 모델만 있을 때: 마지막 질문의 이미지를 글자로 바꿔 붙인다."""
    ocr_model = core.cfg.data["roles"].get("ocr")
    last = conv["messages"][-1]
    for f in last["files"]:
        if f["kind"] == "image" and ocr_model and not f.get("text"):
            try:
                txt = llm.ocr(core.cfg.data["base_url"], core.cfg.api_key, ocr_model, Path(f["path"]).read_bytes(),
                              f["mime"], kind=core.kind)
            except llm.LLMError:
                continue
            f["kind"], f["text"] = "text", txt
            core.store._x("UPDATE files SET text=? WHERE id=?", (txt, f["id"]))


def chat_events(core: Core, body: dict):
    """POST /api/chat → SSE 이벤트를 만든다."""
    text = (body.get("text") or "").strip()
    fids = [f for f in (body.get("files") or []) if isinstance(f, str)]
    cid = body.get("conv_id") or ""
    conv = core.store.conv(cid) if cid else None
    if not conv:
        cid = core.store.new_conv(_title(text) or "새 대화")
    if body.get("regen_from"):          # 다시 생성: 해당 답변부터 지움
        core.store.truncate_from(cid, int(body["regen_from"]))
    elif body.get("edit_id"):           # 질문 고치기: 해당 질문부터 지우고 새로 넣음
        core.store.truncate_from(cid, int(body["edit_id"]))
        core.store.add_message(cid, "user", text, files=fids)
    else:
        if not text and not fids:
            yield {"t": "error", "v": "질문을 입력하세요."}
            return
        core.store.add_message(cid, "user", text, files=fids)
    conv = core.store.conv(cid)
    if not conv["messages"] or conv["messages"][-1]["role"] != "user":
        yield {"t": "error", "v": "다시 생성할 질문이 없습니다."}
        return
    last = conv["messages"][-1]
    has_img = any(f["kind"] == "image" for f in last["files"])
    roles = core.cfg.data["roles"]
    url, key = core.cfg.data["base_url"], core.cfg.api_key
    core.stops[cid] = False
    yield {"t": "meta", "conv_id": cid, "user_id": last["id"], "title": conv["title"]}

    # 그림 그리기 요청 → 이미지 생성 모델
    chosen = body.get("model") or "auto"
    if chosen == "image" or (chosen == "auto" and roles.get("image") and R.wants_image(last["content"]) and not has_img):
        if not roles.get("image"):
            yield {"t": "error", "v": "그림을 그릴 수 있는 모델(Z-Image 등)이 서버에 없습니다."}
            return
        yield {"t": "status", "v": "그림을 그리는 중…"}
        prompt = last["content"]
        if roles.get("chat"):
            try:
                prompt = llm.complete(url, key, roles["chat"],
                                      [{"role": "user", "content": IMAGE_PROMPT_REWRITE.format(req=last["content"])}],
                                      temperature=0.5, max_tokens=400, **core.stream_args(roles["chat"])) or prompt
            except llm.LLMError:
                pass
        try:
            img = llm.generate_image(url, key, roles["image"], prompt)
        except llm.LLMError as e:
            yield {"t": "error", "v": str(e)}
            return
        f = core.store.save_file(f"그림_{time.strftime('%H%M%S')}.png", img, "image/png", "image", note=prompt)
        mid = core.store.add_message(cid, "assistant", "요청하신 그림입니다.", files=[f["id"]], model=roles["image"],
                                     meta={"prompt": prompt})
        yield {"t": "image", "file": public_file(f)}
        yield {"t": "text", "v": "요청하신 그림입니다."}
        yield {"t": "done", "msg_id": mid, "model": roles["image"]}
        return

    if chosen in ("chat", "vision"):
        chosen = roles.get(chosen) or "auto"
    model = R.route(roles, chosen, has_img)
    if not model:
        yield {"t": "error", "v": "사용할 모델이 없습니다. 설정에서 서버에 연결하세요."}
        return
    if has_img and model != roles.get("vision") and roles.get("ocr") and not any(
            x in model.lower() for x in R.ROLES["vision"]):
        yield {"t": "status", "v": "이미지 속 글자를 읽는 중(OCR)…"}
        _ocr_images(core, conv)
    yield {"t": "model", "v": model}
    messages = build_messages(core, conv, model)
    think, answer, finish = [], [], "stop"
    try:
        for ev in llm.stream(url, key, model, messages, temperature=float(body.get("temperature", 0.4)),
                             should_stop=lambda: core.stops.get(cid, False), **core.stream_args(model)):
            if ev["t"] == "think":
                think.append(ev["v"])
            elif ev["t"] == "text":
                answer.append(ev["v"])
            elif ev["t"] == "retro":
                think, answer = think + answer, []
            elif ev["t"] == "done":
                finish = ev["finish"]
                continue
            elif ev["t"] == "tool_calls":
                continue
            yield ev
    except llm.ContextTooLong as e:
        yield {"t": "error", "v": f"대화나 첨부 파일이 너무 깁니다. 새 대화를 시작하거나 파일을 줄여 주세요.\n{e}"}
        return
    except llm.LLMError as e:
        if answer:
            mid = core.store.add_message(cid, "assistant", "".join(answer), "".join(think), model=model,
                                         meta={"finish": "error"})
            yield {"t": "done", "msg_id": mid, "model": model, "finish": "error"}
        yield {"t": "error", "v": str(e)}
        return
    mid = core.store.add_message(cid, "assistant", "".join(answer).strip(), "".join(think).strip(), model=model,
                                 meta={"finish": finish})
    yield {"t": "done", "msg_id": mid, "model": model, "finish": finish}


def _title(text: str) -> str:
    t = re.sub(r"\s+", " ", text).strip()
    return (t[:38] + "…") if len(t) > 40 else t


def bridge_events(core: Core, body: dict):
    """앱(HTML 탭)이 addi.chat()으로 부르는 LLM. 역할 이름('chat','vision') 또는 모델 ID."""
    roles = core.cfg.data["roles"]
    model = body.get("model") or "chat"
    model = roles.get(model, model) if model in R.ROLES else model
    if not model:
        yield {"t": "error", "v": "사용할 모델이 없습니다. ADDi+ 설정에서 서버에 연결하세요."}
        return
    messages = body.get("messages") or []
    if isinstance(body.get("prompt"), str):
        messages = messages + [{"role": "user", "content": body["prompt"]}]
    if body.get("system"):
        messages = [{"role": "system", "content": body["system"]}] + messages
    sid = body.get("stream_id") or ""
    core.stops[sid] = False
    try:
        for ev in llm.stream(core.cfg.data["base_url"], core.cfg.api_key, model, messages,
                             temperature=float(body.get("temperature", 0.4)), max_tokens=body.get("max_tokens"),
                             should_stop=lambda: core.stops.get(sid, False), **core.stream_args(model)):
            if ev["t"] != "tool_calls":
                yield ev
    except llm.LLMError as e:
        yield {"t": "error", "v": str(e)}


# ================================================================ 진단
def probe(core: Core, full: bool = False) -> list[dict]:
    """서버가 어떤 종류이고 무엇을 할 수 있는지 하나씩 확인한다."""
    url, key = core.cfg.data["base_url"], core.cfg.api_key
    out = []

    def check(name, fn):
        t0 = time.time()
        try:
            detail = fn()
            out.append({"name": name, "ok": True, "detail": detail, "ms": int((time.time() - t0) * 1000)})
        except Exception as e:  # noqa: BLE001
            out.append({"name": name, "ok": False, "detail": str(e)[:300], "ms": int((time.time() - t0) * 1000)})

    check("서버 연결", lambda: f"{len(core.connect()['models'])}개 모델" if core.models else _raise(core.conn_error))
    if not core.models:
        return out
    roles = core.cfg.data["roles"]
    out.append({"name": "서버 종류", "ok": True, "detail": core.kind, "ms": 0})
    for r, label in R.ROLE_LABEL.items():
        out.append({"name": f"{label} 모델", "ok": bool(roles.get(r)), "detail": roles.get(r) or "없음", "ms": 0})
    chat = roles.get("chat")
    if chat:
        check("대화", lambda: llm.complete(url, key, chat, [{"role": "user", "content": "1+1은? 숫자만 답하세요."}],
                                         max_tokens=200, **core.stream_args(chat))[:60] or _raise("빈 답변"))
        tool = {"type": "function", "function": {"name": "get_time", "description": "현재 시각을 알려 준다",
                                                 "parameters": {"type": "object", "properties": {}}}}

        def tools():
            for ev in llm.stream(url, key, chat, [{"role": "user", "content": "지금 몇 시야? 도구를 사용해."}],
                                 tools=[tool], max_tokens=300, **core.stream_args(chat)):
                if ev["t"] == "tool_calls":
                    core.cfg.update({"tool_mode": "native"})
                    return "지원 (코딩 탭 도구 실행 가능)"
            core.cfg.update({"tool_mode": "text"})
            raise RuntimeError("도구 호출 응답 없음 — 코딩 탭은 글 방식으로 동작")
        def tools_safe():
            try:
                return tools()
            except llm.LLMError:
                core.cfg.update({"tool_mode": "text"})
                raise
        check("도구 호출", tools_safe)
    if roles.get("vision"):
        check("이미지 이해", lambda: llm.complete(url, key, roles["vision"], [{"role": "user", "content": [
            llm.image_part(_test_png(), "image/png"), {"type": "text", "text": "이 그림의 색은? 한 단어로."}]}],
            max_tokens=100, **core.stream_args(roles["vision"]))[:60] or _raise("빈 답변"))
    if roles.get("embed"):
        check("임베딩", lambda: f"{len(llm.embed(url, key, roles['embed'], ['테스트'])[0])}차원")
    if full and roles.get("ocr"):
        check("OCR", lambda: llm.ocr(url, key, roles["ocr"], _test_png(), kind=core.kind)[:60] or "(글자 없음)")
    if full and roles.get("image"):
        check("그림 그리기", lambda: f"{len(llm.generate_image(url, key, roles['image'], 'a red circle', '512x512')):,} bytes")
    return out


def _raise(msg):
    raise RuntimeError(msg or "실패")


def _test_png() -> bytes:
    """빨간 32x32 PNG (Pillow 없이)."""
    import struct
    import zlib
    raw = b"".join(b"\x00" + b"\xdc\x26\x26" * 32 for _ in range(32))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 32, 32, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def save_download(name: str, data: bytes) -> Path:
    """다운로드 폴더에 같은 이름이 있으면 (1), (2)…를 붙여 저장한다."""
    d = Path.home() / "Downloads"
    d.mkdir(exist_ok=True)
    safe = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", Path(name).name).strip(" .") or "파일"
    p = d / safe
    i = 1
    while p.exists():
        p = d / f"{Path(safe).stem} ({i}){Path(safe).suffix}"
        i += 1
    p.write_bytes(data)
    return p


# ================================================================ HTTP
WEB = resource_dir() / "web"


def app_page(core: Core, app_id: str) -> str | None:
    html = core.apps.html(app_id)
    if html is None:
        return None
    sdk = (WEB / "sdk.js").read_text(encoding="utf-8")
    tag = f"<script>{sdk}</script>"
    m = re.search(r"<head[^>]*>", html, re.I)
    return html[: m.end()] + tag + html[m.end():] if m else tag + html


class Handler(BaseHTTPRequestHandler):
    core: Core = None  # type: ignore
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    # ---------------------------------------------------------- 보조
    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def err(self, msg, code=400):
        self.json({"error": msg}, code)

    def body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_UPLOAD * 1.4:
            raise ValueError("파일이 너무 큽니다(최대 60MB).")
        raw = self.rfile.read(n) if n else b""
        return json.loads(raw.decode("utf-8")) if raw else {}

    def sse(self, events):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            for ev in events:
                self.wfile.write(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            try:
                self.wfile.write(f"data: {json.dumps({'t': 'error', 'v': str(e)}, ensure_ascii=False)}\n\n".encode())
            except OSError:
                pass

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _authed(self, q) -> bool:
        tok = self.headers.get("X-ADDi-Token") or (q.get("k") or [""])[0]
        return secrets.compare_digest(tok, self.core.token)

    # ---------------------------------------------------------- 라우팅
    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_PATCH(self):
        self._route("PATCH")

    def do_DELETE(self):
        self._route("DELETE")

    def _route(self, method: str):
        u = urlparse(self.path)
        path, q = u.path, parse_qs(u.query)
        if not self._host_ok():
            return self.err("허용되지 않은 접근", 403)
        try:
            if method == "GET" and not path.startswith("/api/"):
                return self._static(path)
            if not self._authed(q):
                return self.err("인증 토큰이 없습니다.", 401)
            return self._api(method, path, q)
        except ValueError as e:
            return self.err(str(e))
        except llm.LLMError as e:
            return self.err(str(e), 502)
        except (BrokenPipeError, ConnectionResetError):
            return None
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self.err(f"내부 오류: {e}", 500)

    def _static(self, path: str):
        core = self.core
        if path in ("/", "/index.html"):
            html = (WEB / "index.html").read_text(encoding="utf-8").replace("{{TOKEN}}", core.token)
            return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
        m = re.fullmatch(r"/ws/([0-9a-f]{12})/([A-Za-z0-9_\-]+)/(.*)", path)
        if m:
            return self._workspace_file(m.group(1), m.group(2), unquote(m.group(3)))
        m = re.fullmatch(r"/apps/([A-Za-z0-9_\-]+)/?", path)
        if m:
            page = app_page(core, m.group(1))
            if page is None:
                return self.err("없는 앱", 404)
            return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
        m = re.fullmatch(r"/(static|vendor)/([A-Za-z0-9_\-.]+)", path)
        if m:
            base = WEB if m.group(1) == "static" else WEB / "vendor"
            p = base / m.group(2)
            if p.is_file():
                ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
                if ctype.startswith("text/") or ctype.endswith("javascript"):
                    ctype += "; charset=utf-8"
                return self._send(200, p.read_bytes(), ctype)
        if path == "/favicon.ico":
            p = resource_dir() / "assets" / "icon.png"
            if p.is_file():
                return self._send(200, p.read_bytes(), "image/png")
        return self.err("없는 경로", 404)

    def _api(self, method: str, path: str, q: dict):
        core = self.core
        seg = path[len("/api/"):].strip("/").split("/")
        head = seg[0]
        if head == "ping":
            core.last_ping = time.time()
            return self.json({"ok": True})
        if head == "state" and method == "GET":
            return self.json(core.state())
        if head == "connect" and method == "POST":
            b = self.body()
            if "save_key" in b:
                core.cfg.update({"save_key": bool(b["save_key"])})
            return self.json(core.connect(b.get("base_url"), b.get("api_key")))
        if head == "settings" and method == "POST":
            core.cfg.update(self.body())
            return self.json(core.state())
        if head == "probe" and method == "GET":
            return self.json({"checks": probe(core, full=bool(q.get("full"))), "state": core.state()})
        if head == "convs":
            if len(seg) == 1:
                if method == "GET":
                    return self.json(core.store.convs((q.get("kind") or ["chat"])[0]))
                if method == "POST":
                    b = self.body()
                    return self.json({"id": core.store.new_conv(b.get("title") or "새 대화", b.get("kind") or "chat")})
            cid = seg[1]
            if method == "GET":
                c = core.store.conv(cid)
                if not c:
                    return self.err("없는 대화", 404)
                for m in c["messages"]:
                    m["files"] = [public_file(f) for f in m["files"]]
                return self.json(c)
            if method == "PATCH":
                core.store.update_conv(cid, **{k: v for k, v in self.body().items() if k in ("title", "pinned")})
                return self.json({"ok": True})
            if method == "DELETE":
                core.store.delete_conv(cid)
                return self.json({"ok": True})
        if head == "chat" and method == "POST":
            return self.sse(chat_events(core, self.body()))
        if head == "stop" and method == "POST":
            core.stops[self.body().get("id") or ""] = True
            return self.json({"ok": True})
        if head == "upload" and method == "POST":
            b = self.body()
            data = base64.b64decode(b.get("b64") or "")
            if len(data) > MAX_UPLOAD:
                raise ValueError("파일이 너무 큽니다(최대 60MB).")
            return self.json(public_file(core.upload(b.get("name") or "file", data)))
        if head == "files" and len(seg) == 2 and method == "GET":
            f = core.store.file(seg[1])
            if not f:
                return self.err("없는 파일", 404)
            try:
                data = Path(f["path"]).read_bytes()
            except OSError:
                return self.err("파일이 지워졌습니다", 404)
            disp = "attachment" if q.get("download") else "inline"
            return self._send(200, data, f["mime"],
                              {"Content-Disposition": f"{disp}; filename*=UTF-8''{quote(f['name'])}"})
        if head == "save" and method == "POST":
            b = self.body()
            if b.get("file_id"):
                f = core.store.file(b["file_id"]) or {}
                name, data = f.get("name") or "file", Path(f["path"]).read_bytes() if f else b""
            else:
                name, data = b.get("name") or "파일.txt", base64.b64decode(b.get("b64") or "")
            return self.json({"path": str(save_download(name, data))})
        if head == "bridge" and len(seg) == 2 and method == "POST":
            if seg[1] == "chat":
                return self.sse(bridge_events(core, self.body()))
            if seg[1] == "image":
                b = self.body()
                model = core.cfg.data["roles"].get("image")
                if not model:
                    raise ValueError("그림을 그릴 수 있는 모델이 없습니다.")
                img = llm.generate_image(core.cfg.data["base_url"], core.cfg.api_key, model, b.get("prompt") or "",
                                         b.get("size") or "1024x1024")
                return self.json({"b64": base64.b64encode(img).decode(), "mime": "image/png"})
        if head == "apps":
            if len(seg) == 1 and method == "GET":
                return self.json(core.apps.list())
            if len(seg) == 1 and method == "POST":
                b = self.body()
                html = b.get("html") or ""
                meta = html_meta(html)
                app = core.apps.add(b.get("name") or meta.get("name") or "새 앱", html,
                                    b.get("icon") or meta.get("icon") or "🧩")
                return self.json({"app": app, "tabs": core.apps.tabs()})
            if len(seg) == 2 and method == "DELETE":
                core.apps.remove(seg[1])
                return self.json({"tabs": core.apps.tabs()})
        if head == "code":
            return self._code(method, seg[1:], q)
        if head == "pick_folder" and method == "POST":
            return self.json({"path": pick_folder(self.body().get("initial") or "")})
        if head == "open_folder" and method == "POST":
            p = Path(self.body().get("path") or "")
            if not p.is_dir():
                raise ValueError("폴더가 없습니다.")
            open_in_explorer(p)
            return self.json({"ok": True})
        if head == "tabs" and method == "POST":
            b = self.body()
            core.apps.set_tabs(b.get("order"), b.get("hidden"))
            return self.json({"tabs": core.apps.tabs()})
        return self.err("없는 API", 404)


    def _workspace_file(self, cid: str, key: str, rel: str):
        """미리보기: 작업 폴더의 파일을 그대로 보여 준다. 상대 경로(css·js·이미지)도 이어서 열린다.
        다른 페이지가 ADDi+ API에 손대지 못하도록 CSP sandbox로 별도 출처처럼 다룬다."""
        if not secrets.compare_digest(key, self.core.preview_key):
            return self.err("허용되지 않은 접근", 403)
        sess = agent.Session(self.core.home, cid)
        if not sess.workspace:
            return self.err("없는 작업", 404)
        try:
            p = agent.Workspace(sess.workspace).path(rel or ".")
        except ValueError:
            return self.err("작업 폴더 밖", 403)
        if p.is_dir():
            p = p / "index.html"
        if not p.is_file():
            return self.err("없는 파일", 404)
        if p.stat().st_size > 80 * 1024 * 1024:
            return self.err("파일이 너무 큽니다", 413)
        ctype = mimetypes.guess_type(p.name)[0] or ("text/plain" if p.suffix.lower() in agent_text_ext() else
                                                     "application/octet-stream")
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
            ctype += "; charset=utf-8" if "charset" not in ctype else ""
        extra = {}
        if p.suffix.lower() != ".pdf":
            extra["Content-Security-Policy"] = "sandbox allow-scripts allow-forms allow-modals allow-popups allow-downloads"
        return self._send(200, p.read_bytes(), ctype, extra)

    def _code(self, method: str, seg: list, q: dict):
        core = self.core
        if seg == ["new"] and method == "POST":
            b = self.body()
            ws = agent.Workspace(b.get("workspace") or "")
            cid = core.store.new_conv(ws.root.name or str(ws.root), kind="code", meta={"workspace": str(ws.root)})
            sess = agent.Session(core.home, cid)
            sess.workspace = str(ws.root)
            sess.save()
            recent = [str(ws.root)] + [r for r in core.cfg.data.get("recent_folders", []) if r != str(ws.root)]
            core.cfg.update({"recent_folders": recent[:8]})
            return self.json(dict(sess.public(), title=ws.root.name))
        if seg == ["run"] and method == "POST":
            b = self.body()
            conv = core.store.conv(b.get("id") or "")
            if not conv:
                raise ValueError("없는 작업입니다.")
            sess = agent.Session(core.home, conv["id"])
            text = (b.get("text") or "").strip()
            if not text:
                raise ValueError("요청을 입력하세요.")
            model = b.get("model") or "chat"
            model = core.cfg.data["roles"].get(model, model) if model in ("chat", "vision") else model
            if not model:
                raise ValueError("사용할 모델이 없습니다. 설정에서 서버에 연결하세요.")
            mode = b.get("mode") or core.cfg.data.get("code_mode", "ask")
            core.cfg.update({"code_mode": mode})
            if conv["title"] in ("새 대화", Path(sess.workspace).name) and not sess.ui:
                core.store.update_conv(conv["id"], title=_title(text))
            run = agent.Run(core, sess, text, mode, model)
            core.runs[run.id] = run
            try:
                return self.sse(run.events())
            finally:
                run.stop = True
                core.runs.pop(run.id, None)
        if seg == ["approve"] and method == "POST":
            b = self.body()
            run = core.runs.get(b.get("run_id") or "")
            if not run:
                raise ValueError("이미 끝난 작업입니다.")
            run.decide(b.get("call_id") or "", b.get("decision") or "no", (b.get("note") or "")[:500])
            return self.json({"ok": True})
        if seg == ["stop"] and method == "POST":
            run = core.runs.get(self.body().get("run_id") or "")
            if run:
                run.stop = True
            return self.json({"ok": True})
        if seg == ["undo"] and method == "POST":
            b = self.body()
            sess = agent.Session(core.home, b.get("id") or "")
            if not sess.workspace:
                raise ValueError("없는 작업입니다.")
            return self.json({"files": sess.undo(str(b.get("turn"))), "session": sess.public()})
        if seg == ["files"] and method == "GET":
            sess = agent.Session(core.home, (q.get("id") or [""])[0])
            if not sess.workspace:
                raise ValueError("없는 작업입니다.")
            snap = agent.snapshot(Path(sess.workspace), 3000)
            files = sorted(snap, key=lambda k: (k.count("/"), k.lower()))
            return self.json({"files": files, "truncated": len(snap) >= 3000})
        if seg == ["exec"] and method == "POST":
            b = self.body()
            sess = agent.Session(core.home, b.get("id") or "")
            if not sess.workspace:
                raise ValueError("없는 작업입니다.")
            if any(r.sess.cid == sess.cid for r in core.runs.values()):
                raise ValueError("AI가 작업 중입니다. 끝난 뒤에 실행하세요.")
            cmd = (b.get("command") or "").strip()
            if not cmd:
                raise ValueError("명령을 입력하세요.")
            eid = b.get("exec_id") or uuid.uuid4().hex[:8]
            core.execs[eid] = False
            root = Path(sess.workspace)
            before = agent.snapshot(root)
            t0 = time.time()
            try:
                code, out = agent.run_shell(cmd, root, max(5, min(int(b.get("timeout") or 300), 1800)),
                                            core.py_env.get("path_add", ""), lambda: core.execs.get(eid, False))
            finally:
                core.execs.pop(eid, None)
            made = agent.changed_files(before, agent.snapshot(root))
            sess.ui.append({"type": "tool", "name": "run_command", "icon": "🖥", "summary": cmd[:200], "user": True,
                            "ok": code == 0, "code": code, "output": agent.clip(f"종료 코드 {code}\n{out.strip()}", 6000),
                            "files": made})
            sess.llm.append({"role": "user", "content": f"[알림] 사용자가 직접 명령을 실행했습니다: {cmd}\n"
                                                        f"종료 코드 {code}\n{agent.clip(out.strip(), 3000)}"})
            sess.llm.append({"role": "assistant", "content": "실행 결과를 확인했습니다."})
            sess.save()
            return self.json({"code": code, "output": agent.clip(out, 60000), "files": made,
                              "ms": int((time.time() - t0) * 1000)})
        if seg == ["exec_stop"] and method == "POST":
            core.execs[self.body().get("exec_id") or ""] = True
            return self.json({"ok": True})
        if seg == ["open"] and method == "POST":
            b = self.body()
            sess = agent.Session(core.home, b.get("id") or "")
            p = agent.Workspace(sess.workspace).path(b.get("path") or ".")
            if not p.exists():
                raise ValueError("없는 파일입니다.")
            open_in_explorer(p)
            return self.json({"ok": True})
        if seg == ["always"] and method == "POST":
            b = self.body()
            sess = agent.Session(core.home, b.get("id") or "")
            sess.always = [x for x in (b.get("always") or []) if x in agent.TOOL_NAMES]
            sess.save()
            return self.json(sess.public())
        if len(seg) == 1 and method == "GET":
            conv = core.store.conv(seg[0])
            if not conv:
                return self.err("없는 작업", 404)
            return self.json(dict(agent.Session(core.home, seg[0]).public(), title=conv["title"],
                                  preview=f"/ws/{seg[0]}/{core.preview_key}/"))
        return self.err("없는 API", 404)


def agent_text_ext() -> set:
    return {".py", ".md", ".txt", ".log", ".csv", ".tsv", ".json", ".yaml", ".yml", ".ini", ".toml", ".ps1", ".bat",
            ".sh", ".ts", ".tsx", ".jsx", ".vue", ".java", ".kt", ".c", ".h", ".cpp", ".cs", ".go", ".rs", ".sql", ".r"}


def pick_folder(initial: str = "") -> str:
    """윈도우 폴더 선택 창(tkinter). 취소하면 빈 문자열."""
    with _dialog_lock:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            return filedialog.askdirectory(parent=root, initialdir=initial or str(Path.home()),
                                           title="ADDi+ 작업 폴더 선택", mustexist=True) or ""
        finally:
            root.destroy()


_dialog_lock = threading.Lock()


def open_in_explorer(p: Path):
    import os
    import subprocess
    if os.name == "nt":
        os.startfile(str(p))  # noqa: S606
    else:
        subprocess.Popen(["xdg-open", str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def make_server(core: Core, port: int = 0) -> ThreadingHTTPServer:
    handler = type("H", (Handler,), {"core": core})
    srv = ThreadingHTTPServer(("127.0.0.1", port), handler)
    srv.daemon_threads = True
    return srv


def start(core: Core | None = None, port: int = 0):
    """서버를 백그라운드 스레드로 띄우고 (core, server, url)을 돌려준다."""
    core = core or Core()
    srv = make_server(core, port)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    threading.Thread(target=_safe_connect, args=(core,), daemon=True).start()
    return core, srv, f"http://127.0.0.1:{srv.server_address[1]}/"


def _safe_connect(core: Core):
    try:
        core.connect()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
