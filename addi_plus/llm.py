"""ADDi+ LLM 서버 클라이언트 (OpenAI 호환 API, 표준 라이브러리만 사용).

stream()은 이벤트 사전을 차례로 돌려준다:
  {"t": "think", "v": 생각 과정 조각}   {"t": "text", "v": 답변 조각}
  {"t": "retro"}  — 여는 <think> 없이 </think>가 와서, 지금까지의 답변이 사실 생각 과정이었음
  {"t": "tool_calls", "v": [{"id", "name", "arguments"}]}   {"t": "done", "finish": 이유}
"""
from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from typing import Callable, Iterator


class LLMError(Exception):
    pass


class ContextTooLong(LLMError):
    pass


_CTX_ERR = ("context length", "context_length", "maximum context", "too long", "too many tokens", "exceeds",
            "max_model_len", "prompt is too long", "input length", "context window", "num_ctx")


def base_v1(base_url: str) -> str:
    url = (base_url or "").strip().rstrip("/")
    if not url:
        raise LLMError("LLM 서버 주소를 입력하세요.")
    if not url.startswith(("http://", "https://")):
        url = "http://" + url
    for suffix in ("/chat/completions", "/models", "/embeddings", "/images/generations"):
        if url.endswith(suffix):
            url = url[: -len(suffix)]
    if not url.endswith("/v1"):
        url += "/v1"
    return url


def _headers(api_key: str) -> dict:
    h = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key and api_key.strip():
        h["Authorization"] = f"Bearer {api_key.strip()}"
    return h


def _open(req: urllib.request.Request, timeout: float):
    # 사내망: 시스템 프록시가 내부 서버 요청을 가로채지 않도록 프록시를 쓰지 않는다
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        return opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:600]
        if e.code in (400, 413, 422) and any(k in body.lower() for k in _CTX_ERR):
            raise ContextTooLong(f"입력이 모델 컨텍스트 길이를 넘었습니다: {body[:200]}") from e
        if e.code in (401, 403):
            raise LLMError(f"인증 실패(HTTP {e.code}): API Key를 확인하세요. {body[:200]}") from e
        raise LLMError(f"HTTP {e.code} 오류: {body}") from e
    except urllib.error.URLError as e:
        raise LLMError(f"서버에 연결할 수 없습니다: {e.reason}") from e
    except (TimeoutError, OSError) as e:
        raise LLMError(f"서버 통신 오류: {e}") from e


def _req(base_url, api_key, path, body=None, timeout=30, root=False):
    url = (base_v1(base_url)[:-3] if root else base_v1(base_url)) + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    return _open(urllib.request.Request(url, data=data, headers=_headers(api_key),
                                        method="POST" if body is not None else "GET"), timeout)


def get_json(base_url, api_key, path, timeout=8, root=False):
    with _req(base_url, api_key, path, None, timeout, root) as r:
        return json.loads(r.read().decode("utf-8"))


def list_models(base_url: str, api_key: str, timeout: float = 8) -> list[dict]:
    """[{id, ctx}] — vLLM은 max_model_len을 함께 알려 준다."""
    data = get_json(base_url, api_key, "/models", timeout)
    out = []
    for m in data.get("data", []):
        if m.get("id"):
            ctx = m.get("max_model_len") or m.get("context_length") or m.get("max_context_length")
            out.append({"id": m["id"], "ctx": int(ctx) if isinstance(ctx, (int, float)) else None})
    return sorted(out, key=lambda m: m["id"].lower())


def server_kind(base_url: str, api_key: str = "") -> str:
    """'ollama' / 'vllm' / 'llama.cpp' / 'openai'(그 밖)."""
    try:
        if "version" in get_json(base_url, api_key, "/api/version", 4, root=True):
            return "ollama"
    except (LLMError, ValueError):
        pass
    try:
        if get_json(base_url, api_key, "/version", 4, root=True).get("version"):
            return "vllm"
    except (LLMError, ValueError, AttributeError):
        pass
    try:
        if "default_generation_settings" in get_json(base_url, api_key, "/props", 4, root=True):
            return "llama.cpp"
    except (LLMError, ValueError):
        pass
    try:  # LiteLLM 프록시
        with _req(base_url, api_key, "/health/liveliness", None, 4, root=True) as r:
            if "alive" in r.read(200).decode("utf-8", "replace").lower():
                return "litellm"
    except (LLMError, ValueError):
        pass
    return "openai"


# ---------------------------------------------------------------- 생각 과정 분리
class ThinkSplitter:
    """스트림 속 <think>…</think>를 생각 과정으로 분리한다."""

    def __init__(self):
        self.buf, self.in_think, self.seen_open = "", False, False

    def feed(self, tok: str) -> list[tuple[str, str]]:
        self.buf += tok
        out: list[tuple[str, str]] = []
        while True:
            if self.in_think:
                i = self.buf.find("</think>")
                if i < 0:
                    keep = self._partial("</think>")
                    if len(self.buf) > keep:
                        out.append(("think", self.buf[: len(self.buf) - keep]))
                        self.buf = self.buf[len(self.buf) - keep:]
                    return out
                if i:
                    out.append(("think", self.buf[:i]))
                self.buf = self.buf[i + 8:].lstrip("\n")
                self.in_think = False
                continue
            j = self.buf.find("</think>")
            i = self.buf.find("<think>")
            if j >= 0 and (i < 0 or j < i) and not self.seen_open:
                # 여는 태그 없이 닫는 태그만: 지금까지가 생각 과정
                if j:
                    out.append(("text", self.buf[:j]))
                out.append(("retro", ""))
                self.buf = self.buf[j + 8:].lstrip("\n")
                self.seen_open = True
                continue
            if i >= 0:
                if i:
                    out.append(("text", self.buf[:i]))
                self.buf = self.buf[i + 7:]
                self.in_think = self.seen_open = True
                continue
            keep = max(self._partial("<think>"), self._partial("</think>"))
            if len(self.buf) > keep:
                out.append(("text", self.buf[: len(self.buf) - keep]))
                self.buf = self.buf[len(self.buf) - keep:]
            return out

    def _partial(self, tag: str) -> int:
        for k in range(min(len(tag) - 1, len(self.buf)), 0, -1):
            if tag.startswith(self.buf[-k:]):
                return k
        return 0

    def flush(self) -> list[tuple[str, str]]:
        b, self.buf = self.buf, ""
        return [("think" if self.in_think else "text", b)] if b else []


def strip_think(text: str) -> str:
    s = ThinkSplitter()
    parts = s.feed(text) + s.flush()
    out = []
    for kind, v in parts:
        if kind == "retro":
            out = []
        elif kind == "text":
            out.append(v)
    return "".join(out).strip()


# ---------------------------------------------------------------- 대화(스트리밍)
def _args(a):
    if isinstance(a, dict):
        return a
    try:
        v = json.loads(a or "{}")
        return v if isinstance(v, dict) else {}
    except (TypeError, ValueError):
        return {}


def _ollama_messages(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        c = m.get("content")
        item = {"role": m["role"], "content": c if isinstance(c, str) else ""}
        if isinstance(c, list):
            item["content"] = "\n".join(x.get("text", "") for x in c if x.get("type") == "text")
            item["images"] = [x["image_url"]["url"].split(",", 1)[-1] for x in c if x.get("type") == "image_url"]
        if m.get("tool_calls"):
            item["tool_calls"] = [{"function": {"name": t["function"]["name"],
                                                "arguments": _args(t["function"].get("arguments"))}}
                                  for t in m["tool_calls"]]
        out.append(item)
    return out


def stream(base_url: str, api_key: str, model: str, messages: list[dict], *, tools: list | None = None,
           temperature: float = 0.3, max_tokens: int | None = None, num_ctx: int | None = None,
           kind: str | None = None, should_stop: Callable[[], bool] | None = None,
           timeout: float = 600) -> Iterator[dict]:
    if not (model or "").strip():
        raise LLMError("모델을 선택하세요.")
    split = ThinkSplitter()

    def emit_text(tok):
        for k, v in split.feed(tok):
            yield {"t": k, "v": v} if k != "retro" else {"t": "retro"}

    if kind == "ollama" and num_ctx:
        # Ollama의 /v1은 num_ctx를 못 바꿔 긴 입력을 조용히 자르므로 전용 API를 쓴다
        opts = {"temperature": temperature, "num_ctx": int(num_ctx)}
        if max_tokens:
            opts["num_predict"] = max_tokens
        body = {"model": model, "messages": _ollama_messages(messages), "stream": True, "options": opts}
        if tools:
            body["tools"] = tools
        calls, finish = [], "stop"
        with _req(base_url, api_key, "/api/chat", body, timeout, root=True) as resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if d.get("error"):
                    msg = str(d["error"])
                    raise ContextTooLong(msg) if any(k in msg.lower() for k in _CTX_ERR) else LLMError(msg)
                msg = d.get("message") or {}
                if msg.get("thinking"):
                    yield {"t": "think", "v": msg["thinking"]}
                if msg.get("content"):
                    yield from emit_text(msg["content"])
                for tc in msg.get("tool_calls") or []:
                    f = tc.get("function") or {}
                    calls.append({"id": f"call_{len(calls)}", "name": f.get("name", ""),
                                  "arguments": json.dumps(f.get("arguments") or {}, ensure_ascii=False)})
                if d.get("done"):
                    finish = d.get("done_reason") or "stop"
                    break
                if should_stop and should_stop():
                    finish = "stopped"
                    break
        for k, v in split.flush():
            yield {"t": k, "v": v}
        if calls:
            yield {"t": "tool_calls", "v": calls}
        yield {"t": "done", "finish": "tool_calls" if calls else finish}
        return

    body = {"model": model, "messages": messages, "temperature": temperature, "stream": True}
    if max_tokens:
        body["max_tokens"] = max_tokens
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    calls: dict[int, dict] = {}
    finish = "stop"
    with _req(base_url, api_key, "/chat/completions", body, timeout) as resp:
        if "text/event-stream" not in resp.headers.get("Content-Type", ""):
            data = json.loads(resp.read().decode("utf-8"))
            try:
                m = data["choices"][0]["message"]
                finish = data["choices"][0].get("finish_reason") or "stop"
            except (KeyError, IndexError, TypeError) as e:
                raise LLMError(f"예상하지 못한 응답 형식: {str(data)[:300]}") from e
            if m.get("reasoning_content") or m.get("reasoning"):
                yield {"t": "think", "v": m.get("reasoning_content") or m.get("reasoning")}
            yield from emit_text(m.get("content") or "")
            for i, tc in enumerate(m.get("tool_calls") or []):
                f = tc.get("function") or {}
                calls[i] = {"id": tc.get("id") or f"call_{i}", "name": f.get("name", ""),
                            "arguments": f.get("arguments") or "{}"}
        else:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    chunk = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                if chunk.get("error"):
                    raise LLMError(str(chunk["error"])[:300])
                ch = (chunk.get("choices") or [{}])[0]
                delta = ch.get("delta") or {}
                r = delta.get("reasoning_content") or delta.get("reasoning")
                if r:
                    yield {"t": "think", "v": r}
                if delta.get("content"):
                    yield from emit_text(delta["content"])
                for tc in delta.get("tool_calls") or []:
                    i = tc.get("index", 0)
                    c = calls.setdefault(i, {"id": "", "name": "", "arguments": ""})
                    c["id"] = tc.get("id") or c["id"]
                    f = tc.get("function") or {}
                    c["name"] += f.get("name") or ""
                    c["arguments"] += f.get("arguments") or ""
                if ch.get("finish_reason"):
                    finish = ch["finish_reason"]
                if should_stop and should_stop():
                    finish = "stopped"
                    break
    for k, v in split.flush():
        yield {"t": k, "v": v}
    if calls:
        yield {"t": "tool_calls", "v": [dict(c, id=c["id"] or f"call_{i}") for i, c in sorted(calls.items())]}
    yield {"t": "done", "finish": "tool_calls" if calls else finish}


def complete(base_url, api_key, model, messages, **kw) -> str:
    """스트림을 모아 최종 답변만 돌려준다(생각 과정 제외)."""
    text = []
    for ev in stream(base_url, api_key, model, messages, **kw):
        if ev["t"] == "text":
            text.append(ev["v"])
        elif ev["t"] == "retro":
            text = []
    return "".join(text).strip()


# ---------------------------------------------------------------- 임베딩·OCR·이미지 생성
def embed(base_url, api_key, model, texts: list[str], timeout=120) -> list[list[float]]:
    if not texts:
        return []
    with _req(base_url, api_key, "/embeddings", {"model": model, "input": texts}, timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    items = sorted(data.get("data", []), key=lambda d: d.get("index", 0))
    return [d["embedding"] for d in items]


def image_part(data: bytes, mime: str = "image/png") -> dict:
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode()}"}}


def ocr(base_url, api_key, model, image: bytes, mime="image/png", kind: str | None = None, timeout=300) -> str:
    """GLM-OCR 같은 OCR 모델로 이미지 속 글자를 옮겨 적는다."""
    msgs = [{"role": "user", "content": [image_part(image, mime), {"type": "text", "text": "Text Recognition:"}]}]
    return complete(base_url, api_key, model, msgs, temperature=0.0, max_tokens=4096, kind=kind, timeout=timeout)


def generate_image(base_url, api_key, model, prompt: str, size: str = "1024x1024", timeout=300) -> bytes:
    """OpenAI 호환 /v1/images/generations (Z-Image 서버 등). PNG/JPEG 바이트를 돌려준다."""
    body = {"model": model, "prompt": prompt, "size": size, "n": 1, "response_format": "b64_json"}
    optional = ["response_format", "n", "size"]   # LiteLLM 등이 거부하면 하나씩 빼고 다시 시도
    while True:
        try:
            with _req(base_url, api_key, "/images/generations", body, timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
            break
        except LLMError as e:
            low = str(e).lower()
            if not any(c in low for c in ("http 400", "http 422", "unsupported", "not supported", "drop_params")):
                raise
            named = [k for k in optional if k in body and k in low]
            generic = "unsupported" in low or "not supported" in low or "drop_params" in low
            cand = named or ([k for k in optional if k in body] if generic else [])
            if not cand:
                raise
            body.pop(cand[0])
    try:
        item = data["data"][0]
    except (KeyError, IndexError, TypeError) as e:
        raise LLMError(f"이미지 생성 응답 형식을 알 수 없습니다: {str(data)[:200]}") from e
    if item.get("b64_json"):
        return base64.b64decode(item["b64_json"])
    if item.get("url"):
        url = item["url"]
        if url.startswith("data:"):
            return base64.b64decode(url.split(",", 1)[1])
        with _open(urllib.request.Request(url, headers=_headers(api_key)), timeout) as r:
            return r.read()
    raise LLMError("이미지 생성 결과가 비어 있습니다.")
