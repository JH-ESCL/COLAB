"""테스트용 OpenAI 호환 가짜 서버: 모델 목록, 대화(스트리밍), 임베딩, 이미지 설명(비전)."""
import hashlib
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np


def fake_embedding(text: str, dim: int = 128) -> list[float]:
    """글자 2-gram 해시 벡터 — 비슷한 글자를 공유하면 가까워지는 결정적 임베딩."""
    v = np.zeros(dim, dtype=np.float32)
    t = re.sub(r"\s+", "", text.lower())
    for i in range(len(t) - 1):
        h = int(hashlib.md5(t[i:i + 2].encode()).hexdigest()[:8], 16)
        v[h % dim] += 1
    n = np.linalg.norm(v)
    return (v / n if n else v).tolist()


class Handler(BaseHTTPRequestHandler):
    api_key = "test-key"
    requests = []

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _auth(self):
        if self.headers.get("Authorization") != f"Bearer {self.api_key}":
            self._json(401, {"error": "invalid api key"})
            return False
        return True

    def do_GET(self):
        if not self._auth():
            return
        if self.path == "/v1/models":
            self._json(200, {"data": [{"id": m} for m in ("qwen3:8b", "bge-m3", "qwen2.5vl:7b")]})
        else:
            self._json(404, {})

    def do_POST(self):
        if not self._auth():
            return
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Handler.requests.append((self.path, req))
        if self.path == "/v1/embeddings":
            if req["model"] != "bge-m3":
                self._json(400, {"error": "not an embedding model"})
                return
            self._json(200, {"data": [{"index": i, "embedding": fake_embedding(t)} for i, t in enumerate(req["input"])]})
            return
        msgs = req["messages"]
        last = msgs[-1]["content"]
        if isinstance(last, list):  # 비전 요청
            reply = "막대 차트 이미지입니다. 2026년 분기별 매출이 표시되어 있습니다."
        else:
            m = re.search(r"\[1\] 출처: (.+)\n(.+)", last)
            if m and "관련 자료를 찾지 못했습니다" not in last:
                reply = f"<think>자료를 검토합니다</think>{m.group(2).strip()[:60]} 입니다 [1]. 출처는 {m.group(1)} 입니다 [1]."
            else:
                reply = "폴더의 문서에서 해당 내용을 찾을 수 없습니다."
        if req.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for i in range(0, len(reply), 5):
                chunk = {"choices": [{"delta": {"content": reply[i:i + 5]}}]}
                self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode())
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            self._json(200, {"choices": [{"message": {"content": reply}}]})


def start(port=0):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"
