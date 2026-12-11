"""코딩 탭에서 쓰는 외부 파이썬 라이브러리(pip) 관리.

라이브러리는 모두 <데이터 폴더>/pylibs 한 곳에 설치한다 (pip install --target).
  - ADDi+ 내장 파이썬: run_python이 이 폴더를 sys.path에 넣는다. pip도 exe 안에 들어 있다.
  - PC에 설치된 파이썬: 코딩 탭 명령에 PYTHONPATH로 이 폴더를 넣는다.
인터넷이 막힌 PC는 .whl 파일이 든 폴더(공유 폴더 등)를 지정해 오프라인으로 설치할 수 있고,
사내 PyPI 미러 주소(pip_index)도 정할 수 있다.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

PIP_FLAGS = ["--disable-pip-version-check", "--no-input", "--root-user-action=ignore"]
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def lib_dir(home: Path) -> Path:
    d = Path(home) / "pylibs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def installed(home: Path) -> list[dict]:
    out = []
    for di in sorted(lib_dir(home).glob("*.dist-info")):
        meta = {}
        try:
            for line in (di / "METADATA").read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.strip():
                    break
                k, _, v = line.partition(":")
                if k in ("Name", "Version", "Summary") and k not in meta:
                    meta[k] = v.strip()
        except OSError:
            continue
        if meta.get("Name"):
            out.append({"name": meta["Name"], "version": meta.get("Version", ""), "summary": meta.get("Summary", "")})
    return sorted(out, key=lambda x: x["name"].lower())


def remove(home: Path, name: str) -> bool:
    """pip은 --target 폴더의 제거를 못 하므로 RECORD를 보고 직접 지운다."""
    root = lib_dir(home).resolve()
    want = _norm(name)
    for di in root.glob("*.dist-info"):
        if _norm(di.name[: -len(".dist-info")].rsplit("-", 1)[0]) != want:
            continue
        dirs = set()
        try:
            rec = (di / "RECORD").read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            rec = []
        for line in rec:
            rel = line.split(",")[0].strip()
            if not rel:
                continue
            p = (root / rel).resolve()
            if root not in p.parents:          # 폴더 밖은 건드리지 않음
                continue
            try:
                p.unlink()
            except OSError:
                pass
            dirs.add(p.parent)
        shutil.rmtree(di, ignore_errors=True)
        for d in sorted(dirs, key=lambda x: len(x.parts), reverse=True):   # 비게 된 폴더 정리
            while d != root and root in d.parents:
                if (d / "__pycache__").is_dir() and len(list(d.iterdir())) == 1:
                    shutil.rmtree(d / "__pycache__", ignore_errors=True)
                try:
                    d.rmdir()
                except OSError:
                    break
                d = d.parent
        return True
    return False


def install_args(home: Path, packages: list[str], index: str = "", links: str = "", binary_only: bool = True) -> list[str]:
    """pip install 인자. links(폴더)만 있고 index가 없으면 그 폴더에서만(오프라인) 찾는다."""
    a = ["install", "--target", str(lib_dir(home)), "--upgrade", *PIP_FLAGS]
    if binary_only:
        a.append("--only-binary=:all:")     # 컴파일러 없는 PC: 빌드가 필요한 원본 패키지는 받지 않음
    if index:
        a += ["--index-url", index]
        host = re.sub(r"^\w+://", "", index).split("/")[0].split(":")[0]
        if host and index.startswith("http://"):
            a += ["--trusted-host", host]
    if links:
        a += ["--find-links", links]
        if not index:
            a.append("--no-index")
    return a + packages


def adjust_pip_argv(argv: list[str], home: Path, index: str = "") -> list[str]:
    """내장 파이썬의 `pip …`: 설치는 pylibs로, 목록·정보는 pylibs 기준으로 바꾼다."""
    if not argv:
        return argv
    cmd, rest = argv[0], argv[1:]
    has = lambda *opts: any(x == o or x.startswith(o + "=") for x in rest for o in opts)  # noqa: E731
    if cmd == "install" and not has("--target", "-t", "--prefix", "--root", "--user"):
        extra = ["--target", str(lib_dir(home)), "--upgrade", *PIP_FLAGS]
        if not has("--only-binary", "--no-binary"):
            extra.append("--only-binary=:all:")
        if index and not has("--index-url", "-i", "--no-index"):
            extra += ["--index-url", index]
        return [cmd, *extra, *rest]
    if cmd in ("list", "freeze") and not has("--path"):
        return [cmd, "--path", str(lib_dir(home)), *rest]
    return argv


def pip_command(py_env: dict) -> list[str]:
    """pip을 돌릴 명령. 내장 파이썬이면 exe --run-python -m pip."""
    if py_env.get("bundled"):
        exe = sys.executable
        if getattr(sys, "frozen", False):
            return [exe, "--run-python", "-m", "pip"]
        return [exe, str(Path(__file__).resolve().parent / "main.py"), "--run-python", "-m", "pip"]
    return [py_env.get("exe") or "python", "-m", "pip"]


def run_install(home: Path, py_env: dict, packages: list[str], index: str = "", links: str = "",
                timeout: int = 900) -> tuple[int, str]:
    pkgs = [p for p in packages if p.strip()]
    if not pkgs:
        raise ValueError("설치할 라이브러리 이름(또는 .whl 파일 경로)을 적어 주세요.")
    for p in pkgs:
        if p.startswith("-") and p not in ("--pre",):
            raise ValueError(f"옵션은 넣을 수 없습니다: {p}")
    cmd = pip_command(py_env) + install_args(home, pkgs, index, links, binary_only=bool(py_env.get("bundled")))
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", ADDI_HOME=str(home))
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, env=env, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return 1, f"[{timeout}초가 지나 중단됨]"
    except OSError as e:
        return 1, f"pip을 실행하지 못했습니다: {e}"
    log = (r.stdout or "") + (r.stderr or "")
    if r.returncode and ("No matching distribution" in log or "Could not find a version" in log):
        hint = ("\n\n→ 찾지 못했습니다. 이름을 확인하거나, 인터넷이 막힌 PC라면 .whl 파일을 받아 둔 폴더를 "
                "'wheel 폴더'에 지정하세요.")
        if py_env.get("bundled"):
            hint += (f" 내장 파이썬은 Python {sys.version_info.major}.{sys.version_info.minor} · Windows 64bit용 "
                     f"wheel(cp{sys.version_info.major}{sys.version_info.minor}-win_amd64 또는 py3-none-any)만 쓸 수 있습니다.")
        log += hint
    elif r.returncode and ("ProxyError" in log or "NewConnectionError" in log or "Failed to establish" in log):
        log += "\n\n→ 인터넷(PyPI)에 연결하지 못했습니다. 사내 PyPI 미러 주소를 넣거나 .whl 폴더로 설치하세요."
    return r.returncode, log.strip()
