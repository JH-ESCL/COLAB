"""화면 점검(Playwright): 가짜 LLM 서버로 대화·그림·첨부·설정·앱 추가/삭제·메일 앱을 눌러 보고 스크린숏을 남긴다.
실행: python tests/ui_check.py [스크린숏 폴더]"""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ["ADDI_HOME"] = tempfile.mkdtemp(prefix="addi_ui_")

import mock_server  # noqa: E402
import server  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="addi_shots_"))
OUT.mkdir(parents=True, exist_ok=True)


def main():
    mock, murl = mock_server.start()
    core = server.Core()
    core.cfg.update({"base_url": murl})
    srv = server.make_server(core)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    core.connect()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    errors = []
    sample = Path(tempfile.mkdtemp()) / "예산메모.txt"
    sample.write_text("3분기 예산은 1억 2천만 원이다.", encoding="utf-8")
    pic = Path(tempfile.mkdtemp()) / "사진.png"
    pic.write_bytes(mock_server.png(120, 80, (220, 38, 38)))
    app_html = Path(tempfile.mkdtemp()) / "calc.html"
    app_html.write_text("""<!doctype html><html><head><title>단위 변환기</title><meta name="addi-icon" content="📐">
<style>body{background:var(--addi-bg);color:var(--addi-text);font-family:sans-serif;padding:30px}</style></head>
<body><h2>단위 변환기</h2><button id=b>모델에게 묻기</button><pre id=o></pre>
<script>document.getElementById('b').onclick=async()=>{document.getElementById('o').textContent=await addi.chat('안녕 앱');}</script>
</body></html>""", encoding="utf-8")

    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1360, "height": 860}, device_scale_factor=2)
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
        pg.goto(url)
        pg.wait_for_selector("#conn-dot.ok", timeout=10000)
        pg.screenshot(path=str(OUT / "01_home.png"))

        # 대화: 코드·표·생각 과정
        pg.fill("#input", "파이썬 코드 보여줘")
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".msg.ai .md pre code", timeout=10000)
        pg.wait_for_selector("#btn-send:not([hidden])")
        assert pg.locator(".msg.ai details.think").first.is_visible(), "생각 과정"
        assert pg.locator(".conv").count() == 1, "대화 목록"
        # 첨부(텍스트+이미지) → 비전 모델
        pg.set_input_files("#file-input", [str(sample), str(pic)])
        pg.wait_for_function("document.querySelectorAll('#attach-list .fchip:not(.busy)').length === 2")
        assert "Gemma" in pg.inner_text("#route-hint"), pg.inner_text("#route-hint")
        pg.fill("#input", "이 그림 무슨 색이야?")
        pg.click("#btn-send")
        pg.wait_for_function("[...document.querySelectorAll('.msg.ai .mname')].some(e => e.textContent.includes('Gemma'))")
        pg.wait_for_selector("#btn-send:not([hidden])")
        # 그림 그리기
        pg.fill("#input", "귀여운 로봇 마스코트 그려줘")
        assert "Z-Image" in pg.inner_text("#route-hint")
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".gen-img", timeout=10000)
        pg.wait_for_selector("#btn-send:not([hidden])")
        time.sleep(0.3)
        pg.screenshot(path=str(OUT / "02_chat_light.png"))

        # 다크 모드
        pg.click("#btn-theme")
        time.sleep(0.3)
        assert pg.evaluate("document.documentElement.dataset.theme") == "dark"
        pg.screenshot(path=str(OUT / "03_chat_dark.png"))
        pg.click("#btn-theme")

        # 설정 + 진단
        pg.click("#btn-settings")
        pg.click("#s-probe")
        pg.wait_for_selector(".probe", timeout=20000)
        pg.screenshot(path=str(OUT / "04_settings_probe.png"))
        pg.keyboard.press("Escape")

        # 기본 제공 메일 앱
        pg.click(".tab[data-id=mail]")
        fr = pg.frame_locator(".view.on iframe")
        fr.locator("#draft").fill("다음 주 화요일 회의 2시로 변경")
        fr.locator("#go").click()
        fr.locator("#subject").filter(has_text="회의").wait_for(timeout=10000)
        pg.screenshot(path=str(OUT / "05_mail_app.png"))

        # HTML 앱 추가 → 탭 → 브리지 → 삭제
        pg.click("#btn-addapp")
        pg.set_input_files("#app-file", str(app_html))
        pg.wait_for_function("document.querySelector('#app-name').value === '단위 변환기'")
        pg.click("#app-save")
        pg.wait_for_selector(".tab.on .nm:text('단위 변환기')")
        fr = pg.frame_locator(".view.on iframe")
        fr.locator("#b").click()
        fr.locator("#o").filter(has_text="안녕하세요").wait_for(timeout=10000)
        pg.screenshot(path=str(OUT / "06_custom_app.png"))
        pg.click("#btn-settings")
        pg.click(".th[data-sec=apps]")
        pg.screenshot(path=str(OUT / "07_app_manager.png"))
        pg.once("dialog", lambda d: d.accept())
        pg.locator(".app-row", has_text="단위 변환기").locator("button.danger").click()
        pg.wait_for_function("!document.querySelector('.tab[data-id^=app_]')")
        pg.keyboard.press("Escape")

        # 코딩 탭: 폴더 열기 → 파일 만들기(승인) → 실행(승인) → 되돌리기
        ws = Path(tempfile.mkdtemp(prefix="ws_"))
        (ws / "README.md").write_text("# 데모 프로젝트\n", encoding="utf-8")
        pg.click(".tab[data-id=code]")
        pg.screenshot(path=str(OUT / "09_code_home.png"))
        pg.fill("#c-path", str(ws))
        pg.click("#c-path-go")
        pg.wait_for_selector("#c-ws:not([hidden])")
        pg.fill("#c-input", "hello.py 만들고 실행해줘")
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".tcard.approve", timeout=10000)
        pg.screenshot(path=str(OUT / "10_code_approve.png"))
        pg.click(".tcard.approve .btn.primary")
        pg.wait_for_selector(".tcard.approve .ask b:text('실행')", timeout=10000)
        pg.click(".tcard.approve .btn.primary")
        pg.wait_for_selector(".turn-bar", timeout=10000)
        pg.wait_for_selector("#c-send:not([hidden])")
        assert (ws / "hello.py").exists()
        pg.locator(".tcard .ts", has_text="python hello.py").click()
        time.sleep(0.2)
        pg.screenshot(path=str(OUT / "11_code_done.png"))
        pg.click("#btn-theme")
        time.sleep(0.2)
        pg.screenshot(path=str(OUT / "12_code_dark.png"))
        pg.click("#btn-theme")
        pg.once("dialog", lambda d: d.accept())
        pg.click(".turn-bar .btn")
        pg.wait_for_selector(".notice:text('되돌림')")
        assert not (ws / "hello.py").exists()

        # 실행 결과 미리보기: 차트 만들기(모두 자동) → 패널에 chart.html 자동 표시
        pg.select_option("#c-mode", "auto")
        pg.fill("#c-input", "매출 차트 만들어줘")
        pg.keyboard.press("Enter")
        pg.wait_for_selector("#c-panel:not([hidden]) #p-view iframe", timeout=15000)
        assert pg.inner_text("#p-name") == "chart.html", pg.inner_text("#p-name")
        pg.frame_locator("#p-view iframe").locator("h2").filter(has_text="분기별 매출").wait_for(timeout=5000)
        pg.wait_for_selector("#c-send:not([hidden])")
        time.sleep(0.3)
        pg.screenshot(path=str(OUT / "13_code_preview_chart.png"))
        # CSV 표 보기, 파일 목록, 터미널, 파이썬 파일 ▶ 실행
        pg.locator(".made .pv-chip", has_text="sales.csv").first.click()
        pg.wait_for_selector("#p-view table.pv-table")
        pg.click(".seg2 button[data-p=files]")
        pg.wait_for_selector(".p-file:has-text('make_chart.py')")
        pg.click(".p-file:has-text('make_chart.py')")
        pg.wait_for_selector("#p-run:not([hidden])")
        pg.click("#p-run")
        pg.wait_for_function("document.querySelector('#t-out').textContent.includes('종료 코드 0')", timeout=15000)
        pg.fill("#t-in", 'python -c "print(6*7)"')
        pg.keyboard.press("Enter")
        pg.wait_for_function("document.querySelector('#t-out').textContent.includes('42')", timeout=15000)
        time.sleep(0.3)
        pg.screenshot(path=str(OUT / "14_code_terminal.png"))
        pg.click("#btn-theme")
        pg.click(".made .pv-chip >> text=chart.html")
        time.sleep(0.5)
        pg.screenshot(path=str(OUT / "15_preview_dark.png"))
        pg.click("#btn-theme")

        # 좁은 창
        pg.set_viewport_size({"width": 820, "height": 760})
        pg.click(".tab[data-id=chat]")
        pg.screenshot(path=str(OUT / "08_narrow.png"))
        b.close()
    srv.shutdown()
    mock.shutdown()
    bad = [e for e in errors if "favicon" not in e]
    print("screenshots:", OUT)
    print("JS errors:", bad or "없음")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
