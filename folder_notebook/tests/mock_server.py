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


STUDIO_JSON = {
    "mindmap": {"title": "폴더 문서 요약", "children": [
        {"title": "예산", "sources": [1], "children": [{"title": "3분기 예산 1억 2천만 원", "sources": [1]},
                                                       {"title": "인건비 비중 60%", "sources": [1]}]},
        {"title": "장비", "sources": [2], "children": [{"title": "GPU 서버 3대 도입", "sources": [2]}]},
        {"title": "보안", "sources": [3], "children": [{"title": "비밀번호 90일마다 변경", "sources": [3],
                                                      "children": [{"title": "USB 사용 금지", "sources": [3]}]}]}]},
    "infographic": {"title": "2026년 운영 현황", "subtitle": "예산·장비·실적 한눈에 보기",
                    "stats": [{"value": "1억 2천만 원", "label": "3분기 예산", "sources": [1]},
                              {"value": "4.3점", "label": "고객 만족도", "sources": [2]}],
                    "chart": {"title": "분기별 매출", "unit": "억원", "labels": ["1분기", "2분기", "3분기"],
                              "values": [12, 15, 18], "sources": [2]},
                    "sections": [{"heading": "예산", "points": ["3분기 예산 확정", "인건비 60%"], "sources": [1]},
                                 {"heading": "장비", "points": ["GPU 서버 도입"], "sources": [2]},
                                 {"heading": "보안", "points": ["USB 금지"], "sources": [3]}],
                    "conclusion": "예산과 장비 계획이 확정되었습니다."},
    "report": {"title": "운영 현황 보고서", "summary": "3분기 예산이 확정되었고 장비 도입이 계획되었습니다.",
               "sections": [{"heading": "1. 예산", "paragraphs": ["3분기 총 예산은 1억 2천만 원입니다."],
                             "bullets": ["인건비 60%"], "sources": [1]},
                            {"heading": "2. 장비", "paragraphs": ["GPU 서버를 도입합니다."], "bullets": [], "sources": [2]}],
               "table": {"title": "분기별 매출", "columns": ["분기", "매출"], "rows": [["1분기", "12"], ["2분기", "15"]],
                         "sources": [2]},
               "conclusion": "계획대로 진행이 필요합니다."},
    "slides": {"title": "운영 현황", "subtitle": "2026년 하반기",
               "slides": [{"layout": "stats", "title": "3분기 예산", "icon": "money",
                           "stats": [{"value": "1억 2천만 원", "label": "총 예산"}, {"value": "60%", "label": "인건비 비중"}],
                           "notes": "예산 설명", "sources": [1]},
                          {"layout": "chart", "title": "분기 매출", "icon": "chart",
                           "chart": {"type": "bar", "unit": "억원", "labels": ["1분기", "2분기", "3분기"], "values": [12, 15, 18]},
                           "bullets": ["꾸준히 증가"], "notes": "", "sources": [2]},
                          {"layout": "cards", "title": "보안 정책", "icon": "shield",
                           "cards": [{"icon": "lock", "title": "비밀번호", "text": "90일마다 변경"},
                                     {"icon": "warning", "title": "USB", "text": "사용 금지"}], "sources": [3]},
                          {"layout": "timeline", "title": "일정", "icon": "calendar",
                           "steps": [{"label": "10월", "text": "체육대회"}, {"label": "12월", "text": "계약 만료"}], "sources": [1]},
                          {"layout": "image", "title": "차트 이미지", "image": 99, "bullets": ["번호가 틀리면 글머리표로"]},
                          {"layout": "bullets", "title": "결론", "bullets": ["계획대로 진행"], "notes": "", "sources": [2]}]},
}


class Handler(BaseHTTPRequestHandler):
    api_key = "test-key"
    requests = []
    max_chars = 10 ** 9      # 이보다 긴 요청은 '컨텍스트 초과'로 거부
    broken_once = set()      # 이 종류는 첫 응답을 깨진 JSON으로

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
            self._json(200, {"data": [{"id": "qwen36-35b-a3b", "max_model_len": 131072},
                                      {"id": "gemma4-31b-it"}, {"id": "bge-m3"}]})
        else:
            self._json(404, {})

    def do_POST(self):
        if not self._auth():
            return
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Handler.requests.append((self.path, req))
        if self.path not in ("/v1/embeddings", "/v1/chat/completions"):
            self._json(404, {"error": "not found"})
            return
        if self.path == "/v1/embeddings":
            if req["model"] != "bge-m3":
                self._json(400, {"error": "not an embedding model"})
                return
            self._json(200, {"data": [{"index": i, "embedding": fake_embedding(t)} for i, t in enumerate(req["input"])]})
            return
        msgs = req["messages"]
        size = sum(len(m["content"]) if isinstance(m["content"], str) else 1000 for m in msgs)
        if size > Handler.max_chars:
            self._json(400, {"error": {"message": f"This model's maximum context length is 4096 tokens. "
                                                  f"However, you requested {size} tokens"}})
            return
        last = msgs[-1]["content"]
        system = msgs[0]["content"] if isinstance(msgs[0]["content"], str) else ""
        kind = re.search(r"형식 ID: (\w+)", system)
        if isinstance(last, list):  # 비전 요청
            reply = "막대 차트 이미지입니다. 2026년 분기별 매출이 표시되어 있습니다."
        elif kind:
            k = kind.group(1)
            if k in Handler.broken_once and not any(m["role"] == "assistant" for m in msgs):
                reply = "<think>구성 중</think>```json\n{\"title\": \"깨짐\", \"children\": [ \n```"
            else:
                reply = "<think>구성 중</think>```json\n" + json.dumps(STUDIO_JSON[k], ensure_ascii=False) + "\n```"
        elif "생각태그" in last:  # 여는 <think> 없이 닫는 태그만 오는 Qwen 템플릿 흉내
            reply = "질문을 분석하는 중입니다. 자료 1을 봅니다.\n</think>\n\n태그 처리 확인 답변입니다 [1, 2]."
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
