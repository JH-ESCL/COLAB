"""테스트용 가짜 LLM 서버 (회사 모델 이름 그대로): 모델 목록, 스트리밍 대화(<think> 포함), 도구 호출,
비전 판별, OCR, 이미지 생성, 임베딩. vLLM처럼 /version 도 응답한다."""
import base64
import json
import struct
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODELS = ["BGE-M3", "Gemma-4-31B-IT", "GLM-OCR", "Multilingual-E5-Large", "Qwen36-35B-A3B", "Z-Image-Server"]
LOG: list[dict] = []
STATE = {"no_tools": False, "litellm": False}   # True면 tools 인자를 400으로 거부하는 서버(vLLM 기본 설정)처럼 동작


def agent_reply(msgs: list) -> tuple[str, object]:
    """코딩 에이전트 흉내: 마지막 사용자 요청 이후 도구 결과 개수에 따라 다음 행동을 정한다."""
    n, task = 0, ""
    for m in reversed(msgs):
        c = m.get("content") if isinstance(m.get("content"), str) else ""
        if m["role"] == "tool" or (m["role"] == "user" and c.startswith("<tool_result")):
            n += 1 if m["role"] == "tool" else c.count("<tool_result")
        elif m["role"] == "user":
            task = c
            break
    if "hello" in task:
        plan = [("list_dir", {"path": "."}),
                ("write_file", {"path": "hello.py", "content": 'print("안녕 ADDi+")\n'}),
                ("run_command", {"command": "python hello.py"})]
        done = "hello.py를 만들고 실행해서 `안녕 ADDi+`가 출력되는 것을 확인했습니다."
    elif "고쳐" in task:
        plan = [("read_file", {"path": "hello.py"}),
                ("edit_file", {"path": "hello.py", "old_string": 'print("안녕 ADDi+")', "new_string": 'print("반가워요")'})]
        done = "인사말을 고쳤습니다."
    elif "차트" in task:
        script = ("rows=[('1분기',12),('2분기',15),('3분기',18),('4분기',22)]\n"
                  "bars=''.join(f\"<rect x='{40+i*90}' y='{220-v*8}' width='60' height='{v*8}' fill='#5b4cf0'/>"
                  "<text x='{70+i*90}' y='245' text-anchor='middle'>{n}</text>"
                  "<text x='{70+i*90}' y='{212-v*8}' text-anchor='middle'>{v}억</text>\" for i,(n,v) in enumerate(rows))\n"
                  "open('chart.html','w',encoding='utf-8').write(\"<meta charset=utf-8><body style='font-family:sans-serif'>"
                  "<h2>분기별 매출</h2><svg width='420' height='260'>\"+bars+\"</svg></body>\")\n"
                  "open('sales.csv','w',encoding='utf-8').write('분기,매출\\n'+'\\n'.join(f'{n},{v}' for n,v in rows))\n"
                  "print('chart.html, sales.csv 저장')\n")
        plan = [("write_file", {"path": "make_chart.py", "content": script}),
                ("run_command", {"command": "python make_chart.py"})]
        done = "분기별 매출 차트를 `chart.html`로 만들었습니다. 오른쪽 미리보기에서 확인하세요."
    elif "앱" in task:
        plan = [("write_file", {"path": "timer.html", "content": "<!doctype html><html><head><title>타이머</title>"
                                "<meta name=\"addi-icon\" content=\"⏱\"></head><body>타이머</body></html>"}),
                ("add_app", {"path": "timer.html"})]
        done = "타이머 앱을 탭에 추가했습니다."
    elif "더해" in task:
        plan = [("mcp_calc_add", {"a": 2, "b": 3})]
        done = "MCP 계산 결과는 5입니다."
    elif "밖" in task:
        plan = [("read_file", {"path": "../secret.txt"})]
        done = "작업 폴더 밖은 읽을 수 없습니다."
    else:
        return "text", "무엇을 할까요?"
    if n < len(plan):
        return "call", plan[n]
    return "text", done


def png(w=64, h=64, rgb=(91, 76, 240)) -> bytes:
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def answer_for(model: str, messages: list) -> tuple[str, str]:
    """(생각, 답변)"""
    if "ADDi+의 어떤 기능으로" in str(messages[0].get("content")):
        req = str(messages[0]["content"]).split("요청:", 1)[1]
        return "분류", ("ARTIFACT" if ("화면" in req or "한눈에" in req) else "CHAT")
    if "다음에 입력할 가능성" in str(messages[0].get("content")):
        return "", "사용자: “예시도 하나 보여줘”" if "감사" not in str(messages[-1]["content"]) else ""
    if "발표 자료를 만드는 전문가" in str(messages[0].get("content")):
        extra = "\n\n---\n## 예산 표\n| 항목 | 금액 |\n|---|---|\n| 장비 | 1억 |\n| 인건비 | 2천만 |" \
            if "지금 문서의 원고" in str(messages[0]["content"]) else ""
        return "구성", ("```markdown\n# 3분기 성과 보고\n연구소 중간 보고\n\n---\n## 추진 배경\n- 사내 LLM 도입\n  - Qwen36 운영\n"
                      "> 노트: 짧게 설명\n\n---\n## 성과\n\n---\n## 다음 단계\n1. 확대 적용\n2. 교육" + extra + "\n```")
    if "엑셀 표를 만드는 전문가" in str(messages[0].get("content")):
        return "표 설계", ("# 예산\n## 분기별\n| 항목 | 금액(원) |\n|---|---|\n| 장비 | 1,200,000 |\n| 인건비 | 3,000,000 |\n"
                         "| 합계 | =SUM(B2:B3) |\n> 차트: 막대\n부가세 별도")
    if "사내 문서를 작성하는 전문가" in str(messages[0].get("content")):
        sys_ctx = " ".join(m["content"] for m in messages if isinstance(m.get("content"), str))
        base = "3분기 성과 보고" if "3분기 성과 보고" in sys_ctx else "회의록"
        return "구성", (f"# {base}\n작성 목적 한 줄\n\n## 1. 개요\n본문 **굵게** 문단.\n### 1.1 세부\n- 항목 A\n  - 하위\n"
                      "1. 첫째\n2. 둘째\n\n| 항목 | 내용 |\n|---|---|\n| A | B |\n\n> 참고 문구\n\n```\ncode()\n```")
    if "보고서 작성을 돕는 전문가" in str(messages[0].get("content")):
        req = str(messages[-1]["content"])
        if "검토해 주세요" in req:
            return "검토", ("# 검토 의견\n## 총평\n- 실적은 분명하나 부진 원인과 대책이 약함\n## 고칠 점\n| 위치(원문 일부) | 문제 | 고친 예 |\n|---|---|---|\n"
                          "| 부산 지역 부진 | 원인 근거 없음 | 부산 실적 73%(담당자 공석 2개월) |\n## 빠진 내용\n- 4분기 목표 수치\n## 수치·표현 일관성\n- 없음")
        if "고쳐 주세요" in req:
            return "", "# 3분기 국내 영업 결과 보고\n## 요약\n- 매출 112억, 목표 대비 112% 달성함\n- 부산 부진 대책으로 4분기 충원 예정"
        return "초안", ("# 3분기 국내 영업 결과 보고\n## 1. 개요\n- 기간: 2026년 7~9월\n- 대상: 국내 영업 3개 지역\n"
                      "## 2. 결과 및 성과\n- 매출 112억 원, 목표 100억 원 대비 **112%** 달성함\n- 신규 고객 8곳 확보함\n  - 수도권 위주\n"
                      "| 구분 | 목표 | 실적 | 달성률 |\n|---|---|---|---|\n| 서울 | 40 | 46 | 115% |\n| 부산 | 30 | 22 | 73% |\n| 대구 | 30 | 44 | 147% |\n"
                      "## 3. 문제점 및 개선 사항\n- 부산 지역 부진: 담당자 공석 [확인 필요: 공석 기간]\n"
                      "## 4. 향후 계획\n- 부산 담당자 충원 예정\n- 신제품 프로모션 추진 [확인 필요: 일정·예산]")
    if "제작 도우미" in str(messages[0].get("content")):
        req = messages[-1]["content"]
        color = "red" if "빨갛" in req else "blue"
        return "구조 설계", ("```html\n<!doctype html><html><head><title>계산기</title><meta name=\"addi-icon\" content=\"🧮\">"
                         f"<style>body{{color:{color}}}</style></head><body><div id=a>1+1=2</div></body></html>\n```")
    last = messages[-1]["content"]
    has_img = isinstance(last, list) and any(p.get("type") == "image_url" for p in last)
    text = last if isinstance(last, str) else " ".join(p.get("text", "") for p in last if p.get("type") == "text")
    if "GLM-OCR" in model:
        return "", "회의 안건: 예산 확정" if has_img else ""
    if has_img:
        if "Gemma" not in model:
            return "", "[오류] 이 모델은 이미지를 못 봅니다"
        return "", "빨간색 그림입니다."
    if "1+1" in text:
        return "간단한 덧셈", "2"
    if "영어 프롬프트" in text:
        return "", "A cute small robot mascot, soft studio lighting, 3D render"
    if "메일" in text and messages[0]["role"] == "system":
        return "", "제목: 회의 시간 변경 안내\n\n안녕하세요.\n다음 주 화요일 회의를 오후 2시로 변경합니다.\n감사합니다."
    sys_ctx = " ".join(m["content"] for m in messages if isinstance(m.get("content"), str))
    if "<첨부 파일" in sys_ctx and "요약" in text:
        return "파일을 읽음", "첨부 파일 요약: **3분기 예산은 1억 2천만 원**입니다."
    if "코드" in text:
        return "코드 작성", "다음 코드입니다.\n\n```python\nprint('안녕')\n```\n\n| 항목 | 값 |\n|---|---|\n| a | 1 |"
    if "느리게" in text:
        return "", "천천히 " * 60
    return "질문을 이해함", f"안녕하세요! '{text[:30]}'에 대한 답입니다."


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/v1/models":
            return self._json({"data": [{"id": m, "max_model_len": 32768} for m in MODELS]})
        if self.path == "/health/liveliness" and STATE["litellm"]:
            b = b'"I\'m alive!"'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            return self.wfile.write(b)
        if self.path == "/version" and not STATE["litellm"]:
            return self._json({"version": "0.9.0"})
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        LOG.append({"path": self.path, "body": body})
        if self.path == "/v1/embeddings":
            inp = body["input"] if isinstance(body["input"], list) else [body["input"]]
            return self._json({"data": [{"index": i, "embedding": [0.1] * 1024} for i, _ in enumerate(inp)]})
        if self.path == "/v1/images/generations":
            if STATE["litellm"] and "response_format" in body:
                return self._json({"error": {"message": "litellm.UnsupportedParamsError: Setting response_format is not "
                                             "supported by openai, z-image. To drop it from the call, set "
                                             "`litellm.drop_params = True`.. Received Model Group=Z-Image-Server",
                                             "type": None, "param": None, "code": "400"}}, 400)
            if STATE["litellm"]:
                return self._json({"data": [{"url": "data:image/png;base64," + base64.b64encode(png()).decode()}]})
            return self._json({"data": [{"b64_json": base64.b64encode(png()).decode()}]})
        if self.path != "/v1/chat/completions":
            return self._json({"error": "not found"}, 404)
        model, msgs = body["model"], body["messages"]
        tool_names = [t["function"]["name"] for t in body.get("tools") or []]
        if tool_names and STATE["no_tools"]:
            return self._json({"error": {"message": '"auto" tool choice requires --enable-auto-tool-choice and --tool-call-parser to be set'}}, 400)
        if "read_file" in tool_names or (STATE["no_tools"] and "<tool_call>" in str(msgs[0].get("content"))):
            kind, val = agent_reply(msgs)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            if kind == "text":
                deltas = [{"content": "<think>다음 할 일 결정</think>"}] + [{"content": val[i:i + 8]} for i in range(0, len(val), 8)]
                fin = "stop"
            elif tool_names:
                name, args = val
                a = json.dumps(args, ensure_ascii=False)
                deltas = [{"content": "확인해 보겠습니다."},
                          {"tool_calls": [{"index": 0, "id": f"call_{len(msgs)}", "function": {"name": name, "arguments": a[:10]}}]},
                          {"tool_calls": [{"index": 0, "function": {"arguments": a[10:]}}]}]
                fin = "tool_calls"
            else:
                name, args = val
                txt = "확인해 보겠습니다.\n<tool_call>\n" + json.dumps({"name": name, "arguments": args}, ensure_ascii=False) + "\n</tool_call>"
                deltas = [{"content": txt[i:i + 12]} for i in range(0, len(txt), 12)]
                fin = "stop"
            for d in deltas:
                self.wfile.write(f"data: {json.dumps({'choices': [{'delta': d}]}, ensure_ascii=False)}\n\n".encode())
            self.wfile.write(f'data: {{"choices":[{{"delta":{{}},"finish_reason":"{fin}"}}]}}\n\ndata: [DONE]\n\n'.encode())
            return
        if any(n.startswith("mcp_") for n in tool_names):      # 대화 탭 + MCP 도구
            last_user = max(i for i, m in enumerate(msgs) if m["role"] == "user")
            results = [m for m in msgs[last_user:] if m["role"] == "tool"]
            if "모델 구조" in str(msgs[last_user]["content"]):    # 스킬 읽기 → Simulink 도구 → 답
                plan = [("read_skill", {"name": "model-overview-skill"}), ("mcp_matlab_model_overview", {"model": "vdp"})]
                if len(results) < len(plan):
                    n, a = plan[len(results)]
                    deltas = [{"tool_calls": [{"index": 0, "id": f"s{len(results)}",
                                               "function": {"name": n, "arguments": json.dumps(a)}}]}]
                    fin = "tool_calls"
                else:
                    deltas = [{"content": "요약: " + results[-1]["content"]}]
                    fin = "stop"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for d in deltas:
                    self.wfile.write(f"data: {json.dumps({'choices': [{'delta': d}]}, ensure_ascii=False)}\n\n".encode())
                self.wfile.write(f'data: {{"choices":[{{"delta":{{}},"finish_reason":"{fin}"}}]}}\n\ndata: [DONE]\n\n'.encode())
                return
            if "더해" in str(msgs[last_user]["content"]):
                if not results:
                    deltas = [{"content": "계산해 볼게요."},
                              {"tool_calls": [{"index": 0, "id": "m1", "function": {"name": "mcp_calc_add",
                                                                                   "arguments": '{"a": 2, "b": 3}'}}]}]
                    fin = "tool_calls"
                else:
                    deltas = [{"content": f"결과는 {results[-1]['content']}입니다."}]
                    fin = "stop"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for d in deltas:
                    self.wfile.write(f"data: {json.dumps({'choices': [{'delta': d}]}, ensure_ascii=False)}\n\n".encode())
                self.wfile.write(f'data: {{"choices":[{{"delta":{{}},"finish_reason":"{fin}"}}]}}\n\ndata: [DONE]\n\n'.encode())
                return
            body["tools"] = None
        if body.get("tools"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for d in ({"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "get_time", "arguments": ""}}]},
                      {"tool_calls": [{"index": 0, "function": {"arguments": "{}"}}]}):
                self.wfile.write(f"data: {json.dumps({'choices': [{'delta': d}]})}\n\n".encode())
            self.wfile.write(b'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}\n\ndata: [DONE]\n\n')
            return
        think, ans = answer_for(model, msgs)
        if not body.get("stream"):
            return self._json({"choices": [{"message": {"content": ans}, "finish_reason": "stop"}]})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        pieces = (["<think>", think, "</think>"] if think else []) + [ans[i:i + 6] for i in range(0, len(ans), 6)]
        slow = "천천히" in ans
        try:
            for p in pieces:
                self.wfile.write(f"data: {json.dumps({'choices': [{'delta': {'content': p}}]}, ensure_ascii=False)}\n\n".encode())
                self.wfile.flush()
                time.sleep(0.05 if slow else 0.005)
            self.wfile.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
        except (BrokenPipeError, ConnectionResetError):
            pass


def start(port=0):
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


if __name__ == "__main__":
    import sys
    s, u = start(int(sys.argv[1]) if len(sys.argv) > 1 else 8765)
    print(u, flush=True)
    while True:
        time.sleep(3600)
