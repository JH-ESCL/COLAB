import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import mock_server  # noqa: E402
from llm_client import LLMError, _base_v1, chat, list_models  # noqa: E402
from prompt import build_messages, split_subject  # noqa: E402


class TestURL(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(_base_v1("localhost:11434"), "http://localhost:11434/v1")
        self.assertEqual(_base_v1("http://h:1234/v1/"), "http://h:1234/v1")
        self.assertEqual(_base_v1("http://h/v1/chat/completions"), "http://h/v1")


class TestPrompt(unittest.TestCase):
    def test_build(self):
        msgs = build_messages("내일 회의 2시", recipient="김부장님", sender="홍길동")
        self.assertEqual(msgs[0]["role"], "system")
        self.assertIn("김부장님", msgs[1]["content"])
        self.assertIn("내일 회의 2시", msgs[1]["content"])

    def test_split(self):
        s, b = split_subject("<think>x</think>\n**제목:** 안녕\n\n본문입니다")
        self.assertEqual((s, b), ("안녕", "본문입니다"))
        s, b = split_subject("Subject: Hi\n\nBody")
        self.assertEqual((s, b), ("Hi", "Body"))
        self.assertEqual(split_subject("그냥 본문"), ("", "그냥 본문"))


class TestClient(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv, cls.url = mock_server.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def test_models(self):
        self.assertEqual(list_models(self.url, "test-key"), ["BGE-M3", "GLM-OCR", "Gemma-4-31B-IT", "Qwen36-35B-A3B"])

    def test_bad_key(self):
        with self.assertRaises(LLMError) as cm:
            list_models(self.url, "wrong")
        self.assertIn("401", str(cm.exception))

    def test_unreachable(self):
        with self.assertRaises(LLMError):
            list_models("http://127.0.0.1:1", "k", timeout=2)

    def test_stream_and_plain(self):
        toks = []
        out = chat(self.url, "test-key", "m", [{"role": "user", "content": "hi"}], on_token=toks.append)
        self.assertGreater(len(toks), 5)
        self.assertEqual(split_subject(out)[0], "12월 5일 프로젝트 회의 일정 안내")
        out2 = chat(self.url, "test-key", "m", [{"role": "user", "content": "hi"}], stream=False)
        self.assertEqual(out, out2)
        self.assertEqual(mock_server.Handler.last_request["model"], "m")


if __name__ == "__main__":
    unittest.main()


class TestDefaultModel(unittest.TestCase):
    def test_company_models(self):
        import app
        models = ["BGE-M3", "Gemma-4-31B-IT", "GLM-OCR", "Multilingual-E5-Large", "Qwen36-35B-A3B", "Z-Image-Server"]
        self.assertEqual(app.default_model(models), "Qwen36-35B-A3B")
        self.assertEqual(app.default_model([m for m in models if "Qwen" not in m]), "Gemma-4-31B-IT")
        self.assertEqual(app.default_model(["GLM-OCR", "bge-m3"]), "GLM-OCR")  # 대화 모델이 없으면 첫 번째
