"""테스트용 OpenAI 호환 가짜 서버 (스트리밍/비스트리밍, API 키 검사)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPLY = ("<think>메모를 분석 중</think>제목: 12월 5일 프로젝트 회의 일정 안내\n\n"
         "김부장님, 안녕하세요.\n\n다음 주 프로젝트 회의 일정을 안내드립니다.\n\n"
         "1. 일시: 12월 5일(목) 오후 2시\n2. 안건: 예산 검토\n\n"
         "참석 가능 여부를 12월 3일까지 회신 부탁드립니다.\n\n감사합니다.\n홍길동 드림")


class Handler(BaseHTTPRequestHandler):
    api_key = "test-key"
    last_request = None

    def log_message(self, *a):
        pass

    def _auth(self):
        if self.headers.get("Authorization") != f"Bearer {self.api_key}":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error":"invalid api key"}')
            return False
        return True

    def do_GET(self):
        if not self._auth():
            return
        if self.path == "/v1/models":
            body = json.dumps({"data": [{"id": "BGE-M3"}, {"id": "Gemma-4-31B-IT"}, {"id": "GLM-OCR"}, {"id": "Qwen36-35B-A3B"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if not self._auth():
            return
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Handler.last_request = req
        if req.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for i in range(0, len(REPLY), 7):
                chunk = {"choices": [{"delta": {"content": REPLY[i:i + 7]}}]}
                self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode())
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            body = json.dumps({"choices": [{"message": {"content": REPLY}}]}, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)


def start(port=0):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"
