"""앱 폴더 점검(Playwright): 실제 화면에서 앱이 자기 폴더의 설정 파일을 읽고, 사용자가 파일을 고치면 반영되는지.
실행: python tests/app_folder_check.py [스크린숏 폴더]"""
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ["ADDI_HOME"] = tempfile.mkdtemp(prefix="addi_appdir_")

import mock_server  # noqa: E402
import server  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="addi_shots_"))
OUT.mkdir(parents=True, exist_ok=True)

APP = """<!doctype html><html><head><meta charset="utf-8"><title>설정 읽기</title>
<meta name="addi-icon" content="⚙"></head><body style="font:16px sans-serif;padding:20px">
<h1 id="ver">버전 1</h1><div id="unit">?</div><div id="files">?</div><div id="ev">변경 없음</div><div id="err"></div>
<script>
async function load() {
  const s = await addi.files.json("settings.json", { 단위: "(기본값)" });
  document.getElementById("unit").textContent = "단위: " + s.단위;
  document.getElementById("files").textContent = (await addi.files.list()).map(f => f.name).join(",");
}
addi.files.onChange(list => { document.getElementById("ev").textContent = "변경 " + list.length; load(); });
load().catch(e => document.getElementById("err").textContent = e.message);
window.tryWrite = async () => {
  await addi.files.write("state.json", { n: 1 });
  try { await addi.files.write("index.html", "x"); return "막히지 않음"; } catch (e) { return e.message; }
};
window.tryEscape = async () => { try { await addi.files.read("../mail/index.html"); return "막히지 않음"; } catch (e) { return e.message; } };
</script></body></html>"""


def main():
    mock, murl = mock_server.start()
    core = server.Core()
    core.cfg.update({"base_url": murl})
    srv = server.make_server(core)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    core.connect()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    errors = []
    d = core.apps.dir / "my_settings_app"

    with sync_playwright() as p:
        exe = os.environ.get("PW_CHROMIUM")
        b = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
        pg = b.new_page(viewport={"width": 1300, "height": 800})
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: print("CONSOLE", m.type, m.text) if os.environ.get("DBG") else None)
        pg.goto(core.launch_url(url))
        pg.wait_for_selector("#conn-dot.ok", timeout=10000)

        # 1) 사용자가 apps 폴더에 새 앱 폴더를 넣음 → 탭이 저절로 생김
        d.mkdir()
        (d / "index.html").write_text(APP, encoding="utf-8")
        pg.wait_for_selector(".tab[data-id=my_settings_app]", timeout=8000)
        pg.click(".tab[data-id=my_settings_app]")
        fr = pg.frame_locator(".view.on iframe")
        fr.locator("#unit").filter(has_text="(기본값)").wait_for(timeout=8000)

        # 2) 설정 파일을 넣음(메모장 BOM) → 앱이 onChange로 알고 다시 읽음
        (d / "settings.json").write_text(json.dumps({"단위": "mm"}, ensure_ascii=False), encoding="utf-8-sig")
        fr.locator("#unit").filter(has_text="단위: mm").wait_for(timeout=8000)
        fr.locator("#ev").filter(has_text="변경").wait_for(timeout=2000)
        pg.screenshot(path=str(OUT / "app_settings_read.png"))

        # 3) 앱이 쓰기: 자기 폴더의 데이터 파일은 되고 index.html은 막힘, 다른 앱 폴더는 못 읽음
        frame = next(f for f in pg.frames if f.url.endswith("/apps/my_settings_app/"))
        msg = frame.evaluate("tryWrite()")
        assert "index.html" in msg, msg
        assert (d / "state.json").is_file()
        msg = frame.evaluate("tryEscape()")
        assert "막히지 않음" not in msg, msg

        # 4) 사용자가 index.html을 고쳐 저장 → 탭이 다시 불러옴
        (d / "index.html").write_text(APP.replace("버전 1", "버전 2"), encoding="utf-8")
        pg.frame_locator(".view.on iframe").locator("#ver").filter(has_text="버전 2").wait_for(timeout=8000)

        # 5) 앱 관리 목록의 ✏️ 메뉴
        pg.evaluate("openSettings('apps')")
        pg.wait_for_selector("#app-list .app-row")
        pg.locator("#app-list .app-row", has_text="설정 읽기").locator("button[title^='앱 고치기']").click()
        pg.wait_for_selector(".menu")
        pg.screenshot(path=str(OUT / "app_edit_menu.png"))
        items = pg.locator(".menu").inner_text()
        assert "앱 폴더 열기" in items and "코딩 탭에서 AI로 고치기" in items, items
        b.close()
    srv.shutdown()
    mock.shutdown()
    assert not errors, errors
    print("OK", OUT)


if __name__ == "__main__":
    main()
