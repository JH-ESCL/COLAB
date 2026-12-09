"""스튜디오: 문서 내용을 근거로 마인드맵·인포그래픽(HTML), 보고서(DOCX), 슬라이드(PPTX)를 만든다.

LLM에는 '내용 구조(JSON)'만 요청하고, 파일 모양은 이 모듈이 만든다(로컬 모델에서도 결과가 안정적).
만든 파일은 외부 CDN/글꼴/스크립트를 쓰지 않아 폐쇄망에서도 그대로 열린다.
"""
from __future__ import annotations

import html
import json
import os
import re
import time
from collections import defaultdict
from pathlib import Path

import answer
import llm_client as llm
from retriever import Hit

AUTHOR = "SJH"  # 제작자

KINDS = {
    "mindmap": ("마인드맵", ".html"),
    "infographic": ("인포그래픽", ".html"),
    "report": ("보고서", ".docx"),
    "slides": ("슬라이드", ".pptx"),
}

# ------------------------------------------------------------------ 요청 감지
_VERB = r"(만들|작성|생성|그려|정리|변환|뽑아|써\s*줘|써줘|구성)"
_PATTERNS = [
    ("mindmap", r"마인드\s*맵|mind\s*map"),
    ("infographic", r"인포\s*그래픽|infographic"),
    ("slides", r"슬라이드|발표\s*자료|프레젠테이션|ppt|피피티|발표\s*용"),
    ("report", r"보고서|리포트|report|레포트"),
]


def detect_request(text: str) -> str | None:
    """'…를 마인드맵으로 만들어줘' 같은 생성 요청이면 종류를, 일반 질문이면 None."""
    low = text.lower()
    for kind, pat in _PATTERNS:
        m = re.search(pat, low)
        if not m:
            continue
        after = low[m.end():]
        if re.search(r"^\s*(으로|로|를|을|형식|형태|파일|만|\s)*\s*" + _VERB, after) or \
                re.search(_VERB + r".{0,6}$", low) and re.search(r"(으로|로)\s*" + _VERB, low):
            return kind
    return None


def topic_of(text: str) -> str:
    """요청 문장에서 명령 부분을 떼고 주제만 남긴다. 남는 게 없으면 '' (= 선택된 소스 전체)."""
    t = text
    t = re.sub(r"(마인드\s*맵|인포\s*그래픽|슬라이드|발표\s*자료|프레젠테이션|ppt|피피티|보고서|리포트|레포트|mind\s*map|infographic|report)"
               r"\s*(으로|로|를|을|형식으로|형태로|파일로)?", " ", t, flags=re.I)
    t = re.sub(_VERB + r"\S*", " ", t)
    t = re.sub(r"(이|그|저|전체|모든|폴더|문서|자료|파일|소스|내용|들|좀|해\s*줘|줘|주세요|해주세요|에\s*대해|대해서?|관련|기반으로|바탕으로|을|를|의|으로|로|\.|\?|!)", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t if len(t) >= 2 else ""


# ------------------------------------------------------------------ 근거 자료 모으기
def gather_context(retriever, topic: str, allowed: set[str] | None, budget: int = 12000,
                   query_vec=None, per_chunk: int = 3000) -> list[Hit]:
    """주제가 있으면 관련 조각을 검색, 없으면 파일마다 고르게(앞부분부터) 예산 안에서 모은다."""
    hits: list[Hit] = []
    used = 0
    if topic:
        cands = retriever.search(topic, k=max(30, budget // 300), query_vec=query_vec, allowed=allowed, per_file_cap=None)
    else:
        by_file = defaultdict(list)
        for r in sorted(retriever.rows, key=lambda r: r["id"]):
            if allowed is None or r["rel"] in allowed:
                by_file[r["rel"]].append(r)
        # 메모/설명은 먼저, 원문은 앞부분부터
        for rel in by_file:
            by_file[rel].sort(key=lambda r: (0 if r["src"] in ("memo", "caption") else 1 if r["src"] == "text" else 2, r["id"]))
        cands, depth = [], 0
        while any(len(v) > depth for v in by_file.values()):
            for rel in sorted(by_file):
                if len(by_file[rel]) > depth:
                    r = by_file[rel][depth]
                    cands.append(Hit(r["id"], r["rel"], r["name"], r["loc"], r["text"], r["src"], r["status"], 0.0))
            depth += 1
    for h in cands:
        if h.src == "title":
            continue  # 내용 없는 'DRM 파일 제목'은 자료 만들기에 쓰지 않는다(작은 모델이 내용을 지어내는 원인)
        text = h.text[:per_chunk]
        if used + len(text) > budget and hits:
            if used > budget * 0.9:
                break
            continue
        hits.append(Hit(h.id, h.rel, h.name, h.loc, text, h.src, h.status, h.score))
        used += len(text)
    return hits


# ------------------------------------------------------------------ 프롬프트
COMMON = """당신은 사용자의 폴더 문서를 근거로 자료를 만드는 편집자입니다.
규칙:
- [자료]에 있는 내용만 사용하세요. 자료에 없는 숫자·사실·이름은 절대 만들지 마세요.
- 각 항목의 "sources"에는 근거가 된 자료 번호(정수)를 넣으세요. 예: [1, 3]
- '사용자 메모' 자료는 DRM 파일에 사용자가 적은 요약입니다. 사용할 수 있지만 원문이 아님을 감안하세요.
- 한국어로, 짧고 명확한 문장으로 쓰세요.
- 출력은 설명 없이 아래 형식의 JSON 하나만 출력하세요. 코드블록(```)도 쓰지 마세요."""

SCHEMAS = {
    "mindmap": """형식 ID: mindmap
{"title": "<중심 주제>",
 "children": [
   {"title": "<큰 가지 이름>", "sources": [<번호>],
    "children": [{"title": "<자료에서 뽑은 구체적 내용>", "sources": [<번호>],
                  "children": [{"title": "<더 구체적인 내용>", "sources": [<번호>]}]}]}
 ]}
- <꺾쇠> 부분은 자리 표시일 뿐입니다. 반드시 [자료]의 실제 내용(숫자·날짜·이름 포함)으로 바꿔 쓰고, 꺾쇠 문구를 그대로 쓰지 마세요.
- 큰 가지는 4~7개, 각 큰 가지 아래 세부 내용은 2~5개. 깊이는 최대 3단계. 제목은 25자 이내.
- 예: {"title": "예산", "children": [{"title": "3분기 총 예산 1억 2천만 원", "sources": [3]}]} 처럼 구체적으로.""",
    "infographic": """형식 ID: infographic
{"title": "<제목>", "subtitle": "<한 줄 요약>",
 "stats": [{"value": "<자료의 숫자 값>", "label": "<무엇의 값인지>", "sources": [<번호>]}],
 "chart": {"title": "<차트 제목>", "unit": "<단위>", "labels": ["<항목>", "<항목>"], "values": [<숫자>, <숫자>], "sources": [<번호>]},
 "sections": [{"heading": "<소제목>", "points": ["<자료에 근거한 핵심 문장>"], "sources": [<번호>]}],
 "conclusion": "<한두 문장 결론>"}
- <꺾쇠> 부분은 자리 표시입니다. 반드시 [자료]의 실제 내용으로 바꿔 쓰세요.
- stats는 자료에 실제로 나온 숫자만 2~4개. 숫자가 없으면 빈 목록.
- chart는 자료에 비교 가능한 숫자 계열이 있을 때만 넣고, 없으면 null. values는 숫자만.
- sections는 3~4개, 각 points는 2~4개.""",
    "report": """형식 ID: report
{"title": "<보고서 제목>", "summary": "<핵심 요약 3~5문장>",
 "sections": [{"heading": "1. <소제목>", "paragraphs": ["<문단>"], "bullets": ["<요점>"], "sources": [<번호>]}],
 "table": {"title": "<표 제목>", "columns": ["<열 이름>", "<열 이름>"], "rows": [["<값>", "<값>"]], "sources": [<번호>]},
 "conclusion": "<결론 및 제언(자료에 근거한 범위에서)>"}
- <꺾쇠> 부분은 자리 표시입니다. 반드시 [자료]의 실제 내용으로 바꿔 쓰세요.
- sections는 3~6개. bullets가 필요 없으면 빈 목록.
- table은 자료에 표로 정리할 만한 수치·항목이 있을 때만, 없으면 null.""",
    "slides": """형식 ID: slides
{"title": "<발표 제목>", "subtitle": "<부제(한 줄)>",
 "slides": [<슬라이드>, ...]}
슬라이드마다 내용에 맞는 "layout"을 골라 시각 자료로 만드세요. 공통 필드: "layout", "title", "icon", "notes"(발표자 노트 2~3문장), "sources"
- "bullets": 일반 요점 → "bullets": ["<요점(40자 이내)>", ...] 3~5개
- "stats": 핵심 숫자 강조 → "stats": [{"value": "<자료의 숫자 그대로>", "label": "<무엇의 값인지>"}] 2~4개
- "chart": 비교 가능한 숫자 계열 → "chart": {"type": "bar|line|pie", "unit": "<단위>", "labels": ["<항목>"], "values": [<숫자>]}, "bullets": ["<해석 1~2개>"]
- "cards": 항목 3~4개 나열 → "cards": [{"icon": "<아이콘>", "title": "<짧은 제목>", "text": "<설명(50자 이내)>"}]
- "timeline": 날짜·단계 순서 → "steps": [{"label": "<날짜나 단계>", "text": "<내용(30자 이내)>"}] 3~5개
- "compare": 두 가지 비교 → "left": {"heading": "<A>", "points": ["<요점>"]}, "right": {"heading": "<B>", "points": ["<요점>"]}
- "image": [자료]에 '이미지' 자료가 있을 때만 → "image": <그 이미지 자료 번호>, "bullets": ["<이미지가 보여 주는 내용 1~3개>"]
"icon"은 다음 중 하나: money, chart, calendar, people, shield, lock, server, document, target, check, warning, idea, rocket, clock, building, truck, gear, star, globe, mail
예시(형식만 참고): {"layout": "stats", "title": "<구체적인 제목>", "icon": "money", "stats": [{"value": "<숫자와 단위>", "label": "<무엇의 값인지>"}], "notes": "<노트>", "sources": [<번호>]}
- <꺾쇠> 부분은 자리 표시입니다. 반드시 [자료]의 실제 내용으로 쓰세요.
- 슬라이드는 {n}장(표지 제외). 여러 layout을 골고루 섞고, 같은 layout을 3장 넘게 연달아 쓰지 마세요.
- 숫자·날짜는 [자료]에 실제로 나온 것만 쓰세요. 숫자가 없으면 stats·chart를 쓰지 마세요.
- 슬라이드마다 서로 다른 주제를 다루고, 제목은 실제 내용을 나타내는 구체적인 말로 쓰세요("개요", "본론" 같은 말만 쓰지 않기).
- 마지막 슬라이드는 자료 전체에서 나온 결론·시사점으로 마무리.""",

}


def build_messages(kind: str, hits: list[Hit], topic: str, n_slides: int = 7) -> list[dict]:
    schema = SCHEMAS[kind].replace("{n}", str(n_slides))
    blocks = [f"[{i}] 출처: {answer.source_label(h)}\n{h.text.strip()}" for i, h in enumerate(hits, 1)]
    req = (f"주제: {topic}" if topic else
           "주제: 따로 정하지 않음. [자료] 전체를 종합하고, 자료 내용을 잘 나타내는 제목을 직접 지으세요.")
    return [
        {"role": "system", "content": COMMON + "\n\n" + schema},
        {"role": "user", "content": "[자료]\n" + ("\n\n".join(blocks) or "(자료 없음)") +
         f"\n\n[요청]\n{req}\n위 형식의 {KINDS[kind][0]} JSON을 만드세요."},
    ]


# ------------------------------------------------------------------ JSON 파싱
def parse_json(text: str) -> dict:
    t = llm.strip_think(text)
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t.strip())
    s, e = t.find("{"), t.rfind("}")
    if s < 0 or e <= s:
        raise ValueError("JSON을 찾을 수 없음")
    t = t[s:e + 1]
    for attempt in range(2):
        try:
            data = json.loads(t)
            if not isinstance(data, dict):
                raise ValueError("JSON 객체가 아님")
            return data
        except json.JSONDecodeError:
            if attempt:
                raise
            t = re.sub(r",\s*([}\]])", r"\1", t)  # 끝 쉼표 제거
            t = t.replace("“", '"').replace("”", '"')
    raise ValueError("JSON 해석 실패")


_PLACEHOLDER = re.compile(r"^<[^<>]*>$|^\s*(세부 항목|더 세부|큰 가지|중심 주제|소제목|핵심 문장|요점|문단|제목|값|항목\d*|열\d*)\s*(\(.*\))?\s*$")


def is_placeholder(v) -> bool:
    return bool(_PLACEHOLDER.match(str(v or "").strip()))


def _s(v, n: int = 400) -> str:
    v = str(v if v is not None else "").strip()
    return "" if is_placeholder(v) else v[:n]


def _srcs(v, n_sources: int) -> list[int]:
    out = []
    for x in v if isinstance(v, list) else []:
        try:
            k = int(x)
        except (TypeError, ValueError):
            continue
        if 1 <= k <= n_sources and k not in out:
            out.append(k)
    return out


def _list(v) -> list:
    return v if isinstance(v, list) else []


SLIDE_LAYOUTS = ("bullets", "stats", "chart", "cards", "timeline", "compare", "image")
ICONS = {"money": "💰", "chart": "📊", "calendar": "📅", "people": "👥", "shield": "🛡", "lock": "🔒",
         "server": "🖥", "document": "📄", "target": "🎯", "check": "✅", "warning": "⚠", "idea": "💡",
         "rocket": "🚀", "clock": "⏰", "building": "🏢", "truck": "🚚", "gear": "⚙", "star": "⭐",
         "globe": "🌐", "mail": "✉"}


def _num(v) -> float | None:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    m = re.search(r"-?\d[\d,]*\.?\d*", str(v or ""))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _slide(x: dict, n: int) -> dict:
    """슬라이드 하나를 정리한다. layout에 필요한 데이터가 모자라면 글머리표(bullets)로 바꾼다."""
    lay = str(x.get("layout") or "bullets").strip().lower()
    icon = str(x.get("icon") or "").strip().lower()
    out = {"layout": lay if lay in SLIDE_LAYOUTS else "bullets", "title": _s(x.get("title"), 60),
           "icon": icon if icon in ICONS else "", "notes": _s(x.get("notes"), 800),
           "sources": _srcs(x.get("sources"), n),
           "bullets": [b for b in (_s(b, 110) for b in _list(x.get("bullets"))[:6]) if b]}
    extra: list[str] = []  # layout을 못 쓸 때 글머리표로 살릴 내용
    lay = out["layout"]
    if lay == "stats":
        st = [{"value": _s(a.get("value"), 24), "label": _s(a.get("label"), 40)}
              for a in _list(x.get("stats")) if isinstance(a, dict)]
        st = [a for a in st if a["value"]][:4]
        extra = [f"{a['label']}: {a['value']}" for a in st]
        if len(st) >= 2 or (len(st) == 1 and out["bullets"]):
            out["stats"] = st
        else:
            lay = ""
    elif lay == "chart":
        c = x.get("chart") if isinstance(x.get("chart"), dict) else {}
        labels = [_s(v, 20) for v in _list(c.get("labels"))]
        values = [_num(v) for v in _list(c.get("values"))]
        pairs = [(lab, v) for lab, v in zip(labels, values) if lab and v is not None][:12]
        typ = str(c.get("type") or "bar").lower()
        unit = _s(c.get("unit"), 12)
        extra = [f"{lab}: {v:g}{unit}" for lab, v in pairs]
        if len(pairs) >= 2:
            out["chart"] = {"type": typ if typ in ("bar", "line", "pie") else "bar", "unit": unit,
                            "labels": [p[0] for p in pairs], "values": [p[1] for p in pairs]}
        else:
            lay = ""
    elif lay == "cards":
        cards = [{"icon": str(a.get("icon") or "").lower(), "title": _s(a.get("title"), 24),
                  "text": _s(a.get("text"), 70)} for a in _list(x.get("cards")) if isinstance(a, dict)]
        cards = [dict(a, icon=a["icon"] if a["icon"] in ICONS else "") for a in cards if a["title"]][:4]
        extra = [f"{a['title']}: {a['text']}" if a["text"] else a["title"] for a in cards]
        if len(cards) >= 2:
            out["cards"] = cards
        else:
            lay = ""
    elif lay == "timeline":
        steps = [{"label": _s(a.get("label"), 16), "text": _s(a.get("text"), 40)}
                 for a in _list(x.get("steps")) if isinstance(a, dict)]
        steps = [a for a in steps if a["label"] or a["text"]][:6]
        extra = [f"{a['label']} {a['text']}".strip() for a in steps]
        if len(steps) >= 2:
            out["steps"] = steps
        else:
            lay = ""
    elif lay == "compare":
        sides = []
        for k in ("left", "right"):
            v = x.get(k) if isinstance(x.get(k), dict) else {}
            sides.append({"heading": _s(v.get("heading"), 20),
                          "points": [p for p in (_s(p, 50) for p in _list(v.get("points"))[:4]) if p]})
        extra = [f"{sd['heading']}: {p}" for sd in sides for p in sd["points"]]
        if all(sd["heading"] and sd["points"] for sd in sides):
            out["left"], out["right"] = sides
        else:
            lay = ""
    elif lay == "image":
        try:
            k = int(x.get("image"))
        except (TypeError, ValueError):
            k = 0
        if 1 <= k <= n:
            out["image"] = k
            if k not in out["sources"]:
                out["sources"].append(k)
        else:
            lay = ""
    if not lay:
        out["layout"] = "bullets"
        out["bullets"] = (out["bullets"] + extra)[:6]
    if out["layout"] == "bullets" and not out["bullets"]:
        out["bullets"] = [""]
    return out


def normalize(kind: str, d: dict, n: int) -> dict:
    """LLM이 형식을 조금 어겨도 렌더링이 깨지지 않게 정리한다."""
    if kind == "mindmap":
        def node(x, depth):
            if isinstance(x, str):
                x = {"title": x}
            if not isinstance(x, dict):
                return None
            kids = [node(c, depth + 1) for c in _list(x.get("children"))] if depth < 3 else []
            title = _s(x.get("title") or x.get("name"), 60)
            if not title and depth > 0:
                return None  # 자리표시 문구를 그대로 베낀 노드는 버린다
            return {"title": title or "마인드맵", "sources": _srcs(x.get("sources"), n), "children": [k for k in kids if k][:8]}
        root = node(d, 0)
        root["title"] = root["title"] or "마인드맵"
        return root
    if kind == "infographic":
        chart = d.get("chart") if isinstance(d.get("chart"), dict) else None
        if chart:
            labels, values = _list(chart.get("labels")), []
            for v in _list(chart.get("values")):
                try:
                    values.append(float(str(v).replace(",", "")))
                except ValueError:
                    values = []
                    break
            k = min(len(labels), len(values), 10)
            chart = {"title": _s(chart.get("title"), 60), "unit": _s(chart.get("unit"), 12),
                     "labels": [_s(x, 20) for x in labels[:k]], "values": values[:k],
                     "sources": _srcs(chart.get("sources"), n)} if k >= 2 else None
        return {"title": _s(d.get("title"), 80) or "인포그래픽", "subtitle": _s(d.get("subtitle"), 160),
                "stats": [{"value": _s(x.get("value"), 24), "label": _s(x.get("label"), 40), "sources": _srcs(x.get("sources"), n)}
                          for x in _list(d.get("stats"))[:4] if isinstance(x, dict) and x.get("value")],
                "chart": chart,
                "sections": [{"heading": _s(x.get("heading"), 40), "points": [q for q in (_s(p, 160) for p in _list(x.get("points"))[:5]) if q],
                              "sources": _srcs(x.get("sources"), n)} for x in _list(d.get("sections"))[:6] if isinstance(x, dict)],
                "conclusion": _s(d.get("conclusion"), 300)}
    if kind == "report":
        table = d.get("table") if isinstance(d.get("table"), dict) else None
        if table:
            cols = [_s(c, 40) for c in _list(table.get("columns"))][:8]
            rows = [[_s(c, 80) for c in _list(r)][:len(cols)] for r in _list(table.get("rows"))[:30]]
            rows = [r + [""] * (len(cols) - len(r)) for r in rows]
            table = {"title": _s(table.get("title"), 60), "columns": cols, "rows": rows,
                     "sources": _srcs(table.get("sources"), n)} if cols and rows else None
        return {"title": _s(d.get("title"), 100) or "보고서", "summary": _s(d.get("summary"), 1500),
                "sections": [{"heading": _s(x.get("heading"), 80),
                              "paragraphs": [_s(p, 1500) for p in _list(x.get("paragraphs"))[:6]],
                              "bullets": [_s(p, 300) for p in _list(x.get("bullets"))[:10]],
                              "sources": _srcs(x.get("sources"), n)} for x in _list(d.get("sections"))[:10] if isinstance(x, dict)],
                "table": table, "conclusion": _s(d.get("conclusion"), 1500)}
    if kind == "slides":
        return {"title": _s(d.get("title"), 80) or "발표 자료", "subtitle": _s(d.get("subtitle"), 120),
                "slides": [_slide(x, n) for x in _list(d.get("slides"))[:20] if isinstance(x, dict)]}
    raise ValueError(kind)


# ------------------------------------------------------------------ 생성
def output_dir() -> Path:
    env = os.environ.get("FOLDER_NOTEBOOK_OUTPUT")
    if env:
        d = Path(env)
    else:
        docs = Path.home() / "Documents"
        d = (docs if docs.is_dir() else Path.home()) / "FolderNotebook 결과"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_")[:40] or "결과"


def generate(kind: str, conn, hits: list[Hit], topic: str, n_slides: int = 7,
             on_progress=None, should_stop=None, root: Path | None = None) -> tuple[Path, dict]:
    """LLM으로 구조를 받아 파일을 만들고 (경로, 정리된 데이터)를 돌려준다."""
    msgs = build_messages(kind, hits, topic, n_slides)
    count = [0]

    def tok(t):
        count[0] += len(t)
        if on_progress:
            on_progress(count[0])

    raw = llm.chat(conn.base_url, conn.api_key, conn.chat_model, msgs, temperature=0.3, on_token=tok,
                   should_stop=should_stop, max_tokens=8192,
                   num_ctx=getattr(conn, "context_tokens", None))
    try:
        data = parse_json(raw)
    except (ValueError, json.JSONDecodeError):
        # 한 번 더: JSON만 다시 달라고 요청
        msgs = msgs + [{"role": "assistant", "content": llm.strip_think(raw)[:6000]},
                       {"role": "user", "content": "방금 출력은 올바른 JSON이 아닙니다. 설명 없이 형식에 맞는 JSON 하나만 다시 출력하세요."}]
        raw = llm.chat(conn.base_url, conn.api_key, conn.chat_model, msgs, temperature=0.1, on_token=tok,
                       should_stop=should_stop, max_tokens=8192,
                       num_ctx=getattr(conn, "context_tokens", None))
        try:
            data = parse_json(raw)
        except (ValueError, json.JSONDecodeError) as e:
            raise llm.LLMError(f"모델이 {KINDS[kind][0]} 형식(JSON)으로 답하지 않았습니다. 다시 시도하거나 다른 모델을 써 보세요.") from e
    data = normalize(kind, data, len(hits))
    labels = [answer.source_label(h) for h in hits]
    title = data.get("title", KINDS[kind][0])
    path = output_dir() / f"{KINDS[kind][0]}_{_safe(title)}_{time.strftime('%Y%m%d_%H%M%S')}{KINDS[kind][1]}"
    if kind == "slides":
        # 자료 중 이미지 파일은 슬라이드에 실제 그림으로 넣는다
        images = {k: Path(root) / h.rel for k, h in enumerate(hits, 1)
                  if root and h.status == "image" and (Path(root) / h.rel).is_file()}
        render_slides(data, labels, path, images=images)
    else:
        RENDERERS[kind](data, labels, path)
    return path, data


# ------------------------------------------------------------------ 공통(HTML)
PALETTE = ["#2563eb", "#059669", "#d97706", "#dc2626", "#7c3aed", "#0891b2", "#db2777", "#4d7c0f"]
E = html.escape


def _cite(srcs: list[int]) -> str:
    return "".join(f'<sup class="cite" title="출처 {k}">[{k}]</sup>' for k in srcs)


def _sources_html(labels: list[str], used: set[int]) -> str:
    items = "".join(f'<li{" class=used" if i in used else ""}><b>[{i}]</b> {E(l)}</li>' for i, l in enumerate(labels, 1))
    return f'<section class="sources"><h3>출처</h3><ol>{items}</ol></section>'


def _collect_used(obj) -> set[int]:
    used = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "sources" and isinstance(v, list):
                used.update(v)
            else:
                used |= _collect_used(v)
    elif isinstance(obj, list):
        for v in obj:
            used |= _collect_used(v)
    return used


BASE_CSS = """
:root{--ink:#111827;--muted:#6b7280;--line:#e5e7eb;--bg:#f8fafc;--card:#fff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font-family:"Malgun Gothic","Apple SD Gothic Neo","Noto Sans KR","NanumGothic",sans-serif;line-height:1.55}
.wrap{max-width:1100px;margin:0 auto;padding:28px 20px 40px}
.cite{color:#2563eb;font-size:.72em;margin-left:1px}
.sources{margin-top:28px;font-size:13px;color:var(--muted)}.sources h3{font-size:14px;color:var(--ink);margin:0 0 6px}
.sources ol{list-style:none;padding:0;margin:0;columns:2;column-gap:28px}.sources li{margin:2px 0;break-inside:avoid}
.sources li.used{color:var(--ink)}.meta{color:var(--muted);font-size:12px;margin-top:4px}
@media print{body{background:#fff}.noprint{display:none}}
@media (max-width:700px){.sources ol{columns:1}}
"""


def _page(title: str, body: str, extra_css: str = "") -> str:
    return (f'<!doctype html><html lang="ko"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{E(title)}</title>'
            f'<style>{BASE_CSS}{extra_css}</style></head><body>{body}</body></html>')


# ------------------------------------------------------------------ 마인드맵(HTML+SVG)
def _tw(s: str, size: float = 13) -> float:
    return sum(size if ord(c) > 0x2E80 else size * 0.6 for c in s)


def _wrap(s: str, max_w: float, size: float) -> list[str]:
    lines, cur = [], ""
    for word in re.split(r"(\s+)", s):
        if _tw(cur + word, size) <= max_w or not cur:
            cur += word
            while _tw(cur, size) > max_w:  # 공백 없는 긴 단어
                k = len(cur)
                while k > 1 and _tw(cur[:k], size) > max_w:
                    k -= 1
                lines.append(cur[:k])
                cur = cur[k:]
        else:
            lines.append(cur.strip())
            cur = word.lstrip()
    if cur.strip():
        lines.append(cur.strip())
    return lines[:4] or [""]


def render_mindmap(data: dict, labels: list[str], path: Path):
    size = {0: 17, 1: 14, 2: 13, 3: 12}
    maxw = {0: 200, 1: 190, 2: 230, 3: 230}
    nodes = []  # (node, depth, color, lines, w, h)

    def prep(n, depth, color):
        lines = _wrap(n["title"], maxw[depth], size[depth])
        w = max(_tw(l, size[depth]) for l in lines) + 28
        h = len(lines) * (size[depth] + 6) + 14
        n["_d"] = (depth, color, lines, w, h)
        for i, c in enumerate(n["children"]):
            prep(c, depth + 1, PALETTE[i % len(PALETTE)] if depth == 0 else color)

    prep(data, 0, "#111827")
    colw = defaultdict(float)

    def widths(n):
        d = n["_d"]
        colw[d[0]] = max(colw[d[0]], d[3])
        for c in n["children"]:
            widths(c)

    widths(data)
    gap_x, gap_y = 70, 12
    xs, x = {}, 30
    for depth in sorted(colw):
        xs[depth] = x
        x += colw[depth] + gap_x
    y_cursor = [30.0]

    def place(n):
        depth, color, lines, w, h = n["_d"]
        if not n["children"]:
            n["_xy"] = (xs[depth], y_cursor[0])
            y_cursor[0] += h + gap_y
        else:
            for c in n["children"]:
                place(c)
            first, last = n["children"][0], n["children"][-1]
            cy = (first["_xy"][1] + first["_d"][4] / 2 + last["_xy"][1] + last["_d"][4] / 2) / 2
            top = max(cy - h / 2, y_cursor[0] - (y_cursor[0] - first["_xy"][1]))
            n["_xy"] = (xs[depth], cy - h / 2 if cy - h / 2 >= 0 else top)
        nodes.append(n)

    place(data)
    W, H = x - gap_x + 30, max(y_cursor[0] + 20, data["_xy"][1] + data["_d"][4] + 30)
    links, boxes = [], []
    for n in nodes:
        depth, color, lines, w, h = n["_d"]
        nx, ny = n["_xy"]
        for c in n["children"]:
            cx, cy = c["_xy"]
            x1, y1 = nx + w, ny + h / 2
            x2, y2 = cx, cy + c["_d"][4] / 2
            mx = (x1 + x2) / 2
            links.append(f'<path d="M{x1:.1f},{y1:.1f} C{mx:.1f},{y1:.1f} {mx:.1f},{y2:.1f} {x2:.1f},{y2:.1f}" '
                         f'stroke="{c["_d"][1]}" stroke-width="{3 if depth == 0 else 2}" fill="none" opacity=".55"/>')
        fill = color if depth <= 1 else "#ffffff"
        stroke = color
        tcolor = "#ffffff" if depth <= 1 else "#111827"
        weight = "700" if depth <= 1 else "400"
        cite = f' [{",".join(map(str, n["sources"]))}]' if n["sources"] else ""
        tip = E(n["title"] + (f" — 출처{cite}" if cite else ""))
        texts = "".join(
            f'<text x="{nx + 14:.1f}" y="{ny + 7 + (i + 1) * (size[depth] + 6) - 4:.1f}" font-size="{size[depth]}" '
            f'fill="{tcolor}" font-weight="{weight}">{E(l)}</text>' for i, l in enumerate(lines))
        badge = ""
        if n["sources"] and depth >= 1:
            badge = (f'<text x="{nx + w - 4:.1f}" y="{ny - 3:.1f}" font-size="10" fill="#2563eb" text-anchor="end">'
                     f'{E(cite.strip())}</text>')
        boxes.append(f'<g class="node"><title>{tip}</title><rect x="{nx:.1f}" y="{ny:.1f}" width="{w:.1f}" height="{h:.1f}" '
                     f'rx="{12 if depth <= 1 else 8}" fill="{fill}" stroke="{stroke}" stroke-width="1.5"/>{texts}{badge}</g>')
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W:.0f}" height="{H:.0f}" viewBox="0 0 {W:.0f} {H:.0f}" '
           f'font-family="Malgun Gothic, Apple SD Gothic Neo, Noto Sans KR, NanumGothic, sans-serif">'
           f'{"".join(links)}{"".join(boxes)}</svg>')
    css = ".map{overflow:auto;background:#fff;border:1px solid var(--line);border-radius:12px;padding:8px}h1{margin:0 0 4px;font-size:22px}"
    body = (f'<div class="wrap"><h1>{E(data["title"])}</h1><div class="meta">마인드맵 · {time.strftime("%Y-%m-%d %H:%M")} · '
            f'노드에 마우스를 올리면 출처 번호가 보입니다</div><div class="map" style="margin-top:14px">{svg}</div>'
            f'{_sources_html(labels, _collect_used(data))}</div>')
    path.write_text(_page(data["title"], body, css), encoding="utf-8")


# ------------------------------------------------------------------ 인포그래픽(HTML)
def render_infographic(data: dict, labels: list[str], path: Path):
    css = """
.hero{background:linear-gradient(135deg,#1e3a8a,#2563eb 60%,#0ea5e9);color:#fff;border-radius:18px;padding:30px 32px}
.hero h1{margin:0;font-size:30px;line-height:1.25}.hero p{margin:8px 0 0;opacity:.92;font-size:16px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:14px;margin-top:18px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px 18px 14px;border-top:5px solid var(--c)}
.stat .v{font-size:28px;font-weight:800;color:var(--c);line-height:1.2;word-break:keep-all}.stat .l{color:var(--muted);font-size:14px;margin-top:4px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px 20px;margin-top:18px}
.card h2{font-size:17px;margin:0 0 12px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:14px;margin-top:18px}
.sec{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px 20px}
.sec h3{display:flex;align-items:center;gap:10px;margin:0 0 10px;font-size:17px}
.num{flex:none;width:30px;height:30px;border-radius:50%;background:var(--c);color:#fff;display:grid;place-items:center;font-size:15px}
.sec ul{margin:0;padding-left:18px}.sec li{margin:5px 0}
.concl{margin-top:18px;background:#0f172a;color:#f8fafc;border-radius:14px;padding:18px 22px;font-size:16px}
.concl b{color:#7dd3fc}
"""
    parts = [f'<div class="wrap"><div class="hero"><h1>{E(data["title"])}</h1>'
             f'{"<p>" + E(data["subtitle"]) + "</p>" if data["subtitle"] else ""}</div>']
    if data["stats"]:
        cards = "".join(f'<div class="stat" style="--c:{PALETTE[i % 8]}"><div class="v">{E(s["value"])}</div>'
                        f'<div class="l">{E(s["label"])}{_cite(s["sources"])}</div></div>' for i, s in enumerate(data["stats"]))
        parts.append(f'<div class="stats">{cards}</div>')
    ch = data["chart"]
    if ch:
        mx = max(ch["values"]) or 1
        lw = max(_tw(l, 13) for l in ch["labels"]) + 16
        bw, rowh = 520, 34
        rows = []
        for i, (lab, v) in enumerate(zip(ch["labels"], ch["values"])):
            y = i * rowh
            w = max(2, bw * v / mx) if v > 0 else 2
            val = f"{v:,.0f}" if float(v).is_integer() else f"{v:,.2f}"
            rows.append(f'<text x="{lw - 8:.0f}" y="{y + 22}" text-anchor="end" font-size="13" fill="#374151">{E(lab)}</text>'
                        f'<rect x="{lw:.0f}" y="{y + 7}" width="{w:.1f}" height="20" rx="4" fill="{PALETTE[i % 8]}"/>'
                        f'<text x="{lw + w + 8:.1f}" y="{y + 22}" font-size="13" font-weight="700" fill="#111827">{val}{E(ch["unit"])}</text>')
        svg = (f'<svg width="100%" viewBox="0 0 {lw + bw + 110:.0f} {len(ch["values"]) * rowh + 6}" '
               f'font-family="Malgun Gothic, Noto Sans KR, sans-serif">{"".join(rows)}</svg>')
        parts.append(f'<div class="card"><h2>{E(ch["title"] or "비교")}{_cite(ch["sources"])}</h2>{svg}</div>')
    if data["sections"]:
        secs = "".join(f'<div class="sec" style="--c:{PALETTE[i % 8]}"><h3><span class="num">{i + 1}</span>{E(s["heading"])}'
                       f'{_cite(s["sources"])}</h3><ul>{"".join("<li>" + E(p) + "</li>" for p in s["points"] if p)}</ul></div>'
                       for i, s in enumerate(data["sections"]))
        parts.append(f'<div class="grid">{secs}</div>')
    if data["conclusion"]:
        parts.append(f'<div class="concl"><b>결론</b>&nbsp;&nbsp;{E(data["conclusion"])}</div>')
    parts.append(f'<div class="meta">인포그래픽 · {time.strftime("%Y-%m-%d %H:%M")} · 폴더 노트북으로 생성</div>')
    parts.append(_sources_html(labels, _collect_used(data)) + "</div>")
    path.write_text(_page(data["title"], "".join(parts), css), encoding="utf-8")


# ------------------------------------------------------------------ 보고서(DOCX)
def _cite_txt(srcs):
    return "".join(f"[{k}]" for k in srcs)


def render_report(data: dict, labels: list[str], path: Path):
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    doc = docx.Document()
    doc.core_properties.author = AUTHOR
    st = doc.styles["Normal"]
    st.font.name = "맑은 고딕"
    st.font.size = Pt(10.5)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "맑은 고딕")
    for name in ("Title", "Heading 1", "Heading 2"):
        s = doc.styles[name]
        s.font.name = "맑은 고딕"
        s.element.rPr.rFonts.set(qn("w:eastAsia"), "맑은 고딕")

    doc.add_heading(data["title"], 0)
    meta = doc.add_paragraph(f"작성일 {time.strftime('%Y-%m-%d')} · 폴더 노트북으로 생성 (근거: 선택된 폴더 문서)")
    meta.runs[0].font.color.rgb = RGBColor(0x6B, 0x72, 0x80)
    meta.runs[0].font.size = Pt(9)

    def cite_run(p, srcs):
        if srcs:
            r = p.add_run(" " + _cite_txt(srcs))
            r.font.size = Pt(8)
            r.font.color.rgb = RGBColor(0x25, 0x63, 0xEB)

    if data["summary"]:
        doc.add_heading("요약", 1)
        t = doc.add_table(rows=1, cols=1)
        t.style = "Table Grid"
        cell = t.cell(0, 0)
        cell.text = data["summary"]
        shade = cell._tc.get_or_add_tcPr()
        from docx.oxml import OxmlElement
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:fill"), "EEF4FF")
        shade.append(shd)
    for s in data["sections"]:
        doc.add_heading(s["heading"] or "내용", 1)
        for i, para in enumerate(s["paragraphs"]):
            p = doc.add_paragraph(para)
            if i == len(s["paragraphs"]) - 1 and not s["bullets"]:
                cite_run(p, s["sources"])
        for i, b in enumerate(s["bullets"]):
            p = doc.add_paragraph(b, style="List Bullet")
            if i == len(s["bullets"]) - 1:
                cite_run(p, s["sources"])
        if not s["paragraphs"] and not s["bullets"]:
            cite_run(doc.add_paragraph(""), s["sources"])
    tb = data["table"]
    if tb:
        doc.add_heading(tb["title"] or "정리 표", 1)
        t = doc.add_table(rows=1, cols=len(tb["columns"]))
        t.style = "Light Grid Accent 1"
        for i, c in enumerate(tb["columns"]):
            t.rows[0].cells[i].text = c
        for row in tb["rows"]:
            cells = t.add_row().cells
            for i, v in enumerate(row):
                cells[i].text = v
        if tb["sources"]:
            cite_run(doc.add_paragraph("출처:"), tb["sources"])
    if data["conclusion"]:
        doc.add_heading("결론 및 제언", 1)
        doc.add_paragraph(data["conclusion"])
    doc.add_heading("출처", 1)
    used = _collect_used(data)
    for i, l in enumerate(labels, 1):
        p = doc.add_paragraph(f"[{i}] {l}")
        p.runs[0].font.size = Pt(9)
        if i not in used:
            p.runs[0].font.color.rgb = RGBColor(0x9C, 0xA3, 0xAF)
    for p in doc.paragraphs[:1]:
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    doc.save(str(path))


# ------------------------------------------------------------------ 슬라이드(PPTX)
SLIDE_COLORS = ["4F46E5", "0EA5E9", "10B981", "F59E0B", "EF4444", "8B5CF6", "EC4899", "14B8A6"]


def render_slides(data: dict, labels: list[str], path: Path, images: dict[int, Path] | None = None):
    """레이아웃별 시각 슬라이드(숫자 카드, 차트, 아이콘 카드, 타임라인, 비교, 이미지)를 만든다."""
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_LABEL_POSITION
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Emu, Inches, Pt

    images = images or {}
    C = lambda h: RGBColor.from_string(h)  # noqa: E731
    ACC, NAVY, INK, MUTED, LINE, LIGHT, SOFT = (C("4F46E5"), C("1E1B4B"), C("1F2937"), C("6B7280"),
                                                C("E5E7EB"), C("F6F7FE"), C("EEF0FF"))
    WHITE = C("FFFFFF")
    FONT, EMOJI = "맑은 고딕", "Segoe UI Emoji"
    prs = Presentation()
    prs.core_properties.author = AUTHOR
    prs.slide_width, prs.slide_height = Emu(12192000), Emu(6858000)  # 16:9 (13.333 x 7.5 in)
    blank = prs.slide_layouts[6]
    X0, CW, Y0, CH = 0.6, 12.13, 1.8, 4.95  # 본문 영역(inch)

    def shape(sl, kind, x, y, w, h, fill=None, line=None, radius=None):
        sh = sl.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
        if fill is None:
            sh.fill.background()
        else:
            sh.fill.solid()
            sh.fill.fore_color.rgb = fill
        if line is None:
            sh.line.fill.background()
        else:
            sh.line.color.rgb = line
            sh.line.width = Pt(1)
        if radius is not None and kind == MSO_SHAPE.ROUNDED_RECTANGLE:
            sh.adjustments[0] = radius
        sh.shadow.inherit = False
        return sh

    def text(sl, x, y, w, h, txt, size, color=INK, bold=False, align=PP_ALIGN.LEFT,
             anchor=MSO_ANCHOR.TOP, font=FONT, shp=None):
        box = shp or sl.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        tf = box.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = anchor
        tf.margin_left = tf.margin_right = Inches(0.04)
        tf.margin_top = tf.margin_bottom = Inches(0.02)
        lines = txt if isinstance(txt, list) else [txt]
        for k, line in enumerate(lines):
            p = tf.paragraphs[0] if k == 0 else tf.add_paragraph()
            p.alignment = align
            r = p.add_run()
            r.text = line
            r.font.size, r.font.bold, r.font.name = Pt(size), bold, font
            r.font.color.rgb = color
        return box

    def icon(sl, x, y, d, name, fill=SOFT):
        c = shape(sl, MSO_SHAPE.OVAL, x, y, d, d, fill)
        text(sl, 0, 0, 0, 0, ICONS.get(name, "•"), int(d * 26), ACC, align=PP_ALIGN.CENTER,
             anchor=MSO_ANCHOR.MIDDLE, font=EMOJI, shp=c)
        return c

    def badge(sl, x, y, d, label, fill=ACC):
        c = shape(sl, MSO_SHAPE.OVAL, x, y, d, d, fill)
        text(sl, 0, 0, 0, 0, str(label), int(d * 30), WHITE, True, PP_ALIGN.CENTER, MSO_ANCHOR.MIDDLE, shp=c)
        return c

    def fit(n_chars: int, big: int, small: int, limit: int) -> int:
        return big if n_chars <= limit else small

    def header(sl, sd, i, total, page=True):
        icon(sl, X0, 0.42, 0.78, sd.get("icon") or "document")
        text(sl, X0 + 0.98, 0.38, CW - 1.0, 0.86, sd["title"] or f"슬라이드 {i}", fit(len(sd["title"]), 28, 23, 30),
             NAVY, True, anchor=MSO_ANCHOR.MIDDLE)
        shape(sl, MSO_SHAPE.RECTANGLE, X0, 1.42, CW, 0.02, LINE)
        shape(sl, MSO_SHAPE.RECTANGLE, X0, 1.4, 1.1, 0.06, ACC)
        src = f"출처 {_cite_txt(sd['sources'])}" if sd["sources"] else ""
        text(sl, X0, 6.95, 9, 0.35, src, 10, MUTED)
        if page:
            text(sl, X0 + CW - 2, 6.95, 2, 0.35, f"{i} / {total}", 10, MUTED, align=PP_ALIGN.RIGHT)

    def bullet_rows(sl, items, x, y, w, h, start=1):
        items = [b for b in items if b] or [""]
        n = len(items)
        gap = 0.16
        rh = min(1.0, (h - gap * (n - 1)) / n)
        if n <= 2 and w > 8:  # 요점이 적으면 가운데쯤에 놓는다
            y += (h - (rh * n + gap * (n - 1))) / 3
        size = 18 if n <= 4 and max(len(b) for b in items) <= 60 else 15
        for k, b in enumerate(items):
            yy = y + k * (rh + gap)
            shape(sl, MSO_SHAPE.ROUNDED_RECTANGLE, x, yy, w, rh, LIGHT, radius=0.18)
            shape(sl, MSO_SHAPE.RECTANGLE, x, yy + 0.12, 0.06, rh - 0.24, C(SLIDE_COLORS[(k + start - 1) % 8]))
            badge(sl, x + 0.25, yy + (rh - 0.46) / 2, 0.46, k + start, C(SLIDE_COLORS[(k + start - 1) % 8]))
            text(sl, x + 0.9, yy, w - 1.05, rh, b, size, INK, anchor=MSO_ANCHOR.MIDDLE)

    def picture(sl, img_path, x, y, w, h):
        shape(sl, MSO_SHAPE.ROUNDED_RECTANGLE, x, y, w, h, LIGHT, LINE, radius=0.04)
        try:
            from PIL import Image
            with Image.open(img_path) as im:
                iw, ih = im.size
            pad = 0.15
            bw, bh = w - 2 * pad, h - 2 * pad
            scale = min(bw / iw, bh / ih)
            pw, ph = iw * scale, ih * scale
            sl.shapes.add_picture(str(img_path), Inches(x + pad + (bw - pw) / 2), Inches(y + pad + (bh - ph) / 2),
                                  Inches(pw), Inches(ph))
            return True
        except Exception:  # noqa: BLE001 — 그림을 못 넣어도 슬라이드는 만든다
            text(sl, x, y, w, h, "이미지를 넣지 못했습니다", 14, MUTED, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
            return False

    # ---- 표지
    sl = prs.slides.add_slide(blank)
    shape(sl, MSO_SHAPE.RECTANGLE, 0, 0, 13.333, 7.5, NAVY)
    shape(sl, MSO_SHAPE.OVAL, 8.6, -2.2, 6.6, 6.6, C("2E2A7A"))
    shape(sl, MSO_SHAPE.OVAL, 10.4, 3.7, 4.6, 4.6, C("3730A3"))
    shape(sl, MSO_SHAPE.OVAL, 9.2, 4.9, 1.1, 1.1, ACC)
    text(sl, 10.05, 1.3, 1.6, 1.6, "✦", 66, C("FBBF24"), align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, font=EMOJI)
    text(sl, 0.8, 1.6, 8.6, 2.5, data["title"], fit(len(data["title"]), 40, 32, 22), WHITE, True,
         anchor=MSO_ANCHOR.BOTTOM)
    shape(sl, MSO_SHAPE.RECTANGLE, 0.8, 4.3, 1.3, 0.08, C("FBBF24"))
    if data["subtitle"]:
        text(sl, 0.8, 4.55, 8.6, 1.0, data["subtitle"], 20, C("C7D2FE"))
    text(sl, 0.8, 6.55, 8.6, 0.4, f"{time.strftime('%Y-%m-%d')} · 폴더 노트북 · 제작: {AUTHOR}", 12, C("A5B4FC"))

    slides = data["slides"]
    total = len(slides)
    # ---- 목차 (4장 이상일 때)
    if total >= 4:
        sl = prs.slides.add_slide(blank)
        header(sl, {"title": "목차", "icon": "document", "sources": []}, 0, total, page=False)
        per_col = (total + 1) // 2
        for k, sd in enumerate(slides):
            col, row = divmod(k, per_col)
            x, y = X0 + col * 6.2, Y0 + 0.1 + row * min(0.95, CH / per_col)
            badge(sl, x, y + 0.05, 0.5, k + 1, C(SLIDE_COLORS[k % 8]))
            text(sl, x + 0.7, y, 5.3, 0.6, sd["title"] or f"슬라이드 {k + 1}", 18, INK, anchor=MSO_ANCHOR.MIDDLE)

    for i, sd in enumerate(slides, 1):
        sl = prs.slides.add_slide(blank)
        header(sl, sd, i, total)
        lay = sd["layout"]
        img = images.get(sd.get("image")) if lay == "image" else None
        if lay == "bullets":  # 근거 중 이미지가 있으면 오른쪽에 함께 보여 준다
            img = next((images[k] for k in sd["sources"] if k in images), None)
        if lay == "image" and not img:
            lay = "bullets"

        if lay == "stats":
            st = sd["stats"]
            k = len(st)
            gap = 0.3
            cw = (CW - gap * (k - 1)) / k
            ch = 2.7 if sd["bullets"] else 3.6
            for j, a in enumerate(st):
                x = X0 + j * (cw + gap)
                col = C(SLIDE_COLORS[j % 8])
                shape(sl, MSO_SHAPE.ROUNDED_RECTANGLE, x, Y0, cw, ch, WHITE, LINE, radius=0.08)
                shape(sl, MSO_SHAPE.RECTANGLE, x + 0.25, Y0, cw - 0.5, 0.08, col)
                text(sl, x + 0.2, Y0 + 0.35, cw - 0.4, ch * 0.5, a["value"],
                     fit(len(a["value"]), 40 if k <= 3 else 32, 26, 7), col, True, PP_ALIGN.CENTER, MSO_ANCHOR.MIDDLE)
                text(sl, x + 0.2, Y0 + 0.35 + ch * 0.5, cw - 0.4, ch * 0.4, a["label"], 16, MUTED,
                     align=PP_ALIGN.CENTER)
            if sd["bullets"]:
                bullet_rows(sl, sd["bullets"][:2], X0, Y0 + ch + 0.35, CW, CH - ch - 0.35)
        elif lay == "chart":
            c = sd["chart"]
            cd = CategoryChartData()
            cd.categories = c["labels"]
            cd.add_series(c["unit"] or "값", c["values"])
            typ = {"bar": XL_CHART_TYPE.COLUMN_CLUSTERED, "line": XL_CHART_TYPE.LINE_MARKERS,
                   "pie": XL_CHART_TYPE.DOUGHNUT}[c["type"]]
            side = bool(sd["bullets"])
            cw = 7.7 if side else CW
            shape(sl, MSO_SHAPE.ROUNDED_RECTANGLE, X0, Y0, cw, CH, WHITE, LINE, radius=0.04)
            gf = sl.shapes.add_chart(typ, Inches(X0 + 0.2), Inches(Y0 + 0.15), Inches(cw - 0.4), Inches(CH - 0.3), cd)
            ch = gf.chart
            ch.has_title = False
            ch.font.name, ch.font.size, ch.font.color.rgb = FONT, Pt(13), INK
            plot = ch.plots[0]
            plot.has_data_labels = True
            dl = plot.data_labels
            dl.font.size, dl.font.bold = Pt(13), True
            dl.show_value = True
            dl.number_format = '#,##0.##"' + c["unit"].replace('"', "") + '"'
            dl.number_format_is_linked = False
            ser = plot.series[0]
            if c["type"] == "pie":
                ch.has_legend = True
                ch.legend.position = XL_LEGEND_POSITION.RIGHT
                ch.legend.include_in_layout = False
                for j in range(len(c["values"])):
                    pt = ser.points[j]
                    pt.format.fill.solid()
                    pt.format.fill.fore_color.rgb = C(SLIDE_COLORS[j % 8])
            else:
                ch.has_legend = False
                if c["type"] == "bar":
                    plot.gap_width = 70
                    dl.position = XL_LABEL_POSITION.OUTSIDE_END
                    for j in range(len(c["values"])):
                        pt = ser.points[j]
                        pt.format.fill.solid()
                        pt.format.fill.fore_color.rgb = C(SLIDE_COLORS[j % 8])
                else:
                    ser.format.line.color.rgb = ACC
                    ser.format.line.width = Pt(3)
                    dl.position = XL_LABEL_POSITION.ABOVE
                va = ch.value_axis
                va.has_major_gridlines = True
                va.major_gridlines.format.line.color.rgb = LINE
                va.format.line.fill.background()
                va.tick_labels.font.size = Pt(11)
                va.tick_labels.font.color.rgb = MUTED
                ch.category_axis.tick_labels.font.size = Pt(13)
                ch.category_axis.format.line.color.rgb = LINE
            if side:
                bullet_rows(sl, sd["bullets"][:3], X0 + cw + 0.3, Y0, CW - cw - 0.3, CH)
        elif lay == "cards":
            cards = sd["cards"]
            k = len(cards)
            gap = 0.3
            cw = (CW - gap * (k - 1)) / k
            for j, a in enumerate(cards):
                x = X0 + j * (cw + gap)
                col = C(SLIDE_COLORS[j % 8])
                shape(sl, MSO_SHAPE.ROUNDED_RECTANGLE, x, Y0, cw, CH, WHITE, LINE, radius=0.06)
                shape(sl, MSO_SHAPE.RECTANGLE, x + 0.3, Y0, cw - 0.6, 0.08, col)
                icon(sl, x + 0.35, Y0 + 0.4, 1.0, a["icon"] or sd.get("icon") or "star")
                text(sl, x + 0.35, Y0 + 1.6, cw - 0.6, 0.8, a["title"], fit(len(a["title"]), 20, 17, 12), INK, True)
                text(sl, x + 0.35, Y0 + 2.4, cw - 0.6, CH - 2.6, a["text"], 15 if k <= 3 else 14, MUTED)
        elif lay == "timeline":
            steps = sd["steps"]
            k = len(steps)
            ly = Y0 + 2.0
            shape(sl, MSO_SHAPE.RECTANGLE, X0 + 0.4, ly - 0.03, CW - 0.8, 0.06, C("D1D5DB"))
            span = (CW - 0.8)
            sw = min(2.7, span / k + 0.2)
            for j, a in enumerate(steps):
                cx = X0 + 0.4 + (span * j / (k - 1) if k > 1 else span / 2)
                col = C(SLIDE_COLORS[j % 8])
                left = min(max(cx - sw / 2, X0), X0 + CW - sw)
                if j % 2 == 0:
                    text(sl, left, ly - 1.55, sw, 1.2, a["label"], 17, col, True, PP_ALIGN.CENTER, MSO_ANCHOR.BOTTOM)
                    text(sl, left, ly + 0.5, sw, 1.6, a["text"], 15, INK, align=PP_ALIGN.CENTER)
                else:
                    text(sl, left, ly + 0.5, sw, 0.6, a["label"], 17, col, True, PP_ALIGN.CENTER)
                    text(sl, left, ly + 1.05, sw, 1.4, a["text"], 15, INK, align=PP_ALIGN.CENTER)
                badge(sl, cx - 0.3, ly - 0.3, 0.6, j + 1, col)
        elif lay == "compare":
            gap = 0.9
            cw = (CW - gap) / 2
            for j, side in enumerate((sd["left"], sd["right"])):
                x = X0 + j * (cw + gap)
                col = C(SLIDE_COLORS[j * 4 % 8])
                shape(sl, MSO_SHAPE.ROUNDED_RECTANGLE, x, Y0, cw, CH, WHITE, LINE, radius=0.05)
                head = shape(sl, MSO_SHAPE.ROUNDED_RECTANGLE, x, Y0, cw, 0.85, col, radius=0.3)
                text(sl, 0, 0, 0, 0, side["heading"], 20, WHITE, True, PP_ALIGN.CENTER, MSO_ANCHOR.MIDDLE, shp=head)
                for r, pt in enumerate(side["points"]):
                    yy = Y0 + 1.15 + r * 0.92
                    text(sl, x + 0.3, yy, 0.5, 0.6, "✔", 18, col, True, font=EMOJI)
                    text(sl, x + 0.8, yy, cw - 1.05, 0.85, pt, 16, INK)
            vs = shape(sl, MSO_SHAPE.OVAL, X0 + cw + gap / 2 - 0.38, Y0 + CH / 2 - 0.38, 0.76, 0.76, NAVY)
            text(sl, 0, 0, 0, 0, "VS", 15, WHITE, True, PP_ALIGN.CENTER, MSO_ANCHOR.MIDDLE, shp=vs)
        elif lay == "image" or (lay == "bullets" and img):
            pw = 7.2 if sd["bullets"] and sd["bullets"] != [""] else CW
            picture(sl, img, X0, Y0, pw, CH)
            if pw < CW:
                bullet_rows(sl, sd["bullets"][:4], X0 + pw + 0.3, Y0, CW - pw - 0.3, CH)
        else:
            bullet_rows(sl, sd["bullets"], X0, Y0, CW, CH)

        notes = sd["notes"]
        if sd["sources"]:
            notes += "\n\n출처: " + " / ".join(f"[{k}] {labels[k - 1]}" for k in sd["sources"] if k <= len(labels))
        if notes.strip():
            sl.notes_slide.notes_text_frame.text = notes.strip()

    # ---- 출처
    used = sorted(_collect_used(data))
    sl = prs.slides.add_slide(blank)
    header(sl, {"title": "출처", "icon": "document", "sources": []}, total, total, page=False)
    rows = [f"[{k}] {labels[k - 1]}" for k in (used or range(1, len(labels) + 1)) if k <= len(labels)]
    text(sl, X0, Y0, CW, CH, rows or ["(출처 없음)"], 14 if len(rows) <= 12 else 11, INK)
    prs.save(str(path))


RENDERERS = {"mindmap": render_mindmap, "infographic": render_infographic, "report": render_report, "slides": render_slides}
