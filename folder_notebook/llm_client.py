"""OpenAI 호환 로컬 LLM 서버(Ollama, LM Studio, vLLM, llama.cpp 등) 클라이언트. 표준 라이브러리만 사용."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Callable, Iterator


class LLMError(Exception):
    pass


class ContextTooLong(LLMError):
    """서버가 입력이 모델 컨텍스트 길이를 넘는다고 거부함."""


_CTX_ERR = ("context length", "context_length", "maximum context", "too long", "too many tokens", "exceeds",
            "max_model_len", "prompt is too long", "input length", "context window", "num_ctx")


# 서버 종류를 모를 때 '자동 찾기'로 시도할 주소들
COMMON_PORTS = [
    (11434, "Ollama"),
    (1234, "LM Studio"),
    (8000, "vLLM"),
    (8080, "llama.cpp"),
    (5000, "text-generation-webui"),
    (5001, "KoboldCpp"),
]


def base_v1(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    if not url:
        raise LLMError("LLM 서버 주소를 입력하세요.")
    if not url.startswith(("http://", "https://")):
        url = "http://" + url
    for suffix in ("/chat/completions", "/models", "/embeddings"):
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
    # 폐쇄망/사내망에서 시스템 프록시가 로컬 서버 요청을 가로채지 않도록 프록시를 쓰지 않는다
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        return opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:500]
        if e.code in (400, 413, 422) and any(k in body.lower() for k in _CTX_ERR):
            raise ContextTooLong(f"입력이 모델 컨텍스트 길이를 넘었습니다: {body[:200]}") from e
        if e.code in (401, 403):
            raise LLMError(f"인증 실패(HTTP {e.code}): API Key를 확인하세요. {body}") from e
        raise LLMError(f"HTTP {e.code} 오류: {body}") from e
    except urllib.error.URLError as e:
        raise LLMError(f"서버에 연결할 수 없습니다: {e.reason}") from e
    except (TimeoutError, OSError) as e:
        raise LLMError(f"서버 통신 오류: {e}") from e


def _post(base_url, api_key, path, body, timeout):
    req = urllib.request.Request(
        base_v1(base_url) + path,
        data=json.dumps(body).encode("utf-8"),
        headers=_headers(api_key),
        method="POST",
    )
    return _open(req, timeout)


def list_models(base_url: str, api_key: str, timeout: float = 8) -> list[str]:
    req = urllib.request.Request(base_v1(base_url) + "/models", headers=_headers(api_key))
    with _open(req, timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return sorted(m.get("id", "") for m in data.get("data", []) if m.get("id"))


_KIND_CACHE: dict[str, str] = {}


def server_kind(base_url: str, api_key: str = "", timeout: float = 4) -> str:
    """'ollama' 또는 'openai'(그 밖의 OpenAI 호환 서버). Ollama는 /api/version에 응답한다."""
    root = base_v1(base_url)[:-3]
    if root in _KIND_CACHE:
        return _KIND_CACHE[root]
    kind = "openai"
    try:
        req = urllib.request.Request(root + "/api/version", headers=_headers(api_key))
        with _open(req, timeout) as resp:
            if "version" in json.loads(resp.read().decode("utf-8")):
                kind = "ollama"
    except (LLMError, ValueError):
        pass
    _KIND_CACHE[root] = kind
    return kind


def ollama_model_max_ctx(base_url: str, api_key: str, model: str, timeout: float = 8) -> int | None:
    root = base_v1(base_url)[:-3]
    try:
        req = urllib.request.Request(root + "/api/show", data=json.dumps({"model": model}).encode(),
                                     headers=_headers(api_key), method="POST")
        with _open(req, timeout) as resp:
            d = json.loads(resp.read().decode("utf-8"))
    except (LLMError, ValueError):
        return None
    for k, v in (d.get("model_info") or {}).items():
        if k.endswith(".context_length"):
            return _num(v)
    return None


def _num(v):
    try:
        n = int(v)
        return n if n >= 512 else None
    except (TypeError, ValueError):
        return None


def detect_context_length(base_url: str, api_key: str, model: str, timeout: float = 8) -> int | None:
    """모델 컨텍스트 길이(토큰)를 서버에서 알아낸다. vLLM·LM Studio·llama.cpp·Ollama를 차례로 시도. 모르면 None."""
    v1 = base_v1(base_url)
    root = v1[:-3]
    try:
        req = urllib.request.Request(v1 + "/models", headers=_headers(api_key))
        with _open(req, timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for m in data.get("data", []):
            if m.get("id") == model:
                for k in ("max_model_len", "context_length", "max_context_length", "context_window", "n_ctx"):
                    n = _num(m.get(k)) or _num((m.get("meta") or {}).get(k))
                    if n:
                        return n
    except (LLMError, ValueError):
        pass
    try:  # LM Studio
        req = urllib.request.Request(root + "/api/v0/models/" + model, headers=_headers(api_key))
        with _open(req, timeout) as resp:
            n = _num(json.loads(resp.read().decode("utf-8")).get("max_context_length"))
            if n:
                return n
    except (LLMError, ValueError):
        pass
    try:  # llama.cpp server
        req = urllib.request.Request(root + "/props", headers=_headers(api_key))
        with _open(req, timeout) as resp:
            d = json.loads(resp.read().decode("utf-8"))
            n = _num((d.get("default_generation_settings") or {}).get("n_ctx")) or _num(d.get("n_ctx"))
            if n:
                return n
    except (LLMError, ValueError):
        pass
    if server_kind(base_url, api_key) == "ollama":  # 앱이 num_ctx를 직접 지정하므로 모델 최대값을 쓴다
        return ollama_model_max_ctx(base_url, api_key, model, timeout)
    return None


def discover_servers(host: str = "localhost", api_key: str = "", timeout: float = 1.5) -> list[tuple[str, str, list[str]]]:
    """흔한 포트를 차례로 확인해 응답하는 서버 목록 [(주소, 추정 종류, 모델들)]을 돌려준다."""
    host = host.strip() or "localhost"
    host = host.replace("http://", "").replace("https://", "").split("/")[0].split(":")[0]
    found = []
    # 도메인 주소(예: llm.add.ai)는 보통 기본 포트(80/443) 뒤의 프록시로 서비스된다 → 먼저 확인
    tries = [(f"http://{host}/v1", "기본 포트(http)"), (f"https://{host}/v1", "기본 포트(https)")]
    tries += [(f"http://{host}:{port}/v1", name) for port, name in COMMON_PORTS]
    for url, name in tries:
        try:
            models = list_models(url, api_key, timeout=timeout)
        except LLMError as e:
            if "인증 실패" in str(e):
                found.append((url, name + " (API Key 필요)", []))
            continue
        found.append((url, name, models))
    return found


def embed(base_url: str, api_key: str, model: str, texts: list[str], timeout: float = 120) -> list[list[float]]:
    if not texts:
        return []
    with _post(base_url, api_key, "/embeddings", {"model": model, "input": texts}, timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    try:
        items = sorted(data["data"], key=lambda d: d.get("index", 0))
        vecs = [d["embedding"] for d in items]
    except (KeyError, TypeError) as e:
        raise LLMError(f"임베딩 응답 형식이 예상과 다릅니다: {str(data)[:200]}") from e
    if len(vecs) != len(texts):
        raise LLMError("임베딩 개수가 입력 개수와 다릅니다.")
    return vecs


def _iter_sse(resp) -> Iterator[str]:
    for raw in resp:
        line = raw.decode("utf-8", "replace").strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            return
        try:
            chunk = json.loads(payload)
        except json.JSONDecodeError:
            continue
        choices = chunk.get("choices") or []
        if choices:
            text = (choices[0].get("delta") or {}).get("content")
            if text:
                yield text


def _to_ollama_messages(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        c = m["content"]
        if isinstance(c, list):  # OpenAI 비전 형식 → Ollama 형식(images: base64 목록)
            text = "\n".join(x.get("text", "") for x in c if x.get("type") == "text")
            imgs = [x["image_url"]["url"].split(",", 1)[-1] for x in c if x.get("type") == "image_url"]
            out.append({"role": m["role"], "content": text, "images": imgs})
        else:
            out.append({"role": m["role"], "content": c})
    return out


def _chat_ollama(base_url, api_key, model, messages, temperature, on_token, should_stop, max_tokens, num_ctx, timeout):
    """Ollama 전용 API. /v1은 num_ctx를 못 바꿔 긴 입력을 '조용히 잘라' 버리므로 /api/chat에 num_ctx를 지정한다."""
    root = base_v1(base_url)[:-3]
    opts = {"temperature": temperature, "num_ctx": int(num_ctx)}
    if max_tokens:
        opts["num_predict"] = max_tokens
    body = {"model": model.strip(), "messages": _to_ollama_messages(messages), "stream": True, "options": opts}
    req = urllib.request.Request(root + "/api/chat", data=json.dumps(body).encode("utf-8"),
                                 headers=_headers(api_key), method="POST")
    parts = []
    with _open(req, timeout) as resp:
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
                if any(k in msg.lower() for k in _CTX_ERR):
                    raise ContextTooLong(msg)
                raise LLMError(msg)
            tok = (d.get("message") or {}).get("content") or ""
            if tok:
                parts.append(tok)
                if on_token:
                    on_token(tok)
            if d.get("done") or (should_stop and should_stop()):
                break
    return "".join(parts)


def chat(base_url: str, api_key: str, model: str, messages: list[dict], temperature: float = 0.2,
         stream: bool = True, on_token: Callable[[str], None] | None = None,
         should_stop: Callable[[], bool] | None = None, max_tokens: int | None = None,
         timeout: float = 600, num_ctx: int | None = None) -> str:
    if not model.strip():
        raise LLMError("대화 모델을 선택하세요.")
    if num_ctx and server_kind(base_url, api_key) == "ollama":
        return _chat_ollama(base_url, api_key, model, messages, temperature, on_token, should_stop, max_tokens,
                            num_ctx, timeout)
    body = {"model": model.strip(), "messages": messages, "temperature": temperature, "stream": stream}
    if max_tokens:
        body["max_tokens"] = max_tokens
    with _post(base_url, api_key, "/chat/completions", body, timeout) as resp:
        if stream and "text/event-stream" in resp.headers.get("Content-Type", ""):
            parts = []
            for tok in _iter_sse(resp):
                if should_stop and should_stop():
                    break
                parts.append(tok)
                if on_token:
                    on_token(tok)
            return "".join(parts)
        data = json.loads(resp.read().decode("utf-8"))
    try:
        text = data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as e:
        raise LLMError(f"예상하지 못한 응답 형식: {str(data)[:300]}") from e
    if on_token:
        on_token(text)
    return text


RESET = "\x00"  # ThinkFilter가 '지금까지 표시한 내용은 생각 과정이었으니 지워라'라고 알리는 표시


class ThinkFilter:
    """Qwen3 같은 추론 모델의 <think>...</think> 부분을 스트리밍 중에 숨긴다.
    여는 태그 없이 '</think>'만 오면(채팅 템플릿이 <think>를 미리 넣는 경우) RESET 표시를 앞에 붙여 돌려준다."""

    def __init__(self):
        self.buf = ""
        self.in_think = False
        self.started = False

    def feed(self, tok: str) -> str:
        self.buf += tok
        out = ""
        if not self.in_think and "</think>" in self.buf:
            self.buf = self.buf.split("</think>", 1)[1].lstrip("\n")
            return RESET + self.feed("")
        while True:
            if self.in_think:
                i = self.buf.find("</think>")
                if i < 0:
                    self.buf = self.buf[-8:]
                    return out
                self.buf = self.buf[i + 8:].lstrip("\n")
                self.in_think = False
                continue
            i = self.buf.find("<think>")
            if i >= 0:
                out += self.buf[:i]
                self.buf = self.buf[i + 7:]
                self.in_think = True
                continue
            # '<think' 일부가 끝에 걸려 있을 수 있으므로 마지막 6글자는 보류
            keep = 0
            for k in range(1, min(7, len(self.buf)) + 1):
                if "<think>".startswith(self.buf[-k:]) or "</think>".startswith(self.buf[-k:]):
                    keep = k
            out += self.buf[: len(self.buf) - keep]
            self.buf = self.buf[len(self.buf) - keep:]
            return out

    def flush(self) -> str:
        out = "" if self.in_think else self.buf
        self.buf = ""
        return out


def strip_think(text: str) -> str:
    f = ThinkFilter()
    out = f.feed(text) + f.flush()
    if RESET in out:
        out = out.rsplit(RESET, 1)[1]
    return out.strip()
