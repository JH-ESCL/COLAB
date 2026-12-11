"""대화에서 '문서로 만들어줘' → 회사 모델이 쓴 마크다운을 슬라이드(.pptx)나 Word 문서(.docx)로 바꾼다.

모델에게 JSON 대신 마크다운을 쓰게 하는 것은 사내 모델도 형식을 잘 지키기 때문이다.
python-pptx·python-docx만 쓰므로 exe(PyInstaller)에 그대로 들어간다(빌드에 --collect-data pptx/docx).
"""
from __future__ import annotations

import io
import re
import time
from dataclasses import dataclass, field

FONT = "맑은 고딕"
MONO = "Consolas"
ACCENT = (0x2B, 0x59, 0xC3)      # 진한 파랑
ACCENT_SOFT = (0xE8, 0xEE, 0xFA)
INK = (0x1F, 0x29, 0x37)
MUTED = (0x6B, 0x72, 0x80)

PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
LABEL = {"pptx": "슬라이드(PowerPoint)", "docx": "Word 문서", "xlsx": "Excel 통합 문서", "pdf": "PDF 문서",
         "md": "Markdown 문서", "csv": "CSV 표"}
MIME = {"pptx": PPTX_MIME, "docx": DOCX_MIME, "xlsx": XLSX_MIME, "pdf": "application/pdf",
        "md": "text/markdown", "csv": "text/csv"}
ICON = {"pptx": "📊", "docx": "📄", "xlsx": "📗", "pdf": "📕", "md": "📝", "csv": "🧾"}
UNIT = {"pptx": "슬라이드 {n}장", "xlsx": "시트 {n}개"}

PPTX_PROMPT = """당신은 사내 발표 자료를 만드는 전문가입니다. 대화 내용과 사용자 요청을 바탕으로 슬라이드 원고를 마크다운으로 씁니다.
ADDi+가 이 원고를 PowerPoint(.pptx) 파일로 바꿉니다. 아래 형식만 지키세요.

형식:
# 발표 제목
부제 한 줄 (선택)

---
## 슬라이드 제목
- 핵심 요점 (한 줄에 하나, 짧게)
  - 하위 요점 (공백 두 칸 들여쓰기)
> 발표자 메모 (선택, 슬라이드에는 안 보임)

---
## 표가 필요한 슬라이드
| 항목 | 내용 |
|---|---|
| A | B |

규칙:
- 슬라이드는 '---' 줄로 나눕니다. 첫 슬라이드는 '# 제목'(표지)입니다.
- 내용 슬라이드 하나에 요점 3~6개, 한 요점은 40자 이내. 문단 대신 요점으로 씁니다.
- 본문 없이 '## 제목'만 있는 슬라이드는 장(섹션) 구분 슬라이드가 됩니다.
- 특별히 정하지 않았으면 표지 포함 6~12장. 마지막에 '요약' 또는 '다음 단계' 슬라이드를 둡니다.
- 사용자가 준 자료·대화 내용에 있는 사실만 쓰고, 모르는 숫자는 지어내지 마세요.
- 사용자의 언어(대개 한국어)로 씁니다. 원고만 출력하고 앞뒤 설명은 쓰지 마세요. /no_think"""

DOCX_PROMPT = """당신은 사내 문서를 작성하는 전문가입니다. 대화 내용과 사용자 요청을 바탕으로 문서 원고를 마크다운으로 씁니다.
ADDi+가 이 원고를 Word(.docx) 파일로 바꿉니다. 아래 형식만 지키세요.

형식:
# 문서 제목
부제나 작성 목적 한 줄 (선택)

## 1. 큰 제목
본문 문단.
### 1.1 작은 제목
- 글머리 목록
  - 하위 목록 (공백 두 칸 들여쓰기)
1. 번호 목록
| 항목 | 내용 |
|---|---|
| A | B |
> 참고·주의 문구

규칙:
- 첫 줄은 '# 문서 제목'. 그 아래는 ##, ### 제목으로 구조를 잡습니다.
- 보고서·기획서·회의록 등 요청한 문서 종류에 맞는 구성을 갖춥니다(예: 개요 → 본문 → 결론/향후 계획).
- **굵게**, *기울임*, `코드`를 쓸 수 있습니다. 코드는 ``` 블록으로 씁니다.
- 사용자가 준 자료·대화 내용에 있는 사실만 쓰고, 모르는 숫자는 지어내지 마세요.
- 사용자의 언어(대개 한국어)로 씁니다. 원고만 출력하고 앞뒤 설명은 쓰지 마세요. /no_think"""

XLSX_PROMPT = """당신은 사내 업무용 엑셀 표를 만드는 전문가입니다. 대화 내용과 사용자 요청을 바탕으로 표 원고를 마크다운으로 씁니다.
ADDi+가 이 원고를 Excel(.xlsx) 파일로 바꿉니다. 아래 형식만 지키세요.

형식:
# 통합 문서 제목
## 시트 이름
| 항목 | 1월 | 2월 | 합계 |
|---|---|---|---|
| 장비 | 1,200,000 | 900,000 | =SUM(B2:C2) |
| 인건비 | 3,000,000 | 3,000,000 | =SUM(B3:C3) |
| 합계 | =SUM(B2:B3) | =SUM(C2:C3) | =SUM(D2:D3) |
> 차트: 막대
설명이나 주의 사항 문장 (선택, 표 아래에 들어감)

규칙:
- '## 시트 이름'마다 시트 하나(이름 31자 이내). 시트마다 표를 하나 둡니다.
- 표의 머리글은 엑셀 1행, 첫 데이터는 2행입니다. 합계·평균 등은 =SUM(B2:B5) 같은 엑셀 수식으로 쓸 수 있습니다.
- 숫자 칸에는 숫자만 씁니다(1,200,000 / 12.5% 가능, 단위는 머리글에: '금액(원)').
- 차트가 도움이 되면 표 바로 아래에 '> 차트: 막대' (또는 선, 원) 한 줄을 씁니다. 첫 열이 항목, 숫자 열이 값이 됩니다.
- 사용자가 준 자료·대화 내용에 있는 사실만 쓰고, 모르는 숫자는 지어내지 말고 빈칸으로 둡니다.
- 사용자의 언어(대개 한국어)로 씁니다. 원고만 출력하고 앞뒤 설명은 쓰지 마세요. /no_think"""

EDIT_NOTE = "\n\n지금 문서의 원고입니다. 사용자의 요청대로 고친 뒤, 고친 원고 전체를 같은 형식으로 출력하세요.\n```markdown\n{src}\n```"


def clean_source(text: str) -> str:
    """모델 답에서 원고만 남긴다(``` 감싸기·앞뒤 설명 제거)."""
    t = (text or "").strip()
    m = re.search(r"```(?:markdown|md)?\s*\n(.*?)(?:\n```|$)", t, re.S)
    if m and m.group(1).count("\n") >= 2 and ("#" in m.group(1) or "- " in m.group(1)):
        t = m.group(1).strip()
    i = t.find("# ")
    if 0 < i < 300 and "\n" in t[:i]:
        t = t[t.rfind("\n", 0, i) + 1:]
    return t.strip()


# ================================================================ 마크다운 읽기
@dataclass
class Block:
    kind: str                   # heading, para, bullet, number, table, code, quote, rule
    text: str = ""
    level: int = 0
    rows: list = field(default_factory=list)


_TABLE_SEP = re.compile(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _cells(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def parse(md: str) -> list[Block]:
    out: list[Block] = []
    lines = (md or "").replace("\r\n", "\n").replace("\t", "    ").split("\n")
    i = 0
    para: list[str] = []

    def flush():
        if para:
            out.append(Block("para", " ".join(x.strip() for x in para)))
            para.clear()
    while i < len(lines):
        ln = lines[i]
        s = ln.strip()
        if s.startswith("```"):
            flush()
            code = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            out.append(Block("code", "\n".join(code)))
            i += 1
            continue
        if not s:
            flush()
            i += 1
            continue
        if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", s):
            flush()
            out.append(Block("rule"))
            i += 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", s)
        if m:
            flush()
            out.append(Block("heading", m.group(2).strip().rstrip("#").strip(), len(m.group(1))))
            i += 1
            continue
        if "|" in s and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1].strip()):
            flush()
            rows = [_cells(s)]
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(_cells(lines[i]))
                i += 1
            n = max(len(r) for r in rows)
            out.append(Block("table", rows=[r + [""] * (n - len(r)) for r in rows]))
            continue
        m = re.match(r"^(\s*)([-*+•])\s+(.*)$", ln)
        if m:
            flush()
            out.append(Block("bullet", m.group(3).strip(), min(len(m.group(1)) // 2, 3)))
            i += 1
            continue
        m = re.match(r"^(\s*)(\d{1,3})[.)]\s+(.*)$", ln)
        if m:
            flush()
            out.append(Block("number", f"{m.group(2)}. {m.group(3).strip()}", min(len(m.group(1)) // 2, 3)))
            i += 1
            continue
        if s.startswith(">"):
            flush()
            q = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                q.append(lines[i].strip()[1:].strip())
                i += 1
            out.append(Block("quote", " ".join(x for x in q if x)))
            continue
        para.append(s)
        i += 1
    flush()
    return out


_INLINE = re.compile(r"(\*\*[^*\n]+?\*\*|__[^_\n]+?__|`[^`\n]+?`|\*[^*\s][^*\n]*?\*)")


def runs(text: str) -> list[tuple[str, dict]]:
    """'**굵게** 와 `코드`' → [(글, {bold, italic, code})]"""
    out = []
    for part in _INLINE.split(text or ""):
        if not part:
            continue
        if (part.startswith("**") and part.endswith("**") and len(part) > 4) or (part.startswith("__") and part.endswith("__") and len(part) > 4):
            out.append((part[2:-2], {"bold": True}))
        elif part.startswith("`") and part.endswith("`") and len(part) > 2:
            out.append((part[1:-1], {"code": True}))
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            out.append((part[1:-1], {"italic": True}))
        else:
            out.append((re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", part), {}))
    return out


def plain(text: str) -> str:
    return "".join(t for t, _ in runs(text))


def title_of(md: str) -> str:
    for b in parse(md):
        if b.kind == "heading":
            return plain(b.text)
    return ""


def safe_name(title: str, ext: str) -> str:
    t = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", title or "").strip(" .")
    t = re.sub(r"\s+", " ", t)[:40].strip() or f"문서_{time.strftime('%m%d_%H%M')}"
    return f"{t}.{ext}"


# ================================================================ 슬라이드
@dataclass
class Slide:
    title: str = ""
    sub: list = field(default_factory=list)   # 표지 부제
    body: list = field(default_factory=list)  # Block 목록
    notes: list = field(default_factory=list)
    cover: bool = False


def slides_from(md: str) -> list[Slide]:
    """'---'로 나눈 원고(없으면 #·## 제목마다 한 장)를 슬라이드 목록으로."""
    blocks = parse(md)
    groups: list[list[Block]] = [[]]
    if any(b.kind == "rule" for b in blocks):
        for b in blocks:
            if b.kind == "rule":
                groups.append([])
            else:
                groups[-1].append(b)
    else:
        for b in blocks:
            if b.kind == "heading" and b.level <= 2 and groups[-1]:
                groups.append([])
            groups[-1].append(b)
    slides: list[Slide] = []
    for g in groups:
        if not g:
            continue
        s = Slide()
        rest = g
        if g[0].kind == "heading":
            s.title, rest = plain(g[0].text), g[1:]
            s.cover = g[0].level == 1 and not slides
        for b in rest:
            if b.kind == "quote":
                s.notes.append(re.sub(r"^(노트|메모|발표자\s?메모|notes?)\s*[:：]\s*", "", plain(b.text), flags=re.I))
            elif b.kind == "heading":
                if not s.title:
                    s.title = plain(b.text)
                else:
                    s.body.append(Block("bullet", f"**{plain(b.text)}**", 0))
            elif s.cover and b.kind in ("para", "bullet"):
                s.sub.append(plain(b.text))
            else:
                s.body.append(b)
        if s.title or s.body:
            slides.append(s)
    return slides


def _rgb(c):
    from pptx.dml.color import RGBColor
    return RGBColor(*c)


def _font(run, size=None, bold=None, color=None, mono=False, italic=None):
    from pptx.oxml.ns import qn
    from pptx.util import Pt
    f = run.font
    f.name = MONO if mono else FONT
    rpr = run._r.get_or_add_rPr()
    for tag in ("a:ea", "a:cs"):
        el = rpr.find(qn(tag))
        if el is None:
            el = rpr.makeelement(qn(tag), {})
            rpr.append(el)
        el.set("typeface", MONO if mono else FONT)
    if size:
        f.size = Pt(size)
    if bold is not None:
        f.bold = bold
    if italic is not None:
        f.italic = italic
    if color:
        f.color.rgb = _rgb(color)


def _bullet(p, level: int, char: str | None, size: float):
    """글머리표와 내어쓰기(줄이 바뀌어도 글이 기호 뒤에 맞춰지게)."""
    from pptx.oxml.ns import qn
    from pptx.util import Pt
    ppr = p._p.get_or_add_pPr()
    for el in list(ppr):
        if el.tag in (qn("a:buNone"), qn("a:buChar"), qn("a:buAutoNum"), qn("a:buFont"), qn("a:buClr")):
            ppr.remove(el)
    ind = int(Pt(size * 1.1))
    if char:
        ppr.set("marL", str(int(Pt(6 + 22 * level)) + ind))
        ppr.set("indent", str(-ind))
        clr = ppr.makeelement(qn("a:buClr"), {})
        srgb = clr.makeelement(qn("a:srgbClr"), {"val": "%02X%02X%02X" % ACCENT})
        clr.append(srgb)
        ppr.append(clr)
        ppr.append(ppr.makeelement(qn("a:buFont"), {"typeface": "Arial"}))
        ppr.append(ppr.makeelement(qn("a:buChar"), {"char": char}))
    else:
        ppr.set("marL", str(int(Pt(6 + 22 * level))))
        ppr.set("indent", "0")
        ppr.append(ppr.makeelement(qn("a:buNone"), {}))


def _put_runs(p, text, size, color=INK, bold=False):
    for t, st in runs(text):
        r = p.add_run()
        r.text = t
        _font(r, size, bold=bold or st.get("bold", False), color=color, mono=st.get("code", False),
              italic=st.get("italic") or None)


def _body_lines(body: list[Block]) -> int:
    n = 0
    for b in body:
        if b.kind == "table":
            n += len(b.rows) + 1
        elif b.kind == "code":
            n += b.text.count("\n") + 1
        else:
            n += 1 + len(plain(b.text)) // 60
    return n


def _split_body(body: list[Block], limit: int = 10) -> list[list[Block]]:
    """요점이 너무 많으면 여러 장으로 나눈다(표는 한 장에 하나)."""
    pages, cur, n = [], [], 0
    for b in body:
        w = _body_lines([b])
        if cur and (n + w > limit or (b.kind == "table" and any(x.kind == "table" for x in cur))):
            pages.append(cur)
            cur, n = [], 0
        cur.append(b)
        n += w
    if cur:
        pages.append(cur)
    return pages or [[]]


def build_pptx(md: str) -> tuple[bytes, list[str]]:
    """마크다운 원고 → (.pptx 바이트, 슬라이드 제목 목록)."""
    _frozen_fix()
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Emu, Inches, Pt

    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    W, H = prs.slide_width, prs.slide_height
    blank = prs.slide_layouts[6]
    slides = slides_from(md)
    if not slides:
        slides = [Slide(title="빈 문서", cover=True)]
    titles: list[str] = []
    deck_title = next((s.title for s in slides if s.cover), slides[0].title)

    def rect(sl, x, y, w, h, color, shape=MSO_SHAPE.RECTANGLE):
        sh = sl.shapes.add_shape(shape, x, y, w, h)
        sh.fill.solid()
        sh.fill.fore_color.rgb = _rgb(color)
        sh.line.fill.background()
        sh.shadow.inherit = False
        return sh

    def textbox(sl, x, y, w, h, anchor=MSO_ANCHOR.TOP):
        tb = sl.shapes.add_textbox(x, y, w, h)
        tf = tb.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = anchor
        tf.margin_left = tf.margin_right = Inches(0.05)
        return tf

    def notes(sl, s: Slide):
        if s.notes:
            sl.notes_slide.notes_text_frame.text = "\n".join(s.notes)

    def footer(sl, num):
        tf = textbox(sl, Inches(0.6), H - Inches(0.5), Inches(9), Inches(0.35), MSO_ANCHOR.MIDDLE)
        r = tf.paragraphs[0].add_run()
        r.text = deck_title[:60]
        _font(r, 10, color=MUTED)
        tf = textbox(sl, W - Inches(1.6), H - Inches(0.5), Inches(1.0), Inches(0.35), MSO_ANCHOR.MIDDLE)
        tf.paragraphs[0].alignment = PP_ALIGN.RIGHT
        r = tf.paragraphs[0].add_run()
        r.text = str(num)
        _font(r, 10, color=MUTED)

    def table(sl, rows, x, y, w, max_h):
        nr, nc = len(rows), max(1, len(rows[0]))
        size = 14 if nr <= 6 else 12 if nr <= 10 else 10
        row_h = Pt(size * 2.3)
        shape = sl.shapes.add_table(nr, nc, x, y, w, Emu(min(int(row_h) * nr, int(max_h))))
        tbl = shape.table
        lens = [max(4, max(len(plain(r[c])) for r in rows)) for c in range(nc)]
        tot = sum(min(x_, 40) for x_ in lens)
        for c in range(nc):
            tbl.columns[c].width = Emu(int(w * min(lens[c], 40) / tot))
        for ri, r in enumerate(rows):
            for ci in range(nc):
                cell = tbl.cell(ri, ci)
                cell.fill.solid()
                cell.fill.fore_color.rgb = _rgb(ACCENT if ri == 0 else (ACCENT_SOFT if ri % 2 == 0 else (0xFF, 0xFF, 0xFF)))
                cell.margin_left = cell.margin_right = Inches(0.08)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                p = cell.text_frame.paragraphs[0]
                _put_runs(p, r[ci] if ci < len(r) else "", size, color=(0xFF, 0xFF, 0xFF) if ri == 0 else INK, bold=ri == 0)

    num = 0
    for s in slides:
        if s.cover:
            sl = prs.slides.add_slide(blank)
            num += 1
            rect(sl, 0, 0, W, H, ACCENT)
            rect(sl, Inches(0.8), Inches(2.35), Inches(1.2), Inches(0.08), (0xFF, 0xFF, 0xFF))
            tf = textbox(sl, Inches(0.8), Inches(2.6), W - Inches(1.6), Inches(2.0), MSO_ANCHOR.TOP)
            _put_runs(tf.paragraphs[0], s.title, 40 if len(s.title) < 28 else 32, color=(0xFF, 0xFF, 0xFF), bold=True)
            sub = [x for x in s.sub if x] + [plain(b.text) for b in s.body if b.kind in ("para", "bullet")]
            tf = textbox(sl, Inches(0.8), Inches(4.6), W - Inches(1.6), Inches(1.4))
            first = True
            for line in (sub[:3] or []) + [time.strftime("%Y. %m. %d.")]:
                p = tf.paragraphs[0] if first else tf.add_paragraph()
                first = False
                r = p.add_run()
                r.text = line
                _font(r, 18, color=(0xDD, 0xE6, 0xF7))
            notes(sl, s)
            titles.append(s.title)
            continue
        if not s.body:                      # 장(섹션) 구분 슬라이드
            sl = prs.slides.add_slide(blank)
            num += 1
            rect(sl, 0, 0, Inches(0.35), H, ACCENT)
            tf = textbox(sl, Inches(1.2), Inches(2.8), W - Inches(2.4), Inches(1.6), MSO_ANCHOR.MIDDLE)
            _put_runs(tf.paragraphs[0], s.title, 36, color=ACCENT, bold=True)
            notes(sl, s)
            titles.append(s.title)
            continue
        pages = _split_body(s.body)
        for pi, body in enumerate(pages):
            sl = prs.slides.add_slide(blank)
            num += 1
            title = s.title + (" (계속)" if pi else "")
            titles.append(title)
            rect(sl, 0, 0, W, Inches(0.12), ACCENT)
            tf = textbox(sl, Inches(0.6), Inches(0.35), W - Inches(1.2), Inches(0.95), MSO_ANCHOR.MIDDLE)
            _put_runs(tf.paragraphs[0], title, 28 if len(title) < 30 else 22, color=INK, bold=True)
            rect(sl, Inches(0.6), Inches(1.32), Inches(0.9), Inches(0.06), ACCENT)
            top, left, width = Inches(1.65), Inches(0.7), W - Inches(1.4)
            bottom = H - Inches(0.75)
            lines = _body_lines(body)
            has_table = any(b.kind == "table" for b in body)
            size = 24 if lines <= 5 else 20 if lines <= 8 else 17
            if has_table:
                size = min(size, 18)
            segs: list[list[Block]] = []
            for b in body:                  # 글 덩어리와 표를 원고 순서대로
                if b.kind == "table" or not segs or segs[-1][0].kind == "table":
                    segs.append([b])
                else:
                    segs[-1].append(b)
            y = top
            for seg in segs:
                room = int(bottom) - int(y)
                if room < int(Inches(0.4)):
                    break
                if seg[0].kind == "table":
                    table(sl, seg[0].rows, left, y, width, Emu(room))
                    y = Emu(int(y) + min(int(Pt((14 if len(seg[0].rows) <= 6 else 12 if len(seg[0].rows) <= 10 else 10) * 2.3)) * len(seg[0].rows), room) + int(Inches(0.25)))
                    continue
                h_text = Emu(min(int(Pt(size * 1.6)) * max(_body_lines(seg), 1) + int(Inches(0.1)), room))
                tf = textbox(sl, left, y, width, h_text)
                first = True
                for b in seg:
                    chunks = b.text.split("\n") if b.kind == "code" else [b.text]
                    for chunk in chunks:
                        p = tf.paragraphs[0] if first else tf.add_paragraph()
                        first = False
                        sz = size - 2 * min(b.level, 2) if b.kind in ("bullet", "number") else size
                        p.space_after = Pt(sz * 0.45)
                        if b.kind == "bullet":
                            _bullet(p, b.level, "•" if b.level == 0 else "–", sz)
                            _put_runs(p, b.text, sz, color=INK if b.level == 0 else (0x37, 0x41, 0x51))
                        elif b.kind == "number":
                            _bullet(p, b.level, None, sz)
                            _put_runs(p, b.text, sz)
                        elif b.kind == "code":
                            _bullet(p, 0, None, sz)
                            p.space_after = Pt(0)
                            r = p.add_run()
                            r.text = chunk or " "
                            _font(r, max(12, sz - 6), color=INK, mono=True)
                        else:
                            _bullet(p, 0, None, sz)
                            _put_runs(p, b.text, sz, color=(0x37, 0x41, 0x51))
                y = Emu(int(y) + int(h_text) + int(Inches(0.15)))
            footer(sl, num)
            notes(sl, s)
    buf = io.BytesIO()
    prs.core_properties.title = deck_title
    prs.core_properties.author = "ADDi+"
    prs.save(buf)
    return buf.getvalue(), titles


# ================================================================ Word
def _docx_font(style_or_run, size=None, mono=False):
    from docx.oxml.ns import qn
    from docx.shared import Pt
    f = style_or_run.font
    f.name = MONO if mono else FONT
    el = style_or_run.element
    rpr = el.get_or_add_rPr()
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        rf = rpr.makeelement(qn("w:rFonts"), {})
        rpr.insert(0, rf)
    for a in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rf.set(qn(a), MONO if mono else FONT)
    for a in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        rf.attrib.pop(qn(a), None)
    if size:
        f.size = Pt(size)


def _shade(el, hex_color):
    from docx.oxml.ns import qn
    pr = el.get_or_add_tcPr() if el.tag.endswith("}tc") else el.get_or_add_pPr()
    shd = pr.makeelement(qn("w:shd"), {qn("w:val"): "clear", qn("w:color"): "auto", qn("w:fill"): hex_color})
    pr.append(shd)


def _page_number(paragraph):
    from docx.oxml.ns import qn
    r = paragraph.add_run()
    for kind, text in (("begin", None), (None, "PAGE"), ("end", None)):
        if kind:
            el = r._r.makeelement(qn("w:fldChar"), {qn("w:fldCharType"): kind})
        else:
            el = r._r.makeelement(qn("w:instrText"), {qn("xml:space"): "preserve"})
            el.text = text
        r._r.append(el)
    return r


def _frozen_fix():
    """exe(PyInstaller)에서는 docx/parts 폴더가 없어 'docx/parts/../templates/…' 경로(머리글·바닥글 서식)를 못 찾는다."""
    import os
    import sys
    base = getattr(sys, "_MEIPASS", None)
    if base:
        for pkg in ("docx", "pptx"):
            for sub in ("parts", "oxml", "opc"):
                try:
                    os.makedirs(os.path.join(base, pkg, sub), exist_ok=True)
                except OSError:
                    pass


def build_docx(md: str) -> tuple[bytes, list[str]]:
    """마크다운 원고 → (.docx 바이트, 제목 목록)."""
    _frozen_fix()
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt, RGBColor

    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)        # A4
    sec.left_margin = sec.right_margin = Cm(2.5)
    sec.top_margin = sec.bottom_margin = Cm(2.2)
    st = doc.styles
    _docx_font(st["Normal"], 10.5)
    st["Normal"].paragraph_format.space_after = Pt(6)
    st["Normal"].paragraph_format.line_spacing = 1.3
    for name, size in (("Title", 22), ("Subtitle", 12), ("Heading 1", 16), ("Heading 2", 13.5), ("Heading 3", 12),
                       ("Heading 4", 11), ("List Bullet", None), ("List Bullet 2", None), ("List Bullet 3", None),
                       ("Quote", None), ("Intense Quote", None)):
        try:
            _docx_font(st[name], size)
        except KeyError:
            continue
        if name.startswith("Heading") or name == "Title":
            st[name].font.color.rgb = RGBColor(*(ACCENT if name != "Title" else INK))
            st[name].font.bold = True
    st["Heading 1"].paragraph_format.space_before = Pt(18)
    st["Heading 2"].paragraph_format.space_before = Pt(12)

    blocks = parse(md)
    heads: list[str] = []
    title = ""
    if blocks and blocks[0].kind == "heading":
        title = plain(blocks[0].text)
        blocks = blocks[1:]
    if title:
        doc.add_paragraph(title, style="Title")
        heads.append(title)
        if blocks and blocks[0].kind == "para" and len(blocks[0].text) < 120:
            p = doc.add_paragraph(style="Subtitle")
            r = p.add_run(plain(blocks[0].text))
            r.font.color.rgb = RGBColor(*MUTED)
            blocks = blocks[1:]
        p = doc.add_paragraph()
        r = p.add_run(time.strftime("%Y. %m. %d."))
        r.font.color.rgb = RGBColor(*MUTED)
        r.font.size = Pt(9.5)

    def put(p, text, size=None, color=None):
        for t, s in runs(text):
            r = p.add_run(t)
            if s.get("bold"):
                r.bold = True
            if s.get("italic"):
                r.italic = True
            if s.get("code"):
                _docx_font(r, 9.5, mono=True)
            if size:
                r.font.size = Pt(size)
            if color:
                r.font.color.rgb = RGBColor(*color)

    for b in blocks:
        if b.kind == "heading":
            lv = max(1, min(b.level - 1 if title else b.level, 4))
            doc.add_heading(plain(b.text), level=lv)
            heads.append(plain(b.text))
        elif b.kind == "para":
            put(doc.add_paragraph(), b.text)
        elif b.kind == "bullet":
            style = ["List Bullet", "List Bullet 2", "List Bullet 3"][min(b.level, 2)]
            p = doc.add_paragraph(style=style)
            p.paragraph_format.space_after = Pt(3)
            put(p, b.text)
        elif b.kind == "number":
            p = doc.add_paragraph()
            pf = p.paragraph_format
            pf.left_indent = Cm(0.75 + 0.75 * b.level)
            pf.first_line_indent = Cm(-0.6)
            pf.space_after = Pt(3)
            put(p, b.text)
        elif b.kind == "quote":
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.4)
            _shade(p._p, "%02X%02X%02X" % ACCENT_SOFT)
            put(p, b.text, color=(0x37, 0x41, 0x51))
        elif b.kind == "code":
            for line in b.text.split("\n") or [""]:
                p = doc.add_paragraph()
                p.paragraph_format.space_after = Pt(0)
                p.paragraph_format.line_spacing = 1.0
                p.paragraph_format.left_indent = Cm(0.3)
                _shade(p._p, "F3F4F6")
                r = p.add_run(line or " ")
                _docx_font(r, 9.5, mono=True)
            doc.add_paragraph().paragraph_format.space_after = Pt(0)
        elif b.kind == "table":
            nc = max(1, len(b.rows[0]))
            t = doc.add_table(rows=len(b.rows), cols=nc)
            t.style = "Table Grid"
            t.alignment = WD_TABLE_ALIGNMENT.CENTER
            for ri, row in enumerate(b.rows):
                for ci in range(nc):
                    cell = t.cell(ri, ci)
                    p = cell.paragraphs[0]
                    p.paragraph_format.space_after = Pt(0)
                    put(p, row[ci] if ci < len(row) else "", size=9.5,
                        color=(0xFF, 0xFF, 0xFF) if ri == 0 else None)
                    if ri == 0:
                        for r in p.runs:
                            r.bold = True
                        _shade(cell._tc, "%02X%02X%02X" % ACCENT)
                        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    elif ri % 2 == 0:
                        _shade(cell._tc, "%02X%02X%02X" % ACCENT_SOFT)
            doc.add_paragraph().paragraph_format.space_after = Pt(0)
        elif b.kind == "rule":
            continue
    fp = sec.footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _page_number(fp)
    doc.core_properties.title = title
    doc.core_properties.author = "ADDi+"
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue(), heads


# ================================================================ Excel
def _num(v: str):
    """'1,200,000' → (1200000, '#,##0'), '12.5%' → (0.125, '0.0%'). 숫자가 아니면 None."""
    t = (v or "").strip().replace(" ", "")
    m = re.fullmatch(r"([-+]?)[₩$]?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(%|원|개|명|건)?", t)
    if not m or (len(m.group(2)) > 1 and m.group(2).startswith("0") and not m.group(3)):
        return None             # '0101' 같은 번호·코드는 글자로 둔다
    n = float((m.group(1) or "") + m.group(2).replace(",", "") + (m.group(3) or ""))
    if m.group(4) == "%":
        return n / 100, ("0.0%" if m.group(3) else "0%")
    if m.group(3):
        return n, "#,##0.0#"
    n = int(n)
    return n, ("#,##0" if "," in m.group(2) or abs(n) >= 10000 else "0")


def _sheets(md: str) -> tuple[str, list[dict]]:
    title, sheets, cur = "", [], None
    for b in parse(md):
        if b.kind == "heading" and b.level == 1 and not title and not sheets:
            title = plain(b.text)
            continue
        if b.kind == "heading":
            cur = {"name": plain(b.text), "tables": [], "notes": [], "charts": []}
            sheets.append(cur)
            continue
        if cur is None:
            cur = {"name": title or "Sheet1", "tables": [], "notes": [], "charts": []}
            sheets.append(cur)
        if b.kind == "table":
            cur["tables"].append(b.rows)
        elif b.kind == "quote" and re.match(r"^(차트|chart|그래프)\s*[:：]", plain(b.text), re.I):
            cur["charts"].append((len(cur["tables"]) - 1, plain(b.text).split(":", 1)[-1].split("：", 1)[-1].strip()))
        elif b.kind in ("para", "bullet", "number", "quote"):
            cur["notes"].append(plain(b.text))
    return title, [x for x in sheets if x["tables"] or x["notes"]]


def tables_of(md: str) -> list[list[list[str]]]:
    return [b.rows for b in parse(md) if b.kind == "table"]


def build_xlsx(md: str) -> tuple[bytes, list[str]]:
    """마크다운 원고(## 시트마다 표) → (.xlsx 바이트, 시트 이름 목록). 수식(=SUM…)·숫자 형식·차트 지원."""
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, LineChart, PieChart, Reference
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    title, sheets = _sheets(md)
    if not sheets:
        sheets = [{"name": title or "Sheet1", "tables": [], "notes": ["내용이 없습니다."], "charts": []}]
    wb = Workbook()
    wb.remove(wb.active)
    hexa, soft = "%02X%02X%02X" % ACCENT, "%02X%02X%02X" % ACCENT_SOFT
    thin = Side(style="thin", color="D1D5DB")
    used: set[str] = set()
    names = []
    for sh in sheets:
        nm = re.sub(r"[\[\]:*?/\\]", " ", sh["name"]).strip()[:31] or "Sheet"
        base, i = nm, 2
        while nm.lower() in used:
            nm = f"{base[:28]} ({i})"
            i += 1
        used.add(nm.lower())
        names.append(nm)
        ws = wb.create_sheet(nm)
        row = 1
        widths: dict[int, int] = {}
        for ti, rows in enumerate(sh["tables"]):
            top = row
            for ri, r in enumerate(rows):
                for ci, v in enumerate(r, 1):
                    v = plain(v)
                    cell = ws.cell(row=row, column=ci)
                    if ri > 0 and v.startswith("="):
                        cell.value = v
                        cell.number_format = "#,##0.##"
                    elif ri > 0 and _num(v):
                        cell.value, cell.number_format = _num(v)
                    else:
                        cell.value = v
                    cell.border = Border(top=thin, bottom=thin, left=thin, right=thin)
                    cell.font = Font(name=FONT, size=10, bold=ri == 0, color="FFFFFF" if ri == 0 else None)
                    cell.alignment = Alignment(vertical="center", horizontal="center" if ri == 0 else None, wrap_text=ri == 0)
                    if ri == 0:
                        cell.fill = PatternFill("solid", fgColor=hexa)
                    elif ri % 2 == 0:
                        cell.fill = PatternFill("solid", fgColor=soft)
                    w = sum(2 if ord(c) > 0x2E80 else 1 for c in v)
                    widths[ci] = max(widths.get(ci, 0), min(w + 2, 60))
                row += 1
            if ti == 0:
                ws.freeze_panes = ws.cell(row=top + 1, column=1)
                if len(rows) > 2:
                    ws.auto_filter.ref = f"A{top}:{get_column_letter(len(rows[0]))}{row - 1}"
            for idx, kind in sh["charts"]:
                if idx != ti or len(rows) < 2:
                    continue
                k = kind.lower()
                ch = PieChart() if ("원" in k or "pie" in k) else LineChart() if ("선" in k or "line" in k) else BarChart()
                ch.title = sh["name"][:40]
                ch.height, ch.width = 8, 16
                data_cols = [ci for ci in range(2, len(rows[0]) + 1)
                             if any(isinstance(ws.cell(row=r_, column=ci).value, (int, float)) or
                                    str(ws.cell(row=r_, column=ci).value or "").startswith("=") for r_ in range(top + 1, row))]
                pct = [ci for ci in data_cols if "%" in str(ws.cell(row=top + 1, column=ci).number_format)]
                tot_col = [ci for ci in data_cols if re.search(r"(합계|총계|총액|^계$|total|sum)", plain(rows[0][ci - 1]), re.I)]
                keep = [ci for ci in data_cols if ci not in pct and ci not in tot_col]
                data_cols = keep or data_cols      # 비율·합계 열은 다른 값 열이 있으면 차트에서 뺀다
                last = row - 1
                if len(rows) > 3 and plain(rows[-1][0]).replace(" ", "") in ("합계", "총계", "계", "total", "Total"):
                    last -= 1           # 합계 행은 차트에서 뺀다
                if isinstance(ch, PieChart):
                    data_cols = data_cols[:1]
                for ci in data_cols:
                    ch.add_data(Reference(ws, min_col=ci, min_row=top, max_row=last), titles_from_data=True)
                ch.set_categories(Reference(ws, min_col=1, min_row=top + 1, max_row=last))
                if data_cols:
                    ws.add_chart(ch, f"{get_column_letter(len(rows[0]) + 2)}{top}")
            row += 1
        for n in sh["notes"]:
            c = ws.cell(row=row, column=1, value=n)
            c.font = Font(name=FONT, size=10, italic=True, color="%02X%02X%02X" % MUTED)
            row += 1
        for ci, w in widths.items():
            ws.column_dimensions[get_column_letter(ci)].width = max(8, w)
        ws.page_setup.orientation = "landscape"     # 인쇄: 표와 차트가 한 쪽 너비에 들어가게
        ws.page_setup.paperSize = ws.PAPERSIZE_A4
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    wb.properties.title = title
    wb.properties.creator = "ADDi+"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), names


def build_csv(md: str) -> tuple[bytes, list[str]]:
    """원고의 첫 표 → CSV(엑셀에서 한글이 안 깨지게 BOM). 표가 없으면 목록을 한 열로."""
    import csv
    tbls = tables_of(md)
    rows = [[plain(c) for c in r] for r in tbls[0]] if tbls else [[plain(b.text)] for b in parse(md) if b.kind in ("bullet", "number", "para")]
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\r\n").writerows(rows)
    heads = ([f"열: {', '.join(rows[0][:8])}{' …' if len(rows[0]) > 8 else ''}", f"데이터 {max(0, len(rows) - 1)}행"]
             if rows else ["빈 표"])
    return b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8"), heads


def build_md(md: str) -> tuple[bytes, list[str]]:
    return (md.strip() + "\n").encode("utf-8"), [plain(b.text) for b in parse(md) if b.kind == "heading"]


# ================================================================ PDF
FONT_FILES = [   # (보통, 굵게) — Windows 맑은 고딕이 기본, 없으면 다른 한글 글꼴
    (r"C:\Windows\Fonts\malgun.ttf", r"C:\Windows\Fonts\malgunbd.ttf"),
    ("/usr/share/fonts/truetype/nanum/NanumGothic.ttf", "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf"),
    ("/Library/Fonts/AppleGothic.ttf", ""), ("/System/Library/Fonts/Supplemental/AppleGothic.ttf", ""),
]


def _pdf_fonts() -> tuple[str, str]:
    import os
    extra = os.environ.get("ADDI_PDF_FONT", "")
    cands = ([(extra, os.environ.get("ADDI_PDF_FONT_BOLD", ""))] if extra else []) + FONT_FILES
    windir = os.environ.get("WINDIR")
    if windir:
        cands.insert(0, (os.path.join(windir, "Fonts", "malgun.ttf"), os.path.join(windir, "Fonts", "malgunbd.ttf")))
    for reg, bold in cands:
        if reg and os.path.isfile(reg):
            return reg, bold if bold and os.path.isfile(bold) else ""
    raise RuntimeError("PDF에 쓸 한글 글꼴(맑은 고딕)을 찾지 못했습니다. Word 문서로 만든 뒤 PDF로 저장해 보세요.")


def build_pdf(md: str) -> tuple[bytes, list[str]]:
    """마크다운 원고 → (A4 PDF 바이트, 제목 목록). 한글 글꼴(맑은 고딕)을 넣는다."""
    import logging
    from fpdf import FPDF
    from fpdf.fonts import FontFace
    logging.getLogger("fontTools.subset").setLevel(logging.ERROR)    # 'MERG NOT subset' 같은 글꼴 경고 숨김

    reg, bold = _pdf_fonts()

    class Doc(FPDF):
        def footer(self):
            self.set_y(-14)
            self.set_font("K", size=8.5)
            self.set_text_color(*MUTED)
            self.cell(0, 8, str(self.page_no()), align="C")

    pdf = Doc(format="A4")
    pdf.set_margins(20, 20, 20)
    pdf.set_auto_page_break(True, 20)
    pdf.add_font("K", "", reg)
    pdf.add_font("K", "B", bold or reg)
    pdf.add_page()
    W = pdf.epw

    def md_text(text: str) -> str:
        """굵게만 남기고(**), fpdf 마크다운 기호와 겹치는 글자는 풀어 쓴다."""
        out = []
        for t, st in runs(text):
            t = t.replace("--", "–").replace("__", "_")
            out.append(f"**{t}**" if st.get("bold") and t.strip() else t)
        return "".join(out)

    def para(text, size=10.5, color=INK, indent=0.0, lh=1.55, fill=None):
        pdf.set_font("K", size=size)
        pdf.set_text_color(*color)
        pdf.set_x(pdf.l_margin + indent)
        if fill:
            pdf.set_fill_color(*fill)
        pdf.multi_cell(W - indent, size * 0.3528 * lh, md_text(text), markdown=True, fill=bool(fill),
                       new_x="LMARGIN", new_y="NEXT")

    blocks = parse(md)
    heads: list[str] = []
    title = ""
    if blocks and blocks[0].kind == "heading":
        title = plain(blocks[0].text)
        blocks = blocks[1:]
        heads.append(title)
        pdf.set_font("K", "B", 22)
        pdf.set_text_color(*INK)
        pdf.multi_cell(W, 11, title, new_x="LMARGIN", new_y="NEXT")
        if blocks and blocks[0].kind == "para" and len(blocks[0].text) < 120:
            para(blocks[0].text, 12, MUTED)
            blocks = blocks[1:]
        para(time.strftime("%Y. %m. %d."), 9, MUTED)
        pdf.set_draw_color(*ACCENT)
        pdf.set_line_width(0.6)
        pdf.line(pdf.l_margin, pdf.get_y() + 2, pdf.l_margin + W, pdf.get_y() + 2)
        pdf.ln(6)
    for b in blocks:
        if b.kind == "heading":
            lv = max(1, min(b.level - 1 if title else b.level, 3))
            size = {1: 15, 2: 12.5, 3: 11}[lv]
            if pdf.get_y() > pdf.h - 45:
                pdf.add_page()
            pdf.ln(5 if lv == 1 else 3)
            pdf.set_font("K", "B", size)
            pdf.set_text_color(*(ACCENT if lv < 3 else INK))
            pdf.multi_cell(W, size * 0.3528 * 1.5, plain(b.text), new_x="LMARGIN", new_y="NEXT")
            pdf.ln(1)
            heads.append(plain(b.text))
        elif b.kind == "para":
            para(b.text)
            pdf.ln(1.5)
        elif b.kind in ("bullet", "number"):
            ind = 4 + 6 * b.level
            pdf.set_font("K", size=10.5)
            pdf.set_text_color(*ACCENT)
            pdf.set_x(pdf.l_margin + ind)
            mark = "•" if b.kind == "bullet" else ""
            if mark:
                pdf.cell(4.5, 5.8, mark if b.level == 0 else "–")
            para(b.text, indent=ind + (4.5 if mark else 0))
            pdf.ln(0.5)
        elif b.kind == "quote":
            pdf.ln(1)
            para(b.text, 10, (0x37, 0x41, 0x51), indent=2, fill=ACCENT_SOFT)
            pdf.ln(2)
        elif b.kind == "code":
            pdf.set_font("K", size=9)
            pdf.set_text_color(*INK)
            pdf.set_fill_color(0xF3, 0xF4, 0xF6)
            pdf.multi_cell(W, 4.6, b.text or " ", fill=True, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2)
        elif b.kind == "table":
            nc = max(1, len(b.rows[0]))
            lens = [max(4, max(len(plain(r[c])) for r in b.rows)) for c in range(nc)]
            tot = sum(min(x, 40) for x in lens)
            pdf.set_font("K", size=9)
            pdf.set_text_color(*INK)
            pdf.set_draw_color(0xD1, 0xD5, 0xDB)
            pdf.set_line_width(0.2)
            head = FontFace(emphasis="BOLD", color=(255, 255, 255), fill_color=ACCENT)
            with pdf.table(col_widths=tuple(min(x, 40) / tot for x in lens), headings_style=head, line_height=6,
                           cell_fill_color=ACCENT_SOFT, cell_fill_mode="ROWS", text_align="LEFT") as t:
                for r in b.rows:
                    row = t.row()
                    for c in range(nc):
                        row.cell(plain(r[c]) if c < len(r) else "")
            pdf.ln(3)
    pdf.set_title(title)
    pdf.set_author("ADDi+")
    return bytes(pdf.output()), heads


BUILDERS = {"pptx": build_pptx, "docx": build_docx, "xlsx": build_xlsx, "pdf": build_pdf, "md": build_md, "csv": build_csv}


def prompt_for(fmt: str) -> str:
    if fmt == "pptx":
        return PPTX_PROMPT
    if fmt in ("xlsx", "csv"):
        p = XLSX_PROMPT.replace("Excel(.xlsx)", "CSV" if fmt == "csv" else "Excel(.xlsx)")
        return p + ("\n- CSV는 표 하나만 들어갑니다. 수식·차트 없이 값으로 쓰세요." if fmt == "csv" else "")
    name = {"docx": "Word(.docx)", "pdf": "PDF", "md": "Markdown(.md)"}[fmt]
    return DOCX_PROMPT.replace("Word(.docx)", name)


def build(fmt: str, md: str) -> tuple[bytes, list[str]]:
    return BUILDERS[fmt](md)
