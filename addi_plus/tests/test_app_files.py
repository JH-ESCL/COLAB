"""앱 폴더(apps/<앱 ID>/): 설정 파일 읽기·쓰기, 새 폴더 인식, 직접 고친 기본 앱 지키기·되돌리기."""
import base64
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("ADDI_HOME", tempfile.mkdtemp(prefix="addi_test_"))

import store  # noqa: E402
from store import Apps  # noqa: E402
from test_api import Base  # noqa: E402

HTML = "<!doctype html><html><head><title>{t}</title></head><body>{b}</body></html>"


class TestAppFolder(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="addi_apps_"))
        self.apps = Apps(self.home)
        self.app = self.apps.add("설정 앱", HTML.format(t="설정 앱", b="x"))
        self.d = self.apps.dir / self.app["id"]

    def test_read_settings_file_put_by_user(self):
        (self.d / "settings.json").write_text('{"단위": "mm"}', encoding="utf-8-sig")   # 메모장 BOM
        (self.d / "conf").mkdir()
        (self.d / "conf" / "a.txt").write_bytes("한글".encode("cp949"))
        names = [f["name"] for f in self.apps.files(self.app["id"])]
        self.assertIn("settings.json", names)
        self.assertIn("conf/a.txt", names)
        self.assertNotIn("manifest.json", names)
        self.assertEqual(json.loads(self.apps.read_file(self.app["id"], "settings.json").decode("utf-8-sig")), {"단위": "mm"})
        self.assertEqual(self.apps.read_file(self.app["id"], "conf\\a.txt"), "한글".encode("cp949"))

    def test_paths_stay_inside_own_folder(self):
        other = self.apps.add("다른 앱", HTML.format(t="b", b="secret"))
        (self.apps.dir / other["id"] / "key.txt").write_text("secret")
        for bad in ["../" + other["id"] + "/key.txt", "..\\x", "/etc/passwd", "C:/x", "", ".hidden", "a/../../x"]:
            with self.assertRaises(ValueError, msg=bad):
                self.apps.read_file(self.app["id"], bad)
        with self.assertRaises(ValueError):
            self.apps.read_file(self.app["id"], "manifest.json")
        with self.assertRaises(ValueError):
            self.apps.files("../x")

    def test_write_rules(self):
        self.apps.write_file(self.app["id"], "data/state.json", b'{"n":1}')
        self.assertEqual((self.d / "data" / "state.json").read_bytes(), b'{"n":1}')
        for bad in ["index.html", "INDEX.HTML", "manifest.json", "run.bat", "x.exe", "a.js", "../x.txt"]:
            with self.assertRaises(ValueError, msg=bad):
                self.apps.write_file(self.app["id"], bad, b"x")
        with self.assertRaises(ValueError):
            self.apps.write_file(self.app["id"], "big.bin", b"0" * (store.APP_WRITE_MAX + 1))
        self.apps.delete_file(self.app["id"], "data/state.json")
        self.assertFalse((self.d / "data" / "state.json").exists())

    def test_watch_sees_changes(self):
        w1 = self.apps.watch(self.app["id"])
        (self.d / "settings.json").write_text("{}")
        w2 = self.apps.watch(self.app["id"])
        self.assertNotEqual(w1["files"], w2["files"])
        self.assertEqual(w1["html"], w2["html"])
        time.sleep(0.01)
        (self.d / "index.html").write_text(HTML.format(t="설정 앱", b="고침"), encoding="utf-8")
        w3 = self.apps.watch(self.app["id"])
        self.assertNotEqual(w2["html"], w3["html"])
        self.assertEqual(w2["files"], w3["files"])           # index.html 변경은 html 쪽에만
        new = self.apps.dir / "my_tool"
        new.mkdir()
        (new / "index.html").write_text(HTML.format(t="내 도구", b=""), encoding="utf-8")
        self.assertNotEqual(w3["apps"], self.apps.watch()["apps"])

    def test_folder_with_only_index_html_becomes_app(self):
        new = self.apps.dir / "my_tool"
        new.mkdir()
        (new / "index.html").write_text('<html><head><title>내 도구</title><meta name="addi-icon" content="🔧"></head></html>',
                                        encoding="utf-8-sig")
        bad = self.apps.dir / "한글폴더"
        bad.mkdir()
        (bad / "index.html").write_text("<html></html>")
        tabs = {t["id"]: t for t in self.apps.tabs()}
        self.assertEqual((tabs["my_tool"]["name"], tabs["my_tool"]["icon"]), ("내 도구", "🔧"))
        self.assertTrue((new / "manifest.json").is_file())
        self.assertNotIn("한글폴더", tabs)
        self.assertIn("내 도구", self.apps.html("my_tool"))
        self.assertEqual(tabs["my_tool"]["dir"], str(new))

    def test_ansi_index_html(self):
        (self.d / "index.html").write_bytes(HTML.format(t="앱", b="한글 본문").encode("cp949"))
        self.assertIn("한글 본문", self.apps.html(self.app["id"]))


class TestBundledEdits(unittest.TestCase):
    """기본 제공 앱: 고치지 않았으면 새 버전으로 갱신, 고쳤으면 그대로 두고 되돌리기 가능."""

    def setUp(self):
        self.res = Path(tempfile.mkdtemp(prefix="addi_res_"))
        (self.res / "builtin_apps").mkdir()
        self.src = self.res / "builtin_apps" / "demo.html"
        self.src.write_text(HTML.format(t="데모", b="v1"), encoding="utf-8")
        self.home = Path(tempfile.mkdtemp(prefix="addi_home_"))
        self.p = mock.patch.object(store, "resource_dir", lambda: self.res)
        self.p.start()
        self.addCleanup(self.p.stop)

    def idx(self):
        return (self.home / "apps" / "demo" / "index.html").read_text(encoding="utf-8")

    def test_untouched_app_is_updated(self):
        Apps(self.home)
        self.src.write_text(HTML.format(t="데모", b="v2"), encoding="utf-8")
        apps = Apps(self.home)
        self.assertIn("v2", self.idx())
        self.assertFalse(next(t for t in apps.tabs() if t["id"] == "demo")["modified"])

    def test_user_edit_is_kept_and_restorable(self):
        Apps(self.home)
        (self.home / "apps" / "demo" / "index.html").write_text(HTML.format(t="데모", b="내가 고침"), encoding="utf-8")
        (self.home / "apps" / "demo" / "settings.json").write_text("{}")
        self.src.write_text(HTML.format(t="데모", b="v2"), encoding="utf-8")
        apps = Apps(self.home)
        self.assertIn("내가 고침", self.idx())
        self.assertTrue(next(t for t in apps.tabs() if t["id"] == "demo")["modified"])
        apps.restore_bundled("demo")
        self.assertIn("v2", self.idx())
        self.assertTrue((self.home / "apps" / "demo" / "settings.json").is_file())    # 다른 파일은 그대로
        self.assertFalse(next(t for t in apps.tabs() if t["id"] == "demo")["modified"])
        self.src.write_text(HTML.format(t="데모", b="v3"), encoding="utf-8")
        Apps(self.home)
        self.assertIn("v3", self.idx())                                                 # 되돌린 뒤엔 다시 갱신됨

    def test_legacy_install_without_hash(self):
        apps = Apps(self.home)
        m = self.home / "apps" / "demo" / "manifest.json"
        man = json.loads(m.read_text(encoding="utf-8"))
        man.pop("bundled_hash")
        m.write_text(json.dumps(man), encoding="utf-8")
        idx = self.home / "apps" / "demo" / "index.html"
        os.utime(idx, (m.stat().st_mtime, m.stat().st_mtime))
        self.src.write_text(HTML.format(t="데모", b="v2"), encoding="utf-8")
        Apps(self.home)
        self.assertIn("v2", self.idx())
        # 예전 설치 + 사용자가 나중에 고친 것(시간 차이 큼)은 지킨다
        man = json.loads(m.read_text(encoding="utf-8"))
        man.pop("bundled_hash")
        m.write_text(json.dumps(man), encoding="utf-8")
        idx.write_text(HTML.format(t="데모", b="내 것"), encoding="utf-8")
        os.utime(idx, (m.stat().st_mtime + 3600, m.stat().st_mtime + 3600))
        self.src.write_text(HTML.format(t="데모", b="v3"), encoding="utf-8")
        Apps(self.home)
        self.assertIn("내 것", self.idx())
        self.assertTrue(apps.restore_bundled("demo"))

    def test_deleted_bundled_app_not_reinstalled(self):
        apps = Apps(self.home)
        apps.remove("demo")
        Apps(self.home)
        self.assertFalse((self.home / "apps" / "demo").exists())


class TestAppFilesApi(Base):
    def test_files_api_and_auth(self):
        app = self.core.apps.add("API 앱", HTML.format(t="API 앱", b=""))
        base = f"/api/apps/{app['id']}/files"
        self.call(base + "/write", {"name": "settings.json", "text": '{"a": 1}'})
        self.assertEqual(self.call(base + "/read", {"name": "settings.json"})["text"], '{"a": 1}')
        b64 = self.call(base + "/read", {"name": "settings.json", "as": "b64"})["b64"]
        self.assertEqual(base64.b64decode(b64), b'{"a": 1}')
        self.call(base + "/write", {"name": "img.png", "b64": base64.b64encode(b"\x89PNG").decode()})
        names = [f["name"] for f in self.call(base)["files"]]
        self.assertEqual(sorted(names), ["img.png", "index.html", "settings.json"])
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.call(base + "/read", {"name": "../../config.json"})
        self.assertEqual(e.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.call(base + "/write", {"name": "index.html", "text": "<html>"})
        self.assertEqual(e.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.call(base, token=False)
        self.assertEqual(e.exception.code, 401)
        self.call(base + "/delete", {"name": "img.png"})
        self.assertNotIn("img.png", [f["name"] for f in self.call(base)["files"]])
        w = self.call(f"/api/apps/watch?id={app['id']}")
        self.assertTrue(w["apps"] and w["html"] and w["files"])
        self.assertTrue(any(t["id"] == app["id"] for t in self.call("/api/tabs")["tabs"]))

    def test_app_page_csp_unchanged(self):
        app = self.core.apps.add("CSP 앱", HTML.format(t="CSP", b=""))
        r, _ = self.call(f"/apps/{app['id']}/", raw=True)
        self.assertIn("connect-src blob: data:", r.headers.get("Content-Security-Policy", ""))
        with self.assertRaises(urllib.error.HTTPError):          # 앱 폴더의 다른 파일은 주소로 열리지 않는다
            self.call(f"/apps/{app['id']}/settings.json", raw=True)


if __name__ == "__main__":
    unittest.main()
