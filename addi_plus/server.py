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
import appshare as AS
import docgen
import docsearch
import llm
import loaders
import mcp
import mcp_catalog as CAT
from plugins import Plugins
import pylibs
import videoedit
import roles as R
from store import AUTHOR, RUNNABLE_EXT, VERSION, Apps, Config, Store, app_home, html_meta, resource_dir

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
    "첨부 파일이 있으면 그 내용을 근거로 답하고, 파일에 없는 내용은 구분해서 말하세요. "
    "눈으로 보는 결과물(웹 페이지·차트·SVG 그림·작은 도구)을 보여 줄 때는 외부 주소 없이 바로 열리는 완전한 HTML을 "
    "```html 코드 블록 하나에 담으세요. 화면에서 아티팩트로 바로 미리 볼 수 있습니다.\n오늘 날짜: {today}"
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
        self.mem = Store(self.home, memory=True, fallback=self.store)   # 시크릿 대화: 디스크에 남지 않음
        self.apps = Apps(self.home)
        self.token = secrets.token_urlsafe(24)
        # 첫 화면(토큰이 든 HTML)은 실행할 때 만든 1회용 코드나, 그 코드로 받은 쿠키가 있어야 열린다.
        # 같은 PC의 다른 프로그램·다른 사용자가 127.0.0.1:포트를 열어 토큰을 얻지 못하게 한다.
        self.session = secrets.token_urlsafe(24)
        self.launch_codes: set[str] = set()
        self.models: list[dict] = []
        self.kind = ""
        self.conn_error = ""
        self.stops: dict[str, bool] = {}
        self.lock = threading.Lock()
        self.last_ping = 0.0
        self.window_note = ""   # 앱 창 대신 브라우저로 열린 이유 (main.open_window)
        self.save_dialog = None   # 앱 창일 때 '다른 이름으로 저장' 창 (이름 → 경로 | "" 실패 | None 취소)
        self.folder_dialog = None  # 앱 창일 때 '폴더 선택' 창 (→ 경로 | None 취소)
        self.open_dialog = None    # 앱 창일 때 '파일 열기' 창 (→ 경로 목록 | None 취소)
        self.docs = docsearch.DocIndex(self.home)   # 문서 검색 앱의 폴더 색인
        self.video = videoedit.VideoEditor(self.home)   # 동영상 편집 앱
        self.runs: dict[str, agent.Run] = {}
        self.py_env = agent.python_env(self.home)
        self.pip_lock = threading.Lock()
        self.preview_key = secrets.token_urlsafe(12)
        self.execs: dict[str, bool] = {}
        self.mcp = mcp.Manager(self.home, self.py_env.get("path_add", ""))
        self.plugins = Plugins(self.home, self.apps, self.mcp)
        self.chat_always: list[str] = []

    def launch_url(self, base: str) -> str:
        """앱 창·브라우저로 열 주소: 한 번만 쓸 수 있는 코드를 붙인다."""
        code = secrets.token_urlsafe(18)
        with self.lock:
            self.launch_codes.add(code)
        return base.split("?")[0].split("#")[0] + "?c=" + code

    def use_launch_code(self, code: str) -> bool:
        with self.lock:
            for c in list(self.launch_codes):
                if code and secrets.compare_digest(c, code):
                    self.launch_codes.discard(c)
                    return True
        return False

    def extra_instructions(self) -> str:
        return "\n".join(x for x in (self.plugins.instructions(), self.mcp.instructions()) if x)

    def docs_conn(self) -> docsearch.Conn:
        return docsearch.Conn(self.cfg.data["base_url"], self.cfg.api_key, self.cfg.data["roles"].get("embed") or "")

    def store_for(self, incognito) -> Store:
        return self.mem if incognito else self.store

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
        # https를 먼저 시도하고, 사용자가 https 주소를 적었으면 API 키를 평문(http)으로 보내지 않는다
        tries = [f"https://{host}"]
        if u.scheme != "https":
            tries += [f"http://{host}"] + [f"http://{host}:{p}" for p in (8000, 11434, 8080, 4000, 5000)]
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
                "tabs": self.apps.tabs(), "commands": self.plugins.commands(),
                "mcp_tools": self.mcp.mcp_tool_count(), "skills": len(self.mcp.skill_list()), "python": self.py_env.get("system", ""), "author": AUTHOR, "version": VERSION, "home": str(self.home),
                "window_note": self.window_note}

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
    def upload(self, name: str, data: bytes, incognito: bool = False) -> dict:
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
        return self.store_for(incognito).save_file(name, data, mime, kind, text, note)


def public_file(f: dict | None) -> dict | None:
    if not f:
        return None
    return {k: f[k] for k in ("id", "name", "mime", "kind", "size", "note", "chars")}


# ================================================================ 대화 처리
def build_messages(core: Core, conv: dict, model: str) -> list[dict]:
    vision = model == core.cfg.data["roles"].get("vision") or any(x in model.lower() for x in R.ROLES["vision"])
    sys_p = SYSTEM_PROMPT.format(today=time.strftime("%Y-%m-%d"))
    extra = core.extra_instructions()
    if extra:
        sys_p += "\n\n## 추가 지침 (플러그인·MCP)\n" + extra[:6000]
    out = [{"role": "system", "content": sys_p}]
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


def _ocr_images(core: Core, conv: dict, st: Store) -> None:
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
            st._x("UPDATE files SET text=? WHERE id=?", (txt, f["id"]))


def chat_events(core: Core, body: dict):
    """POST /api/chat → SSE 이벤트를 만든다."""
    text = (body.get("text") or "").strip()
    fids = [f for f in (body.get("files") or []) if isinstance(f, str)]
    st = core.store_for(body.get("incognito"))
    cid = body.get("conv_id") or ""
    conv = st.conv(cid) if cid else None
    if not conv:
        cid = st.new_conv(_title(text) or "새 대화")
    if body.get("regen_from"):          # 다시 생성: 해당 답변부터 지움
        st.truncate_from(cid, int(body["regen_from"]))
    elif body.get("edit_id"):           # 질문 고치기: 해당 질문부터 지우고 새로 넣음
        st.truncate_from(cid, int(body["edit_id"]))
        st.add_message(cid, "user", text, files=fids)
    else:
        if not text and not fids:
            yield {"t": "error", "v": "질문을 입력하세요."}
            return
        st.add_message(cid, "user", text, files=fids)
    conv = st.conv(cid)
    if not conv["messages"] or conv["messages"][-1]["role"] != "user":
        yield {"t": "error", "v": "다시 생성할 질문이 없습니다."}
        return
    last = conv["messages"][-1]
    has_img = any(f["kind"] == "image" for f in last["files"])
    roles = core.cfg.data["roles"]
    url, key = core.cfg.data["base_url"], core.cfg.api_key
    core.stops[cid] = False
    yield {"t": "meta", "conv_id": cid, "user_id": last["id"], "title": conv["title"]}

    chosen = body.get("model") or "auto"
    # 요청 의도: 그림 · 아티팩트(새로/고치기) · 일반 대화. 비슷한 말도 알아듣고, 애매하면 대화 모델에게 짧게 물어 본다.
    t = last["content"]
    prev_art = last_artifact(core, st, conv)
    prev_doc = last_doc(st, conv)       # 아티팩트보다 나중에 만든 슬라이드·Word 문서
    kind = "chat"
    if chosen == "app":
        kind = "app_edit" if prev_art and (R.wants_app_edit(t) or not R.wants_app(t)) else "app"
    elif chosen == "image":
        kind = "image"
    elif chosen == "auto" and not has_img:
        kind, sure = R.intent(t, bool(prev_art or prev_doc))
        if not sure and roles.get("chat"):
            yield {"t": "status", "v": "요청을 살펴보는 중…"}
            kind = classify_intent(core, t, prev_doc or prev_art) or kind
        if kind == "image" and not roles.get("image"):
            kind = "chat"
    if has_img and kind in ("app", "app_edit") and chosen != "app":
        kind = "chat"

    # 슬라이드(.pptx)·Word(.docx) 파일로 만들기. 방금 만든 문서를 고쳐 달라고 하면 그 문서를 고친다.
    if kind == "app_edit" and prev_doc and chosen != "app":
        yield from doc_events(core, st, cid, conv, prev_doc["format"], prev_doc, edit=True)
        return
    if kind in R.DOC_FORMATS:
        yield from doc_events(core, st, cid, conv, kind, prev_doc,
                              edit=bool(prev_doc and prev_doc["format"] == kind and R.wants_app_edit(t) and not R.wants_doc(t)))
        return

    # 앱·페이지·차트 만들기 요청 → HTML 아티팩트를 만들어 오른쪽 패널에 보여 줌
    if kind in ("app", "app_edit"):
        yield from artifact_events(core, st, cid, last, prev_art if kind == "app_edit" and prev_art else None)
        return

    # 그림 그리기 요청 → 이미지 생성 모델
    if kind == "image":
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
        f = st.save_file(f"그림_{time.strftime('%H%M%S')}.png", img, "image/png", "image", note=prompt)
        mid = st.add_message(cid, "assistant", "요청하신 그림입니다.", files=[f["id"]], model=roles["image"],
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
        _ocr_images(core, conv, st)
    yield {"t": "model", "v": model}
    messages = build_messages(core, conv, model)
    defs, table = ([], {}) if body.get("no_tools") or core.cfg.data.get("tool_mode") == "text" else core.mcp.tool_defs()
    run = ChatRun(core, cid, table)
    if defs:
        core.runs[run.id] = run
        yield {"t": "run", "run_id": run.id}
    acc = {"think": [], "answer": [], "finish": "stop", "tools": []}
    think, answer, tools_used = acc["think"], acc["answer"], acc["tools"]
    try:
        yield from tool_loop(core, run, url, key, model, messages, defs, table, acc,
                             float(body.get("temperature", 0.4)), cid)
        think, answer, finish = acc["think"], acc["answer"], acc["finish"]
    except llm.ContextTooLong as e:
        yield {"t": "error", "v": f"대화나 첨부 파일이 너무 깁니다. 새 대화를 시작하거나 파일을 줄여 주세요.\n{e}"}
        return
    except llm.LLMError as e:
        think, answer = acc["think"], acc["answer"]
        if answer or tools_used:
            mid = st.add_message(cid, "assistant", "".join(answer), "".join(think), model=model,
                                 meta={"finish": "error", "tools": tools_used})
            yield {"t": "done", "msg_id": mid, "model": model, "finish": "error"}
        yield {"t": "error", "v": str(e)}
        return
    finally:
        core.runs.pop(run.id, None)
    meta = {"finish": finish}
    if tools_used:
        meta["tools"] = tools_used
    mid = st.add_message(cid, "assistant", "".join(answer).strip(), "".join(think).strip(), model=model, meta=meta)
    yield {"t": "done", "msg_id": mid, "model": model, "finish": finish}


SUGGEST = """아래는 사용자와 AI의 대화 끝부분입니다. 사용자가 다음에 입력할 가능성이 가장 높은 메시지 하나를 사용자 말투로 쓰세요.
- 한국어, 한 문장, 40자 이내. 따옴표·번호·설명 없이 그 문장만.
- 방금 답변을 이어 가는 구체적인 요청(더 자세히, 예시, 다른 형식으로, 다음 단계 등).
- 대화가 끝난 느낌(감사 인사 등)이면 빈 줄만 출력."""


def suggest_next(core: Core, msgs: list[dict]) -> str:
    """답변이 끝난 뒤 입력창에 띄울 '다음에 물어볼 말' 추천."""
    model = core.cfg.data["roles"].get("chat")
    if not model or not core.cfg.data.get("suggest", True):
        return ""
    tail = []
    for m in msgs[-6:]:
        c = m.get("content")
        if isinstance(c, list):
            c = " ".join(p.get("text", "") for p in c if isinstance(p, dict))
        c = re.sub(r"```.*?```", "[코드]", str(c or ""), flags=re.S)
        tail.append(f"{'사용자' if m.get('role') == 'user' else 'AI'}: {c[:1500]}")
    if not tail:
        return ""
    try:
        text = llm.complete(core.cfg.data["base_url"], core.cfg.api_key, model,
                            [{"role": "system", "content": SUGGEST},
                             {"role": "user", "content": "\n\n".join(tail) + "\n\n사용자가 다음에 입력할 말:"}],
                            temperature=0.4, max_tokens=800, **core.stream_args(model))
    except llm.LLMError:
        return ""
    lines = [x.strip() for x in (text or "").strip().splitlines() if x.strip()]
    if not lines:
        return ""
    t = re.sub(r"^(사용자\s*[:：]|[-*•]|\d+[.)])\s*", "", lines[0]).strip().strip("\"'“”‘’「」")
    return t[:80] if 2 <= len(t) <= 80 else ""


CHAT_MAX_STEPS = 8


def tool_loop(core: Core, run, url: str, key: str, model: str, messages: list, defs: list, table: dict,
              acc: dict, temperature: float, sid: str, max_tokens=None):
    """LLM ↔ MCP 도구 반복(대화 탭·앱 공용). acc에 think·answer·finish·tools를 쌓는다."""
    think, answer, tools_used = acc["think"], acc["answer"], acc["tools"]
    for step in range(CHAT_MAX_STEPS):
        calls, seg = [], []
        try:
            for ev in llm.stream(url, key, model, messages, tools=defs or None, temperature=temperature,
                                 max_tokens=max_tokens,
                                 should_stop=lambda: core.stops.get(sid, False), **core.stream_args(model)):
                if ev["t"] == "think":
                    think.append(ev["v"])
                elif ev["t"] == "text":
                    answer.append(ev["v"])
                    seg.append(ev["v"])
                elif ev["t"] == "retro":
                    think.extend(answer)
                    answer.clear()
                elif ev["t"] == "done":
                    acc["finish"] = ev["finish"]
                    continue
                elif ev["t"] == "tool_calls":
                    calls = ev["v"]
                    continue
                yield ev
        except llm.LLMError as e:
            m = str(e).lower()
            if defs and step == 0 and not answer and ("tool" in m or "function" in m) \
                    and not isinstance(e, llm.ContextTooLong):
                defs = []          # 서버가 도구 호출을 받지 않음 → 도구 없이 다시
                yield {"t": "notice", "v": "이 서버는 도구 호출을 받지 않아 MCP 도구 없이 답합니다."}
                continue
            raise
        if not calls or core.stops.get(sid):
            break
        messages.append({"role": "assistant", "content": "".join(seg),
                         "tool_calls": [{"id": c["id"], "type": "function",
                                         "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
                                        for c in calls]})
        for c in calls:
            item = {"type": "tool", "id": c["id"], "name": c["name"]}
            try:
                args = json.loads(c["arguments"] or "{}") if isinstance(c["arguments"], str) else (c["arguments"] or {})
                if not isinstance(args, dict):
                    raise ValueError
            except ValueError:
                args = None
            if args is None or c["name"] not in table:
                out = "도구 인자를 읽을 수 없습니다." if args is None else f"없는 도구입니다: {c['name']}"
                item.update(icon="🔌", summary=c["name"], ok=False, output=out)
            elif core.stops.get(sid):
                out = "사용자가 멈춰서 실행하지 않음"
                item.update(icon="🔌", summary=c["name"], ok=False, output=out)
            else:
                out = yield from agent.mcp_call(run, c, args, item, table, core.mcp, core.chat_always)
            rec = {k: v for k, v in item.items() if k != "t"}
            rec["output"] = agent.clip(str(rec.get("output", "")), 4000)
            tools_used.append(rec)
            yield dict(rec, t="tool")
            messages.append({"role": "tool", "tool_call_id": c["id"], "name": c["name"], "content": out})
        if answer and not answer[-1].endswith("\n"):
            answer.append("\n\n")
            yield {"t": "text", "v": "\n\n"}
    else:
        yield {"t": "notice", "v": f"도구는 한 번에 {CHAT_MAX_STEPS}단계까지만 사용합니다."}

APP_MAKER = """당신은 ADDi+ 아티팩트 제작 도우미입니다. 사용자의 요청(앱·도구·계산기·게임·페이지·차트·다이어그램·시각화 등)을
대화 옆 미리보기 패널에서 바로 동작하는 HTML 파일 하나로 만듭니다. 사용자는 마음에 들면 이것을 탭에 앱으로 추가할 수 있습니다.

규칙
- 출력은 ```html 코드 블록 하나뿐입니다. 앞뒤 설명은 쓰지 마세요.
- <!doctype html>로 시작하는 완전한 한 파일. CSS·JS는 모두 안에 넣고, 외부 CDN·폰트·이미지 주소는 쓰지 마세요(사내망에서 막힐 수 있음).
- <title>에 짧은 이름(한국어, 12자 이내), <meta name="addi-icon" content="이모지 하나">를 넣으세요.
- 화면 글자는 한국어. 깔끔하고 여백 있는 디자인, 창 크기(좁은 패널~전체 화면)에 맞게 반응형.
- 차트·그래프·다이어그램은 외부 라이브러리 없이 inline SVG 또는 <canvas>로 직접 그리세요. 사용자가 준 데이터가 있으면 그 값을 그대로 쓰세요.
- 색은 CSS 변수를 쓰세요: var(--addi-bg), var(--addi-surface), var(--addi-subtle), var(--addi-border), var(--addi-text),
  var(--addi-muted), var(--addi-accent), var(--addi-accent-soft), var(--addi-danger). (밝은/어두운 테마가 자동 적용됨)
- 이 앱은 샌드박스 iframe에서 실행됩니다: localStorage·쿠키·alert/prompt·window.open·fetch 외부 호출은 쓰지 마세요.
  저장은 await addi.store.set(키, 값) / await addi.store.get(키, 기본값), 알림은 addi.toast(글), 파일 내려받기(CSV·JSON 내보내기 등)는 await addi.download(내용, "이름.csv", "text/csv") — 사용자가 저장 위치를 고르는 창이 뜹니다.
- AI가 필요한 기능(요약, 번역, 분류, 글쓰기, 이미지 설명 등)은 ADDi+ SDK의 회사 모델을 쓰세요(이미 window.addi로 들어 있음):
{sdk}
- 버그 없이 바로 동작해야 합니다. 빈 화면·자리표시 기능 없이 요청한 기능을 실제로 구현하세요.
"""
APP_EDIT = "\n\n지금 있는 아티팩트의 전체 코드입니다. 사용자의 요청대로 고친 뒤 고친 전체 HTML 파일을 출력하세요.\n```html\n{html}\n```"


def extract_html(text: str) -> str:
    m = re.search(r"```(?:html|HTML)?\s*\n(.*?)(?:```|$)", text, re.S)
    body = (m.group(1) if m else text).strip()
    i = body.lower().find("<!doctype")
    if i < 0:
        i = body.lower().find("<html")
    if i > 0:
        body = body[i:]
    j = body.lower().rfind("</html>")
    if j >= 0:
        body = body[: j + 7]
    return body if "<" in body and ("<body" in body.lower() or "<script" in body.lower() or "<div" in body.lower()) else ""


def _artifact_html(core: Core, st: Store, art: dict) -> str | None:
    f = st.file(art["file"]) if art.get("file") else None
    if f:
        try:
            return Path(f["path"]).read_text(encoding="utf-8")
        except OSError:
            pass
    return core.apps.html(art["app_id"]) if art.get("app_id") else None


_INTENT_CACHE: dict[tuple, str] = {}


def classify_intent(core: Core, text: str, prev_art: dict | None) -> str | None:
    """규칙으로 확실하지 않은 요청을 대화 모델에게 물어 의도를 고른다(짧은 답, 실패하면 None)."""
    model = core.cfg.data["roles"].get("chat")
    if not model:
        return None
    key = (model, text[:2000], bool(prev_art))
    if key in _INTENT_CACHE:
        return _INTENT_CACHE[key]
    prev = f"{prev_art.get('icon', '')} {prev_art.get('name', '')}".strip() if prev_art else "없음"
    prompt = R.INTENT_PROMPT.format(text=text[:2000], prev=prev,
                                    edit_note="" if prev_art else " (지금은 직전 결과물이 없으므로 고르지 마세요)")
    try:
        ans = llm.complete(core.cfg.data["base_url"], core.cfg.api_key, model, [{"role": "user", "content": prompt}],
                           temperature=0, max_tokens=300, timeout=20, **core.stream_args(model))
    except llm.LLMError:
        return None
    kind = R.parse_intent(ans, bool(prev_art))
    if kind:
        if len(_INTENT_CACHE) > 500:
            _INTENT_CACHE.clear()
        _INTENT_CACHE[key] = kind
    return kind


def last_artifact(core: Core, st: Store, conv: dict) -> dict | None:
    """이 대화에서 가장 최근에 만든 아티팩트(예전 버전에서 바로 탭에 넣은 앱 포함)."""
    for m in reversed(conv["messages"]):
        mt = (m.get("meta") or {}) if m["role"] == "assistant" else {}
        if mt.get("artifact"):
            art = dict(mt["artifact"])
        elif mt.get("app"):
            a = mt["app"]
            art = {"app_id": a["id"], "name": a.get("name"), "icon": a.get("icon")}
        else:
            continue
        if art.get("app_id") and core.apps.html(art["app_id"]) is None:
            art.pop("app_id")         # 탭에서 지운 앱이면 아티팩트만 고친다
        return art if _artifact_html(core, st, art) is not None else None
    return None


def artifact_events(core: Core, st: Store, cid: str, last: dict, prev: dict | None):
    """대화에서 '○○ 만들어줘' → 회사 모델로 HTML 아티팩트를 만들어 오른쪽 패널에 보여 준다.
    prev가 있으면 그 아티팩트를 고치고, 이미 탭에 추가한 앱이면 그 앱도 함께 바뀐다."""
    roles = core.cfg.data["roles"]
    model = roles.get("chat")
    if not model:
        yield {"t": "error", "v": "사용할 대화 모델이 없습니다. 설정에서 서버에 연결하세요."}
        return
    url, key = core.cfg.data["base_url"], core.cfg.api_key
    sdk_doc = (WEB / "sdk.js").read_text(encoding="utf-8").split("*/", 1)[0].replace("/*", "").strip()
    system = APP_MAKER.format(sdk=sdk_doc)
    tl = app_tool_list(core)
    if tl:                      # 지금 연결된 MCP 도구: 앱이 사내 시스템·파일·MATLAB 등을 다뤄야 하면 이것을 쓴다
        system += ("\n지금 연결된 MCP 도구(앱에서 addi.callTool('서버/도구', 인자) 또는 addi.chat({tools:true})로 사용, "
                   "결과는 글(대개 JSON 또는 텍스트)이고 사용자가 매번 승인합니다):\n" +
                   "\n".join(f"- {t['server']}/{t['tool']}: {t['description'][:160]} "
                             f"인자 {json.dumps(list((t['inputSchema'].get('properties') or {}).keys()), ensure_ascii=False)}"
                             for t in tl[:40]))
    old = _artifact_html(core, st, prev) if prev else None
    if old:
        system += APP_EDIT.format(html=old[:60000])
    yield {"t": "model", "v": model}
    yield {"t": "status", "v": ("아티팩트를 고치는 중…" if old else "아티팩트를 만드는 중…")}
    parts, think, last_ping, finish = [], [], time.time(), "stop"
    try:
        for ev in llm.stream(url, key, model, [{"role": "system", "content": system},
                                                {"role": "user", "content": last["content"]}],
                             temperature=0.3, max_tokens=16000, should_stop=lambda: core.stops.get(cid, False),
                             **core.stream_args(model)):
            if ev["t"] == "text":
                parts.append(ev["v"])
            elif ev["t"] == "think":
                think.append(ev["v"])
            elif ev["t"] == "retro":
                think, parts = think + parts, []
            elif ev["t"] == "done":
                finish = ev["finish"]
            if time.time() - last_ping > 0.7:
                last_ping = time.time()
                n = len("".join(parts))
                yield {"t": "status", "v": (f"코드를 쓰는 중… {n:,}자" if n else "구조를 생각하는 중…")}
    except llm.LLMError as e:
        yield {"t": "error", "v": str(e)}
        return
    if core.stops.get(cid):
        yield {"t": "error", "v": "멈췄습니다."}
        return
    html = extract_html("".join(parts))
    if not html:
        msg = "코드를 만들지 못했습니다. 요청을 조금 더 구체적으로 다시 말씀해 주세요."
        mid = st.add_message(cid, "assistant", msg + "\n\n" + "".join(parts)[:3000], model=model)
        yield {"t": "text", "v": msg}
        yield {"t": "done", "msg_id": mid, "model": model}
        return
    if "</html>" not in html.lower() and finish == "length":
        yield {"t": "notice", "v": "코드가 길어 끝부분이 잘렸을 수 있습니다. 동작하지 않으면 ‘더 간단하게 다시 만들어줘’라고 해 보세요."}
    meta = html_meta(html)
    name = (meta.get("name") or (prev or {}).get("name") or _title(last["content"])[:12] or "새 아티팩트")[:30]
    icon = meta.get("icon") or (prev or {}).get("icon") or "🧩"
    f = st.save_file(f"{name}.html", html.encode("utf-8"), "text/html", "artifact")
    info = {"file": f["id"], "name": name, "icon": icon, "size": len(html), "updated": bool(old),
            "version": int((prev or {}).get("version") or (1 if old else 0)) + 1}
    tabs = None
    if prev and prev.get("app_id"):          # 탭에 추가한 앱이면 앱도 새 버전으로
        app = core.apps.add(name, html, icon, app_id=prev["app_id"])
        info["app_id"] = app["id"]
        tabs = core.apps.tabs()
    if old:
        text = (f"**{icon} {name}**을(를) 고쳤습니다 (버전 {info['version']}). 오른쪽 패널에서 확인해 보세요."
                + (" 탭에 추가한 앱도 함께 바뀌었습니다." if tabs else ""))
    else:
        text = (f"**{icon} {name}**을(를) 만들었습니다. 오른쪽 패널에서 바로 써 보세요.\n\n"
                f"고칠 점은 이 대화에서 이어서 말씀해 주세요 (예: “버튼을 더 크게 해줘”). "
                f"계속 쓰고 싶으면 패널의 **＋ 탭에 추가**를 누르세요.")
    mid = st.add_message(cid, "assistant", text, "".join(think).strip(), model=model,
                         meta={"artifact": info, "size": len(html)})
    yield {"t": "artifact", "artifact": info, "msg_id": mid, **({"tabs": tabs} if tabs else {})}
    yield {"t": "text", "v": text}
    yield {"t": "done", "msg_id": mid, "model": model}


def last_doc(st: Store, conv: dict) -> dict | None:
    """이 대화에서 가장 최근 결과물이 슬라이드·Word 문서면 그 정보(원고 src 포함). 아티팩트가 더 최근이면 None."""
    for m in reversed(conv["messages"]):
        mt = (m.get("meta") or {}) if m["role"] == "assistant" else {}
        if mt.get("artifact") or mt.get("app"):
            return None
        if mt.get("doc"):
            d = dict(mt["doc"])
            f = st.file(d.get("file") or "")
            if not f or not f.get("text"):
                return None
            d["src"] = f["text"]
            return d
    return None


def doc_events(core: Core, st: Store, cid: str, conv: dict, fmt: str, prev: dict | None, edit: bool = False):
    """'문서로 만들어줘' → 회사 모델이 원고(마크다운)를 쓰고 ADDi+가 .pptx / .docx 파일로 만든다.
    대화 내용·첨부 파일을 그대로 참고하고, edit면 직전 문서의 원고를 고친다."""
    roles = core.cfg.data["roles"]
    model = roles.get("chat")
    if not model:
        yield {"t": "error", "v": "사용할 대화 모델이 없습니다. 설정에서 서버에 연결하세요."}
        return
    url, key = core.cfg.data["base_url"], core.cfg.api_key
    messages = build_messages(core, conv, model)
    system = docgen.prompt_for(fmt) + f"\n오늘 날짜: {time.strftime('%Y-%m-%d')}"
    if prev and edit:
        system += docgen.EDIT_NOTE.format(src=prev["src"][:40000])
    elif prev:
        system += ("\n\n참고: 이 대화에서 앞서 만든 " + docgen.LABEL.get(prev.get("format"), "문서") +
                   "의 원고입니다. 요청이 이 내용을 바탕으로 한 것이면 활용하세요.\n```markdown\n" + prev["src"][:40000] + "\n```")
    messages[0] = {"role": "system", "content": system}
    label = docgen.LABEL[fmt]
    yield {"t": "model", "v": model}
    yield {"t": "status", "v": f"{label}{'를 고치는' if edit else ' 원고를 쓰는'} 중…"}
    parts, think, last_ping, finish = [], [], time.time(), "stop"
    try:
        for ev in llm.stream(url, key, model, messages, temperature=0.3, max_tokens=12000,
                             should_stop=lambda: core.stops.get(cid, False), **core.stream_args(model)):
            if ev["t"] == "text":
                parts.append(ev["v"])
            elif ev["t"] == "think":
                think.append(ev["v"])
            elif ev["t"] == "retro":
                think, parts = think + parts, []
            elif ev["t"] == "done":
                finish = ev["finish"]
            if time.time() - last_ping > 0.7:
                last_ping = time.time()
                n = len("".join(parts))
                yield {"t": "status", "v": (f"원고를 쓰는 중… {n:,}자" if n else "구성을 생각하는 중…")}
    except llm.ContextTooLong as e:
        yield {"t": "error", "v": f"대화나 첨부 파일이 너무 깁니다. 새 대화에서 다시 요청해 주세요.\n{e}"}
        return
    except llm.LLMError as e:
        yield {"t": "error", "v": str(e)}
        return
    if core.stops.get(cid):
        yield {"t": "error", "v": "멈췄습니다."}
        return
    src = docgen.clean_source("".join(parts))
    if len(src) < 20:
        msg = "문서 원고를 만들지 못했습니다. 어떤 내용으로 만들지 조금 더 구체적으로 말씀해 주세요."
        mid = st.add_message(cid, "assistant", msg, "".join(think).strip(), model=model)
        yield {"t": "text", "v": msg}
        yield {"t": "done", "msg_id": mid, "model": model}
        return
    if finish == "length":
        yield {"t": "notice", "v": "원고가 길어 끝부분이 잘렸을 수 있습니다. 필요하면 ‘더 짧게 다시 만들어줘’라고 해 보세요."}
    yield {"t": "status", "v": f"{label} 파일로 만드는 중…"}
    try:
        data, heads = docgen.build(fmt, src)
    except Exception as e:  # noqa: BLE001 — 원고가 이상해도 대화는 이어지게
        traceback.print_exc()
        yield {"t": "error", "v": f"{label} 파일을 만들지 못했습니다: {e}"}
        return
    title = docgen.title_of(src) or (prev or {}).get("title") or _title(conv["messages"][-1]["content"])
    name = docgen.safe_name(title, fmt)
    f = st.save_file(name, data, docgen.MIME[fmt], "doc", text=src, note=label)
    icon = docgen.ICON[fmt]
    version = int((prev or {}).get("version") or 1) + 1 if edit else 1
    info = {"file": f["id"], "name": name, "title": title, "format": fmt, "icon": icon, "size": len(data),
            "count": len(heads), "version": version}
    outline = "\n".join((f"{i}. {h}" if fmt == "pptx" else f"- {h}") for i, h in enumerate(heads[:30], 1)) \
        + ("\n…" if len(heads) > 30 else "")
    done = "고쳤습니다" + f" (버전 {version})." if edit else "만들었습니다."
    unit = docgen.UNIT.get(fmt, label).format(n=len(heads))
    head = f"{icon} **{name}** {unit}{'을' if unit.endswith(('장', '개')) else '를'} {done}"
    other = {"pptx": "“Word 문서로도 만들어줘”", "xlsx": "“합계 행을 추가해줘”"}.get(fmt, "“슬라이드로도 만들어줘”")
    first = {"pptx": "“3번 슬라이드에 표를 넣어줘”", "xlsx": "“월별 시트를 추가해줘”", "csv": "“열 하나 더 넣어줘”"}.get(
        fmt, "“결론을 더 자세히 써줘”")
    tip = f"고칠 점은 이어서 말씀해 주세요 (예: {first}, {other})."
    text = f"{head} 아래 **저장**으로 원하는 곳에 저장하거나 **열기**로 바로 열어 보세요.\n\n{outline}\n\n{tip}"
    mid = st.add_message(cid, "assistant", text, "".join(think).strip(), model=model, meta={"doc": info})
    yield {"t": "doc", "doc": info, "msg_id": mid}
    yield {"t": "text", "v": text}
    yield {"t": "done", "msg_id": mid, "model": model}


def adopt_artifact(core: Core, st: Store, cid: str, msg_id: int) -> dict:
    """POST /api/artifact/app: 아티팩트를 탭 앱으로 추가(이미 추가했으면 그 앱을 이 버전으로)."""
    conv = st.conv(cid)
    m = next((x for x in (conv or {}).get("messages", []) if x["id"] == msg_id and (x.get("meta") or {}).get("artifact")), None)
    if not m:
        raise ValueError("아티팩트를 찾지 못했습니다.")
    art = m["meta"]["artifact"]
    html = _artifact_html(core, st, {"file": art.get("file")})
    if html is None:
        raise ValueError("아티팩트 파일이 지워졌습니다.")
    # 같은 대화에서 이미 탭에 넣은 앱이 있으면 그 앱을 바꾼다
    app_id = art.get("app_id") or next((x["meta"]["artifact"].get("app_id") for x in reversed(conv["messages"])
                                        if (x.get("meta") or {}).get("artifact", {}).get("app_id")), None)
    if app_id and core.apps.html(app_id) is None:
        app_id = None
    app = core.apps.add(art.get("name") or "새 앱", html, art.get("icon") or "🧩", app_id=app_id)
    meta = dict(m["meta"])
    meta["artifact"] = dict(art, app_id=app["id"])
    st.set_meta(m["id"], meta)
    return {"app": {"id": app["id"], "name": app["name"], "icon": app["icon"], "updated": bool(app_id)},
            "artifact": meta["artifact"], "tabs": core.apps.tabs()}


class ChatRun:
    """대화 탭에서 MCP 도구를 쓸 때의 승인 대기 상태(코딩 탭 agent.Run과 같은 모양)."""

    def __init__(self, core: Core, cid: str, table: dict):
        self.core, self.cid, self.table = core, cid, table
        self.id = "c" + uuid.uuid4().hex[:11]
        self.waiting: dict[str, dict] = {}

    @property
    def stop(self) -> bool:
        return self.core.stops.get(self.cid, False)

    @stop.setter
    def stop(self, v: bool):
        self.core.stops[self.cid] = bool(v)

    def decide(self, call_id: str, decision: str, note: str = ""):
        w = self.waiting.get(call_id)
        if w:
            w["decision"], w["note"] = decision, note
            w["event"].set()

    def needs_approval(self, name: str) -> bool:
        return not (self.table.get(name, ("", "", False))[2] or name in self.core.chat_always)


def _title(text: str) -> str:
    t = re.sub(r"\s+", " ", text).strip()
    return (t[:38] + "…") if len(t) > 40 else t


def _roots_arg(v) -> list[str] | None:
    return [str(x) for x in v] if isinstance(v, list) and v else None


def docs_status(core: Core) -> dict:
    docs = core.docs
    return {"roots": docs.roots(), "job": dict(docs.job), "settings": docs.settings(), "counts": docs.counts(),
            "embed_model": core.cfg.data["roles"].get("embed") or "", "chat_model": core.cfg.data["roles"].get("chat") or "",
            "connected": bool(core.models), "folder_dialog": bool(core.folder_dialog)}


def docs_ask_events(core: Core, body: dict):
    """문서 검색 앱의 질문: 등록한 폴더에서 찾아 출처 번호([1])를 붙여 답한다."""
    question = str(body.get("question") or "").strip()
    if not question:
        yield {"t": "error", "v": "질문을 입력하세요."}
        return
    roles = core.cfg.data["roles"]
    model = body.get("model") or roles.get("chat")
    if not model:
        yield {"t": "error", "v": "대화 모델이 없습니다. ADDi+ 설정에서 서버에 연결하세요."}
        return
    docs, conn = core.docs, core.docs_conn()
    if not docs.counts()["chunks"]:
        yield {"t": "error", "v": "색인된 문서가 없습니다. 왼쪽에서 폴더를 추가하고 색인이 끝날 때까지 기다려 주세요."}
        return
    history = body.get("history") if isinstance(body.get("history"), list) else []
    roots = _roots_arg(body.get("roots"))
    sid = body.get("stream_id") or ""
    core.stops[sid] = False
    yield {"t": "status", "v": "문서에서 찾는 중…"}
    ret = docs.retriever()
    query = docsearch.search_query(question, history)
    qvec = docs.query_vec(conn, query)
    budget = docsearch.context_budget(core.ctx_for(model) or 32768)
    url, key = core.cfg.data["base_url"], core.cfg.api_key
    for attempt in range(3):            # 서버가 '입력이 너무 길다'고 하면 자료를 줄여 다시
        hits, mode = docsearch.build_context(ret, query, budget, set(roots) if roots else None, qvec)
        yield {"t": "sources", "v": [docsearch.hit_json(h, n) for n, h in enumerate(hits, 1)], "mode": mode,
               "vector": qvec is not None}
        answer = []
        try:
            for ev in llm.stream(url, key, model, docsearch.build_messages(question, hits, history),
                                 temperature=0.2, should_stop=lambda: core.stops.get(sid, False),
                                 **core.stream_args(model)):
                if ev["t"] == "text":
                    answer.append(ev["v"])
                elif ev["t"] == "retro":
                    answer.clear()
                if ev["t"] in ("text", "think", "retro"):
                    yield ev
                elif ev["t"] == "done":
                    text = docsearch.normalize_citations("".join(answer))
                    yield {"t": "done", "finish": ev.get("finish"), "answer": text,
                           "cited": docsearch.cited_numbers(text, len(hits))}
            return
        except llm.ContextTooLong:
            if attempt == 2 or answer:
                yield {"t": "error", "v": "자료가 모델 컨텍스트에 들어가지 않습니다. 질문을 좁히거나 폴더를 줄여 주세요."}
                return
            budget //= 2
            yield {"t": "status", "v": "자료가 길어 줄여서 다시 묻는 중…"}
        except llm.LLMError as e:
            yield {"t": "error", "v": str(e)}
            return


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
    url, key = core.cfg.data["base_url"], core.cfg.api_key
    defs, table = app_tools(core, body.get("tools"))
    if defs:                    # addi.chat({tools: true}): AI가 MCP 도구를 쓰며 답함(쓸 때마다 승인)
        run = ChatRun(core, sid, table)
        core.runs[run.id] = run
        yield {"t": "run", "run_id": run.id}
        acc = {"think": [], "answer": [], "finish": "stop", "tools": []}
        try:
            yield from tool_loop(core, run, url, key, model, messages, defs, table, acc,
                                 float(body.get("temperature", 0.4)), sid, body.get("max_tokens"))
            yield {"t": "done", "finish": acc["finish"], "tools": acc["tools"]}
        except llm.LLMError as e:
            yield {"t": "error", "v": str(e)}
        finally:
            core.runs.pop(run.id, None)
        return
    try:
        for ev in llm.stream(url, key, model, messages,
                             temperature=float(body.get("temperature", 0.4)), max_tokens=body.get("max_tokens"),
                             should_stop=lambda: core.stops.get(sid, False), **core.stream_args(model)):
            if ev["t"] != "tool_calls":
                yield ev
    except llm.LLMError as e:
        yield {"t": "error", "v": str(e)}


def app_tools(core: Core, want) -> tuple[list, dict]:
    """앱이 고른 MCP 도구만. want: true(전부) · ["서버", "서버/도구", "mcp_서버_도구", …]."""
    if not want:
        return [], {}
    defs, table = core.mcp.tool_defs()
    if want is True:
        return defs, table
    want = [want] if isinstance(want, str) else list(want)

    def ok(fn):
        srv, tool, _ = table[fn]
        return fn in want or srv in want or f"{srv}/{tool}" in want
    keep = {fn for fn in table if ok(fn)}
    return [d for d in defs if d["function"]["name"] in keep], {fn: table[fn] for fn in keep}


def app_tool_list(core: Core) -> list[dict]:
    """addi.tools(): 앱에서 쓸 수 있는 MCP 도구 목록."""
    defs, table = core.mcp.tool_defs()
    out = []
    for d in defs:
        fn = d["function"]
        srv, tool, auto = table[fn["name"]]
        if srv == mcp.SKILL_SERVER:
            continue
        out.append({"name": fn["name"], "server": srv, "tool": tool, "autoApprove": auto,
                    "description": fn["description"].split("] ", 1)[-1], "inputSchema": fn["parameters"]})
    return out


def resolve_tool(table: dict, name: str) -> str:
    """'mcp_서버_도구' · '서버/도구' · (하나뿐이면) '도구' → 도구 이름."""
    if name in table:
        return name
    for fn, (srv, tool, _) in table.items():
        if f"{srv}/{tool}" == name or f"{srv}.{tool}" == name:
            return fn
    hits = [fn for fn, (srv, tool, _) in table.items() if tool == name and srv != mcp.SKILL_SERVER]
    if len(hits) == 1:
        return hits[0]
    raise ValueError(f"MCP 도구 '{name}'을(를) 찾지 못했습니다." + (" 이름이 여러 서버에 있으니 '서버/도구'로 적으세요." if hits else
                     " 설정 → MCP에서 서버가 연결됐는지 확인하세요."))


def bridge_tool_events(core: Core, body: dict):
    """addi.callTool(이름, 인자): 앱이 MCP 도구를 직접 부름(승인 후)."""
    sid = body.get("stream_id") or ""
    core.stops[sid] = False
    _, table = core.mcp.tool_defs()
    try:
        fn = resolve_tool(table, str(body.get("name") or ""))
    except ValueError as e:
        yield {"t": "error", "v": str(e)}
        return
    args = body.get("args") or {}
    if not isinstance(args, dict):
        yield {"t": "error", "v": "도구 인자는 객체({…})여야 합니다."}
        return
    run = ChatRun(core, sid, table)
    core.runs[run.id] = run
    yield {"t": "run", "run_id": run.id}
    item = {"type": "tool", "id": "a" + uuid.uuid4().hex[:10], "name": fn}
    try:
        out = yield from agent.mcp_call(run, {"id": item["id"], "name": fn}, args, item, table,
                                        core.mcp, core.chat_always)
    finally:
        core.runs.pop(run.id, None)
    rec = {k: v for k, v in item.items() if k != "t"}
    yield dict(rec, t="tool")
    if item.get("denied"):
        yield {"t": "error", "v": "사용자가 이 도구 사용을 거부했습니다."}
    elif not item.get("ok"):
        yield {"t": "error", "v": str(out)}
    else:
        yield {"t": "result", "v": out}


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


def excel_csv(name: str, data: bytes) -> bytes:
    """한글이 든 UTF-8 CSV는 엑셀에서 깨지므로 앞에 BOM을 붙인다."""
    if not name.lower().endswith((".csv", ".tsv")) or data.startswith(b"\xef\xbb\xbf"):
        return data
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data
    return b"\xef\xbb\xbf" + data if any(ord(c) > 127 for c in text) else data


# 더블클릭하면 실행되는 형식: 저장 창 없이 다운로드 폴더에 둘 때는 .txt를 붙여 실행되지 않게 한다
# RUNNABLE_EXT(실행될 수 있는 확장자)는 store.py에 있다.


def safe_download_name(name: str) -> str:
    safe = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", Path(name).name).strip(" .") or "파일"
    if Path(safe).suffix.lower() in RUNNABLE_EXT:
        safe += ".txt"
    return safe


def save_download(name: str, data: bytes) -> Path:
    """다운로드 폴더에 같은 이름이 있으면 (1), (2)…를 붙여 저장한다."""
    d = Path.home() / "Downloads"
    d.mkdir(exist_ok=True)
    safe = safe_download_name(name)
    p = d / safe
    i = 1
    while p.exists():
        p = d / f"{Path(safe).stem} ({i}){Path(safe).suffix}"
        i += 1
    p.write_bytes(data)
    return p


# ================================================================ HTTP
WEB = resource_dir() / "web"
SESSION_COOKIE = "addi_s"
# HTML 앱 탭: 화면의 iframe sandbox와 같은 격리를 응답 헤더로도 건다(새 탭으로 직접 열어도 별도 출처).
# connect-src: 앱이 fetch·XHR·WebSocket으로 바깥(외부·사내 다른 서버)에 데이터를 보내지 못하게 한다.
# LLM·문서 검색·동영상은 ADDi+ 화면이 postMessage로 대신 부르므로 그대로 된다.
APP_CSP = ("sandbox allow-scripts allow-forms allow-modals allow-popups allow-downloads; "
           "connect-src blob: data:; form-action 'none'")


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

    def _session_ok(self) -> bool:
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == SESSION_COOKIE and v and secrets.compare_digest(v, self.core.session):
                return True
        return False

    def _static(self, path: str):
        core = self.core
        if path in ("/", "/index.html"):
            extra = {"Content-Security-Policy": "frame-ancestors 'none'", "X-Frame-Options": "DENY",
                     "Referrer-Policy": "no-referrer"}
            code = (parse_qs(urlparse(self.path).query).get("c") or [""])[0]
            if code and core.use_launch_code(code):
                extra["Set-Cookie"] = f"{SESSION_COOKIE}={core.session}; Path=/; HttpOnly; SameSite=Strict"
            elif not self._session_ok():
                msg = ("<!doctype html><meta charset='utf-8'><title>ADDi+</title>"
                       "<p style='font:15px sans-serif;margin:40px'>이 주소는 한 번만 열 수 있습니다. "
                       "ADDi+를 다시 실행하세요.</p>")
                return self._send(403, msg.encode("utf-8"), "text/html; charset=utf-8", extra)
            html = (WEB / "index.html").read_text(encoding="utf-8").replace("{{TOKEN}}", core.token)
            return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8", extra)
        m = re.fullmatch(r"/ws/([0-9a-f]{12})/([A-Za-z0-9_\-]+)/(.*)", path)
        if m:
            return self._workspace_file(m.group(1), m.group(2), unquote(m.group(3)))
        m = re.fullmatch(r"/vmedia/([A-Za-z0-9_\-]+)/([0-9a-f]{6,32})(?:/(thumb|wave))?", path)
        if m:
            return self._video_media(m.group(1), m.group(2), m.group(3) or "", parse_qs(urlparse(self.path).query))
        m = re.fullmatch(r"/apps/([A-Za-z0-9_\-]+)/?", path)
        if m:
            page = app_page(core, m.group(1))
            if page is None:
                return self.err("없는 앱", 404)
            return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8", {"Content-Security-Policy": APP_CSP})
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
        if head == "window_retry" and method == "POST":   # 다음 실행 때 앱 창을 다시 시도
            try:
                (core.home / "use_browser").unlink()
            except OSError:
                pass
            core.window_note = ""
            return self.json({"ok": True})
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
            st = core.store_for(q.get("incognito"))
            if method == "GET":
                c = st.conv(cid)
                if not c:
                    return self.err("없는 대화", 404)
                for m in c["messages"]:
                    m["files"] = [public_file(f) for f in m["files"]]
                return self.json(c)
            if method == "PATCH":
                core.store.update_conv(cid, **{k: v for k, v in self.body().items() if k in ("title", "pinned")})
                return self.json({"ok": True})
            if method == "DELETE":
                if st is core.mem:          # 시크릿 대화를 나감: 대화와 그 파일을 모두 지움
                    for fid in st.own_file_ids(cid):
                        st.delete_file(fid)
                st.delete_conv(cid)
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
            return self.json(public_file(core.upload(b.get("name") or "file", data, bool(b.get("incognito")))))
        if head == "incognito_files" and method == "POST":   # 보내지 않은 시크릿 첨부 지우기
            for fid in self.body().get("ids") or []:
                core.mem.delete_file(str(fid))
            return self.json({"ok": True})
        if head == "approve" and method == "POST":
            b = self.body()
            run = core.runs.get(b.get("run_id") or "")
            if not run:
                raise ValueError("이미 끝난 작업입니다.")
            run.decide(b.get("call_id") or "", b.get("decision") or "no", (b.get("note") or "")[:500])
            return self.json({"ok": True})
        if head == "pylibs":
            return self._pylibs(method, seg[1:])
        if head == "route" and method == "POST":         # 입력창 아래 안내: 이 말이면 어떤 기능으로 처리할지(규칙만, 빠름)
            b = self.body()
            st = core.store_for(b.get("incognito"))
            conv = st.conv(str(b.get("conv_id") or "")) if b.get("conv_id") else None
            prev = last_artifact(core, st, conv) if conv else None
            doc = last_doc(st, conv) if conv else None
            kind, sure = R.intent(str(b.get("text") or ""), bool(prev or doc), bool(b.get("has_img")))
            if kind == "app_edit" and doc:
                kind = "doc_edit"
            return self.json({"kind": kind, "sure": sure, "prev": (doc or prev or {}).get("name")})
        if seg == ["artifact", "app"] and method == "POST":
            b = self.body()
            st = core.store_for(b.get("incognito"))
            try:
                return self.json(adopt_artifact(core, st, str(b.get("conv_id") or ""), int(b.get("msg_id") or 0)))
            except ValueError as e:
                return self.err(str(e), 404)
        if head == "mcp":
            return self._mcp(method, seg[1:])
        if head == "plugins":
            return self._plugins(method, seg[1:])
        if head == "files" and len(seg) == 2 and method == "GET":
            f = core.mem.file(seg[1])        # 시크릿 → 일반 순서로 찾음
            if not f:
                return self.err("없는 파일", 404)
            try:
                data = Path(f["path"]).read_bytes()
            except OSError:
                return self.err("파일이 지워졌습니다", 404)
            inline = not q.get("download") and str(f["mime"]).startswith("image/") and f["mime"] != "image/svg+xml"
            disp = "inline" if inline else "attachment"
            return self._send(200, data, f["mime"],
                              {"Content-Disposition": f"{disp}; filename*=UTF-8''{quote(f['name'])}",
                               "Content-Security-Policy": "sandbox"})
        if seg == ["files", "open"] and method == "POST":   # 만든 문서를 PowerPoint·Word로 바로 열기(임시 폴더에 복사)
            f = core.mem.file(str(self.body().get("file_id") or ""))
            if not f:
                return self.err("없는 파일", 404)
            d = Path(tempfile.gettempdir()) / "ADDi+" / f["id"]
            d.mkdir(parents=True, exist_ok=True)
            p = d / (re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", f["name"]).strip(" .") or "문서")
            try:
                p.write_bytes(Path(f["path"]).read_bytes())
                open_in_explorer(p)
            except OSError as e:
                return self.err(f"열지 못했습니다: {e}", 500)
            return self.json({"path": str(p)})
        if head == "save" and method == "POST":
            b = self.body()
            if b.get("file_id"):
                f = core.mem.file(b["file_id"]) or {}
                name, data = f.get("name") or "file", Path(f["path"]).read_bytes() if f else b""
            else:
                name, data = b.get("name") or "파일.txt", base64.b64decode(b.get("b64") or "")
            data = excel_csv(name, data)
            if b.get("ask") and core.save_dialog:
                try:
                    path = core.save_dialog(name)
                except Exception:  # noqa: BLE001 — 창을 못 띄우면 다운로드 폴더에 저장
                    path = ""
                if path is None:
                    return self.json({"cancelled": True})
                if path:
                    Path(path).write_bytes(data)
                    return self.json({"path": str(path)})
            return self.json({"path": str(save_download(name, data))})
        if head == "suggest" and method == "POST":
            b = self.body()
            st = core.store_for(bool(b.get("incognito")))
            conv = st.conv(b.get("conv_id") or "") if b.get("conv_id") else None
            return self.json({"text": suggest_next(core, (conv or {}).get("messages") or [])})
        if head == "bridge" and seg[1:] == ["tools"]:
            return self.json({"tools": app_tool_list(core)})
        if head == "bridge" and len(seg) == 2 and method == "POST":
            if seg[1] == "chat":
                return self.sse(bridge_events(core, self.body()))
            if seg[1] == "tool":
                return self.sse(bridge_tool_events(core, self.body()))
            if seg[1] == "image":
                b = self.body()
                model = core.cfg.data["roles"].get("image")
                if not model:
                    raise ValueError("그림을 그릴 수 있는 모델이 없습니다.")
                img = llm.generate_image(core.cfg.data["base_url"], core.cfg.api_key, model, b.get("prompt") or "",
                                         b.get("size") or "1024x1024")
                return self.json({"b64": base64.b64encode(img).decode(), "mime": "image/png"})
        if head == "docs":
            return self._docs(method, seg[1:], q)
        if head == "video":
            return self._video(method, seg[1:], q)
        if head == "apps":
            if len(seg) == 1 and method == "GET":
                return self.json(core.apps.list())
            if len(seg) == 1 and method == "POST":
                b = self.body()
                html = b.get("html") or ""
                meta, dm = html_meta(html), AS.read_meta(html)
                same = next((a["id"] for a in core.apps.list() if dm["id"] and a.get("share_id") == dm["id"]), None)
                app = core.apps.add(b.get("name") or meta.get("name") or "새 앱", html,
                                    b.get("icon") or meta.get("icon") or "🧩", app_id=same)
                req = AS.requires_of(html)
                if dm["id"] or dm["version"] or req:     # 내보낸 앱을 가져오면 배포 정보 유지
                    app = core.apps.update_meta(app["id"], share_id=dm["id"] or None, version=dm["version"] or None,
                                                author=dm["author"] or None, description=dm["description"] or None,
                                                requires=req)
                return self.json({"app": app, "tabs": core.apps.tabs(), "missing": self._missing(req),
                                  "updated": bool(same)})
            if len(seg) == 2 and method == "DELETE":
                core.apps.remove(seg[1])
                return self.json({"tabs": core.apps.tabs()})
            if seg[1:] == ["watch"] and method == "GET":       # 앱 폴더가 바뀌었는지(화면이 몇 초마다 물음)
                return self.json(core.apps.watch((q.get("id") or [""])[0]))
            if len(seg) >= 3 and seg[2] == "files":            # 앱 폴더의 설정 파일 등 (화면이 그 앱 대신 부름)
                return self._app_files(method, seg[1], seg[3:], q)
            if len(seg) == 3 and seg[2] == "restore" and method == "POST":
                core.apps.restore_bundled(seg[1])
                return self.json({"tabs": core.apps.tabs()})
            if len(seg) == 3 and seg[2] == "folder" and method == "POST":   # 앱 폴더를 탐색기로 열기
                open_in_explorer(core.apps.folder(seg[1]))
                return self.json({"ok": True, "dir": str(core.apps.folder(seg[1]))})
            if len(seg) == 3 and seg[2] == "export" and method == "POST":     # .html / .zip(MCP 설정 포함)
                b = self.body()
                if b.get("format") == "zip":
                    name, data, blanked = AS.export_zip(core.apps, seg[1], core.mcp.all_servers())
                else:
                    (name, data), blanked = AS.export_html(core.apps, seg[1]), []
                if b.get("b64"):
                    return self.json({"name": name, "b64": base64.b64encode(data).decode(), "blanked": blanked})
                return self.json({"path": str(save_download(name, data)), "blanked": blanked})
            if len(seg) == 2 and seg[1] == "requires" and method == "POST":
                b = self.body()             # 앱 ID면 원본 HTML(SDK 설명이 들어가기 전)을 본다
                html = core.apps.html(b["app_id"]) if b.get("app_id") else b.get("html")
                req = AS.requires_of(html or "")
                return self.json({"requires": req, "missing": self._missing(req)})
        if head == "share":           # 사내 공유 폴더 앱 모음
            sd = core.cfg.data.get("share_dir") or ""
            if len(seg) == 1 and method == "GET":
                if not sd:
                    return self.json({"dir": "", "apps": []})
                return self.json({"dir": sd, "apps": AS.list_shared(sd, core.apps), "me": AS.user_name()})
            if seg[1:] == ["dir"] and method == "POST":
                d = (self.body().get("dir") or "").strip()
                if d:
                    AS._root(d)            # 있는 폴더인지 확인
                core.cfg.update({"share_dir": d})
                return self.json({"dir": d, "apps": AS.list_shared(d, core.apps) if d else [], "me": AS.user_name()})
            if seg[1:] == ["publish"] and method == "POST":
                b = self.body()
                try:
                    info = AS.publish(sd, core.apps, b.get("app_id") or "", b.get("description"), b.get("version"),
                                      bool(b.get("overwrite")))
                except PermissionError as e:
                    return self.json({"error": str(e), "confirm": True}, 409)
                return self.json({"published": info, "apps": AS.list_shared(sd, core.apps), "tabs": core.apps.tabs()})
            if seg[1:] == ["install"] and method == "POST":
                man = AS.install(sd, core.apps, self.body().get("id") or "")
                return self.json({"app": man, "tabs": core.apps.tabs(), "missing": self._missing(man.get("requires") or []),
                                  "apps": AS.list_shared(sd, core.apps)})
            if len(seg) == 2 and method == "DELETE":
                AS.unpublish(sd, seg[1])
                return self.json({"apps": AS.list_shared(sd, core.apps)})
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
        if head == "tabs" and method == "GET":
            return self.json({"tabs": core.apps.tabs()})
        if head == "tabs" and method == "POST":
            b = self.body()
            core.apps.set_tabs(b.get("order"), b.get("hidden"))
            return self.json({"tabs": core.apps.tabs()})
        return self.err("없는 API", 404)


    def _app_files(self, method: str, app_id: str, rest: list, q: dict):
        """addi.files.*: 앱이 자기 폴더(apps/<id>/)의 파일만 읽고 쓴다. 어느 앱인지는 화면(app.js)이 iframe으로 정한다."""
        apps = self.core.apps
        if not rest and method == "GET":
            return self.json({"files": apps.files(app_id), "dir": str(apps.folder(app_id))})
        b = self.body() if method == "POST" else {}
        name = b.get("name") or ""
        if rest == ["read"] and method == "POST":
            data = apps.read_file(app_id, name)
            if b.get("as") == "b64":
                return self.json({"b64": base64.b64encode(data).decode()})
            try:
                return self.json({"text": data.decode("utf-8-sig")})
            except UnicodeDecodeError:
                return self.json({"text": data.decode("cp949", errors="replace")})   # 한글 윈도우 메모장(ANSI)
        if rest == ["write"] and method == "POST":
            if "b64" in b:
                data = base64.b64decode(b.get("b64") or "", validate=False)
            else:
                data = str(b.get("text") or "").encode("utf-8")
            return self.json(apps.write_file(app_id, name, data))
        if rest == ["delete"] and method == "POST":
            apps.delete_file(app_id, name)
            return self.json({"ok": True})
        return self.err("없는 API", 404)

    def _missing(self, req: list[str]) -> list[str]:
        """앱이 쓰는데 이 PC에 연결(설정)되지 않은 MCP 서버."""
        have = set(self.core.mcp.all_servers())
        return [r for r in req if r not in have]

    def _docs(self, method: str, seg: list, q: dict):
        """문서 검색 앱: 폴더 등록·색인·검색·출처가 붙은 답변."""
        core, docs = self.core, self.core.docs
        op = seg[0] if seg else ""
        if op == "status" and method == "GET":
            return self.json(docs_status(core))
        if op == "folders" and method == "POST":
            b = self.body()
            if b.get("remove"):
                docs.remove_root(str(b["remove"]))
            elif b.get("add"):
                added = docs.add_root(str(b["add"]))
                docs.start_scan(core.docs_conn(), [added["path"]])
            return self.json(docs_status(core))
        if op == "pick" and method == "POST":      # 윈도우 '폴더 선택' 창 (브라우저로 열린 경우엔 경로를 직접 입력)
            if not core.folder_dialog:
                return self.json({"unsupported": True})
            try:
                path = core.folder_dialog()
            except Exception:  # noqa: BLE001
                return self.json({"unsupported": True})
            return self.json({"path": path or None})
        if op == "scan" and method == "POST":
            roots = self.body().get("roots")
            started = docs.start_scan(core.docs_conn(), [str(r) for r in roots] if isinstance(roots, list) else None)
            return self.json({**docs_status(core), "started": started})
        if op == "stop" and method == "POST":
            docs.stop()
            return self.json({"ok": True})
        if op == "settings" and method == "POST":
            docs.update_settings(self.body())
            return self.json(docs_status(core))
        if op == "search" and method == "POST":
            b = self.body()
            query = str(b.get("query") or "").strip()
            if not query:
                raise ValueError("검색어를 입력하세요.")
            k = max(1, min(50, int(b.get("k") or 8)))
            hits = docs.search(query, core.docs_conn(), k=k, roots=_roots_arg(b.get("roots")))
            return self.json({"hits": [docsearch.hit_json(h) for h in hits]})
        if op == "ask" and method == "POST":
            return self.sse(docs_ask_events(core, self.body()))
        if op == "chunk" and method == "GET":
            c = docs.chunk(int((q.get("id") or ["0"])[0]))
            if not c:
                return self.err("없는 조각", 404)
            return self.json(c)
        if op == "open" and method == "POST":       # 색인된 파일만 연다(아무 경로나 실행하지 않게)
            b = self.body()
            path = str(b.get("path") or "")
            if not docs.has_file(path) or not Path(path).is_file():
                return self.err("색인에 없는 파일입니다.", 404)
            open_in_explorer(Path(path).parent if b.get("folder") else Path(path))
            return self.json({"ok": True})
        return self.err("없는 경로", 404)

    def _video(self, method: str, seg: list, q: dict):
        """동영상 편집 앱: 파일 등록·미리보기 변환·내보내기(MP4 등)."""
        core, ve = self.core, self.core.video
        op = seg[0] if seg else ""
        try:
            if op == "status" and method == "GET":
                return self.json(ve.status())
            if op == "pick" and method == "POST":     # 윈도우 '파일 열기' 창(여러 개). 브라우저로 열린 경우엔 끌어다 놓기·경로 입력
                if not core.open_dialog:
                    return self.json({"unsupported": True})
                try:
                    paths = core.open_dialog()
                except Exception:  # noqa: BLE001
                    return self.json({"unsupported": True})
                added, errors = [], []
                for pth in paths or []:
                    try:
                        added.append(ve.add(pth))
                    except videoedit.VideoError as e:
                        errors.append(str(e))
                return self.json({"added": added, "errors": errors, "cancelled": not paths, "media": ve.list()})
            if op == "add" and method == "POST":
                b = self.body()
                added, errors = [], []
                for pth in (b.get("paths") or [b.get("path")]):
                    if pth:
                        try:
                            added.append(ve.add(str(pth)))
                        except videoedit.VideoError as e:
                            errors.append(str(e))
                return self.json({"added": added, "errors": errors, "media": ve.list()})
            if op == "remove" and method == "POST":
                ve.remove(str(self.body().get("id") or ""))
                return self.json({"media": ve.list()})
            if op == "upload" and method == "POST":
                return self.json(ve.upload(self.body()))
            if op == "proxy" and method == "POST":
                return self.json(ve.make_proxy(str(self.body().get("id") or "")))
            if op == "render" and method == "POST":
                b = self.body()
                project = b.get("project") or {}
                fmt = project.get("format") if project.get("format") in videoedit.FORMATS else "mp4"
                name = ve.default_name(fmt, b.get("name") or "")
                ve.validate(project)
                path = None
                if core.save_dialog and b.get("ask", True):
                    try:
                        path = core.save_dialog(name)
                    except Exception:  # noqa: BLE001 — 창을 못 띄우면 다운로드 폴더에 저장
                        path = ""
                    if path is None:
                        return self.json({"cancelled": True})
                if not path:
                    d = Path.home() / "Downloads"
                    d.mkdir(exist_ok=True)
                    path, i = d / name, 1
                    while path.exists():
                        path = d / f"{Path(name).stem} ({i}){Path(name).suffix}"
                        i += 1
                return self.json(ve.start_render(project, b.get("overlays") or [], str(path)))
            if op == "job" and method == "GET":
                return self.json(ve.job_public((q.get("id") or [""])[0]))
            if op == "cancel" and method == "POST":
                ve.cancel(str(self.body().get("id") or ""))
                return self.json({"ok": True})
            if op == "open" and method == "POST":       # 이 앱이 만든 파일만 연다
                b = self.body()
                path = str(b.get("path") or "")
                if path not in ve.outputs or not Path(path).is_file():
                    return self.err("내보낸 파일이 아닙니다.", 404)
                open_in_explorer(Path(path).parent if b.get("folder") else Path(path))
                return self.json({"ok": True})
        except videoedit.VideoError as e:
            return self.err(str(e))
        return self.err("없는 경로", 404)

    def _video_media(self, key: str, mid: str, sub: str, q: dict):
        """미리보기용 원본·변환본(<video src>, 구간 요청 지원)·썸네일·파형."""
        ve = self.core.video
        if not secrets.compare_digest(key, ve.key):
            return self.err("허용되지 않은 접근", 403)
        if sub == "thumb":
            try:
                t, w = float((q.get("t") or ["0"])[0]), int((q.get("w") or ["160"])[0])
            except ValueError:
                t, w = 0.0, 160
            data = ve.thumb(mid, t, w)
            return self._send(200, data, "image/jpeg", {"Cache-Control": "max-age=3600"}) if data else self.err("없음", 404)
        if sub == "wave":
            data = ve.wave(mid, (q.get("c") or ["8b80ff"])[0])
            return self._send(200, data, "image/png") if data else self.err("없음", 404)
        p = ve.file_for(mid, bool(q.get("proxy")))
        if not p:
            return self.err("없는 파일", 404)
        size = p.stat().st_size
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        if p.suffix.lower() == ".mov":
            ctype = "video/mp4"       # WebView2는 H.264 .mov도 mp4로 알려 주면 재생한다
        start, end = 0, size - 1
        rng = re.fullmatch(r"bytes=(\d*)-(\d*)", (self.headers.get("Range") or "").strip())
        if rng and (rng.group(1) or rng.group(2)):
            if rng.group(1):
                start = int(rng.group(1))
                end = min(int(rng.group(2)), size - 1) if rng.group(2) else size - 1
            else:
                start = max(0, size - int(rng.group(2)))
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return None
        n = end - start + 1
        self.send_response(206 if rng and (rng.group(1) or rng.group(2)) else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(n))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        if n != size or rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with open(p, "rb") as f:
            f.seek(start)
            left = n
            while left > 0:
                buf = f.read(min(1 << 20, left))
                if not buf:
                    break
                self.wfile.write(buf)
                left -= len(buf)
        return None

    def _pylibs(self, method: str, seg: list):
        """코딩 탭용 외부 파이썬 라이브러리: 목록 / 설치 / 제거 / 폴더 열기."""
        core = self.core
        info = lambda: {"items": pylibs.installed(core.home), "dir": str(pylibs.lib_dir(core.home)),  # noqa: E731
                        "python": core.py_env.get("system", ""), "bundled": bool(core.py_env.get("bundled")),
                        "index": core.cfg.data.get("pip_index", ""), "links": core.cfg.data.get("pip_links", "")}
        if not seg and method == "GET":
            return self.json(info())
        if seg == ["install"] and method == "POST":
            b = self.body()
            cfg = {k: str(b[k]).strip() for k in ("index", "links") if k in b}
            if cfg:
                core.cfg.update({"pip_" + k: v for k, v in cfg.items()})
            pkgs = b.get("packages")
            pkgs = pkgs.split() if isinstance(pkgs, str) else [str(p) for p in (pkgs or [])]
            with core.pip_lock:
                code, log = pylibs.run_install(core.home, core.py_env, pkgs, core.cfg.data.get("pip_index", ""),
                                               core.cfg.data.get("pip_links", ""))
            return self.json({**info(), "ok": code == 0, "log": log[-8000:]})
        if seg == ["open"] and method == "POST":
            open_in_explorer(pylibs.lib_dir(core.home))
            return self.json({"ok": True})
        if len(seg) == 1 and method == "DELETE":
            if not pylibs.remove(core.home, unquote(seg[0])):
                return self.err("설치되지 않은 라이브러리입니다.", 404)
            return self.json(info())
        return self.err("없는 주소", 404)

    def _mcp(self, method: str, seg: list):
        core, m = self.core, self.core.mcp
        if not seg:
            if method == "GET":
                CAT.refresh_path()
                return self.json({"servers": m.status(), "node": bool(_which("npx")), "uv": bool(_which("uvx"))})
            if method == "POST":
                b = self.body()
                if b.get("json") or b.get("text"):
                    names = m.import_json(b.get("json") or b.get("text"))
                else:
                    cfg = {k: b.get(k) for k in ("command", "args", "env", "url", "headers", "cwd")}
                    names = [m.upsert(b.get("name") or "server", cfg)]
                for n in names:
                    threading.Thread(target=m.client, args=(n,), daemon=True).start()
                return self.json({"added": names, "servers": m.status()})
        if seg == ["catalog"]:     # 추천 MCP 목록 / 골라서 추가
            if method == "GET":
                have = set(m.all_servers())
                return self.json({"catalog": [dict(c, added=c["id"] in have) for c in CAT.CATALOG],
                                  "prereqs": CAT.prereqs()})
            if method == "POST":
                b = self.body()
                name, cfg = CAT.build(b.get("id") or "", b.get("values") or {})
                name = m.upsert(b.get("name") or name, cfg)
                threading.Thread(target=m.client, args=(name,), daemon=True).start()
                return self.json({"added": [name], "servers": m.status()})
        if seg == ["parse"] and method == "POST":      # 붙여 넣은 내용 미리 보기
            return self.json({"servers": CAT.parse_any(self.body().get("text") or "")})
        if seg == ["test"] and method == "POST":       # 저장하지 않고 시험 연결
            b = self.body()
            if b.get("catalog"):
                servers = dict([CAT.build(b["catalog"], b.get("values") or {})])
            elif b.get("text"):
                servers = CAT.parse_any(b["text"])
            else:
                cfg = {k: b.get(k) for k in ("command", "args", "env", "url", "headers", "cwd") if b.get(k)}
                servers = {b.get("name") or "server": cfg}
            out = []
            for n, cfg in servers.items():
                c = mcp.Client(n, cfg).start()
                out.append({"name": n, "ok": c.status == "on", "error": c.error, "log": c.log,
                            "server": (c.info.get("name", "") + " " + c.info.get("version", "")).strip(),
                            "tools": [t["name"] for t in c.tools]})
                c.closed = True
                c.close()
            return self.json({"results": out})
        if seg == ["install"] and method == "POST":    # Node.js·uv 설치 도우미
            return self.json(CAT.install(self.body().get("tool") or ""))
        if seg == ["matlab"]:      # MATLAB·Simulink Agentic Toolkit 자동 찾기 / 연결
            if method == "GET":
                return self.json(mcp.detect_matlab())
            if method == "POST":
                b = self.body()
                info = mcp.detect_matlab()
                if b.get("server"):
                    info["server"] = b["server"]
                cfg = mcp.matlab_config(info, b.get("matlab_root") or "", b.get("work_folder") or "",
                                        b.get("display") or "desktop", b.get("kits"), b.get("session") or "auto")
                name = m.upsert("matlab", cfg)
                threading.Thread(target=m.client, args=(name,), daemon=True).start()
                return self.json({"added": [name], "config": cfg, "servers": m.status()})
        name = seg[0]
        if len(seg) == 1 and method == "DELETE":
            m.remove(name)
            return self.json({"servers": m.status()})
        if len(seg) == 2 and seg[1] == "restart" and method == "POST":
            m.stop(name)
            c = m.client(name)          # 연결이 끝날 때까지 기다림
            return self.json({"ok": c.status == "on", "error": c.error, "servers": m.status()})
        if len(seg) == 2 and seg[1] == "toggle" and method == "POST":
            b = self.body()
            m.set_flags(name, b.get("enabled"), b.get("auto"))
            if b.get("enabled"):
                threading.Thread(target=m.client, args=(name,), daemon=True).start()
            return self.json({"servers": m.status()})
        return self.err("없는 API", 404)

    def _plugins(self, method: str, seg: list):
        pl = self.core.plugins
        if not seg:
            if method == "GET":
                return self.json({"plugins": pl.list()})
            if method == "POST":
                b = self.body()
                info = pl.install(b.get("name") or "plugin.zip", base64.b64decode(b.get("b64") or ""))
                self.core.mcp.start_all()
                return self.json({"plugin": info, "plugins": pl.list(), "tabs": self.core.apps.tabs()})
        if len(seg) == 1 and method == "DELETE":
            pl.remove(seg[0])
            return self.json({"plugins": pl.list(), "tabs": self.core.apps.tabs()})
        if len(seg) == 1 and method == "POST":
            pl.set_enabled(seg[0], bool(self.body().get("enabled")))
            self.core.mcp.start_all()
            return self.json({"plugins": pl.list(), "tabs": self.core.apps.tabs()})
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
                                            core.py_env, lambda: core.execs.get(eid, False))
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
            sess.always = [x for x in (b.get("always") or []) if x in agent.TOOL_NAMES or str(x).startswith("mcp_")]
            sess.save()
            return self.json(sess.public())
        if len(seg) == 1 and method == "GET":
            conv = core.store.conv(seg[0])
            if not conv:
                return self.err("없는 작업", 404)
            return self.json(dict(agent.Session(core.home, seg[0]).public(), title=conv["title"],
                                  preview=f"/ws/{seg[0]}/{core.preview_key}/"))
        return self.err("없는 API", 404)


def _which(cmd: str) -> str:
    import os
    import shutil
    return shutil.which(cmd) or (shutil.which(cmd + ".cmd") if os.name == "nt" else "") or ""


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
    core.mcp.start_all()
    import atexit
    atexit.register(core.mcp.stop_all)
    return core, srv, f"http://127.0.0.1:{srv.server_address[1]}/"


def _safe_connect(core: Core):
    try:
        core.connect()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
