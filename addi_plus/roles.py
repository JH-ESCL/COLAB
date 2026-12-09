"""모델 역할(대화·비전·OCR·이미지 생성·임베딩) 기본값 고르기와 요청별 모델 고르기."""
from __future__ import annotations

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


def route(roles: dict, chosen: str, has_images: bool) -> str:
    """이번 질문에 쓸 대화 모델. chosen이 'auto'면 이미지가 있을 때 비전 모델을 쓴다."""
    if chosen and chosen != "auto":
        return chosen
    if has_images and roles.get("vision"):
        return roles["vision"]
    return roles.get("chat", "")
