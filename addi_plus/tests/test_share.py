"""앱 배포: 내보내기(.html·.zip) → 가져오기, 공유 폴더에 올리기 → 다른 사람이 설치·업데이트."""
import base64
import io
import json
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import appshare as AS  # noqa: E402
from store import Apps  # noqa: E402
from test_api import Base  # noqa: E402

APP = """<!doctype html><html><head><title>모델 점검</title><meta name="addi-icon" content="📐"></head>
<body><button id=b>점검</button><script>
b.onclick = async () => { await addi.callTool("matlab/model_check", {model: "vdp"});
  await addi.chat({prompt: "요약", tools: ["calc", "files/read_text_file"]}); };
</script></body></html>"""


class TestUnits(unittest.TestCase):
    def test_requires_and_stamp(self):
        self.assertEqual(AS.requires_of(APP), ["calc", "files", "matlab"])
        s = AS.stamp(APP, {"id": "x1", "version": "1.2", "author": "kim", "description": 'a "b" <c>', "requires": ["m"]})
        m = AS.read_meta(s)
        self.assertEqual((m["id"], m["version"], m["author"], m["description"], m["requires"]), ("x1", "1.2", "kim", 'a "b" <c>', ["m"]))
        s2 = AS.stamp(s, {"version": "1.3"})                    # 다시 찍으면 바뀜(중복 없음)
        self.assertEqual(s2.count('name="addi-version"'), 1)
        self.assertEqual(AS.read_meta(s2)["version"], "1.3")
        self.assertTrue(AS.newer("1.10", "1.9"))
        self.assertFalse(AS.newer("1.0", "1.0"))
        self.assertEqual(AS._bump("1.9"), "1.10")

    def test_share_two_people(self):
        share = tempfile.mkdtemp(prefix="share_")
        kim, lee = Apps(Path(tempfile.mkdtemp())), Apps(Path(tempfile.mkdtemp()))
        a = kim.add("모델 점검", APP, "📐")
        with mock.patch.object(AS, "user_name", return_value="kim"):
            info = AS.publish(share, kim, a["id"], "Simulink 모델 점검")
            self.assertEqual((info["version"], info["author"], info["requires"]), ("1.0", "kim", ["calc", "files", "matlab"]))
            self.assertTrue((Path(share) / info["id"] / "app.html").is_file())
        with mock.patch.object(AS, "user_name", return_value="lee"):
            items = AS.list_shared(share, lee)
            self.assertEqual(len(items), 1)
            self.assertFalse(items[0]["mine"])
            self.assertEqual(items[0]["installed"], "")
            man = AS.install(share, lee, info["id"])
            self.assertEqual((man["version"], man["author"], man["share_id"]), ("1.0", "kim", info["id"]))
            self.assertIn("addi.callTool", lee.html(man["id"]))
            # 남의 앱은 덮어쓰기 확인 필요, 내릴 수 없음
            with self.assertRaises(PermissionError):
                AS.publish(share, lee, man["id"])
            with self.assertRaises(ValueError):
                AS.unpublish(share, info["id"])
        with mock.patch.object(AS, "user_name", return_value="kim"):     # 새 버전 올림 → 자동 1.1
            (kim.dir / a["id"] / "index.html").write_text(APP.replace("점검</button>", "점검 v2</button>"), encoding="utf-8")
            self.assertEqual(AS.publish(share, kim, a["id"])["version"], "1.1")
            with self.assertRaises(ValueError):
                AS.publish(share, kim, a["id"], version="1.0")             # 버전 내리기 금지
        with mock.patch.object(AS, "user_name", return_value="lee"):
            it = AS.list_shared(share, lee)[0]
            self.assertTrue(it["update"])
            self.assertEqual(it["installed"], "1.0")
            man2 = AS.install(share, lee, info["id"])                       # 업데이트: 같은 탭 ID 유지
            self.assertEqual((man2["id"], man2["version"]), (man["id"], "1.1"))
            self.assertIn("점검 v2", lee.html(man["id"]))
            self.assertEqual(len([x for x in lee.list() if x.get("share_id")]), 1)
            self.assertFalse(AS.list_shared(share, lee)[0]["update"])
        with mock.patch.object(AS, "user_name", return_value="kim"):
            AS.unpublish(share, info["id"])
            self.assertEqual(AS.list_shared(share, kim), [])

    def test_bad_share_dir(self):
        with self.assertRaises(ValueError):
            AS.list_shared("", None)
        with self.assertRaises(ValueError):
            AS.list_shared(str(Path(tempfile.mkdtemp()) / "없음"), None)
        with self.assertRaises(ValueError):
            AS.install(tempfile.mkdtemp(), None, "../x")


class TestApi(Base):
    def test_export_import_zip_and_share(self):
        a = self.call("/api/apps", {"html": APP})["app"]
        self.assertEqual(a["requires"], ["calc", "files", "matlab"])
        # MCP 서버 설정(토큰 포함)을 등록해 두고 zip으로 내보내기 → 토큰은 비워짐
        self.call("/api/mcp", {"json": json.dumps({"mcpServers": {"files": {
            "command": "no-such-cmd", "args": ["x"], "env": {"API_TOKEN": "비밀", "MODE": "ro"}}}})})
        r = self.call(f"/api/apps/{a['id']}/export", {"format": "zip", "b64": True})
        self.assertTrue(r["name"].endswith(".zip"))
        self.assertEqual(r["blanked"], ["files: API_TOKEN"])
        z = zipfile.ZipFile(io.BytesIO(base64.b64decode(r["b64"])))
        plugin = json.loads(z.read("plugin.json"))
        self.assertEqual(plugin["mcpServers"]["files"]["env"], {"API_TOKEN": "", "MODE": "ro"})
        self.assertEqual(plugin["apps"][0]["file"], "app.html")
        # html 내보내기 → 다른 이름으로 가져오면 배포 정보 유지·없는 MCP 알림
        r = self.call(f"/api/apps/{a['id']}/export", {"format": "html", "b64": True})
        html = base64.b64decode(r["b64"]).decode()
        self.assertIn('name="addi-requires" content="calc,files,matlab"', html)
        r = self.call("/api/apps", {"html": html})
        self.assertEqual(sorted(r["missing"]), ["calc", "matlab"])          # files는 등록돼 있음
        self.assertEqual(r["app"]["version"], "1.0")
        self.call("/api/mcp/files", method="DELETE")

        # 공유 폴더
        with self.assertRaises(urllib.error.HTTPError):
            self.call("/api/share/dir", {"dir": str(Path(tempfile.mkdtemp()) / "없음")})
        share = tempfile.mkdtemp(prefix="share_")
        r = self.call("/api/share/dir", {"dir": share})
        self.assertEqual(r["apps"], [])
        r = self.call("/api/share/publish", {"app_id": a["id"], "description": "점검 앱"})
        sid = r["published"]["id"]
        self.assertEqual(r["apps"][0]["name"], "모델 점검")
        self.assertTrue(r["apps"][0]["mine"])
        self.assertEqual(r["apps"][0]["installed"], "1.0")                 # 올린 사람 앱과 연결됨
        # 남이 올린 새 버전처럼 공유 폴더를 직접 바꿈 → 업데이트 표시 → 설치
        d = Path(share) / sid
        info = json.loads((d / "app.json").read_text(encoding="utf-8"))
        info.update(version="2.0")
        (d / "app.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
        (d / "app.html").write_text(APP.replace("점검</button>", "새 점검</button>"), encoding="utf-8")
        it = self.call("/api/share")["apps"][0]
        self.assertTrue(it["update"])
        r = self.call("/api/share/install", {"id": sid})
        self.assertEqual((r["app"]["id"], r["app"]["version"]), (a["id"], "2.0"))
        self.assertIn("matlab", r["missing"])
        self.call("/api/share/" + sid, method="DELETE")
        self.assertEqual(self.call("/api/share")["apps"], [])
        self.call("/api/share/dir", {"dir": ""})


if __name__ == "__main__":
    unittest.main()
