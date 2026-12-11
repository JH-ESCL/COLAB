"""문서 검색(RAG) 테스트: 조각 나누기, 증분 색인, 하이브리드 검색, 출처 번호, API·SSE. 실행: python -m unittest tests.test_docsearch"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("ADDI_HOME", tempfile.mkdtemp(prefix="addi_test_"))

import docsearch as D  # noqa: E402
import mock_server  # noqa: E402
import server  # noqa: E402

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
RULES = ("출장 규정\n\n출장비 한도는 하루 10만 원입니다. 숙박비는 실비로 정산합니다.\n"
         "해외 출장은 본부장 승인이 필요합니다.")
SECURITY = "보안 규정\n\nUSB 저장장치는 보안팀 승인을 받은 경우에만 사용할 수 있습니다."


def make_folder(files: dict) -> Path:
    d = Path(tempfile.mkdtemp(prefix="docs_"))
    for rel, text in files.items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return d


def make_docx(path: Path, paras: list[str]):
    import docx
    doc = docx.Document()
    for t in paras:
        doc.add_paragraph(t)
    doc.save(str(path))


class TestChunkAndSearch(unittest.TestCase):
    def test_korean_chunks_split_on_sentences_with_overlap(self):
        long = " ".join(f"{i}번째 문장은 규정에 대한 설명입니다." for i in range(60))
        chunks = D.chunk_segments([("p.3", long)], size=200, overlap=40)
        self.assertGreater(len(chunks), 5)
        self.assertTrue(all(loc == "p.3" for loc, _ in chunks))
        self.assertTrue(all(len(t) <= 260 for _, t in chunks))
        self.assertTrue(chunks[0][1].rstrip().endswith("."))   # 문장 끝에서 끊김
        tail = chunks[0][1][-20:]
        self.assertIn(tail.split()[-1], chunks[1][1])           # 앞 조각 끝부분이 겹침

    def test_tokenize_korean_bigrams(self):
        self.assertEqual(D.tokenize("출장비는 ABC-12"), ["출장", "장비", "비는", "abc", "12"])

    def test_bm25_finds_word_with_particle(self):
        rows = [{"id": i + 1, "path": f"/x/{i}.txt", "root": "/x", "name": f"{i}.txt", "loc": "", "text": t,
                 "src": "text", "status": "ok", "emb": None} for i, t in enumerate([RULES, SECURITY, "점심 메뉴 안내"])]
        hits = D.Retriever(rows).search("출장비가 얼마야", k=2)
        self.assertEqual(hits[0].name, "0.txt")
        hits = D.Retriever(rows).search("USB", k=3, roots={"/y"})
        self.assertEqual(hits, [])

    def test_vectors_rank_even_without_keywords(self):
        import numpy as np
        e = lambda v: np.asarray(v, dtype=np.float32).tobytes()   # noqa: E731
        rows = [{"id": 1, "path": "/x/a", "root": "/x", "name": "a", "loc": "", "text": "가나다", "src": "text", "status": "ok", "emb": e([1, 0])},
                {"id": 2, "path": "/x/b", "root": "/x", "name": "b", "loc": "", "text": "라마바", "src": "text", "status": "ok", "emb": e([0, 1])},
                {"id": 3, "path": "/x/c", "root": "/x", "name": "c", "loc": "", "text": "사아자", "src": "text", "status": "ok", "emb": None}]
        r = D.Retriever(rows)
        self.assertTrue(r.has_vectors)
        hits = r.search("전혀 없는 말", k=3, query_vec=[0.1, 0.9])
        self.assertEqual([h.name for h in hits], ["b", "a"])     # 임베딩 없는 조각은 벡터 검색에서 빠짐

    def test_citations(self):
        t = D.normalize_citations("한도는 10만 원[1, 3]. 기간[2-4]. 끝[9]")
        self.assertEqual(t, "한도는 10만 원[1][3]. 기간[2][3][4]. 끝[9]")
        self.assertEqual(D.cited_numbers(t, 4), [1, 3, 2, 4])
        self.assertEqual(D.search_query("그럼 해외는?", [["출장비 한도는?", "10만 원[1]"]]), "출장비 한도는? 그럼 해외는?")

    def test_build_context_whole_or_relevant(self):
        rows = [{"id": i, "path": f"/x/{i}", "root": "/x", "name": f"{i}", "loc": "", "text": ("출장 " if i == 7 else "기타 ") * 100,
                 "src": "text", "status": "ok", "emb": None} for i in range(1, 30)]
        r = D.Retriever(rows)
        hits, mode = D.build_context(r, "출장", 10**6)
        self.assertEqual((mode, len(hits)), ("전체", 29))
        hits, mode = D.build_context(r, "출장", 2000)
        self.assertEqual(mode, "관련")
        self.assertEqual(hits[0].id, 7)
        self.assertLessEqual(sum(len(h.text) + 40 for h in hits), 2000)


class TestIndex(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="docs_home_"))
        self.idx = D.DocIndex(self.home)

    def tearDown(self):
        self.idx.close()

    def test_incremental_scan(self):
        d = make_folder({"규정/출장.txt": RULES, "보안.md": SECURITY, "node_modules/x.txt": "무시", "~$임시.docx": "x",
                         "사진.png": "not really"})
        make_docx(d / "회의록.docx", ["3분기 회의록", "예산은 2억 원으로 확정했습니다."])
        root = self.idx.add_root(str(d))["path"]
        st = self.idx.scan()
        self.assertEqual(st["updated"], 4)                   # txt, md, docx, png(이름만) — node_modules·~$ 제외
        self.assertIn("10만", self.idx.search("출장비 한도")[0].text)
        self.assertEqual(self.idx.search("예산 확정")[0].name, "회의록.docx")
        self.assertEqual(self.idx.search("사진")[0].src, "title")
        self.assertEqual(self.idx.scan()["updated"], 0)      # 바뀐 것 없음 → 다시 안 읽음
        time.sleep(0.01)
        (d / "보안.md").write_text(SECURITY + "\n노트북 반출은 금지입니다.", encoding="utf-8")
        os.utime(d / "보안.md", (time.time() + 5, time.time() + 5))
        (d / "규정/출장.txt").unlink()
        st = self.idx.scan()
        self.assertEqual((st["updated"], st["removed"]), (1, 1))
        self.assertIn("반출", self.idx.search("노트북 반출")[0].text)
        self.assertFalse(any("10만" in h.text for h in self.idx.search("출장비 한도")))
        r = self.idx.roots()[0]
        self.assertEqual((r["path"], r["n_files"]), (root, 3))
        self.idx.remove_root(root)
        self.assertEqual(self.idx.counts()["chunks"], 0)

    def test_nested_roots_and_missing_folder(self):
        d = make_folder({"a/1.txt": RULES})
        self.idx.add_root(str(d))
        with self.assertRaises(ValueError):
            self.idx.add_root(str(d / "a"))
        with self.assertRaises(ValueError):
            self.idx.add_root(str(d.parent / "없는폴더_xyz"))
        self.idx.scan()
        moved = d.with_name(d.name + "_moved")
        d.rename(moved)                                     # 네트워크 드라이브가 끊긴 상황
        st = self.idx.scan()
        self.assertEqual(st["missing_roots"], [str(d.resolve())])
        self.assertEqual(self.idx.counts()["files"], 1)      # 색인은 그대로 유지
        self.assertFalse(self.idx.roots()[0]["exists"])

    def test_settings_exclude_and_size(self):
        d = make_folder({"keep.txt": RULES, "draft_1.txt": SECURITY, "big.txt": "가" * 3_000_000})
        self.idx.update_settings({"exclude": "draft_*, node_modules", "max_mb": 1})
        self.assertEqual(self.idx.settings()["exclude"], ["draft_*", "node_modules"])
        self.idx.add_root(str(d))
        self.assertEqual(self.idx.scan()["updated"], 1)

    def test_embeddings_with_server_and_model_change(self):
        srv, url = mock_server.start()
        try:
            d = make_folder({"출장.txt": RULES})
            self.idx.add_root(str(d))
            conn = D.Conn(url, "", "BGE-M3")
            self.assertFalse(self.idx.scan(conn)["errors"])
            c = self.idx.counts()
            self.assertEqual(c["embedded"], c["chunks"])
            self.assertTrue(self.idx.retriever().has_vectors)
            self.assertIsNotNone(self.idx.query_vec(conn, "출장"))
            self.idx.scan(D.Conn(url, "", "Multilingual-E5-Large"))   # 모델이 바뀌면 벡터를 다시 만든다
            self.assertEqual(self.idx.get_meta("embed_model"), "Multilingual-E5-Large")
            st = self.idx.scan(D.Conn("http://127.0.0.1:9", "", "BGE-M3"))   # 서버가 죽어도 색인은 됨
            self.assertTrue(any("임베딩 실패" in e for e in st["errors"]))
            self.assertTrue(self.idx.search("출장비", D.Conn("http://127.0.0.1:9", "", "BGE-M3")))
        finally:
            srv.shutdown()

    def test_background_scan_progress(self):
        d = make_folder({f"{i}.txt": RULES + f" {i}" for i in range(20)})
        self.idx.add_root(str(d))
        self.assertTrue(self.idx.start_scan(D.Conn()))
        self.assertTrue(self.idx.wait(30))
        self.assertEqual(self.idx.job["stats"]["updated"], 20)
        self.assertEqual(self.idx.job["msg"], "완료")


class TestAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mock, cls.mock_url = mock_server.start()
        cls.core = server.Core(Path(tempfile.mkdtemp(prefix="addi_home_")))
        cls.core.cfg.update({"base_url": cls.mock_url})
        cls.core.connect()
        cls.srv = server.make_server(cls.core)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.core.docs.close()
        cls.srv.shutdown()
        cls.mock.shutdown()

    def call(self, path, body=None):
        req = urllib.request.Request(self.url + "/api/" + path, data=json.dumps(body).encode() if body is not None else None,
                                     method="POST" if body is not None else "GET",
                                     headers={"Content-Type": "application/json", "X-ADDi-Token": self.core.token})
        try:
            with OPENER.open(req, timeout=30) as r:
                data = r.read()
                if r.headers.get("Content-Type", "").startswith("text/event-stream"):
                    return [json.loads(line[5:]) for line in data.decode().split("\n\n") if line.startswith("data:")]
                return json.loads(data)
        except urllib.error.HTTPError as e:
            return {"status": e.code, **json.loads(e.read() or b"{}")}

    def test_bundled_app_installed(self):
        tabs = self.core.apps.tabs()
        app = next(t for t in tabs if t["id"] == "docsearch")
        self.assertEqual((app["name"], app["icon"]), ("문서 검색", "📚"))
        page = server.app_page(self.core, "docsearch")
        self.assertIn("addi.docs.ask", page)

    def test_flow_add_scan_search_ask_open(self):
        st = self.call("docs/status")
        self.assertEqual(st["embed_model"], "BGE-M3")
        ev = self.call("docs/ask", {"question": "출장비 한도는?"})
        self.assertEqual(ev[-1]["t"], "error")                # 색인 전에는 안내
        d = make_folder({"출장.txt": RULES, "보안.txt": SECURITY})
        st = self.call("docs/folders", {"add": str(d)})       # 추가하면 바로 백그라운드 색인
        self.assertEqual(len(st["roots"]), 1)
        self.assertTrue(self.core.docs.wait(30))
        st = self.call("docs/status")
        self.assertEqual((st["counts"]["files"], st["job"]["msg"]), (2, "완료"))
        self.assertEqual(st["counts"]["embedded"], st["counts"]["chunks"])
        hits = self.call("docs/search", {"query": "USB 사용", "k": 3})["hits"]
        self.assertEqual(hits[0]["name"], "보안.txt")
        evs = self.call("docs/ask", {"question": "출장비 한도는?", "history": [["안녕", "안녕하세요[1]"]]})
        kinds = [e["t"] for e in evs]
        self.assertIn("sources", kinds)
        done = evs[-1]
        self.assertEqual(done["t"], "done")
        self.assertIn("[1][2]", done["answer"])                # '[1, 2]' → '[1][2]'
        self.assertEqual(done["cited"], [1, 2])
        src = next(e for e in evs if e["t"] == "sources")
        self.assertEqual(src["mode"], "전체")                  # 작은 폴더는 통째로 읽음
        self.assertTrue(src["vector"])
        c = self.call(f"docs/chunk?id={src['v'][0]['id']}")
        self.assertIn("text", c)
        r = self.call("docs/open", {"path": "C:\\Windows\\System32\\calc.exe"})
        self.assertEqual(r["status"], 404)                     # 색인에 없는 파일은 열지 않음
        r = self.call("docs/folders", {"add": str(d / "없음")})
        self.assertEqual(r["status"], 400)
        self.call("docs/settings", {"exclude": ["보안*"]})
        self.call("docs/scan", {})
        self.assertTrue(self.core.docs.wait(30))
        self.assertEqual(self.call("docs/status")["counts"]["files"], 1)
        st = self.call("docs/folders", {"remove": st["roots"][0]["path"]})
        self.assertEqual(st["roots"], [])

    def test_pick_without_window(self):
        self.assertEqual(self.call("docs/pick", {}), {"unsupported": True})


if __name__ == "__main__":
    unittest.main()
