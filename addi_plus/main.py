"""ADDi+ 실행 진입점.

  ADDi+.exe                 앱 창(Edge WebView2)으로 실행. 창을 못 띄우면 Edge(없으면 Chrome)의 앱 창으로,
                            둘 다 없을 때만 기본 브라우저로 연다. (기본 브라우저가 IE인 PC에서 IE로 가지 않도록)
                            WebView2가 설치되지 않은 PC는 exe 옆에 'WebView2' 폴더(Fixed Version 런타임)를 두면 그것을 쓴다.
  ADDi+.exe --browser       브라우저(Edge/Chrome 앱 창)로 열기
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
import threading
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


# ---------------------------------------------------------------- 앱 창 (WebView2)
WATCH_SEC = 30      # 이 시간 안에 화면이 서버에 신호를 보내지 않으면 흰 창으로 보고 브라우저로 바꾼다


def startup_log(home: Path, msg: str):
    """%LOCALAPPDATA%\\ADDi+\\logs\\startup.log — 흰 화면 등 실행 문제를 확인할 때 이 파일을 받는다."""
    try:
        d = home / "logs"
        d.mkdir(exist_ok=True)
        p = d / "startup.log"
        if p.is_file() and p.stat().st_size > 200_000:
            p.write_text("", encoding="utf-8")
        with p.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def _webview2_registered() -> bool:
    """pywebview와 같은 방법(레지스트리)으로 WebView2 런타임을 찾는다."""
    try:
        import winreg
    except ImportError:
        return False
    key = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for hive, sub in (("HKEY_CURRENT_USER", rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{key}"),
                      ("HKEY_LOCAL_MACHINE", rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{key}")):
        try:
            with winreg.OpenKey(getattr(winreg, hive), sub) as k:
                v = str(winreg.QueryValueEx(k, "pv")[0])
                if v and v != "0.0.0.0":
                    return True
        except OSError:
            continue
    return False


def _webview2_folder() -> str:
    """레지스트리에 없어도 설치 폴더에 WebView2가 있으면 그 폴더(버전 폴더)를 돌려준다."""
    def ver(p: Path):
        try:
            return tuple(int(x) for x in p.name.split("."))
        except ValueError:
            return (0,)
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if not base:
            continue
        app = Path(base) / "Microsoft" / "EdgeWebView" / "Application"
        found = sorted((d for d in app.glob("*") if (d / "msedgewebview2.exe").is_file()), key=ver)
        if found:
            return str(found[-1])
    return ""


def _exe_dir() -> Path:
    return Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent


def _bundled_webview2_folder() -> str:
    """설치 없이 쓰는 WebView2 Fixed Version 런타임 폴더를 찾는다.

    찾는 곳(앞에서부터): 환경 변수 ADDI_WEBVIEW2, exe 옆 'WebView2' 폴더, exe 옆
    'Microsoft.WebView2.FixedVersionRuntime.*' 폴더. 폴더 바로 아래나 한 단계 아래에 msedgewebview2.exe가 있으면 된다.
    """
    cands: list[Path] = []
    env = os.environ.get("ADDI_WEBVIEW2", "").strip().strip('"')
    if env:
        cands.append(Path(env))
    d = _exe_dir()
    cands.append(d / "WebView2")
    cands += sorted(d.glob("Microsoft.WebView2.FixedVersionRuntime.*"), reverse=True)
    for c in cands:
        found = ""
        if (c / "msedgewebview2.exe").is_file():
            found = str(c)
        elif c.is_dir():
            subs = sorted((x for x in c.iterdir() if (x / "msedgewebview2.exe").is_file()), reverse=True)
            found = str(subs[0]) if subs else ""
        if found and _microsoft_signed(Path(found) / "msedgewebview2.exe"):
            return found
    return ""


def _microsoft_signed(exe: Path) -> bool:
    """exe 옆 폴더는 다른 사람이 파일을 바꿔 넣을 수 있으므로, Microsoft 서명이 유효할 때만 쓴다."""
    if os.name != "nt":
        return True
    import subprocess
    lit = str(exe).replace("'", "''")
    cmd = (f"$s = Get-AuthenticodeSignature -LiteralPath '{lit}'; "
           "if ($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -match 'O=Microsoft Corporation') "
           "{ 'ok' } else { 'bad:' + $s.Status }")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True,
                           text=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return False
    return r.stdout.strip() == "ok"


# ---------------------------------------------------------------- WebView2가 없을 때: Edge/Chrome 앱 창
_APP_BROWSERS = (
    ("Edge", "msedge.exe", ("Microsoft", "Edge", "Application")),
    ("Chrome", "chrome.exe", ("Google", "Chrome", "Application")),
)


def _app_paths_lookup(exe: str) -> str:
    """레지스트리 App Paths에 등록된 실행 파일 경로."""
    try:
        import winreg
    except ImportError:
        return ""
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as k:
                v = str(winreg.QueryValueEx(k, "")[0]).strip('"')
                if v and Path(v).is_file():
                    return v
        except OSError:
            continue
    return ""


def find_app_browser() -> tuple[str, str]:
    """앱 창(--app)을 열 수 있는 브라우저. (이름, exe 경로), 없으면 ("", "")."""
    bases = [os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    for name, exe, subs in _APP_BROWSERS:
        for base in bases:
            if not base:
                continue
            p = Path(base).joinpath(*subs, exe)
            if p.is_file():
                return name, str(p)
        found = _app_paths_lookup(exe)
        if found:
            return name, found
    return "", ""


def open_browser(home: Path, url: str) -> str:
    """Edge/Chrome 앱 창(주소창 없는 창)으로 연다. 둘 다 없으면 기본 브라우저. 연 것의 이름을 돌려준다."""
    name, exe = find_app_browser() if os.name == "nt" else ("", "")
    if exe:
        import subprocess
        prof = home / "appwindow"      # 별도 프로필: 이미 열린 Edge 창에 탭으로 붙지 않고 독립된 앱 창으로 뜬다
        args = [exe, f"--app={url}", f"--user-data-dir={prof}", "--window-size=1320,860",
                "--no-first-run", "--no-default-browser-check"]
        try:
            subprocess.Popen(args, close_fds=True, creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
            startup_log(home, f"{name} 앱 창으로 엽니다: {exe}")
            return name
        except OSError as e:
            startup_log(home, f"{name} 앱 창 실패 → 기본 브라우저: {e}")
    else:
        startup_log(home, "Edge·Chrome을 찾지 못해 기본 브라우저로 엽니다")
    webbrowser.open(url)
    return "default"


def ask_save_path(webview, win, name: str):
    """'다른 이름으로 저장' 창. 고른 경로, 취소면 None."""
    safe = "".join("_" if c in '\\/:*?"<>|' else c for c in Path(name).name).strip(" .") or "파일"
    ext = Path(safe).suffix.lower()
    types = ((f"{ext[1:].upper()} file (*{ext})", "All files (*.*)") if ext and ext[1:].isalnum() else ("All files (*.*)",))
    kind = getattr(getattr(webview, "FileDialog", None), "SAVE", None) or webview.SAVE_DIALOG
    down = Path.home() / "Downloads"
    try:
        r = win.create_file_dialog(kind, directory=str(down if down.is_dir() else Path.home()),
                                   save_filename=safe, file_types=types)
    except ValueError:            # 파일 형식 표기를 못 읽는 버전
        r = win.create_file_dialog(kind, directory=str(down if down.is_dir() else Path.home()), save_filename=safe)
    if not r:
        return None
    p = r if isinstance(r, str) else r[0]
    if ext and not Path(p).suffix:
        p += ext
    return p


def ask_folder(webview, win):
    """'폴더 선택' 창 (문서 검색 앱). 고른 경로, 취소면 None."""
    kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None) or webview.FOLDER_DIALOG
    r = win.create_file_dialog(kind, directory=str(Path.home()))
    if not r:
        return None
    return r if isinstance(r, str) else r[0]


MEDIA_TYPES = ("Media files (*.mp4;*.mov;*.m4v;*.mkv;*.avi;*.webm;*.wmv;*.mpg;*.mpeg;*.ts;*.mts;*.3gp;"
               "*.mp3;*.wav;*.m4a;*.aac;*.flac;*.ogg;*.opus;*.wma;*.png;*.jpg;*.jpeg;*.gif;*.bmp;*.webp;*.tif;*.tiff)",
               "All files (*.*)")


def ask_open_files(webview, win):
    """'파일 열기' 창, 여러 개 고르기 (동영상 편집 앱). 고른 경로 목록, 취소면 None."""
    kind = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or webview.OPEN_DIALOG
    vids = Path.home() / "Videos"
    start = str(vids if vids.is_dir() else Path.home())
    try:
        r = win.create_file_dialog(kind, directory=start, allow_multiple=True, file_types=MEDIA_TYPES)
    except ValueError:            # 파일 형식 표기를 못 읽는 버전
        r = win.create_file_dialog(kind, directory=start, allow_multiple=True)
    if not r:
        return None
    return [r] if isinstance(r, str) else list(r)


def open_window(core, url: str, version: str) -> str:
    """앱 창으로 연다. 창이 정상적으로 쓰이다 닫히면 "closed", 브라우저로 바꿔야 하면 "fallback"."""
    home = core.home
    flag = home / "use_browser"
    if flag.exists():
        startup_log(home, "이전에 앱 창이 표시되지 않아 브라우저로 엽니다 (정보 탭의 '앱 창으로 다시 시도'로 해제)")
        core.window_note = "browser_saved"
        return "fallback"
    try:
        import webview  # pywebview (Windows: Edge WebView2)
        if os.name == "nt":
            if not _webview2_registered():
                folder = _webview2_folder()
                startup_log(home, f"WebView2 레지스트리 없음 → 설치 폴더 {folder or '(없음)'}")
                if not folder:
                    folder = _bundled_webview2_folder()
                    startup_log(home, f"exe 옆 WebView2 폴더(Fixed Version) {folder or '(없음)'}")
                if folder:
                    webview.settings["WEBVIEW2_RUNTIME_PATH"] = folder
            import webview.platforms.winforms as wf   # 여기서 화면 엔진이 정해진다
            startup_log(home, f"ADDi+ {version} · 화면 엔진: {wf.renderer}")
            if wf.renderer != "edgechromium":     # IE(MSHTML) 엔진은 ADDi+ 화면을 못 그려 흰 창이 된다
                core.window_note = "no_webview2"
                return "fallback"
        win = webview.create_window(f"ADDi+  v{version}", url, width=1320, height=860, min_size=(420, 360),
                                    text_select=True)
        state = {"fallback": False}

        def watch():
            t0 = time.time()
            while time.time() - t0 < WATCH_SEC:
                if core.last_ping:
                    startup_log(home, f"화면 정상 표시 ({time.time() - t0:.1f}초)")
                    return
                time.sleep(0.5)
            startup_log(home, f"{WATCH_SEC}초 동안 화면 신호 없음(흰 창) → 브라우저로 전환")
            state["fallback"] = True
            core.window_note = "white_window"
            try:
                flag.write_text("앱 창이 표시되지 않아 브라우저로 엽니다. 이 파일을 지우면 다시 앱 창을 시도합니다.",
                                encoding="utf-8")
            except OSError:
                pass
            try:
                win.destroy()
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=watch, daemon=True).start()
        core.save_dialog = lambda name: ask_save_path(webview, win, name)
        core.folder_dialog = lambda: ask_folder(webview, win)
        core.open_dialog = lambda: ask_open_files(webview, win)
        try:
            webview.settings["ALLOW_DOWNLOADS"] = True     # 그 밖의 다운로드도 WebView2가 받도록
        except Exception:  # noqa: BLE001
            pass
        webview.start(private_mode=False, storage_path=str(home / "webview"))
        return "fallback" if state["fallback"] else "closed"
    except Exception as e:  # noqa: BLE001 — WebView2·.NET이 없거나 막혀 있으면 브라우저로
        startup_log(home, f"앱 창 실패 → 브라우저: {type(e).__name__}: {e}")
        core.window_note = "no_webview2"
        return "fallback"


def smoke_test() -> int:
    import json
    import tempfile
    import urllib.error
    import urllib.request
    os.environ.setdefault("ADDI_HOME", tempfile.mkdtemp(prefix="addi_smoke_"))
    import server
    core, srv, url = server.start()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    html = opener.open(core.launch_url(url), timeout=10).read().decode("utf-8")
    assert core.token in html and "ADDi+" in html, "index.html"
    try:        # 1회용 코드는 다시 쓸 수 없고, 코드 없이는 토큰이 든 첫 화면이 열리지 않는다
        opener.open(url, timeout=10).read()
        raise AssertionError("index without code")
    except urllib.error.HTTPError as e:
        assert e.code == 403, "index without code"
    req = urllib.request.Request(url + "api/state", headers={"X-ADDi-Token": core.token})
    st = json.loads(opener.open(req, timeout=10).read())
    assert any(t["id"] == "chat" for t in st["tabs"]), "tabs"
    for f in ("app.js", "style.css", "sdk.js"):
        opener.open(url + "static/" + f, timeout=10).read()
    srv.shutdown()
    import docgen        # 슬라이드·Word 만들기: python-pptx·python-docx 기본 서식 파일이 exe 안에 있어야 함
    sample = "# 점검\n부제\n\n---\n## 하나\n- **요점**\n> 발표자 메모\n\n| a | b |\n|---|---|\n| 1 | 2,000 |\n> 차트: 막대"
    for fmt in docgen.BUILDERS:
        try:
            data, heads = docgen.build(fmt, sample)
        except RuntimeError as e:          # 이 PC에 한글 글꼴이 없으면 PDF만 건너뜀
            if fmt != "pdf" or os.name == "nt":     # Windows에는 맑은 고딕이 있으므로 PDF도 꼭 만들어져야 함
                raise
            print("PDF 건너뜀:", e)
            continue
        assert heads and data[:4] in (b"PK\x03\x04", b"%PDF") or fmt in ("md", "csv"), fmt
        print("doc", fmt, len(data))
    import docsearch     # 문서 검색: numpy·sqlite가 exe 안에서 동작하는지, 기본 앱이 깔렸는지
    assert any(t["id"] == "docsearch" for t in st["tabs"]), "docsearch app"
    d = Path(tempfile.mkdtemp(prefix="addi_docs_"))
    (d / "규정.txt").write_text("출장비 한도는 하루 10만 원입니다.\n숙박비는 실비로 정산합니다.", encoding="utf-8")
    idx = docsearch.DocIndex(Path(tempfile.mkdtemp(prefix="addi_docsdb_")))
    idx.add_root(str(d))
    stats = idx.scan()
    hits = idx.search("출장비 한도")
    assert stats["updated"] == 1 and hits and "10만" in hits[0].text, "docsearch"
    idx.close()
    print("docsearch", stats["updated"], len(hits))
    import videoedit     # 동영상 편집: exe 안의 ffmpeg으로 MP4가 실제로 만들어지는지, 기본 앱이 깔렸는지
    assert any(t["id"] == "videoedit" for t in st["tabs"]), "videoedit app"
    vd = Path(tempfile.mkdtemp(prefix="addi_video_"))
    ve = videoedit.VideoEditor(vd)
    job = ve.start_render({"width": 320, "height": 180, "fps": 15, "format": "mp4",
                           "clips": [{"media": "color:#5b4cf0", "out": 1}]}, [], str(vd / "smoke.mp4"))
    t0 = time.time()
    while ve.job_public(job["id"])["state"] == "running" and time.time() - t0 < 60:
        time.sleep(0.2)
    jr = ve.job_public(job["id"])
    assert jr["state"] == "done" and (vd / "smoke.mp4").read_bytes()[4:8] == b"ftyp", ("videoedit", jr.get("error"))
    print("videoedit", videoedit.ffmpeg_exe(), jr["size"])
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
    ap.add_argument("--tab", default="", help="처음에 열 탭(앱 id). 예: 바로가기로 특정 앱 열기")
    a = ap.parse_args()
    if a.smoke_test:
        return smoke_test()
    import server
    from store import VERSION
    core, srv, url = server.start(port=a.port)
    if a.serve_only:
        print(core.launch_url(url), flush=True)
        print("TOKEN", core.token, flush=True)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            return 0
    tab = ("#tab=" + "".join(c for c in a.tab if c.isalnum() or c in "-_")) if a.tab else ""
    # 여는 곳마다 새 1회용 코드(앱 창이 실패해 브라우저로 넘어가도 열리도록)
    if not a.browser and open_window(core, core.launch_url(url) + tab, VERSION) == "closed":
        return 0
    open_browser(core.home, core.launch_url(url) + tab)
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
