"""'문서로 만들어줘' → 슬라이드(.pptx)·Word(.docx) 파일 만들기."""
import io
import sys
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import docgen  # noqa: E402
import roles as R  # noqa: E402
from test_api import Base  # noqa: E402

MD = """# 발표 제목
부제

---
## 배경
- **굵게** 요점
  - 하위 요점
> 노트: 메모

---
## 섹션만

---
## 표
| a | b |
|---|---|
| 1 | 2 |
- 표 아래 요점
"""

INTENT = [
    ("이 내용 문서로 만들어줘", False, "docx"),
    ("이 대화 내용을 정리해서 문서로 줘", False, "docx"),
    ("회의록을 워드로 작성해줘", False, "docx"),
    ("워드 파일로 저장해줘", False, "docx"),
    ("보고서 파일로 뽑아줘", False, "docx"),
    ("이걸 docx로 변환해줘", False, "docx"),
    ("write a word document for the report", False, "docx"),
    ("위 내용을 슬라이드로 만들어줘", False, "pptx"),
    ("발표 자료 만들어줘", False, "pptx"),
    ("PPT로 정리해줘", False, "pptx"),
    ("피피티 만들어 줄래?", False, "pptx"),
    ("프레젠테이션 10장으로 만들어줘", False, "pptx"),
    ("ADDi+ 앱 소개 발표자료 만들어줘", False, "pptx"),
    ("make slides about our Q3 results", False, "pptx"),
    ("슬라이드 내용을 워드로 바꿔줘", False, "docx"),
    ("워드 문서를 슬라이드로 바꿔줘", False, "pptx"),
    ("HTML 슬라이드 만들어줘", False, "app"),
    ("슬라이드 쇼 앱 만들어줘", False, "app"),
    ("PPT 만드는 법 알려줘", False, "chat"),
    ("이 문서 요약해줘", False, "chat"),
    ("첨부한 문서 번역해줘", False, "chat"),
    ("보고서 작성해줘", False, "chat"),
    ("3번 슬라이드 빼줘", True, "app_edit"),
    ("이 표 엑셀 파일로 만들어줘", False, "xlsx"),
    ("예산표를 엑셀로 줘", False, "xlsx"),
    ("export this as a spreadsheet", False, "xlsx"),
    ("PDF로 뽑아줘", False, "pdf"),
    ("PDF 문서로 만들어줘", False, "pdf"),
    ("워드 문서를 PDF로 바꿔줘", False, "pdf"),
    ("마크다운으로 정리해줘", False, "md"),
    ("csv로 내보내줘", False, "csv"),
    ("이 pdf 요약해줘", False, "chat"),
    ("첨부한 엑셀 분석해줘", False, "chat"),
    ("엑셀 수식 만들어줘", False, "chat"),
    ("파이썬으로 엑셀 정리하는 프로그램 짜줘", False, "chat"),
    ("엑셀 데이터를 차트로 보여줘", False, "app"),
]


class TestDocIntent(unittest.TestCase):
    def test_cases(self):
        for text, prev, want in INTENT:
            with self.subTest(text=text):
                self.assertEqual(R.intent(text, prev)[0], want)

    def test_parse(self):
        self.assertEqual(R.parse_intent("SLIDES", False), "pptx")
        self.assertEqual(R.parse_intent("DOCX", False), "docx")


class TestBuild(unittest.TestCase):
    def test_pptx(self):
        data, titles = docgen.build_pptx(MD)
        self.assertEqual(titles, ["발표 제목", "배경", "섹션만", "표"])
        from pptx import Presentation
        prs = Presentation(io.BytesIO(data))
        self.assertEqual(len(prs.slides), 4)
        self.assertAlmostEqual(prs.slide_width / prs.slide_height, 16 / 9, places=2)
        texts = [" ".join(sh.text_frame.text for sh in s.shapes if sh.has_text_frame) for s in prs.slides]
        self.assertIn("굵게 요점", texts[1])
        self.assertNotIn("**", texts[1])
        self.assertIn("메모", prs.slides[1].notes_slide.notes_text_frame.text)
        self.assertTrue(any(sh.has_table for sh in prs.slides[3].shapes))
        self.assertIn("표 아래 요점", texts[3])

    def test_pptx_long_list_splits(self):
        md = "# 제목\n\n---\n## 많은 요점\n" + "\n".join(f"- 요점 {i}" for i in range(25))
        _, titles = docgen.build_pptx(md)
        self.assertEqual(titles[1:], ["많은 요점", "많은 요점 (계속)", "많은 요점 (계속)"])

    def test_pptx_without_rules(self):
        _, titles = docgen.build_pptx("# 제목\n## 하나\n- a\n## 둘\n- b")
        self.assertEqual(titles, ["제목", "하나", "둘"])

    def test_docx(self):
        data, heads = docgen.build_docx("# 보고서\n목적\n\n## 1. 개요\n**굵게** 본문\n- 목록\n1. 번호\n\n| a | b |\n|---|---|\n| 1 | 2 |")
        self.assertEqual(heads, ["보고서", "1. 개요"])
        import docx
        d = docx.Document(io.BytesIO(data))
        self.assertEqual(d.paragraphs[0].style.name, "Title")
        self.assertEqual(len(d.tables), 1)
        body = "\n".join(p.text for p in d.paragraphs)
        self.assertIn("굵게 본문", body)
        self.assertNotIn("**", body)
        xml = zipfile.ZipFile(io.BytesIO(data)).read("word/styles.xml").decode()
        self.assertIn('w:eastAsia="맑은 고딕"', xml)      # 한글 글꼴

    def test_xlsx(self):
        md = ("# 예산\n## 분기별\n| 항목 | 금액 | 합계 | 비중 |\n|---|---|---|---|\n| 장비 | 1,200,000 | =B2 | 35% |\n"
              "| 교육 | 400 | =B3 | 12.5% |\n| 합계 | =SUM(B2:B3) | =SUM(C2:C3) | 100% |\n> 차트: 막대\n메모 문장\n## 일정\n| 단계 | 코드 |\n|---|---|\n| 도입 | 0101 |")
        data, names = docgen.build_xlsx(md)
        self.assertEqual(names, ["분기별", "일정"])
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data))
        ws = wb["분기별"]
        self.assertEqual((ws["B2"].value, ws["B2"].number_format), (1200000, "#,##0"))
        self.assertEqual(ws["D3"].value, 0.125)
        self.assertEqual(ws["B4"].value, "=SUM(B2:B3)")
        self.assertEqual(ws["A6"].value, "메모 문장")
        self.assertEqual(len(ws._charts), 1)
        self.assertEqual(len(ws._charts[0].series), 1)        # 합계·비중 열은 차트에서 뺌
        self.assertEqual(wb["일정"]["B2"].value, "0101")

    def test_csv_md(self):
        data, heads = docgen.build_csv("# t\n| a | b |\n|---|---|\n| 한글 | 1 |")
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(data[3:].decode(), "a,b\r\n한글,1\r\n")
        self.assertEqual(heads, ["열: a, b", "데이터 1행"])
        data, heads = docgen.build_md("# 제목\n## 하나\n본문")
        self.assertEqual((data.decode(), heads), ("# 제목\n## 하나\n본문\n", ["제목", "하나"]))

    def test_pdf(self):
        try:
            docgen._pdf_fonts()
        except RuntimeError:
            self.skipTest("한글 글꼴 없음")
        data, heads = docgen.build_pdf(MD.replace("---", "") + "\n```\ncode()\n```\n1. 번호")
        self.assertTrue(data.startswith(b"%PDF"))
        self.assertEqual(heads[0], "발표 제목")
        from pypdf import PdfReader
        text = PdfReader(io.BytesIO(data)).pages[0].extract_text()
        self.assertIn("굵게", text)
        self.assertNotIn("**", text)

    def test_clean_and_name(self):
        self.assertEqual(docgen.clean_source("네, 만들었습니다.\n```markdown\n# 제목\n- a\n- b\n```\n끝"), "# 제목\n- a\n- b")
        self.assertEqual(docgen.safe_name('a/b:c?', "pptx"), "a b c.pptx")


class TestDocChat(Base):
    def setUp(self):
        self.call("/api/connect", {})

    def test_slides_then_edit_then_word(self):
        ev = self.call("/api/chat", {"text": "3분기 성과를 발표 자료로 만들어줘"})
        doc = next(e for e in ev if e["t"] == "doc")["doc"]
        self.assertEqual((doc["format"], doc["count"], doc["version"]), ("pptx", 4, 1))
        self.assertEqual(doc["name"], "3분기 성과 보고.pptx")
        cid = ev[0]["conv_id"]
        r, data = self.call(f"/api/files/{doc['file']}?k={self.core.token}", raw=True)
        self.assertTrue(r.headers["Content-Type"].startswith("application/vnd.openxmlformats-officedocument.presentationml"))
        self.assertEqual(data[:2], b"PK")
        msgs = self.call(f"/api/convs/{cid}")["messages"]
        self.assertEqual(msgs[-1]["meta"]["doc"]["file"], doc["file"])
        # 입력창 안내: 방금 만든 문서 고치기
        r = self.call("/api/route", {"text": "예산 표 슬라이드 추가해줘", "conv_id": cid})
        self.assertEqual(r["kind"], "doc_edit")
        # 고치기 → 같은 형식 새 버전
        ev = self.call("/api/chat", {"text": "예산 표 슬라이드 추가해줘", "conv_id": cid})
        d2 = next(e for e in ev if e["t"] == "doc")["doc"]
        self.assertEqual((d2["format"], d2["count"], d2["version"]), ("pptx", 5, 2))
        # 같은 내용을 Word로
        ev = self.call("/api/chat", {"text": "워드 문서로도 만들어줘", "conv_id": cid})
        d3 = next(e for e in ev if e["t"] == "doc")["doc"]
        self.assertEqual((d3["format"], d3["name"]), ("docx", "3분기 성과 보고.docx"))
        # 다른 이름으로 저장 창 대신 다운로드 폴더(창 없음) — 저장 경로 확인
        import tempfile
        from unittest import mock
        with mock.patch("pathlib.Path.home", return_value=Path(tempfile.mkdtemp())):
            p = Path(self.call("/api/save", {"file_id": d3["file"], "ask": True})["path"])
        self.assertEqual(p.suffix, ".docx")
        self.assertEqual(p.read_bytes()[:2], b"PK")

    def test_excel_and_csv(self):
        ev = self.call("/api/chat", {"text": "분기별 예산을 엑셀 파일로 만들어줘"})
        doc = next(e for e in ev if e["t"] == "doc")["doc"]
        self.assertEqual((doc["format"], doc["name"], doc["count"]), ("xlsx", "예산.xlsx", 1))
        r, data = self.call(f"/api/files/{doc['file']}?k={self.core.token}", raw=True)
        self.assertTrue(r.headers["Content-Type"].startswith("application/vnd.openxmlformats-officedocument.spreadsheetml"))
        cid = ev[0]["conv_id"]
        self.assertEqual(self.call("/api/route", {"text": "CSV로도 줘", "conv_id": cid})["kind"], "csv")
        ev = self.call("/api/chat", {"text": "CSV로도 줘", "conv_id": cid})
        self.assertEqual(next(e for e in ev if e["t"] == "doc")["doc"]["name"], "예산.csv")

    def test_incognito_doc_and_open(self):
        ev = self.call("/api/chat", {"text": "회의록을 워드로 작성해줘", "incognito": True})
        doc = next(e for e in ev if e["t"] == "doc")["doc"]
        self.assertEqual(doc["format"], "docx")
        self.assertIsNone(self.core.store.file(doc["file"]))          # 시크릿: 디스크 기록에 안 남음
        import tempfile
        from unittest import mock
        with mock.patch("pathlib.Path.home", return_value=Path(tempfile.mkdtemp())):
            p = Path(self.call("/api/save", {"file_id": doc["file"], "ask": True})["path"])
        self.assertEqual(p.read_bytes()[:2], b"PK")
        with mock.patch("server.open_in_explorer") as op:
            r = self.call("/api/files/open", {"file_id": doc["file"]})
        self.assertTrue(r["path"].endswith(".docx"))
        op.assert_called_once()

    def test_plain_chat_not_doc(self):
        ev = self.call("/api/chat", {"text": "보고서 잘 쓰는 요령 알려줘"})
        self.assertFalse(any(e["t"] == "doc" for e in ev))


if __name__ == "__main__":
    unittest.main()
