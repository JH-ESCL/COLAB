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


def _attach_std():
    """--windowed exe는 sys.stdout이 None이다. 부모가 넘겨 준 파이프(명령 실행 결과)가 있으면 연결한다."""
    if os.name != "nt":
        return
    try:
        import ctypes
        import msvcrt
        k32 = ctypes.windll.kernel32
        k32.GetStdHandle.restype = ctypes.c_void_p
        for num, name, flag, mode in ((-10, "stdin", os.O_RDONLY, "r"), (-11, "stdout", os.O_WRONLY, "w"),
                                      (-12, "stderr", os.O_WRONLY, "w")):
            if getattr(sys, name) is not None:
                continue
            h = k32.GetStdHandle(num)
            if not h or h == ctypes.c_void_p(-1).value:
                continue
            try:
                fd = msvcrt.open_osfhandle(h, flag)
                setattr(sys, name, open(fd, mode, encoding="utf-8", errors="replace", buffering=1, closefd=False))
            except OSError:
                continue
    except Exception:  # noqa: BLE001
        pass


_PY_FLAGS = {"-u", "-B", "-E", "-s", "-S", "-I", "-O", "-OO", "-q", "-b", "-bb", "-d", "-v"}


def _pylibs_setup() -> tuple[Path, str]:
    """설치한 외부 라이브러리 폴더를 sys.path에 넣는다. (폴더, 사내 PyPI 주소)"""
    import json
    import site
    from store import app_home
    home = app_home()
    lib = home / "pylibs"
    lib.mkdir(exist_ok=True)
    before = list(sys.path)
    site.addsitedir(str(lib))          # .pth 파일(pywin32 등)도 처리
    added = [p for p in sys.path if p not in before]
    sys.path[:] = added + before       # 사용자가 설치한 버전이 exe에 든 버전보다 먼저
    try:
        index = json.loads((home / "config.json").read_text(encoding="utf-8")).get("pip_index") or ""
    except (OSError, ValueError):
        index = ""
    return home, index


def _frozen_pip_fix():
    """exe(PyInstaller) 안의 pip: distlib이 PyInstaller 모듈 로더를 몰라 실패하므로 일반 폴더 방식으로 등록."""
    try:
        import pip._vendor.distlib as dl
        from pip._vendor.distlib import resources
        resources.register_finder(dl.__loader__, resources.ResourceFinder)
    except Exception:  # noqa: BLE001
        pass


def run_python(argv: list[str]) -> int:
    """python 대신: run-python 파일.py 인자… / -c 코드 / -m 모듈 / --version"""
    _attach_std()
    _fix_stdio()
    # 스크립트가 subprocess로 sys.executable(=ADDiPlus.exe)을 다시 부르면 앱 창 대신 파이썬으로 동작하게
    os.environ["ADDI_AS_PYTHON"] = "1"
    while argv and (argv[0] in _PY_FLAGS or argv[0] in ("-X", "-W")):   # python -u … 같은 옵션은 무시
        argv = argv[2:] if argv[0] in ("-X", "-W") else argv[1:]
    try:
        home, index = _pylibs_setup()
    except Exception:  # noqa: BLE001
        home, index = None, ""
    if home and len(argv) > 1 and argv[0] == "-m" and argv[1] == "pip":
        import pylibs
        if getattr(sys, "frozen", False):
            _frozen_pip_fix()
        argv = argv[:2] + pylibs.adjust_pip_argv(argv[2:], home, index)
    if argv and argv[0] in ("--version", "-V"):
        print("Python " + sys.version.split()[0])
        return 0
    try:
        if argv and argv[0] == "-c":
            sys.argv = ["-c"] + argv[2:]
            sys.path.insert(0, os.getcwd())
            exec(compile(argv[1] if len(argv) > 1 else "", "<string>", "exec"), {"__name__": "__main__"})
        elif argv and argv[0] == "-m":
            sys.argv = argv[1:]
            sys.path.insert(0, os.getcwd())
            runpy.run_module(argv[1], run_name="__main__", alter_sys=True)
        elif argv:
            script = argv[0]
            sys.argv = argv
            sys.path.insert(0, str(Path(script).resolve().parent))
            runpy.run_path(script, run_name="__main__")
        else:
            print("ADDi+ 내장 Python: 대화형 실행은 지원하지 않습니다. 파일이나 -c 코드를 주세요.", file=sys.stderr)
            return 2
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    except BaseException:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        return 1
    finally:
        for f in (sys.stdout, sys.stderr):
            try:
                f.flush()
            except Exception:  # noqa: BLE001
                pass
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
    if len(sys.argv) > 1 and sys.argv[1] == "--run-python":
        return run_python(sys.argv[2:])
    if os.environ.get("ADDI_AS_PYTHON") == "1" and getattr(sys, "frozen", False):
        return run_python(sys.argv[1:])     # 내장 파이썬 안에서 sys.executable을 다시 부른 경우
    _fix_stdio()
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
