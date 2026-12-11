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


# ---------------------------------------------------------------- 요청 의도 파악
# 비슷한 말도 알아듣도록 '무엇을' + '어떻게'를 나눠서 본다. 확실하지 않으면 회사 모델에게 짧게 물어 본다(server.classify_intent).
_MAKE = r"(만들|만드|제작|생성|뽑아|짜\s?줘|짜\s?줄|짜\s?봐|짜\s?주|개발|구현|코딩|디자인|그려|그리|작성해\s?줘\s*(?:html|HTML))"
_IMG_NOUN = (r"(그림|이미지|일러스트|삽화|사진|로고|캐릭터|마스코트|포스터|배경\s?화면|월페이퍼|아이콘|초상화|풍경화|스케치|"
             r"수채화|유화|만화|웹툰|이모티콘|썸네일|배너\s?이미지|\bimage\b|\bpicture\b|\billustration\b|\blogo\b|\bdrawing\b)")
_IMG_RE = re.compile(_IMG_NOUN + r"[^\n]{0,20}?" + _MAKE, re.I)
_IMG_DRAW = re.compile(r"(그려\s?줘|그려\s?줄래|그려\s?주세요|그려\s?봐|그려\s?주라|그려\s?달라|그려\s?줄\s?수|그림\s?으로\s*(보여|그려|표현)|"
                       r"\bdraw\b|\bpaint\b|\bsketch\b|generate an? image|generate image)", re.I)
_VIS_NOUN = r"(차트|그래프|도표|다이어그램|순서도|흐름도|플로\s?차트|조직도|마인드\s?맵|타임\s?라인|간트|히트\s?맵|시각화|인포그래픽|\bchart\b|\bgraph\b|\bplot\b|\bdiagram\b)"
_VIS_RE = re.compile(_VIS_NOUN + r"[^\n]{0,12}?(그려|그리|보여|만들|시각화|표현|나타내|정리해|\bdraw\b|\bmake\b|\bshow\b)", re.I)
_VIS_RE2 = re.compile(r"(시각화|차트로|그래프로|도표로|다이어그램으로|순서도로|흐름도로)", re.I)
_APP_NOUN = (r"(앱|어플|애플리케이션|웹\s?앱|웹\s?페이지|프로그램|기능|도구|툴|계산기|위젯|대시보드|게임|타이머|변환기|생성기|"
             r"메모장|체크리스트|슬라이드|웹\s?사이트|홈페이지|랜딩\s?페이지|페이지|폼|양식|입력\s?화면|화면|UI|퀴즈|시뮬레이션|"
             r"시뮬레이터|스톱워치|달력|캘린더|투두|할\s?일\s?목록|가계부|추첨기|룰렛|뽑기|카운터|\bapp\b|\btool\b|\bpage\b|"
             r"\bwebsite\b|\bwidget\b|\bdashboard\b|\bgame\b|\bcalculator\b|\bform\b|\bUI\b)")
_APP_RE = re.compile(_APP_NOUN + r"[^\n]{0,12}?" + _MAKE, re.I)
_APP_EN = re.compile(r"\b(make|build|create|code|write)\b.{0,30}\b(app|tool|widget|calculator|game|page|website|chart|dashboard|form|ui)\b", re.I)
# 웹 화면이 아닌 언어로 짠 코드(파이썬 스크립트, 엑셀 매크로 등)는 글 답변(코드 블록)으로 준다
_LANG = re.compile(r"(파이썬|python|\.py\b|자바\b|java\b|c\+\+|c#|씨샵|matlab|매트랩|vba|매크로|sql|쿼리|\br\s?코드|파워\s?셸|powershell|"
                   r"배치\s?파일|bash|셸\s?스크립트|엑셀\s?수식|함수\s?식|정규\s?식|regex)", re.I)
_WEB = re.compile(r"(html|웹|브라우저|화면|ui\b|페이지|아티팩트|svg)", re.I)
_HOWTO = re.compile(r"(방법|어떻게|하는\s?법|만드는\s?법|그리는\s?법|원리|설명해|알려\s?줘|뭐야|무엇|차이|why|how to|what is)", re.I)
_EDIT_RE = re.compile(r"(수정|고쳐|고치|바꿔|바꾸|추가해|추가\s?해|넣어|넣고|빼\s?줘|빼고|없애|지워|개선|키워|줄여|크게|작게|넓게|좁게|"
                      r"색을|색깔|색상|글씨|폰트|버튼|정렬|배치|레이아웃|다시\s?만들|다시\s?해|이번엔|대신|말고|더\s?\S+하게|"
                      r"안\s?돼|안\s?됨|작동|동작|에러|오류|버그|안\s?나와|안\s?보여)", re.I)
# 의도가 있을 법한 말(이게 있는데 위 규칙으로 확실하지 않으면 모델에게 물어 본다)
_CUE = re.compile(r"(슬라이드|발표|ppt|워드|문서로|파일로|만들|만드|그려|그리|그림|이미지|시각|차트|그래프|도표|표로\s?보여|화면|인터랙티브|디자인|생성|일러스트|"
                  r"로고|앱|프로그램|도구|툴|계산|페이지|웹|html|svg|\bdraw\b|\bmake\b|\bcreate\b|\bbuild\b|\bplot\b|\bvisual)", re.I)


# 문서 파일 만들기: 슬라이드(.pptx) · Word(.docx)
_PPT_NOUN = (r"(슬라이드|프레젠테이션|프리젠테이션|발표\s?자료|발표\s?용|발표\s?문서|장표|피피티|파워\s?포인트|ppt|pptx|"
             r"\bslides?\b|\bdeck\b|\bpresentation\b|\bpowerpoint\b)")
_DOCX_NOUN = r"(워드|word|docx|문서|한글\s?파일|\bdocument\b)"
_DOC_VERB = r"(만들|만드|작성|정리|뽑아|생성|변환|바꿔|바꾸|옮겨|내보내|저장|짜\s?줘|짜\s?주|\bmake\b|\bcreate\b|\bwrite\b|\bturn\b|\bconvert\b|\bexport\b)"
_PPT_RE = re.compile(_PPT_NOUN + r"[^\n]{0,16}?" + _DOC_VERB, re.I)
_DOCX_RE = re.compile(_DOCX_NOUN + r"\s?(?:파일|형식|형태|문서)?\s?(?:로|으로|에)도?\s?[^\n]{0,10}?" + _DOC_VERB + r"|"
                      r"(워드|word|docx)[^\n]{0,16}?" + _DOC_VERB + r"|"
                      r"(문서|보고서|기획서|회의록|제안서|계획서|매뉴얼|보도\s?자료)\s?(파일)\s?(?:로|으로)도??\s?[^\n]{0,8}?" + _DOC_VERB + r"|"
                      r"(?:문서|document)\s?(?:를|을)?\s?(?:하나\s?)?(만들어|작성해|뽑아|생성해)", re.I)
_GIVE = r"\s?(?:로|으로)도?\s?(?:줘|주세요|줄래|주라|부탁|받고\s?싶|받을\s?수|원해)"
_PPT_RE2 = re.compile(_PPT_NOUN + _GIVE + r"|\b(make|create|build|write|prepare|turn|convert|export)\b[^\n]{0,40}?"
                      r"\b(slides?|deck|presentation|powerpoint|ppt|pptx)\b", re.I)
_DOCX_RE2 = re.compile(r"(워드|word|docx|문서|문서\s?파일)" + _GIVE + r"|\b(make|create|write|prepare|turn|convert|export)\b[^\n]{0,40}?"
                       r"\b(word|docx|document)\b", re.I)
_DOC_NOT = re.compile(r"(html|웹\s?(페이지|슬라이드|화면)|아티팩트|화면에서|브라우저에서|인터랙티브|"
                      r"(앱|어플|\bapp\b)\s?(?:을|를|하나)?\s?(?:만들|짜|개발))", re.I)


# 그 밖의 내보내기 형식: 엑셀·PDF·마크다운·CSV ('○○ 파일로/로 만들어줘·저장해줘·뽑아줘'처럼 형식을 콕 집은 경우만)
_FMT_NOUN = {
    "xlsx": r"(엑셀|excel|xlsx|스프레드\s?시트|spreadsheet)",
    "pdf": r"(pdf|피디에프)",
    "md": r"(마크\s?다운|markdown|\.md\b|md\s?파일)",
    "csv": r"(csv)",
}
_FMT_TAIL = (r"\s?(?:파일|시트|문서|형식|형태|표)?\s?(?:로|으로|에)도?\s?[^\n]{0,12}?" + _DOC_VERB + "|" +
             r"\s?(?:파일|시트|표)\s?(?:을|를|하나|로)?\s?(?:만들|작성|생성|뽑아|저장|내보내)|" + _GIVE.replace("\\s?(?:로|으로)도?", "\\s?(?:파일)?\\s?(?:로|으로)도?"))
_FMT_RE = {k: re.compile(v + "(?:" + _FMT_TAIL + ")", re.I) for k, v in _FMT_NOUN.items()}
_FMT_EN = {k: re.compile(r"\b(make|create|write|export|save|convert|turn)\b[^\n]{0,40}?\b(" + w + r")\b", re.I)
           for k, w in (("xlsx", "excel|xlsx|spreadsheet"), ("pdf", "pdf"), ("md", "markdown"), ("csv", "csv"))}
_FMT_NOT = re.compile(r"(엑셀\s?(수식|함수|매크로)|vba|파이썬|python|코드)", re.I)
DOC_FORMATS = ("pptx", "docx", "xlsx", "pdf", "md", "csv")


def wants_doc(text: str) -> str:
    """내보낼 파일 형식. '슬라이드로 만들어줘' → 'pptx', '문서로 만들어줘' → 'docx', '엑셀 파일로' → 'xlsx',
    'PDF로 뽑아줘' → 'pdf', '마크다운으로' → 'md', 'CSV로' → 'csv', 아니면 ''.
    여러 형식이 나오면 동사에 가까운(마지막에 나온) 형식('슬라이드 내용을 워드로 바꿔줘' → docx)."""
    t = text or ""
    if _DOC_NOT.search(t):
        return ""               # 'HTML 슬라이드 만들어줘'는 아티팩트
    hits: dict[str, int] = {}
    ppt = _PPT_RE.search(t) or _PPT_RE2.search(t)
    if ppt:
        hits["pptx"] = ppt.start()
    docx = _DOCX_RE.search(t) or _DOCX_RE2.search(t)
    if docx:
        w = re.search(r"(워드|word|docx)", t, re.I)
        hits["docx"] = w.start() if w else docx.start()
    if not _FMT_NOT.search(t):
        for k in _FMT_RE:
            m = _FMT_RE[k].search(t) or _FMT_EN[k].search(t)
            if m:
                hits[k] = m.start() if m.re is _FMT_RE[k] else m.start(2)
    if not hits:
        return ""
    if _HOWTO.search(t) and not re.search(r"(만들어\s?줘|만들어\s?주세요|만들어\s?줄래|만들어\s?봐|정리해\s?줘|작성해\s?줘|"
                                         r"바꿔\s?줘|변환해\s?줘|뽑아\s?줘|저장해\s?줘|내보내\s?줘)", t):
        return ""               # 'PPT 만드는 법 알려줘'
    if "docx" in hits and len(hits) > 1 and not re.search(r"(워드|word|docx)", t, re.I):
        hits.pop("docx")        # 'PDF 문서로 만들어줘' → pdf ('문서'는 일반 명사)
    return max(hits, key=hits.get)


def wants_image(text: str) -> bool:
    """그림(이미지 생성 모델) 요청. 차트·도표를 그려 달라는 것은 아티팩트로 보낸다."""
    t = text or ""
    if _VIS_RE.search(t) or _VIS_RE2.search(t):
        return False
    return bool(_IMG_RE.search(t) or _IMG_DRAW.search(t))


def wants_app(text: str) -> bool:
    """'○○ 앱/페이지/도구 만들어줘', '○○ 차트로 보여줘' → HTML 아티팩트를 만들어 오른쪽 패널에 보여 준다."""
    t = text or ""
    if _IMG_RE.search(t) and not (_APP_RE.search(t) or _VIS_RE.search(t)):
        return False
    hit = bool(_APP_RE.search(t) or _APP_EN.search(t) or _VIS_RE.search(t) or _VIS_RE2.search(t))
    if hit and _LANG.search(t) and not _WEB.search(t):
        return False            # '파이썬으로 엑셀 정리하는 프로그램 짜줘' → 코드로 답함
    if hit and _HOWTO.search(t) and not re.search(r"(만들어\s?줘|만들어\s?주세요|만들어\s?줄래|만들어\s?봐|그려\s?줘|보여\s?줘|짜\s?줘)", t):
        return False            # '앱 만드는 법 알려줘' 같은 질문
    return hit


def wants_app_edit(text: str) -> bool:
    """같은 대화에서 방금 만든 아티팩트를 고쳐 달라는 요청."""
    return bool(_EDIT_RE.search(text or ""))


def intent(text: str, has_prev_art: bool = False, has_img: bool = False) -> tuple[str, bool]:
    """(의도, 확실한가). 의도: 'image' 그림 생성 · 'app' 새 아티팩트 · 'app_edit' 방금 결과물(아티팩트·문서) 고치기 ·
    'pptx'/'docx' 슬라이드·Word 파일 만들기 · 'chat' 일반 대화.
    확실하지 않으면(False) 서버가 대화 모델에게 한 번 더 물어 본다."""
    t = (text or "").strip()
    if not t:
        return "chat", True
    if has_img:                 # 첨부 이미지가 있으면 그 이미지를 보고 답한다(비전 모델)
        return "chat", True
    doc = wants_doc(t)
    if doc:
        return doc, True
    img, app = wants_image(t), wants_app(t)
    if app and not img:
        return ("app_edit" if has_prev_art and wants_app_edit(t) and not _APP_RE.search(t) else "app"), True
    if img and not app:
        return "image", True
    if has_prev_art and wants_app_edit(t):
        return "app_edit", len(t) < 200      # 긴 글이면 고쳐 달라는 건지 모델에게 확인
    if _LANG.search(t) and not _WEB.search(t):
        return "chat", True     # 파이썬·SQL·엑셀 수식 등 코드는 글 답변
    if _HOWTO.search(t) and not re.search(r"(해\s?줘|해\s?주세요|해\s?줄래)$", t):
        return "chat", True
    if img and app:
        return "app", False
    return "chat", not _CUE.search(t)


INTENT_PROMPT = """사용자 요청을 보고 ADDi+의 어떤 기능으로 처리할지 하나만 고르세요.
- IMAGE: 그림·사진·일러스트·로고·캐릭터 같은 '이미지'를 새로 그려 달라는 요청 (그림 생성 모델)
- ARTIFACT: 화면에서 동작하거나 보이는 결과물을 만들어 달라는 요청 — 앱·도구·계산기·게임·웹 페이지·양식·대시보드,
  차트·그래프·도표·다이어그램·순서도·시각화, 인터랙티브 화면 (HTML로 만들어 바로 실행)
- SLIDES: 발표 자료·슬라이드·PPT 파일로 만들어 달라는 요청 (PowerPoint 파일)
- DOCX: 보고서·기획서·회의록 등을 Word 문서 파일로 만들어 달라는 요청, 내용을 '문서로' 만들어 달라는 요청
- XLSX: 엑셀(스프레드시트) 파일로 만들어 달라는 요청
- PDF: PDF 파일로 만들어 달라는 요청
- EDIT: 방금 만든 결과물(아래 '직전 결과물')을 고치거나 기능을 더해 달라는 요청{edit_note}
- CHAT: 질문·설명·요약·번역·글쓰기 등 글로 답하면 되는 요청. 만드는 '방법'을 묻는 것, 파이썬·SQL·엑셀 수식 같은 코드를 짜 달라는 것도 CHAT
직전 결과물: {prev}
요청: {text}
답은 IMAGE, ARTIFACT, SLIDES, DOCX, XLSX, PDF, EDIT, CHAT 중 한 단어만 쓰세요. /no_think"""


def parse_intent(answer: str, has_prev_art: bool) -> str | None:
    a = (answer or "").upper()
    for word, kind in (("ARTIFACT", "app"), ("SLIDES", "pptx"), ("DOCX", "docx"), ("XLSX", "xlsx"), ("PDF", "pdf"),
                       ("EDIT", "app_edit"),
                       ("IMAGE", "image"), ("CHAT", "chat")):
        if word in a:
            return "app" if kind == "app_edit" and not has_prev_art else kind
    return None


def route(roles: dict, chosen: str, has_images: bool) -> str:
    """이번 질문에 쓸 대화 모델. chosen이 'auto'면 이미지가 있을 때 비전 모델을 쓴다."""
    if chosen and chosen != "auto":
        return chosen
    if has_images and roles.get("vision"):
        return roles["vision"]
    return roles.get("chat", "")
