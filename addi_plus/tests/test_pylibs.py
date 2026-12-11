"""외부 파이썬 라이브러리(pip) 테스트: 인터넷 없이 .whl 폴더로 설치 → 내장 파이썬에서 import → 목록 → 제거.

  python tests/test_pylibs.py --make-wheel 폴더   # CI에서 exe 검사용 시험 wheel 만들기
"""
import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def make_wheel(folder: Path, name: str = "addi_hello", version: str = "1.0") -> Path:
    """순수 파이썬 시험 wheel (py3-none-any)."""
    folder.mkdir(parents=True, exist_ok=True)
    di = f"{name}-{version}.dist-info"
    files = {
        f"{name}/__init__.py": f"def hi():\n    return 'hello from {name} {version}'\n",
        f"{di}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\nSummary: ADDi+ test wheel\n\n",
        f"{di}/WHEEL": "Wheel-Version: 1.0\nGenerator: addi-test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    rec = []
    for path, text in files.items():
        data = text.encode()
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        rec.append(f"{path},sha256={digest},{len(data)}")
    rec.append(f"{di}/RECORD,,")
    whl = folder / f"{name}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(whl, "w") as z:
        for path, text in files.items():
            z.writestr(path, text)
        z.writestr(f"{di}/RECORD", "\n".join(rec) + "\n")
    return whl


def run_py(home: Path, *args, cwd=None) -> subprocess.CompletedProcess:
    """ADDi+ 내장 파이썬(소스 실행: python main.py --run-python …)."""
    env = dict(os.environ, ADDI_HOME=str(home), PYTHONIOENCODING="utf-8")
    env.pop("PYTHONPATH", None)
    return subprocess.run([sys.executable, str(ROOT / "main.py"), "--run-python", *args], capture_output=True,
                          text=True, encoding="utf-8", timeout=300, env=env, cwd=cwd)


class TestPylibs(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="addi_py_"))
        self.wheels = Path(tempfile.mkdtemp(prefix="addi_whl_"))
        make_wheel(self.wheels)

    def test_args(self):
        import pylibs
        a = pylibs.install_args(self.home, ["numpy"], links=r"\\srv\wheels")
        self.assertIn("--no-index", a)
        self.assertIn("--only-binary=:all:", a)
        a = pylibs.install_args(self.home, ["numpy"], index="http://nexus.local/simple", links="w")
        self.assertNotIn("--no-index", a)
        self.assertEqual(a[a.index("--trusted-host") + 1], "nexus.local")
        # 내장 pip: 설치 대상은 pylibs, 사용자가 직접 정한 --target은 그대로
        self.assertIn(str(self.home / "pylibs"), pylibs.adjust_pip_argv(["install", "x"], self.home))
        self.assertEqual(pylibs.adjust_pip_argv(["install", "--target", "d", "x"], self.home), ["install", "--target", "d", "x"])
        self.assertEqual(pylibs.adjust_pip_argv(["list"], self.home)[:2], ["list", "--path"])
        with self.assertRaises(ValueError):
            pylibs.run_install(self.home, {"bundled": True}, ["--index-url=http://evil"])

    def test_bundled_pip_offline(self):
        import pylibs
        code, log = pylibs.run_install(self.home, {"bundled": True}, ["addi_hello"], links=str(self.wheels))
        self.assertEqual(code, 0, log)
        self.assertEqual([i["name"] for i in pylibs.installed(self.home)], ["addi_hello"])
        r = run_py(self.home, "-c", "import addi_hello; print(addi_hello.hi())")
        self.assertIn("hello from addi_hello 1.0", r.stdout, r.stderr)
        # 스크립트 파일 + python -u 같은 옵션
        s = self.home / "s.py"
        s.write_text("import addi_hello, sys\nprint(addi_hello.hi(), sys.argv[1])\n", encoding="utf-8")
        r = run_py(self.home, "-u", str(s), "arg1")
        self.assertIn("hello from addi_hello 1.0 arg1", r.stdout, r.stderr)
        # 제거
        self.assertTrue(pylibs.remove(self.home, "addi-hello"))
        self.assertEqual(pylibs.installed(self.home), [])
        self.assertEqual([p.name for p in (self.home / "pylibs").iterdir()], [])
        self.assertNotEqual(run_py(self.home, "-c", "import addi_hello").returncode, 0)

    def test_pip_command_like_terminal(self):
        """코딩 탭에서 `pip install …`(= python -m pip) 하면 pylibs로 들어가고 pip list에 보인다."""
        make_wheel(self.wheels, version="2.0")
        r = run_py(self.home, "-m", "pip", "install", "addi_hello==2.0", "--no-index", "--find-links", str(self.wheels))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(list((self.home / "pylibs").glob("addi_hello-2.0.dist-info")))
        r = run_py(self.home, "-m", "pip", "list")
        self.assertIn("addi_hello", r.stdout.replace("-", "_"), r.stderr)
        r = run_py(self.home, "-c", "import addi_hello; print(addi_hello.hi())")
        self.assertIn("2.0", r.stdout, r.stderr)

    def test_shell_sees_pylibs(self):
        """PC 파이썬도 코딩 탭 명령에서 PYTHONPATH로 pylibs를 본다."""
        import agent
        import pylibs
        pylibs.run_install(self.home, {"bundled": True}, ["addi_hello"], links=str(self.wheels))
        env = {"path_add": "", "pythonpath": str(self.home / "pylibs")}
        call = "& " if os.name == "nt" else ""      # PowerShell은 따옴표로 묶은 실행 파일 앞에 & 필요
        code, out = agent.run_shell(f'{call}"{sys.executable}" -c "import addi_hello; print(addi_hello.hi())"',
                                    self.home, 60, env, lambda: False)
        self.assertEqual(code, 0, out)
        self.assertIn("hello from addi_hello", out)


class TestPylibsApi(unittest.TestCase):
    def test_endpoints(self):
        import server
        home = Path(tempfile.mkdtemp(prefix="addi_pyapi_"))
        wheels = Path(tempfile.mkdtemp(prefix="addi_whl_"))
        make_wheel(wheels)
        core = server.Core(home)
        core.py_env = dict(core.py_env, bundled=True)      # PC 파이썬이 있어도 내장 pip 경로를 시험
        srv = server.make_server(core)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_address[1]}/api/"

        def call(path, body=None, method=None):
            req = urllib.request.Request(url + path, data=json.dumps(body).encode() if body is not None else None,
                                         method=method or ("POST" if body is not None else "GET"),
                                         headers={"Content-Type": "application/json", "X-ADDi-Token": core.token})
            with OPENER.open(req, timeout=300) as r:
                return json.loads(r.read())
        try:
            self.assertEqual(call("pylibs")["items"], [])
            r = call("pylibs/install", {"packages": "addi_hello", "links": str(wheels)})
            self.assertTrue(r["ok"], r["log"])
            self.assertEqual(r["items"][0]["name"], "addi_hello")
            self.assertEqual(r["links"], str(wheels))
            self.assertEqual(core.cfg.data["pip_links"], str(wheels))       # 다음에도 기억
            r = call("pylibs/install", {"packages": "no_such_pkg_xyz"})
            self.assertFalse(r["ok"])
            self.assertIn("wheel", r["log"])
            self.assertEqual(call("pylibs/addi_hello", method="DELETE")["items"], [])
        finally:
            srv.shutdown()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--make-wheel":
        print(make_wheel(Path(sys.argv[2])))
    else:
        unittest.main()
