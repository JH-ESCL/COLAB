"""가이드북용: 대화에서 만든 슬라이드·Word·Excel 파일이 실제로 어떻게 생겼는지 한 장(g35e_doc_files.png)으로 만든다.
LibreOffice(soffice)와 pdftoppm이 있는 PC에서 실행: python tests/guide_doc_files.py docs/guide"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DECK = """# 시험평가팀 주간 업무 보고
2026년 12월 둘째 주

---
## 이번 주 요약
- 시험 장비 셋업 **완료** (진척률 100%)
- 1차 성능 시험 준비 90%
- 부품 입고 3일 지연 → 일정 조정 필요
> 노트: 한 줄씩 짧게 읽고 넘어가기

---
## 주요 성과
- 진동 시험대 교정 완료
  - 교정 성적서 발급 (12/9)
- 데이터 수집 자동화 스크립트 적용
  - 수작업 2시간 → 10분

---
## 일정 현황
| 항목 | 계획 | 실적 | 상태 |
|---|---|---|---|
| 장비 셋업 | 12/8 | 12/8 | 완료 |
| 부품 입고 | 12/9 | 12/12 | 지연 |
| 1차 시험 | 12/15 | - | 예정 |

---
## 이슈와 대응
- 부품 입고 지연 (공급사 사정)
  - 대체 공급사 견적 요청
- 시험실 예약 충돌 → 12/16 오전으로 변경

---
## 다음 주 계획
1. 1차 성능 시험 (12/15~16)
2. 시험 결과 분석 보고
3. 2차 시험 조건 확정
"""
REPORT = """# 시험평가팀 주간 업무 보고
2026년 12월 둘째 주 (12/8 ~ 12/12)

## 1. 요약
이번 주에는 **시험 장비 셋업을 끝내고** 1차 성능 시험을 준비했습니다. 부품 입고가 3일 늦어 일정을 일부 조정합니다.

## 2. 주요 성과
- 진동 시험대 교정 완료 (12/9, 교정 성적서 발급)
- 데이터 수집 자동화 스크립트 적용: 수작업 2시간 → 10분

## 3. 일정 현황
| 항목 | 계획 | 실적 | 상태 |
|---|---|---|---|
| 장비 셋업 | 12/8 | 12/8 | 완료 |
| 부품 입고 | 12/9 | 12/12 | 지연 |
| 1차 시험 | 12/15 | - | 예정 |

## 4. 이슈와 대응
> 부품 입고 지연: 대체 공급사 견적을 요청했습니다.

## 5. 다음 주 계획
1. 1차 성능 시험 (12/15~16)
2. 시험 결과 분석 보고
"""
SHEET = """# 시험평가팀 예산
## 분기별 집행
| 항목 | 3분기(원) | 4분기(원) | 합계 |
|---|---|---|---|
| 장비 | 1,200,000 | 900,000 | =SUM(B2:C2) |
| 인건비 | 3,000,000 | 3,100,000 | =SUM(B3:C3) |
| 교육 | 400,000 | 600,000 | =SUM(B4:C4) |
| 합계 | =SUM(B2:B4) | =SUM(C2:C4) | =SUM(D2:D4) |
> 차트: 막대
금액은 부가세 별도입니다.
"""


def render(out_dir: Path) -> Path:
    import docgen
    from PIL import Image, ImageDraw, ImageFont
    tmp = Path(tempfile.mkdtemp(prefix="addi_docimg_"))
    pages = {}
    for fmt, src in (("pptx", DECK), ("docx", REPORT), ("xlsx", SHEET)):
        f = tmp / f"sample.{fmt}"
        f.write_bytes(docgen.build(fmt, src)[0])
        subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(tmp / fmt), str(f)],
                       check=True, capture_output=True, timeout=180)
        subprocess.run(["pdftoppm", "-r", "80", "-png", str(tmp / fmt / "sample.pdf"), str(tmp / fmt / "p")], check=True)
        pages[fmt] = sorted((tmp / fmt).glob("p-*.png"))
    W = 900

    def fit(p, w):
        im = Image.open(p).convert("RGB")
        return im.resize((w, int(im.height * w / im.width)))
    tiles = [("슬라이드 (.pptx) — 표지", fit(pages["pptx"][0], W)), ("슬라이드 — 표", fit(pages["pptx"][3], W)),
             ("Word (.docx)", fit(pages["docx"][0], W)), ("Excel (.xlsx) — 수식·차트", fit(pages["xlsx"][0], W))]
    tiles[2] = (tiles[2][0], tiles[2][1].crop((0, 0, W, tiles[0][1].height)))
    tiles[3] = (tiles[3][0], tiles[3][1].crop((0, 0, W, min(tiles[3][1].height, tiles[0][1].height))))
    pad, cap = 30, 44
    rh = max(t[1].height for t in tiles)
    canvas = Image.new("RGB", (2 * W + 3 * pad, 2 * (rh + cap) + 3 * pad), (243, 244, 246))
    d = ImageDraw.Draw(canvas)
    font = None
    for cand in ("C:/Windows/Fonts/malgunbd.ttf", "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf"):
        try:
            font = ImageFont.truetype(cand, 26)
            break
        except OSError:
            continue
    for i, (label, im) in enumerate(tiles):
        x, y = pad + (i % 2) * (W + pad), pad + (i // 2) * (rh + cap + pad)
        d.text((x, y), label, fill=(31, 41, 55), font=font or ImageFont.load_default())
        canvas.paste(im, (x, y + cap))
        d.rectangle((x - 1, y + cap - 1, x + im.width, y + cap + im.height), outline=(209, 213, 219), width=2)
    out = out_dir / "g35e_doc_files.png"
    canvas.save(out)
    return out


if __name__ == "__main__":
    print(render(Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()))
