"""사용 가이드북 PDF 만들기: 표지 + 1부 README(전체 기능) + 2부 문서 내보내기 + 3부 동영상 편집.
실행: python tests/guidebook_pdf.py 가이드북.pdf   (markdown, Playwright 필요. 글꼴: 맑은 고딕 또는 Noto Sans KR)"""
import os
import re
import sys
import tempfile
from pathlib import Path

import markdown
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from store import VERSION  # noqa: E402

PARTS = [("README.md", "1부 전체 기능 안내"),
         ("docs/문서_내보내기_가이드.md", "2부 대화로 문서 파일 만들기"),
         ("docs/동영상_편집_가이드.md", "3부 동영상 편집하고 MP4로 내보내기")]

CSS = """
@page { size: A4; margin: 18mm 16mm 18mm 16mm; }
body { font-family: "Malgun Gothic", "Noto Sans KR", sans-serif; font-size: 10.2pt; line-height: 1.6; color: #1f1e1c; }
h1 { font-size: 19pt; color: #2b50c8; border-bottom: 2px solid #2b50c8; padding-bottom: 5px; margin: 0 0 14px; }
h2 { font-size: 13.5pt; color: #2b50c8; margin: 20px 0 8px; break-after: avoid; }
h3 { font-size: 11.5pt; margin: 14px 0 6px; break-after: avoid; }
p { margin: 5px 0; }
ul, ol { margin: 4px 0 8px; padding-left: 22px; } li { margin: 2px 0; }
code { font-family: Consolas, "D2Coding", monospace; background: #f1f0ec; padding: 0 3px; border-radius: 3px; font-size: 9pt; }
pre { background: #f6f5f2; border: 1px solid #e3e1dc; border-radius: 6px; padding: 8px 10px; font-size: 8.4pt; white-space: pre-wrap; word-break: break-all; }
pre code { background: none; padding: 0; }
table { border-collapse: collapse; width: 100%; margin: 8px 0 12px; font-size: 9.4pt; break-inside: avoid; }
th, td { border: 1px solid #d9d7d1; padding: 5px 8px; text-align: left; vertical-align: top; }
th { background: #f1f0ec; }
img { display: block; max-width: 100%; max-height: 120mm; margin: 8px auto 10px; border: 1px solid #e3e1dc; border-radius: 4px; break-inside: avoid; }
a { color: #2b50c8; }
.part { break-before: page; }
.cover { height: 250mm; display: flex; flex-direction: column; justify-content: center; padding-left: 6mm; }
.cover h1 { border: 0; font-size: 34pt; color: #2b50c8; margin: 0 0 18px; }
.cover .v { font-size: 13pt; color: #444; margin-bottom: 40px; }
.cover .toc { font-size: 10.5pt; color: #555; line-height: 1.9; }
"""


SMALL = Path(tempfile.mkdtemp(prefix="addi_book_img_"))


def small_image(src: Path) -> Path:
    """PDF 용량을 줄이려고 화면 캡처를 1600px JPEG로 바꿔 넣는다."""
    from PIL import Image
    out = SMALL / (src.stem + ".jpg")
    if not out.exists():
        im = Image.open(src).convert("RGB")
        if im.width > 1600:
            im = im.resize((1600, round(im.height * 1600 / im.width)), Image.LANCZOS)
        im.save(out, quality=82, optimize=True)
    return out


def part_html(rel: str) -> str:
    path = ROOT / rel
    text = path.read_text(encoding="utf-8")
    html = markdown.markdown(text, extensions=["tables", "fenced_code", "sane_lists"])
    base = path.parent

    def fix(m):           # 그림은 절대 경로로, 다른 문서 링크는 글자만
        src = m.group(1)
        if not re.match(r"^[a-z]+:", src):
            p = (base / src).resolve()
            src = (small_image(p) if p.suffix.lower() == ".png" and p.is_file() else p).as_uri()
        return f'src="{src}"'
    html = re.sub(r'src="([^"]+)"', fix, html)
    html = re.sub(r'<a href="(?!https?:)[^"]*">(.*?)</a>', r"\1", html)
    return html


def build(out: Path):
    toc = "<br>".join(t for _, t in PARTS)
    body = (f'<div class="cover"><h1>ADDi+ 사용 가이드북</h1><div class="v">v{VERSION} · 사내 LLM 통합 도우미</div>'
            f'<div class="toc">{toc}</div></div>')
    for rel, _ in PARTS:
        body += f'<section class="part">{part_html(rel)}</section>'
    html = f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>ADDi+ 사용 가이드북 v{VERSION}</title><style>{CSS}</style></head><body>{body}</body></html>'
    tmp = Path(tempfile.mkdtemp(prefix="addi_book_")) / "guide.html"
    tmp.write_text(html, encoding="utf-8")
    exe = os.environ.get("PW_CHROMIUM")
    with sync_playwright() as p:
        b = p.chromium.launch(**({"executable_path": exe} if exe else {}))
        pg = b.new_page()
        pg.goto(tmp.as_uri(), wait_until="networkidle")
        pg.pdf(path=str(out), format="A4", print_background=True, display_header_footer=True,
               header_template="<span></span>",
               footer_template='<div style="width:100%;text-align:center;font-size:8px;color:#888"><span class="pageNumber"></span></div>',
               margin={"top": "16mm", "bottom": "16mm", "left": "14mm", "right": "14mm"})
        b.close()
    print("PDF:", out)


if __name__ == "__main__":
    build(Path(sys.argv[1] if len(sys.argv) > 1 else "ADDi+_사용_가이드북.pdf").resolve())
