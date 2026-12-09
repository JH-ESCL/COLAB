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
        c = Conn(self.url, "test-key", "qwen3:8b", "", "")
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
        st = self.nb.scan(self.conn(embed_model="bge-m3", vision_model="qwen2.5vl:7b"))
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
        out = llm.chat(self.url, "test-key", "qwen3:8b", msgs, on_token=toks.append)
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
