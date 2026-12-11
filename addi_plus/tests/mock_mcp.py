"""테스트용 MCP 서버. 기본은 stdio, `--http 포트`면 Streamable HTTP(JSON 응답)로 동작한다.
도구: add(a, b), echo(text)."""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOOLS = [
    {"name": "add", "description": "두 수를 더한다", "inputSchema": {
        "type": "object", "properties": {"a": {"type": "number"}, "b": {"type": "number"}}, "required": ["a", "b"]}},
    {"name": "echo", "description": "글을 그대로 돌려준다", "inputSchema": {
        "type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
]


def handle(m: dict):
    if "id" not in m:
        return None
    meth, p = m.get("method"), m.get("params") or {}
    if meth == "initialize":
        r = {"protocolVersion": p.get("protocolVersion"), "capabilities": {"tools": {}},
             "serverInfo": {"name": "mock-calc", "version": "0.1"}, "instructions": "계산은 calc 도구로 하세요."}
    elif meth == "tools/list":
        r = {"tools": TOOLS}
    elif meth == "tools/call":
        a = p.get("arguments") or {}
        if p.get("name") == "add":
            r = {"content": [{"type": "text", "text": str(a.get("a", 0) + a.get("b", 0))}]}
        elif p.get("name") == "echo":
            r = {"content": [{"type": "text", "text": str(a.get("text", ""))}]}
        else:
            return {"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32602, "message": "unknown tool"}}
    elif meth == "ping":
        r = {}
    else:
        return {"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32601, "message": "no method"}}
    return {"jsonrpc": "2.0", "id": m["id"], "result": r}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        out = handle(json.loads(self.rfile.read(n)))
        if out is None:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Mcp-Session-Id", "s1")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_DELETE(self):
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()


def http_server(port=0):
    import threading
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/mcp"


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--http":
        ThreadingHTTPServer(("127.0.0.1", int(sys.argv[2])), H).serve_forever()
    print("mock mcp ready", file=sys.stderr, flush=True)
    for line in sys.stdin:
        if line.strip():
            out = handle(json.loads(line))
            if out is not None:
                sys.stdout.write(json.dumps(out) + "\n")
                sys.stdout.flush()
