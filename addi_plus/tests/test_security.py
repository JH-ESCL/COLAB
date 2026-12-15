"""보안 점검(2026-12)에서 고친 것: 앱 격리 헤더, 첨부 파일 응답, 다운로드 폴더 저장, 서버 찾기 순서, 업로드 한도."""
import base64
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("ADDI_HOME", tempfile.mkdtemp(prefix="addi_test_"))

import llm  # noqa: E402
import server  # noqa: E402
import videoedit  # noqa: E402
from test_api import Base  # noqa: E402


class TestHeaders(Base):
    def test_app_page_is_sandboxed_and_cannot_fetch_out(self):
        app_id = self.core.apps.list()[0]["id"]
        r, _ = self.call(f"/apps/{app_id}/", raw=True)
        csp = r.headers.get("Content-Security-Policy", "")
        self.assertIn("sandbox allow-scripts", csp)
        self.assertNotIn("allow-same-origin", csp)
        self.assertIn("connect-src blob: data:", csp)

    def test_attachments_not_inline_html(self):
        f = self.call("/api/upload", {"name": "x.html", "b64": base64.b64encode(b"<script>alert(1)</script>").decode()})
        r, _ = self.call(f"/api/files/{f['id']}?k={self.core.token}", raw=True)
        self.assertTrue(r.headers["Content-Disposition"].startswith("attachment"))
        self.assertEqual(r.headers["Content-Security-Policy"], "sandbox")


class TestSaveAndDiscover(unittest.TestCase):
    def test_runnable_ext_gets_txt(self):
        self.assertEqual(server.safe_download_name("run.exe"), "run.exe.txt")
        self.assertEqual(server.safe_download_name("a.BAT"), "a.BAT.txt")
        n = server.safe_download_name("..\\..\\x.lnk")
        self.assertTrue(n.endswith("x.lnk.txt") and "\\" not in n and "/" not in n, n)
        self.assertEqual(server.safe_download_name("보고서.xlsx"), "보고서.xlsx")

    def test_discover_https_first_and_no_http_for_https(self):
        seen = []

        def fake(url, key, timeout=3):
            seen.append(url)
            raise llm.LLMError("x")
        with mock.patch.object(llm, "list_models", fake):
            server.Core._discover("https://llm.example:9443", "k")
            self.assertEqual(seen, ["https://llm.example"])
            seen.clear()
            server.Core._discover("llm.example", "k")
            self.assertTrue(seen[0].startswith("https://"), seen)


class TestUploadLimit(unittest.TestCase):
    def test_upload_dir_cap(self):
        ve = videoedit.VideoEditor(Path(tempfile.mkdtemp()))
        with mock.patch.object(videoedit, "MAX_UPLOAD_DIR", 10):
            up = ve.dir / "uploads"
            up.mkdir(parents=True)
            (up / "big").write_bytes(b"x" * 20)
            with self.assertRaises(videoedit.VideoError):
                ve.upload({"op": "start", "name": "a.mp4"})


if __name__ == "__main__":
    unittest.main()
