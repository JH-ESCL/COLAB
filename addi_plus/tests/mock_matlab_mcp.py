"""테스트용 'MATLAB MCP Server' 대역(MATLAB 없이). 실제 서버와 같은 명령줄 인자와 도구 이름을 흉내 낸다.
  --matlab-root=…  --extension-file=…(여러 번)  --matlab-display-mode=…  --matlab-session-mode=…
기본 도구 5개 + extension 파일(tools.json)의 tools 배열을 그대로 노출한다."""
import json
import sys

ARGS = {}
EXT_TOOLS = []
for a in sys.argv[1:]:
    if a.startswith("--") and "=" in a:
        k, v = a[2:].split("=", 1)
        ARGS.setdefault(k, []).append(v)
for f in ARGS.get("extension-file", []):
    with open(f, encoding="utf-8") as fh:
        EXT_TOOLS += json.load(fh)["tools"]

CORE = [{"name": n, "description": d, "inputSchema": {"type": "object", "properties": p, "required": list(p)}} for n, d, p in [
    ("detect_matlab_toolboxes", "설치된 MATLAB과 툴박스 확인", {}),
    ("check_matlab_code", "MATLAB 코드 검사", {"script_path": {"type": "string"}}),
    ("evaluate_matlab_code", "MATLAB 코드 실행", {"code": {"type": "string"}, "project_path": {"type": "string"}}),
    ("run_matlab_file", "MATLAB 파일 실행", {"script_path": {"type": "string"}}),
    ("run_matlab_test_file", "MATLAB 테스트 실행", {"script_path": {"type": "string"}}),
]]


def result(name, a):
    if name == "detect_matlab_toolboxes":
        return f"MATLAB root: {ARGS.get('matlab-root', ['(PATH)'])[0]}\nSimulink Version 24.2\nSimulink Test Version 24.2"
    if name == "evaluate_matlab_code":
        return f">> {a.get('code')}\nans =\n     4"
    if name == "model_overview":
        return f"Model '{a.get('model', '?')}': 9 blocks, 2 subsystems, solver ode45, StopTime 20"
    return f"{name} 완료"


def handle(m):
    if "id" not in m:
        return None
    meth, p = m.get("method"), m.get("params") or {}
    if meth == "initialize":
        r = {"protocolVersion": p.get("protocolVersion"), "capabilities": {"tools": {}},
             "serverInfo": {"name": "matlab-mcp-server(mock)", "version": "0.0"}}
    elif meth == "tools/list":
        r = {"tools": CORE + EXT_TOOLS}
    elif meth == "tools/call":
        r = {"content": [{"type": "text", "text": result(p.get("name"), p.get("arguments") or {})}]}
    else:
        return {"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32601, "message": "no method"}}
    return {"jsonrpc": "2.0", "id": m["id"], "result": r}


for line in sys.stdin:
    if line.strip():
        out = handle(json.loads(line))
        if out is not None:
            sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
            sys.stdout.flush()
