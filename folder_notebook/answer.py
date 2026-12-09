"""질문 + 검색된 조각 → LLM 프롬프트, 그리고 답변 속 출처 번호 처리."""
from __future__ import annotations

import re

from retriever import Hit

SYSTEM_PROMPT = """당신은 사용자의 폴더에 있는 문서만을 근거로 답하는 문서 도우미입니다.

규칙:
1. 반드시 아래 [자료]에 있는 내용만 사용하세요. 자료에 없는 내용은 추측하거나 지어내지 마세요.
2. 문장마다 근거가 된 자료 번호를 [1], [2]처럼 붙이세요. 여러 개면 [1][3]처럼 붙이세요.
3. 자료에서 답을 찾을 수 없으면 "폴더의 문서에서 해당 내용을 찾을 수 없습니다."라고 답하세요.
4. '사용자 메모' 자료는 DRM 등으로 원문을 읽을 수 없어 사용자가 직접 적은 요약입니다. 이를 근거로 쓸 때는 "메모에 따르면"처럼 밝히세요.
5. '파일 제목' 자료는 내용을 읽을 수 없는 파일입니다. 관련 있어 보이면 "관련 파일로 '파일명'이 있지만 내용은 확인할 수 없습니다(직접 열어 확인 필요)."처럼 안내만 하세요.
6. 한국어로, 핵심부터 간결하고 논리적으로 답하세요. 필요하면 목록을 쓰세요."""

SRC_LABEL = {"text": "원문", "memo": "사용자 메모", "title": "파일 제목", "caption": "AI 이미지 설명"}


def source_label(h: Hit) -> str:
    parts = [h.name]
    if h.loc and h.src == "text":
        parts.append(h.loc)
    tag = SRC_LABEL.get(h.src, h.src)
    if h.status == "drm":
        tag = "DRM 파일 · " + tag
    return f"{' · '.join(parts)} ({tag})"


def build_messages(question: str, hits: list[Hit], history: list[tuple[str, str]] | None = None,
                   max_history: int = 3) -> list[dict]:
    blocks = []
    for n, h in enumerate(hits, 1):
        blocks.append(f"[{n}] 출처: {source_label(h)}\n{h.text.strip()}")
    context = "\n\n".join(blocks) if blocks else "(관련 자료를 찾지 못했습니다)"
    msgs = [{"role": "system", "content": SYSTEM_PROMPT}]
    for q, a in (history or [])[-max_history:]:
        msgs.append({"role": "user", "content": q})
        msgs.append({"role": "assistant", "content": strip_citations(a)})
    msgs.append({"role": "user", "content": f"[자료]\n{context}\n\n[질문]\n{question}"})
    return msgs


CITE_RE = re.compile(r"\[(\d{1,2})\]")


def strip_citations(text: str) -> str:
    return CITE_RE.sub("", text)


def cited_numbers(text: str, n_sources: int) -> list[int]:
    seen = []
    for m in CITE_RE.finditer(text):
        k = int(m.group(1))
        if 1 <= k <= n_sources and k not in seen:
            seen.append(k)
    return seen


def search_query(question: str, history: list[tuple[str, str]] | None) -> str:
    """후속 질문('그럼 4분기는?')도 검색되도록 직전 질문을 덧붙인다."""
    if history and len(question) < 40:
        return history[-1][0] + " " + question
    return question
