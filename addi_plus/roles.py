"""모델 역할(대화·비전·OCR·이미지 생성·임베딩) 기본값 고르기와 요청별 모델 고르기."""
from __future__ import annotations

import re

ROLES = {
    "chat":   ("qwen36", "qwen3.6", "qwen3", "qwen", "gemma4", "gemma-4", "gemma", "llama", "mistral"),
    "vision": ("gemma4", "gemma-4", "gemma3", "gemma-3", "qwen3-vl", "qwen2.5-vl", "-vl", "vision", "llava"),
    "ocr":    ("glm-ocr", "glmocr", "ocr", "paddle", "got-"),
    "image":  ("z-image", "zimage", "image-server", "flux", "sdxl", "stable-diffusion", "diffusion"),
    "embed":  ("bge-m3", "bgem3", "bge", "multilingual-e5", "e5-large", "e5", "embed", "gte", "nomic"),
}
ROLE_LABEL = {"chat": "대화·코딩", "vision": "이미지 이해", "ocr": "문서 글자 읽기(OCR)",
              "image": "그림 그리기", "embed": "문서 검색(임베딩)"}
NOT_CHAT = ROLES["embed"] + ROLES["ocr"] + ROLES["image"] + ("whisper", "rerank", "tts")


def _norm(s: str) -> str:
    return "".join(c for c in s.lower() if c.isalnum())


def _has(name: str, key: str) -> bool:
    return key in name.lower() or (len(_norm(key)) >= 3 and _norm(key) in _norm(name))


def pick(models: list[str], keys: tuple[str, ...], exclude: tuple[str, ...] = ()) -> str:
    cands = [m for m in models if not any(x in m.lower() for x in exclude)]
    for k in keys:
        for m in cands:
            if _has(m, k):
                return m
    return ""


def defaults(models: list[str]) -> dict[str, str]:
    """서버 모델 목록에서 역할별 기본 모델을 고른다. 없으면 빈 문자열."""
    chat = pick(models, ROLES["chat"], NOT_CHAT) or pick(models, ("",), NOT_CHAT) or (models[0] if models else "")
    return {
        "chat": chat,
        "vision": pick(models, ROLES["vision"], ROLES["ocr"] + ROLES["image"]),
        "ocr": pick(models, ROLES["ocr"]),
        "image": pick(models, ROLES["image"]),
        "embed": pick(models, ROLES["embed"]),
    }


IMAGE_REQ = ("그려줘", "그려 줘", "그림 그려", "이미지 생성", "이미지 만들어", "이미지를 만들어", "그림을 만들어",
             "그림 만들어", "draw ", "generate an image", "generate image")


def wants_image(text: str) -> bool:
    t = text.lower()
    return any(k in t for k in IMAGE_REQ)


_APP_NOUN = r"(앱|어플|애플리케이션|웹\s?앱|웹\s?페이지|프로그램|기능|도구|툴|계산기|위젯|대시보드|게임|타이머|변환기|생성기|메모장|체크리스트|차트|그래프|다이어그램|시각화|슬라이드|웹\s?사이트|홈페이지|페이지|폼|양식|퀴즈|시뮬레이션|시뮬레이터|\bapp\b|\btool\b|\bpage\b)"
_APP_RE = re.compile(_APP_NOUN + r"\S{0,3}\s*(?:하나\s*|좀\s*|를\s*|을\s*)*(만들어|만들자|만들래|만들 수|제작|짜\s?줘|개발해|생성해|구현해)", re.I)
_APP_EN = re.compile(r"\b(make|build|create)\b.{0,30}\b(app|tool|widget|calculator|game|page|chart|dashboard)\b", re.I)
_VIS_RE = re.compile(r"(차트|그래프|다이어그램|순서도|흐름도|플로\s?차트|조직도|시각화)\S{0,3}\s*(?:로\s*|으로\s*|를\s*|을\s*|좀\s*)*(그려|보여|시각화)", re.I)
_EDIT_RE = re.compile(r"(수정|고쳐|바꿔|추가해|추가 해|변경|넣어|빼\s?줘|없애|개선|키워|줄여|크게|작게|색을|색깔)", re.I)


def wants_app(text: str) -> bool:
    """'○○ 앱/페이지/차트 만들어줘' → HTML 아티팩트를 만들어 오른쪽 패널에 보여 준다."""
    return bool(_APP_RE.search(text or "") or _APP_EN.search(text or "") or _VIS_RE.search(text or ""))


def wants_app_edit(text: str) -> bool:
    """같은 대화에서 방금 만든 앱을 고쳐 달라는 요청."""
    return bool(_EDIT_RE.search(text or ""))


def route(roles: dict, chosen: str, has_images: bool) -> str:
    """이번 질문에 쓸 대화 모델. chosen이 'auto'면 이미지가 있을 때 비전 모델을 쓴다."""
    if chosen and chosen != "auto":
        return chosen
    if has_images and roles.get("vision"):
        return roles["vision"]
    return roles.get("chat", "")
