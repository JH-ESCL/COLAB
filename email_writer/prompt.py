"""이메일 작성용 프롬프트 생성 및 결과 정리."""
from __future__ import annotations

import re

TONES = {
    "격식 (비즈니스)": "정중하고 격식 있는 비즈니스 어조",
    "공손 (일반)": "공손하지만 지나치게 딱딱하지 않은 어조",
    "친근": "친근하고 편안하지만 예의를 갖춘 어조",
    "간결": "핵심만 담은 짧고 명확한 어조",
}

LANGUAGES = {"한국어": "Korean", "English": "English", "日本語": "Japanese"}

SYSTEM_PROMPT = """당신은 전문 비즈니스 이메일 작성 도우미입니다.
사용자가 대충 적은 메모를 바탕으로, 논리적이고 깔끔한 이메일을 작성합니다.

규칙:
1. 메모에 있는 사실(날짜, 숫자, 이름, 요청 사항)은 빠짐없이 정확히 반영하고, 없는 사실을 지어내지 마세요.
2. 구조: 인사 → 목적(한두 문장) → 본문(배경/세부 사항, 필요하면 번호 목록) → 요청 사항 또는 다음 단계 → 맺음말 → 서명.
3. 문장은 명확하고 중복 없이 작성하세요.
4. 정보가 부족한 부분은 [대괄호 자리표시자]로 남기세요. 예: [회의 장소]
5. 출력 형식은 반드시 아래와 같이, 다른 설명 없이 출력하세요:

제목: <이메일 제목>

<본문>
"""


def build_messages(
    draft: str,
    tone: str = "격식 (비즈니스)",
    language: str = "한국어",
    recipient: str = "",
    sender: str = "",
    extra: str = "",
) -> list[dict]:
    lines = [
        f"- 어조: {TONES.get(tone, tone)}",
        f"- 작성 언어: {LANGUAGES.get(language, language)} (제목 표기 'Subject:'/'件名:' 등도 해당 언어로)",
    ]
    if recipient.strip():
        lines.append(f"- 받는 사람: {recipient.strip()}")
    if sender.strip():
        lines.append(f"- 보내는 사람(서명): {sender.strip()}")
    else:
        lines.append("- 보내는 사람(서명): [이름]")
    if extra.strip():
        lines.append(f"- 추가 요청: {extra.strip()}")
    user = "작성 조건:\n" + "\n".join(lines) + "\n\n메모(대충 적은 내용):\n" + draft.strip()
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]


_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_SUBJECT_RE = re.compile(r"^[\s*#]*(제목|subject|件名)\s*\**\s*[:：]\s*\**\s*(.+?)[\s*]*$", re.IGNORECASE)


def clean_output(text: str) -> str:
    """추론 모델의 <think> 블록, 코드펜스 등을 제거."""
    text = _THINK_RE.sub("", text)
    text = re.sub(r"^.*?</think>", "", text, flags=re.DOTALL) if "</think>" in text else text
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text)
    return text.strip()


def split_subject(text: str) -> tuple[str, str]:
    """'제목: ...' 줄을 분리해 (제목, 본문)으로 반환."""
    text = clean_output(text)
    lines = text.splitlines()
    for i, line in enumerate(lines[:5]):
        m = _SUBJECT_RE.match(line)
        if m:
            body = "\n".join(lines[i + 1:]).strip()
            return m.group(2).strip(), body
    return "", text
