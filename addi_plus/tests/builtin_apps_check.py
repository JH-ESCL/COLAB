"""기본 앱 점검(Playwright): 수식 변환기·논문 읽기 도우미를 ADDi+ 앱 탭(격리된 창·통신 제한)에서 열어 본다.
논문 도우미는 바깥 서버에 직접 접속하지 않고 ADDi+ 연결(가짜 LLM 서버)로 요약·질문을 하는지 확인한다.
실행: python tests/builtin_apps_check.py <PDF 파일> [스크린숏 폴더]"""
import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ["ADDI_HOME"] = tempfile.mkdtemp(prefix="addi_apps_")

import mock_server  # noqa: E402
import server  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

PDF = Path(sys.argv[1])
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else tempfile.mkdtemp(prefix="addi_shots_"))
OUT.mkdir(parents=True, exist_ok=True)


def main():
    mock, murl = mock_server.start()
    core = server.Core()
    core.cfg.update({"base_url": murl})
    srv = server.make_server(core)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    core.connect()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    errors, outside = [], []

    with sync_playwright() as p:
        exe = os.environ.get("PW_CHROMIUM")
        b = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1400, "height": 880}, device_scale_factor=1)
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
        # 앱 탭에서 바깥으로 나가는 요청이 있으면 기록(llm.add.ai 등)
        pg.on("request", lambda r: not r.url.startswith((url, "blob:", "data:")) and outside.append(r.url))
        pg.goto(core.launch_url(url) if hasattr(core, "launch_url") else url)  # 보안 PR 뒤에는 1회용 주소
        pg.wait_for_selector("#conn-dot.ok", timeout=10000)
        ids = [t["id"] for t in core.apps.tabs()]
        assert "eqconv" in ids and "paperhelper" in ids, ids

        # ---- 수식 변환기
        pg.click(".tab[data-id=eqconv]")
        fr = pg.frame_locator(".view.on iframe")
        fr.locator("header h1").filter(has_text="수식").wait_for(timeout=10000)
        fr.locator(".katex").first.wait_for(timeout=10000)
        pg.wait_for_timeout(600)
        pg.screenshot(path=str(OUT / "eqconv_light.png"))
        pg.evaluate("document.querySelector('#theme-toggle, #btn-theme')?.click()")
        pg.wait_for_timeout(400)
        pg.screenshot(path=str(OUT / "eqconv_theme2.png"))
        pg.evaluate("document.querySelector('#theme-toggle, #btn-theme')?.click()")

        # ---- 논문 읽기 도우미
        pg.click(".tab[data-id=paperhelper]")
        fr = pg.frame_locator(".view.on iframe")
        fr.locator("#conn.ok").wait_for(timeout=10000)
        conn = fr.locator("#conn").inner_text()
        assert "ADDi+" in conn or mock_server.MODELS[0] in conn or conn.startswith("●"), conn
        fr.locator("#fileIn").set_input_files(str(PDF))
        fr.locator(".page canvas").first.wait_for(timeout=20000)
        pg.wait_for_timeout(800)
        pg.screenshot(path=str(OUT / "paper_open.png"))
        # 요약
        n0 = len(mock_server.LOG)
        fr.locator("#sumBtn, button:has-text('요약 만들기')").first.click()
        fr.locator("#sumStatus").filter(has_text="완료").wait_for(timeout=30000)
        assert any(x["path"] == "/v1/chat/completions" for x in mock_server.LOG[n0:]), "ADDi+로 LLM을 부르지 않음"
        pg.screenshot(path=str(OUT / "paper_summary.png"))
        # 설정 창: 주소·키 칸은 숨김
        fr.locator("#setBtn").click()
        fr.locator("#setModal.on").wait_for()
        assert not fr.locator("#sUrl").is_visible() and not fr.locator("#sKey").is_visible()
        fr.locator("#sModel option").nth(1).wait_for(state="attached", timeout=5000)
        pg.screenshot(path=str(OUT / "paper_settings.png"))
        fr.locator("#sCancel").click()
        # 질문하기
        n0 = len(mock_server.LOG)
        fr.locator("button:has-text('질문하기')").first.click()
        fr.locator("#qaIn").fill("이 문서의 핵심은?")
        fr.locator("#qaSend").click()
        fr.locator("#chatLog .msg.bot").last.wait_for(timeout=20000)
        pg.wait_for_function("1", timeout=1000)
        pg.wait_for_timeout(1500)
        assert any(x["path"] == "/v1/chat/completions" for x in mock_server.LOG[n0:]), "질문하기가 ADDi+로 가지 않음"
        # 어두운 테마
        pg.click("#btn-theme")
        pg.wait_for_timeout(500)
        pg.screenshot(path=str(OUT / "paper_dark.png"))

        b.close()
    srv.shutdown()
    mock.shutdown()
    errors = [e for e in errors if "favicon" not in e]
    print("스크린숏:", OUT)
    print("바깥 요청:", outside)
    print("오류:", errors)
    assert not outside, outside
    assert not errors, errors
    print("OK")


if __name__ == "__main__":
    main()
