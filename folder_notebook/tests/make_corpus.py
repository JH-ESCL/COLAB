"""테스트용 샘플 폴더 생성: 일반 문서 + DRM 모방 파일 + 이미지/동영상."""
import os
import random
import zipfile
from pathlib import Path

FONT_CANDIDATES = ["/usr/share/fonts/truetype/nanum/NanumGothic.ttf", "C:/Windows/Fonts/malgun.ttf"]


def fake_drm_bytes(seed: int, n: int = 4096) -> bytes:
    """DRM으로 암호화된 파일처럼 해석 불가능한 바이트(특수 문자 헤더 + 무작위)."""
    rnd = random.Random(seed)
    return b"\x9b\xa7\x00\xfe<##DRM-CONTAINER##>\x01\x02" + bytes(rnd.randrange(256) for _ in range(n))


def make(folder: str | Path) -> Path:
    d = Path(folder)
    (d / "하위폴더").mkdir(parents=True, exist_ok=True)

    (d / "회의록.txt").write_text(
        "2026년 3분기 예산 회의록\n\n일시: 2026년 7월 2일\n참석: 김부장, 이과장, 박대리\n\n"
        "결정 사항: 3분기 총 예산은 1억 2천만 원으로 확정한다. 인건비 비중은 60%이다.\n"
        "다음 회의는 10월 1일에 4분기 예산을 논의한다.", encoding="utf-8")
    (d / "하위폴더" / "참고.md").write_text("# 출장 규정\n\n국내 출장 일비는 하루 5만 원이다.\n해외 출장은 사전 승인이 필요하다.", encoding="utf-8")

    import docx
    doc = docx.Document()
    doc.add_heading("신규 장비 구매 계획", 1)
    doc.add_paragraph("서버 3대를 2026년 11월까지 도입한다. 담당자는 최주임이다.")
    t = doc.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "품목", "금액"
    t.cell(1, 0).text, t.cell(1, 1).text = "GPU 서버", "4,500만 원"
    doc.save(d / "장비계획.docx")

    from pptx import Presentation
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "고객 만족도 조사 결과"
    s.placeholders[1].text = "전체 만족도 4.3점(5점 만점), 전년 대비 0.4점 상승"
    s.notes_slide.notes_text_frame.text = "응답자 수는 1,250명"
    prs.save(d / "발표자료.pptx")

    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "매출"
    ws.append(["분기", "매출(억원)"])
    for q, v in [("1분기", 12), ("2분기", 15), ("3분기", 18)]:
        ws.append([q, v])
    wb.save(d / "실적.xlsx")

    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas
    font = "Helvetica"
    for fp in FONT_CANDIDATES:
        if os.path.exists(fp):
            pdfmetrics.registerFont(TTFont("KFont", fp))
            font = "KFont"
            break
    korean = font != "Helvetica"  # 한글 글꼴이 없으면 영문으로 작성
    c = canvas.Canvas(str(d / "보안정책.pdf"), pagesize=A4)
    c.setFont(font, 12)
    c.drawString(72, 760, "정보보안 정책 (1페이지)" if korean else "Security policy (page 1)")
    c.showPage()
    c.setFont(font, 12)
    c.drawString(72, 760, "비밀번호는 90일마다 변경해야 한다. USB 사용은 금지된다." if korean
                 else "Passwords must be changed every 90 days. USB storage is prohibited.")
    c.save()

    from pypdf import PdfReader, PdfWriter
    w = PdfWriter()
    for p in PdfReader(str(d / "보안정책.pdf")).pages:
        w.add_page(p)
    w.encrypt("secret-pw")
    with open(d / "암호문서.pdf", "wb") as f:
        w.write(f)

    sec = ('<?xml version="1.0" encoding="UTF-8"?><hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
           'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph"><hp:p><hp:run><hp:t>사내 체육대회 공지</hp:t></hp:run></hp:p>'
           '<hp:p><hp:run><hp:t>체육대회는 2026년 10월 15일 잠실 운동장에서 열립니다.</hp:t></hp:run></hp:p></hs:sec>')
    with zipfile.ZipFile(d / "공지.hwpx", "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/section0.xml", sec)

    from PIL import Image, ImageDraw
    im = Image.new("RGB", (320, 200), "white")
    dr = ImageDraw.Draw(im)
    for i, h in enumerate([60, 90, 140]):
        dr.rectangle([40 + i * 90, 180 - h, 100 + i * 90, 180], fill=(200, 40, 40))
    im.save(d / "매출차트.png")

    (d / "홍보영상.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 2000)

    # DRM 모방 파일들 (확장자는 정상, 내용은 해석 불가)
    (d / "계약서_A사.pdf").write_bytes(fake_drm_bytes(1))
    (d / "인사평가_2026.xlsx").write_bytes(fake_drm_bytes(2))
    (d / "기밀보고.hwp").write_bytes(fake_drm_bytes(3))
    (d / "하위폴더" / "비밀메모.txt").write_bytes(fake_drm_bytes(4))
    (d / "전략.docx").write_bytes(fake_drm_bytes(5))
    return d


if __name__ == "__main__":
    import sys
    print(make(sys.argv[1]))
