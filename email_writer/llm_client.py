"""OpenAI 호환 API(Ollama, LM Studio, vLLM, llama.cpp server 등)를 위한 최소 클라이언트.

표준 라이브러리만 사용하므로 별도 설치가 필요 없습니다.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Callable, Iterator


class LLMError(Exception):
    pass


def _base_v1(base_url: str) -> str:
    """사용자가 입력한 주소를 .../v1 형태로 정규화."""
    url = base_url.strip().rstrip("/")
    if not url:
        raise LLMError("LLM 서버 주소를 입력하세요.")
    if not url.startswith(("http://", "https://")):
        url = "http://" + url
    for suffix in ("/chat/completions", "/models"):
        if url.endswith(suffix):
            url = url[: -len(suffix)]
    if not url.endswith("/v1"):
        url += "/v1"
    return url


def _headers(api_key: str) -> dict:
    h = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key.strip():
        h["Authorization"] = f"Bearer {api_key.strip()}"
    return h


def _open(req: urllib.request.Request, timeout: float):
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:500]
        raise LLMError(f"HTTP {e.code} 오류: {body}") from e
    except urllib.error.URLError as e:
        raise LLMError(f"서버에 연결할 수 없습니다: {e.reason}") from e
    except TimeoutError as e:
        raise LLMError("요청 시간이 초과되었습니다.") from e


def list_models(base_url: str, api_key: str, timeout: float = 10) -> list[str]:
    req = urllib.request.Request(_base_v1(base_url) + "/models", headers=_headers(api_key))
    with _open(req, timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return sorted(m.get("id", "") for m in data.get("data", []) if m.get("id"))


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
            delta = choices[0].get("delta") or {}
            text = delta.get("content")
            if text:
                yield text


def chat(
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict],
    temperature: float = 0.4,
    stream: bool = True,
    on_token: Callable[[str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    timeout: float = 300,
) -> str:
    if not model.strip():
        raise LLMError("모델 이름을 입력하세요.")
    body = {
        "model": model.strip(),
        "messages": messages,
        "temperature": temperature,
        "stream": stream,
    }
    req = urllib.request.Request(
        _base_v1(base_url) + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers=_headers(api_key),
        method="POST",
    )
    with _open(req, timeout) as resp:
        ctype = resp.headers.get("Content-Type", "")
        if stream and "text/event-stream" in ctype:
            parts: list[str] = []
            for tok in _iter_sse(resp):
                if should_stop and should_stop():
                    break
                parts.append(tok)
                if on_token:
                    on_token(tok)
            return "".join(parts)
        # 스트리밍을 지원하지 않는 서버는 일반 JSON으로 응답
        data = json.loads(resp.read().decode("utf-8"))
    try:
        text = data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as e:
        raise LLMError(f"예상하지 못한 응답 형식: {str(data)[:300]}") from e
    if on_token:
        on_token(text)
    return text
