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
    import json as _json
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
        # 답변 뒤 입력창에 다음 질문 추천 → Tab으로 채우기
        pg.wait_for_selector("#input.suggest", timeout=10000)
        assert "예시도 하나 보여줘" in pg.get_attribute("#input", "placeholder")
        pg.screenshot(path=str(OUT / "01b_suggest.png"))
        pg.focus("#input")
        pg.keyboard.press("Tab")
        assert pg.input_value("#input") == "예시도 하나 보여줘", pg.input_value("#input")
        pg.fill("#input", "")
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
        pg.wait_for_function("document.querySelector('#route-hint').textContent.includes('Z-Image')", timeout=5000)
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

        # 기본 제공 보고서 도우미: 초안 → Word 저장 → 검토로 이어가기 → 표 계산
        pg.click(".tab[data-id=report]")
        fr = pg.frame_locator(".view.on iframe")
        fr.locator("#src").fill("- 3분기 매출 112억, 목표 100억\n- 부산 부진 (담당자 공석)")
        fr.locator("#go").click()
        fr.locator("#out table").wait_for(timeout=10000)
        fr.locator("#out .need").first.wait_for()
        pg.screenshot(path=str(OUT / "05b_report_draft.png"))
        saved = []
        core.save_dialog = lambda name: (saved.append(name), str(Path(tempfile.mkdtemp()) / name))[1]
        fr.locator("#word").click()
        fr.locator("#status").filter(has_text="저장").wait_for(timeout=10000)
        assert saved == ["3분기 국내 영업 결과 보고.docx"], saved
        core.save_dialog = None
        fr.locator("#chain [data-next=review]").click()
        assert fr.locator("#tools button.on").inner_text().endswith("검토·피드백")
        fr.locator("#go").click()
        fr.locator("#out h1", has_text="검토 의견").wait_for(timeout=10000)
        fr.locator("#status").filter(has_text="완료").wait_for(timeout=10000)
        fr.locator("#tools button[data-t=data]").click()
        fr.locator("#src").fill("구분\t목표\t실적\n서울\t40\t46\n부산\t30\t22")
        fr.locator("#stats").filter(has_text="부산 73.33%").wait_for(timeout=5000)
        pg.screenshot(path=str(OUT / "05c_report_data.png"))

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
        # 공유 폴더: 정하기 → 📤 공유 폴더에 올리기 → 목록 → (새 버전이 올라옴) → 업데이트
        share = tempfile.mkdtemp(prefix="share_")
        pg.fill("#share-dir", share)
        pg.click("#share-save")
        pg.wait_for_selector("#share-list .empty-note:has-text('아직 올라온 앱이 없습니다')")
        row = pg.locator(".app-row", has_text="단위 변환기")
        row.locator("button[title='내보내기·공유']").click()
        pg.click(".menu button:has-text('공유 폴더에 올리기')")
        pg.wait_for_selector("#publish:not([hidden])")
        pg.fill("#pub-desc", "길이·무게 단위를 바꿔 주는 앱")
        time.sleep(0.3)
        assert pg.inner_text("#pub-req") == "", pg.inner_text("#pub-req")     # MCP 안 쓰는 앱
        pg.screenshot(path=str(OUT / "07b_publish.png"))
        pg.click("#pub-go")
        pg.wait_for_selector(".share-row:has-text('단위 변환기'):has-text('설치됨')")
        d = next(Path(share).iterdir())
        info = _json.loads((d / "app.json").read_text(encoding="utf-8"))
        info["version"] = "1.1"
        (d / "app.json").write_text(_json.dumps(info, ensure_ascii=False), encoding="utf-8")
        pg.click("#share-refresh")
        pg.wait_for_selector(".share-row button:has-text('업데이트 v1.1')")
        pg.screenshot(path=str(OUT / "07c_share_update.png"))
        pg.click(".share-row button:has-text('업데이트 v1.1')")
        pg.wait_for_selector(".share-row:has-text('단위 변환기'):has-text('설치됨')")
        assert "v1.1" in row.inner_text(), row.inner_text()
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

        # 대화에서 '발표 자료로 만들어줘' → 슬라이드 파일 카드(열기·저장) → '워드로도' → Word 카드
        pg.click(".tab[data-id=chat]")
        pg.click("#btn-new")
        pg.fill("#input", "3분기 성과를 발표 자료로 만들어줘")
        pg.wait_for_function("document.querySelector('#route-hint').textContent.includes('슬라이드')", timeout=5000)
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".msg.ai .doc-card", timeout=15000)
        pg.wait_for_selector("#btn-send:not([hidden])")
        assert "3분기 성과 보고.pptx" in pg.locator(".msg.ai .doc-card").first.inner_text(), "슬라이드 카드"
        pg.fill("#input", "워드 문서로도 만들어줘")
        pg.wait_for_function("document.querySelector('#route-hint').textContent.includes('Word')", timeout=5000)
        pg.keyboard.press("Enter")
        pg.wait_for_function("document.querySelectorAll('.msg.ai .doc-card').length === 2", timeout=15000)
        pg.wait_for_selector("#btn-send:not([hidden])")
        pg.fill("#input", "예산을 엑셀 파일로도 만들어줘")
        pg.wait_for_function("document.querySelector('#route-hint').textContent.includes('Excel')", timeout=5000)
        pg.keyboard.press("Enter")
        pg.wait_for_function("document.querySelectorAll('.msg.ai .doc-card').length === 3", timeout=15000)
        pg.wait_for_selector("#btn-send:not([hidden])")
        assert "예산.xlsx" in pg.locator(".msg.ai .doc-card").last.inner_text(), "엑셀 카드"
        time.sleep(0.3)
        pg.screenshot(path=str(OUT / "16b_chat_doc.png"))

        # 대화에서 앱 만들기 → 아티팩트 패널 → 탭에 추가 → 열기
        pg.click(".tab[data-id=chat]")
        pg.click("#btn-new")
        pg.fill("#input", "간단한 계산기 만들어줘")
        pg.wait_for_function("document.querySelector('#route-hint').textContent.includes('아티팩트')", timeout=5000)
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".msg.ai .art-card", timeout=15000)
        pg.wait_for_selector("#a-panel:not([hidden])")
        pg.frame_locator("#a-view iframe").locator("#a").filter(has_text="1+1=2").wait_for(timeout=5000)
        assert not pg.locator(".tab .nm:text('계산기')").count(), "탭에 바로 추가되면 안 됨"
        time.sleep(0.4)
        pg.screenshot(path=str(OUT / "16_chat_artifact.png"))
        pg.click("#a-seg button[data-a=code]")
        try:
            pg.wait_for_selector("#a-code:not([hidden]) code.hljs", timeout=4000)
        except Exception:
            print("DEBUG", pg.evaluate("() => [document.querySelector('#a-code').outerHTML.slice(0,300), document.querySelector('#a-seg').outerHTML]"))
            raise
        pg.click("#a-seg button[data-a=view]")
        pg.click("#a-add")
        pg.wait_for_selector(".tab .nm:text('계산기')")
        assert "탭에서 열기" in pg.inner_text("#a-add")
        pg.click("#a-close")
        assert pg.locator("#a-panel").is_hidden()
        pg.click(".msg.ai .art-card")
        pg.wait_for_selector("#a-panel:not([hidden])")
        pg.click("#a-add")
        pg.frame_locator(".view.on iframe").locator("#a").filter(has_text="1+1=2").wait_for(timeout=5000)
        pg.click(".tab[data-id=chat]")
        # 일반 답변의 완전한 HTML 코드 블록 → ▶ 미리보기
        pg.evaluate("""() => { const d = document.createElement('div'); d.className = 'md'; d.id = 'art-test';
            document.querySelector('#msgs').append(d);
            setMD(d, '```html\\n<!doctype html><html><head><title>테스트</title></head><body><p id=t>hello art</p></body></html>\\n```', { art: true }); }""")
        pg.click("#art-test .art-run")
        pg.frame_locator("#a-view iframe").locator("#t").filter(has_text="hello art").wait_for(timeout=5000)
        pg.evaluate("document.querySelector('#art-test').remove()")
        pg.click("#a-close")

        # 앱 안의 다운로드(<a download>, 코드로 만든 blob 링크) → '다른 이름으로 저장' 창으로 저장, 한글 CSV는 BOM
        dl_dir = Path(tempfile.mkdtemp(prefix="addi_dl_"))
        asked = []
        core.save_dialog = lambda name: (asked.append(name), str(dl_dir / name))[1]
        dl_html = ("<!doctype html><html><head><title>내보내기</title></head><body>"
                   "<a id=l1 download='결과.csv' href='data:text/csv;charset=utf-8,%EC%9D%B4%EB%A6%84,%EA%B0%92%0A%EA%B0%80,1'>CSV</a>"
                   "<button id=b onclick=\"const a=document.createElement('a');a.href=window.URL.createObjectURL(new Blob(['x,y\\n1,2'],{type:'text/csv'}));"
                   "a.download='blob';a.click()\">B</button></body></html>")
        dl_app = core.apps.add("내보내기", dl_html, "⬇")["id"]
        pg.evaluate("refreshTabs()")
        pg.click(f".tab[data-id='{dl_app}']")
        fr = pg.frame_locator(".view.on iframe")
        fr.locator("#l1").click()
        for _ in range(50):
            if (dl_dir / "결과.csv").exists():
                break
            time.sleep(0.1)
        data = (dl_dir / "결과.csv").read_bytes()
        assert data.startswith(b"\xef\xbb\xbf") and "이름,값" in data.decode("utf-8-sig"), data
        fr.locator("#b").click()
        for _ in range(50):
            if (dl_dir / "blob.csv").exists():
                break
            time.sleep(0.1)
        assert (dl_dir / "blob.csv").exists(), (asked, list(dl_dir.iterdir()), errors)
        assert (dl_dir / "blob.csv").read_bytes() == b"x,y\n1,2", asked
        pg.wait_for_selector("#toast.show:has-text('저장했습니다')")
        core.save_dialog = lambda name: None                       # 취소 → 저장 안 함
        fr.locator("#l1").click()
        time.sleep(0.6)
        assert len(list(dl_dir.iterdir())) == 2
        core.save_dialog = None
        core.apps.remove(dl_app)
        pg.evaluate("refreshTabs()")
        pg.click(".tab[data-id=chat]")

        # / 명령 메뉴
        pg.fill("#input", "/")
        pg.wait_for_selector("#slash-menu:not([hidden]) .slash-item")
        pg.screenshot(path=str(OUT / "17_slash.png"))
        pg.keyboard.press("Enter")
        assert pg.input_value("#input").endswith("앱 만들어줘"), pg.input_value("#input")
        pg.fill("#input", "")

        # Python 라이브러리: wheel 폴더 지정 → 설치(오프라인) → 목록 → 제거
        from test_pylibs import make_wheel
        whl_dir = Path(tempfile.mkdtemp(prefix="addi_whl_"))
        make_wheel(whl_dir)
        core.py_env = dict(core.py_env, bundled=True)
        pg.click("#btn-settings")
        pg.click(".th[data-sec=py]")
        pg.wait_for_selector("#py-status.ok")
        pg.click(".py-adv summary")
        pg.fill("#py-links", str(whl_dir))
        pg.fill("#py-pkgs", "addi_hello")
        pg.click("#py-install")
        pg.wait_for_selector("#py-list .share-row:has-text('addi_hello')", timeout=120000)
        assert "ok" in pg.get_attribute("#py-log", "class"), pg.inner_text("#py-log")
        pg.screenshot(path=str(OUT / "17p_pylibs.png"))
        pg.once("dialog", lambda d: d.accept())
        pg.click("#py-list .share-row:has-text('addi_hello') .icon-btn")
        pg.wait_for_selector("#py-list .empty-note")
        pg.keyboard.press("Escape")

        # MCP 서버 추가(JSON 붙여넣기) → 대화에서 도구 사용(승인)
        cfg = _json.dumps({"mcpServers": {"calc": {"command": sys.executable, "args": [str(ROOT / "tests" / "mock_mcp.py")]}}}, indent=1)
        pg.click("#btn-settings")
        pg.click(".th[data-sec=mcp]")
        pg.wait_for_selector(".cat-card:has-text('파일 탐색')")
        pg.screenshot(path=str(OUT / "17a_mcp_catalog.png"))
        pg.click(".cat-card:has-text('파일 탐색')")
        pg.wait_for_selector("#cat-form:not([hidden]) input[data-key=folder]")
        pg.screenshot(path=str(OUT / "17b_mcp_catalog_form.png"))
        n_err = len(errors)
        pg.click("#cat-form .btn.primary")                 # 폴더를 안 넣으면 안내
        pg.wait_for_selector("#toast.show:has-text('폴더')")
        # 서버가 일부러 400으로 거절한 것이므로 이 단계의 '400' 콘솔 오류는 빼고 센다.
        errors[n_err:] = [e for e in errors[n_err:] if "status of 400" not in e]
        pg.click("#cat-form .icon-btn")
        # 아무 형식 붙여넣기: 명령줄 → 미리 보기 → 시험 연결 → 추가
        cmdline = f'"{sys.executable}" "{ROOT / 'tests' / 'mock_mcp.py'}"'
        pg.click("#mcp-add summary")
        pg.fill("#mcp-json", cmdline)
        pg.wait_for_selector("#mcp-preview.ok-text")
        pg.click("#mcp-test")
        pg.wait_for_selector("#mcp-test-out .status-box.ok", timeout=20000)
        pg.screenshot(path=str(OUT / "17c_mcp_test.png"))
        pg.fill("#mcp-json", cfg)
        pg.click("#mcp-save")
        pg.wait_for_selector(".mcp-row:has-text('연결됨')", timeout=20000)
        pg.screenshot(path=str(OUT / "18_mcp_settings.png"))
        pg.keyboard.press("Escape")
        pg.wait_for_selector("#mcp-badge:not([hidden])")
        pg.click("#btn-new")
        pg.fill("#input", "2랑 3 더해줘")
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".msg.ai .tcard.approve", timeout=10000)
        pg.screenshot(path=str(OUT / "19_mcp_approve.png"))
        pg.click(".tcard.approve .btn.primary")
        pg.wait_for_function("[...document.querySelectorAll('.msg.ai .md')].some(e => e.textContent.includes('결과는 5'))", timeout=10000)
        pg.wait_for_selector("#btn-send:not([hidden])")
        time.sleep(0.3)
        pg.screenshot(path=str(OUT / "20_mcp_chat.png"))

        # HTML 앱에서 MCP 도구: addi.tools() · addi.callTool() (승인 카드는 앱 탭 위에)
        tool_app = Path(tempfile.mkdtemp()) / "tools.html"
        tool_app.write_text("""<!doctype html><html><head><title>도구 앱</title><meta name="addi-icon" content="🔌">
<style>body{background:var(--addi-bg);color:var(--addi-text);font-family:sans-serif;padding:30px}</style></head>
<body><h2>MCP 도구 앱</h2><button id=l>도구 목록</button> <button id=c>2+3 계산</button> <button id=a>AI에게(도구 사용)</button>
<pre id=o></pre><pre id=r></pre><pre id=s></pre>
<script>
l.onclick=async()=>{o.textContent=(await addi.tools()).map(t=>t.server+'/'+t.tool).join(', ');};
c.onclick=async()=>{try{r.textContent='결과='+await addi.callTool('calc/add',{a:2,b:3});}catch(e){r.textContent='오류 '+e.message;}};
a.onclick=async()=>{const seen=[];s.textContent=await addi.chat({prompt:'2랑 3 더해줘',tools:['calc'],onTool:e=>seen.push(e.t)})+' / '+seen.join(',');};
</script></body></html>""", encoding="utf-8")
        core.apps.add("도구 앱", tool_app.read_text(encoding="utf-8"), "🔌", app_id="app_tools")
        pg.evaluate("refreshTabs()")
        pg.click(".tab[data-id=app_tools]")
        fr = pg.frame_locator(".view.on iframe")
        fr.locator("#l").click()
        fr.locator("#o").filter(has_text="calc/add").wait_for(timeout=10000)
        fr.locator("#c").click()
        pg.wait_for_selector(".view.on .app-tools .tcard.approve", timeout=10000)
        pg.screenshot(path=str(OUT / "20b_app_tool_approve.png"))
        pg.click(".view.on .app-tools .tcard.approve .btn.primary")
        fr.locator("#r").filter(has_text="결과=5").wait_for(timeout=10000)
        fr.locator("#a").click()
        pg.wait_for_selector(".view.on .app-tools .tcard.approve", timeout=10000)
        pg.click(".view.on .app-tools .tcard.approve .btn.primary")
        fr.locator("#s").filter(has_text="결과는 5입니다").wait_for(timeout=10000)
        assert "approve" in fr.locator("#s").inner_text() and "tool" in fr.locator("#s").inner_text()
        time.sleep(0.3)
        pg.screenshot(path=str(OUT / "20c_app_tool_done.png"))
        assert not pg.locator(".view.on .app-tools > *").count()
        pg.click(".tab[data-id=chat]")

        # MATLAB·Simulink Agentic Toolkit (대역 서버): 자동 찾기 → 연결 → 스킬 + Simulink 도구
        from test_mcp import fake_matlab_install
        fk = fake_matlab_install(Path(tempfile.mkdtemp()))
        os.environ["APPDATA"] = fk["appdata"]
        pg.click("#btn-settings")
        pg.click(".th[data-sec=mcp]")
        pg.click("#mcp-add summary")
        pg.click("#mcp-kind button[data-k=matlab]")
        pg.wait_for_selector("#ml-detect.ok")
        pg.screenshot(path=str(OUT / "22_matlab_detect.png"))
        pg.fill("#ml-server", fk["runner"])
        pg.click("#mcp-save")
        pg.wait_for_selector(".mcp-row:has-text('matlab'):has-text('스킬 1개')", timeout=20000)
        # '스킬 1개'는 연결 중에도 보이므로, 도구가 실제로 붙을 때까지 기다린 뒤 질문한다.
        pg.wait_for_selector(".mcp-row:has-text('matlab'):has-text('연결됨')", timeout=30000)
        pg.screenshot(path=str(OUT / "23_matlab_connected.png"))
        pg.keyboard.press("Escape")
        pg.click("#btn-new")
        pg.fill("#input", "vdp 모델 구조 알려줘")
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".msg.ai .tcard.approve", timeout=15000)
        pg.click(".tcard.approve .btn.primary")
        pg.wait_for_function("[...document.querySelectorAll('.msg.ai .md')].some(e => e.textContent.includes('9 blocks'))", timeout=15000)
        pg.wait_for_selector("#btn-send:not([hidden])")
        time.sleep(0.3)
        pg.screenshot(path=str(OUT / "24_matlab_chat.png"))
        assert "16" in pg.inner_text("#mcp-badge"), pg.inner_text("#mcp-badge")

        # 시크릿 대화: 목록에 남지 않음
        n_convs = pg.locator(".conv").count()
        pg.click("#btn-incog")
        assert pg.is_visible("#incog-banner")
        pg.fill("#input", "비밀 이야기 하나 해도 돼?")
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".msg.ai .md", timeout=10000)
        pg.wait_for_selector("#btn-send:not([hidden])")
        time.sleep(0.3)
        assert pg.locator(".conv").count() == n_convs, "시크릿 대화가 목록에 생김"
        pg.screenshot(path=str(OUT / "21_incognito.png"))
        pg.click("#btn-incog")
        time.sleep(0.3)
        assert not core.mem.convs(), "시크릿 대화가 지워지지 않음"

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
