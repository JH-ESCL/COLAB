"""ADDi+ 실행 진입점.

  ADDi+.exe                 앱 창(Edge WebView2)으로 실행. 창을 못 띄우면 기본 브라우저로 연다.
  ADDi+.exe --browser       브라우저로 열기
  ADDi+.exe --serve-only    서버만 실행(테스트용). --port N 으로 포트 지정
  ADDi+.exe --smoke-test    서버를 띄워 화면·API가 응답하는지 확인 후 종료(CI용)
  ADDi+.exe --run-python 파일.py [인자...]
                            PC에 파이썬이 없어도 ADDi+ 안의 파이썬으로 스크립트를 실행(코딩 탭에서 사용)
"""
from __future__ import annotations

import argparse
import os
import runpy
import sys
import time
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def _fix_stdio():
    # --windowed exe에서는 stdout/stderr가 None이라 print가 터진다
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))


def run_python(argv: list[str]) -> int:
    script = argv[0]
    sys.argv = argv
    sys.path.insert(0, str(Path(script).resolve().parent))
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    return 0


def smoke_test() -> int:
    import json
    import tempfile
    import urllib.request
    os.environ.setdefault("ADDI_HOME", tempfile.mkdtemp(prefix="addi_smoke_"))
    import server
    core, srv, url = server.start()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    html = opener.open(url, timeout=10).read().decode("utf-8")
    assert core.token in html and "ADDi+" in html, "index.html"
    req = urllib.request.Request(url + "api/state", headers={"X-ADDi-Token": core.token})
    st = json.loads(opener.open(req, timeout=10).read())
    assert any(t["id"] == "chat" for t in st["tabs"]), "tabs"
    for f in ("app.js", "style.css", "sdk.js"):
        opener.open(url + "static/" + f, timeout=10).read()
    srv.shutdown()
    print("SMOKE OK", len(st["tabs"]), "tabs")
    return 0


def main() -> int:
    _fix_stdio()
    if len(sys.argv) > 2 and sys.argv[1] == "--run-python":
        return run_python(sys.argv[2:])
    ap = argparse.ArgumentParser(prog="ADDi+")
    ap.add_argument("--serve-only", action="store_true")
    ap.add_argument("--browser", action="store_true")
    ap.add_argument("--smoke-test", action="store_true")
    ap.add_argument("--port", type=int, default=0)
    a = ap.parse_args()
    if a.smoke_test:
        return smoke_test()
    import server
    from store import AUTHOR, VERSION
    core, srv, url = server.start(port=a.port)
    if a.serve_only:
        print(url, flush=True)
        print("TOKEN", core.token, flush=True)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            return 0
    if not a.browser:
        try:
            import webview  # pywebview (Windows: Edge WebView2)
            webview.create_window(f"ADDi+  ·  제작: {AUTHOR}", url, width=1320, height=860, min_size=(900, 600),
                                  text_select=True)
            webview.start(private_mode=False, storage_path=str(core.home / "webview"))
            return 0
        except Exception as e:  # noqa: BLE001 — WebView2 런타임이 없으면 브라우저로
            print("webview 실패, 브라우저로 엽니다:", e)
    webbrowser.open(url)
    print(f"ADDi+ {VERSION} — {url}")
    # 브라우저 모드: 화면이 2분 넘게 신호를 보내지 않으면(탭을 닫으면) 스스로 종료
    t0 = time.time()
    try:
        while True:
            time.sleep(5)
            last = core.last_ping or t0
            if time.time() - last > (180 if not core.last_ping else 150):
                return 0
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
