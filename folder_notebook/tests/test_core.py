import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import answer  # noqa: E402
import llm_client as llm  # noqa: E402
import loaders  # noqa: E402
import make_corpus  # noqa: E402
import mock_server  # noqa: E402
from index_store import Conn, Notebook  # noqa: E402
from retriever import Retriever, tokenize  # noqa: E402

EXPECTED = {
    "회의록.txt": "ok", "하위폴더/참고.md": "ok", "장비계획.docx": "ok", "발표자료.pptx": "ok", "실적.xlsx": "ok",
    "보안정책.pdf": "ok", "공지.hwpx": "ok", "매출차트.png": "image", "홍보영상.mp4": "video",
    "암호문서.pdf": "drm", "계약서_A사.pdf": "drm", "인사평가_2026.xlsx": "drm", "기밀보고.hwp": "drm",
    "하위폴더/비밀메모.txt": "drm", "전략.docx": "drm",
}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv, cls.url = mock_server.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["FOLDER_NOTEBOOK_HOME"] = str(self.tmp / "home")
        self.folder = make_corpus.make(self.tmp / "docs")
        self.nb = Notebook(self.folder)

    def tearDown(self):
        self.nb.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def conn(self, **kw):
        c = Conn(self.url, "test-key", "qwen36-35b-a3b", "", "")
        for k, v in kw.items():
            setattr(c, k, v)
        return c


class TestLoaders(Base):
    def test_statuses(self):
        for rel, status in EXPECTED.items():
            with self.subTest(rel=rel):
                self.assertEqual(loaders.load(self.folder / rel).status, status, loaders.load(self.folder / rel).reason)

    def test_content(self):
        txt = lambda rel: " ".join(t for _, t in loaders.load(self.folder / rel).segments)  # noqa: E731
        self.assertIn("4,500만 원", txt("장비계획.docx"))
        self.assertIn("응답자 수는 1,250명", txt("발표자료.pptx"))
        self.assertIn("3분기 | 18", txt("실적.xlsx"))
        self.assertIn("잠실 운동장", txt("공지.hwpx"))
        segs = loaders.load(self.folder / "보안정책.pdf").segments
        self.assertEqual([loc for loc, _ in segs], ["p.1", "p.2"])

    def test_garbled_ratio(self):
        self.assertTrue(loaders.looks_garbled("\x01\x02�" * 20))
        self.assertFalse(loaders.looks_garbled("정상적인 한국어 문장입니다. Normal text 123." * 3))

    @unittest.skipUnless(os.environ.get("HWP_SAMPLE_DIR"), "HWP_SAMPLE_DIR(실제 .hwp 샘플 폴더) 미지정")
    def test_real_hwp(self):
        d = Path(os.environ["HWP_SAMPLE_DIR"])
        r = loaders.load(d / "charshape.hwp")
        self.assertEqual(r.status, "ok")
        self.assertIn("기울임", r.segments[0][1])
        self.assertEqual(loaders.load(d / "password-12345.hwp").status, "drm")
        self.assertEqual(loaders.load(d / "viewtext.hwp").status, "drm")


class TestIndex(Base):
    def test_scan_incremental(self):
        st = self.nb.scan(self.conn())
        self.assertEqual(st["total"], len(EXPECTED))
        self.assertEqual(st["updated"], len(EXPECTED))
        self.assertEqual(st["drm"], 6)
        self.assertEqual(self.nb.scan(self.conn())["updated"], 0)
        p = self.folder / "회의록.txt"
        p.write_text(p.read_text(encoding="utf-8") + "\n추가: 회의 녹음은 보관한다.", encoding="utf-8")
        os.utime(p, (time.time() + 5, time.time() + 5))
        self.assertEqual(self.nb.scan(self.conn())["updated"], 1)
        (self.folder / "실적.xlsx").unlink()
        st = self.nb.scan(self.conn())
        self.assertEqual(st["removed"], 1)
        self.assertIsNone(self.nb.file("실적.xlsx"))

    def test_drm_title_and_memo(self):
        self.nb.scan(self.conn())
        f = self.nb.file("계약서_A사.pdf")
        self.assertEqual(f["status"], "drm")
        r = Retriever(self.nb.chunks())
        self.assertEqual(r.search("계약서 A사", k=1)[0].src, "title")  # 제목으로 찾힘

        self.nb.set_memo("계약서_A사.pdf", "A사 유지보수 계약, 월 300만 원, 2026년 12월 만료")
        r = Retriever(self.nb.chunks())
        hit = r.search("유지보수 계약 만료 언제", k=1)[0]
        self.assertEqual((hit.rel, hit.src), ("계약서_A사.pdf", "memo"))

        # 파일 이름을 바꿔도 메모가 따라간다
        (self.folder / "계약서_A사.pdf").rename(self.folder / "계약서_A사_최종.pdf")
        self.nb.scan(self.conn())
        self.assertEqual(self.nb.file("계약서_A사_최종.pdf")["memo"], "A사 유지보수 계약, 월 300만 원, 2026년 12월 만료")
        self.assertFalse(Notebook.memo_is_stale(self.nb.file("계약서_A사_최종.pdf")))

        # 파일 내용이 바뀌면 '메모 확인 필요'
        p = self.folder / "계약서_A사_최종.pdf"
        p.write_bytes(make_corpus.fake_drm_bytes(9, 5000))
        os.utime(p, (time.time() + 5, time.time() + 5))
        self.nb.scan(self.conn())
        self.assertTrue(Notebook.memo_is_stale(self.nb.file("계약서_A사_최종.pdf")))

        self.nb.set_memo("계약서_A사_최종.pdf", "")
        self.assertIsNone(self.nb.file("계약서_A사_최종.pdf")["memo"])

    def test_embeddings_and_vision(self):
        st = self.nb.scan(self.conn(embed_model="bge-m3", vision_model="gemma4-31b-it"))
        self.assertEqual(st["errors"], [])
        rows = self.nb.chunks()
        self.assertTrue(all(r["emb"] is not None for r in rows))
        cap = self.nb.file("매출차트.png")["caption"]
        self.assertIn("막대 차트", cap)
        r = Retriever(rows)
        self.assertTrue(r.has_vectors)
        qv = llm.embed(self.url, "test-key", "bge-m3", ["국내 출장 일비"])[0]
        self.assertEqual(r.search("국내 출장 일비", k=1, query_vec=qv)[0].rel, "하위폴더/참고.md")
        # 이미지 설명으로 검색
        self.assertEqual(r.search("분기별 매출 차트 이미지", k=3, query_vec=None)[0].rel, "매출차트.png")

    def test_bad_embed_model_falls_back(self):
        st = self.nb.scan(self.conn(embed_model="qwen3:8b"))
        self.assertTrue(st["errors"] and "임베딩 실패" in st["errors"][0])
        r = Retriever(self.nb.chunks())
        self.assertFalse(r.has_vectors)
        self.assertEqual(r.search("서버 3대 도입", k=1)[0].rel, "장비계획.docx")

    def test_allowed_filter(self):
        self.nb.scan(self.conn())
        r = Retriever(self.nb.chunks())
        hits = r.search("예산", k=5, allowed={"실적.xlsx"})
        self.assertTrue(all(h.rel == "실적.xlsx" for h in hits))


class TestAnswer(Base):
    def test_rag_answer(self):
        self.nb.scan(self.conn())
        hits = Retriever(self.nb.chunks()).search("3분기 총 예산은 얼마야", k=5)
        self.assertEqual(hits[0].rel, "회의록.txt")
        msgs = answer.build_messages("3분기 총 예산은 얼마야", hits, history=[("이전 질문", "이전 답 [1]")])
        self.assertIn("[1] 출처: 회의록.txt", msgs[-1]["content"])
        self.assertEqual(msgs[2]["content"], "이전 답 ")
        toks = []
        out = llm.chat(self.url, "test-key", "qwen36-35b-a3b", msgs, on_token=toks.append)
        clean = llm.strip_think(out)
        self.assertNotIn("<think>", clean)
        self.assertEqual(answer.cited_numbers(clean, len(hits)), [1])

    def test_think_filter_split_tokens(self):
        f = llm.ThinkFilter()
        parts = ["앞", "<th", "ink>생각 중", "...</thi", "nk>\n본문 ", "[1]"]
        out = "".join(f.feed(p) for p in parts) + f.flush()
        self.assertEqual(out, "앞본문 [1]")
        for size in range(1, 9):  # 어떤 크기로 잘려 와도 <think>가 새지 않아야 한다
            reply = "<think>생각</think>답변 [1]"
            f = llm.ThinkFilter()
            got = "".join(f.feed(reply[i:i + size]) for i in range(0, len(reply), size)) + f.flush()
            self.assertEqual(got, "답변 [1]", size)

    def test_tokenize_korean(self):
        self.assertEqual(tokenize("예산안 GPU"), ["예산", "산안", "gpu"])

    def test_auth_error(self):
        with self.assertRaises(llm.LLMError) as cm:
            llm.list_models(self.url, "wrong")
        self.assertIn("인증 실패", str(cm.exception))

    def test_base_url(self):
        self.assertEqual(llm.base_v1("192.168.0.10:11434"), "http://192.168.0.10:11434/v1")


if __name__ == "__main__":
    unittest.main()


class TestBigContext(Base):
    def test_full_when_fits(self):
        self.nb.scan(self.conn())
        r = Retriever(self.nb.chunks())
        hits, mode = answer.build_context(r, "예산", answer.context_budget(32768))
        self.assertEqual(mode, "전체")
        self.assertEqual({h.rel for h in hits}, {row["rel"] for row in r.rows})  # 모든 파일이 들어감
        hits, mode = answer.build_context(r, "3분기 예산", 400)
        self.assertEqual(mode, "관련")
        self.assertLessEqual(sum(len(h.text) + 40 for h in hits), 400)
        self.assertIn("회의록.txt", {h.rel for h in hits})

    def test_budget_scales(self):
        self.assertGreater(answer.context_budget(131072), 150000)
        self.assertLess(answer.context_budget(8192), 5000)

    def test_context_detection_and_overflow_retry(self):
        self.assertEqual(llm.detect_context_length(self.url, "test-key", "qwen36-35b-a3b"), 131072)
        self.assertIsNone(llm.detect_context_length(self.url, "test-key", "gemma4-31b-it"))
        mock_server.Handler.max_chars = 500
        try:
            with self.assertRaises(llm.ContextTooLong):
                llm.chat(self.url, "test-key", "m", [{"role": "user", "content": "가" * 600}])
        finally:
            mock_server.Handler.max_chars = 10 ** 9

    def test_citation_formats(self):
        self.assertEqual(answer.normalize_citations("가 [1, 3] 나 [2-4] 다 [5]"), "가 [1][3] 나 [2][3][4] 다 [5]")
        self.assertEqual(answer.cited_numbers("[120] [3]", 200), [120, 3])


class TestStudio(Base):
    def setUp(self):
        super().setUp()
        os.environ["FOLDER_NOTEBOOK_OUTPUT"] = str(self.tmp / "out")

    def test_detect_request(self):
        import studio
        cases = {
            "이 문서들 마인드맵으로 만들어줘": "mindmap", "예산 내용을 슬라이드로 만들어줘": "slides",
            "보안 정책 인포그래픽 만들어 주세요": "infographic", "보고서 작성해줘": "report",
            "발표자료로 정리해줘": "slides", "PPT로 만들어줘": "slides",
            "보고서에 뭐라고 써 있어?": None, "슬라이드 3에 무슨 내용 있어?": None, "3분기 예산 얼마야?": None,
        }
        for text, kind in cases.items():
            with self.subTest(text=text):
                self.assertEqual(studio.detect_request(text), kind)
        self.assertEqual(studio.topic_of("이 문서들 마인드맵으로 만들어줘"), "")
        self.assertEqual(studio.topic_of("보안 정책을 슬라이드로 만들어줘"), "보안 정책")

    def test_generate_all_kinds(self):
        import studio
        self.nb.scan(self.conn())
        r = Retriever(self.nb.chunks())
        hits = studio.gather_context(r, "", None, budget=20000)
        # 파일마다 고르게, 단 내용 없는 DRM 제목(메모 없는 DRM 파일)은 제외
        self.assertTrue(all(h.src != "title" for h in hits))
        readable = {row["rel"] for row in r.rows if row["src"] != "title"}
        self.assertEqual({h.rel for h in hits}, readable)
        for kind in studio.KINDS:
            with self.subTest(kind=kind):
                path, data = studio.generate(kind, self.conn(), hits, "")
                self.assertTrue(path.exists() and path.stat().st_size > 1000)
                if kind == "mindmap":
                    h = path.read_text(encoding="utf-8")
                    self.assertEqual(h.count('class="node"'), 9)
                    self.assertIn("USB 사용 금지", h)
                    self.assertNotIn("http", h.split("<body>")[1].split("출처")[0].replace("http://www.w3.org/2000/svg", ""))
                elif kind == "infographic":
                    h = path.read_text(encoding="utf-8")
                    self.assertIn("1억 2천만 원", h)
                    self.assertIn("<svg", h)
                elif kind == "report":
                    import docx
                    d = docx.Document(str(path))
                    heads = [p.text for p in d.paragraphs if p.style.name.startswith("Heading")]
                    self.assertIn("1. 예산", heads)
                    self.assertIn("출처", heads)
                    self.assertEqual(len(d.tables), 2)  # 요약 상자 + 매출 표
                else:
                    from pptx import Presentation
                    prs = Presentation(str(path))
                    self.assertEqual(len(prs.slides), 1 + 1 + 6 + 1)  # 표지 + 목차 + 6장 + 출처
                    self.assertTrue(prs.slides[2].notes_slide.notes_text_frame.text.startswith("예산 설명"))
                    self.assertEqual([x["layout"] for x in data["slides"]],
                                     ["stats", "chart", "cards", "timeline", "bullets", "bullets"])  # 이미지 번호 오류 → 글머리표
                    self.assertTrue(any(sh.has_chart for sh in prs.slides[3].shapes))  # 실제 차트 개체
                    texts = " ".join(sh.text_frame.text for sh in prs.slides[2].shapes if sh.has_text_frame)
                    self.assertIn("1억 2천만 원", texts)

    def test_slides_layouts_and_image(self):
        import studio
        from pptx import Presentation
        from PIL import Image
        tmp = Path(tempfile.mkdtemp())
        img = tmp / "chart_img.png"
        Image.new("RGB", (400, 300), "#4F46E5").save(img)
        raw = {"title": "t", "slides": [
            {"layout": "image", "title": "그림", "image": 2, "bullets": ["설명"]},
            {"layout": "compare", "title": "비교", "left": {"heading": "A", "points": ["a"]},
             "right": {"heading": "B", "points": ["b"]}},
            {"layout": "chart", "title": "파이", "chart": {"type": "pie", "labels": ["x", "y"], "values": ["60%", 40]}},
            {"layout": "stats", "title": "빈 숫자", "stats": [{"value": "", "label": "없음"}], "bullets": []},
            {"layout": "mystery", "title": "모르는 형식", "bullets": ["그대로 글머리표"]},
        ]}
        data = studio.normalize("slides", raw, 2)
        self.assertEqual([x["layout"] for x in data["slides"]], ["image", "compare", "chart", "bullets", "bullets"])
        self.assertEqual(data["slides"][2]["chart"]["values"], [60.0, 40.0])
        self.assertIn(2, data["slides"][0]["sources"])
        out = tmp / "layouts.pptx"
        studio.render_slides(data, ["a.txt", "chart_img.png"], out, images={2: img})
        prs = Presentation(str(out))
        pics = [sh for sh in prs.slides[2].shapes if sh.shape_type == 13]  # 13 = PICTURE
        self.assertEqual(len(pics), 1)

    def test_broken_json_retry(self):
        import studio
        self.nb.scan(self.conn())
        hits = studio.gather_context(Retriever(self.nb.chunks()), "예산", None, budget=5000)
        mock_server.Handler.broken_once = {"mindmap"}
        try:
            path, data = studio.generate("mindmap", self.conn(), hits, "예산")
        finally:
            mock_server.Handler.broken_once = set()
        self.assertEqual(data["title"], "폴더 문서 요약")

    def test_normalize_bad_shapes(self):
        import studio
        d = studio.normalize("infographic", {"title": "x", "stats": "없음", "chart": {"labels": ["a"], "values": ["n/a"]},
                                             "sections": [{"heading": "h", "points": ["p"], "sources": [99, "1"]}]}, 3)
        self.assertIsNone(d["chart"])
        self.assertEqual(d["sections"][0]["sources"], [1])
        m = studio.normalize("mindmap", {"title": "t", "children": ["문자열 가지", {"name": "이름 키"}]}, 2)
        self.assertEqual([c["title"] for c in m["children"]], ["문자열 가지", "이름 키"])
        # 작은 모델이 예시의 자리표시 문구를 베낀 경우(실제 Ollama qwen3:1.7b에서 발생) 버린다
        m = studio.normalize("mindmap", {"title": "요약", "children": [
            {"title": "계약서", "children": [{"title": "세부 항목(선택)"}, {"title": "<자료에서 뽑은 구체적 내용>"},
                                           {"title": "월 300만 원"}]}]}, 2)
        self.assertEqual([c["title"] for c in m["children"][0]["children"]], ["월 300만 원"])


class TestModelDefaults(unittest.TestCase):
    """사내 서버 모델 목록에서 기본값이 맞게 골라지는지."""
    MODELS = ["BGE-M3", "Gemma-4-31B-IT", "GLM-OCR", "Multilingual-E5-Large", "Qwen36-35B-A3B", "Z-Image-Server"]

    def test_company_models(self):
        import app
        for models in (self.MODELS, [m.lower() for m in self.MODELS], list(reversed(self.MODELS))):
            low = [m.lower() for m in models]
            self.assertEqual(app.pick(models, app.CHAT_PREF, app.NOT_CHAT).lower(), "qwen36-35b-a3b")
            self.assertEqual(app.pick(models, app.EMBED_PREF).lower(), "bge-m3")
            self.assertEqual(app.pick(models, app.VISION_PREF, ("ocr",)).lower(), "gemma-4-31b-it")
            self.assertIn(app.pick(models, ("",), app.NOT_CHAT).lower(), low)
        # Qwen이 없으면 Gemma, BGE가 없으면 E5
        rest = [m for m in self.MODELS if m not in ("Qwen36-35B-A3B", "BGE-M3")]
        self.assertEqual(app.pick(rest, app.CHAT_PREF, app.NOT_CHAT), "Gemma-4-31B-IT")
        self.assertEqual(app.pick(rest, app.EMBED_PREF), "Multilingual-E5-Large")
        # OCR·이미지 생성·임베딩 모델은 대화 모델 후보에서 빠진다
        self.assertEqual(app.pick(["GLM-OCR", "Z-Image-Server", "BGE-M3"], ("",), app.NOT_CHAT), "")
