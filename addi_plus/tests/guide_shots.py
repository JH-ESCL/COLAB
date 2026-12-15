"""가이드북용 화면 캡처: 가짜 LLM 서버로 실제 앱을 조작하며, 누를 곳에 빨간 테두리·번호를 그려서 찍는다.
화면 속 테스트 경로·주소는 Windows 사용자가 보게 될 표기(C:\\..., llm.add.ai)로 바꿔 찍는다.
실행: python tests/guide_shots.py . docs/guide"""
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]).resolve()
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ["ADDI_HOME"] = tempfile.mkdtemp(prefix="addi_guide_")
os.environ["USERNAME"] = "홍길동"
os.environ["USER"] = "홍길동"

import mock_server  # noqa: E402
import server  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

_orig = mock_server.answer_for


def nicer(model, messages):
    last = messages[-1]["content"]
    text = last if isinstance(last, str) else " ".join(p.get("text", "") for p in last if p.get("type") == "text")
    if "다음에 입력할 가능성" in str(messages[0].get("content")):
        return "", "사용자: “팀장님께 보낼 예시 보고서도 써 줘”" if "보고서" in str(messages) else "사용자: “예시도 하나 보여줘”"
    sys0 = str(messages[0].get("content"))
    if "발표 자료를 만드는 전문가" in sys0:
        return "주간 보고 흐름(요약 → 성과 → 이슈 → 계획)으로 구성", DECK
    if "사내 문서를 작성하는 전문가" in sys0:
        return "보고서 형식으로 구성", REPORT
    if "엑셀 표를 만드는 전문가" in sys0:
        return "표·합계 수식·차트 구성", SHEET
    if "제작 도우미" in str(messages[0].get("content")):
        html = CHART if "매출" in text else CALC
        return "화면 구성과 동작을 설계함", "```html\n" + html + "\n```"
    if "공식" in text:
        return ("", "원의 넓이는 반지름을 $r$이라 할 때 $A = \\pi r^2$ 입니다.\n\n"
                "**이차방정식의 근의 공식**은 다음과 같습니다.\n\n"
                "$$x = \\frac{-b \\pm \\sqrt{b^2 - 4ac}}{2a}$$\n\n"
                "여기서 **$b^2 - 4ac$**를 판별식이라 하며, 0보다 크면 서로 다른 두 실근을 가집니다.")
    if "보고서" in text and "제작 도우미" not in str(messages[0].get("content")):
        return ("주간 보고서의 목적과 독자를 먼저 생각함",
                "주간 보고서는 **읽는 사람이 1분 안에 핵심을 파악**하도록 쓰는 것이 좋습니다.\n\n"
                "1. **요약 먼저**: 이번 주 성과·이슈를 세 줄로\n"
                "2. **숫자로 말하기**: 진척률, 일정, 비용\n"
                "3. **다음 주 계획**과 **도움이 필요한 일**을 분리\n\n"
                "| 항목 | 예시 |\n|---|---|\n| 성과 | 시험 장비 셋업 완료 (100%) |\n| 이슈 | 부품 입고 3일 지연 |\n| 다음 주 | 1차 성능 시험 |")
    return _orig(model, messages)


from guide_doc_files import DECK, REPORT, SHEET  # noqa: E402
mock_server.answer_for = nicer
CALC = r'''<!doctype html><html><head><title>계산기</title><meta name="addi-icon" content="🧮">
<style>
body{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--addi-bg);color:var(--addi-text);font-family:system-ui,sans-serif}
.c{width:min(320px,92vw);background:var(--addi-surface);border:1px solid var(--addi-border);border-radius:18px;padding:18px;box-shadow:0 10px 30px rgba(0,0,0,.08)}
#d{font-size:34px;text-align:right;padding:14px 8px;min-height:44px;font-variant-numeric:tabular-nums}
#h{font-size:13px;color:var(--addi-muted);text-align:right;min-height:18px;padding:0 8px}
.g{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-top:10px}
button{font-size:19px;padding:14px 0;border-radius:12px;border:0;background:var(--addi-subtle);color:var(--addi-text);cursor:pointer}
button.o{background:var(--addi-accent-soft);color:var(--addi-accent);font-weight:600}
button.eq{background:var(--addi-accent);color:#fff}
</style></head><body><div class="c"><div id="h">128 × 3 =</div><div id="d">384</div><div class="g">
<button>C</button><button>±</button><button>%</button><button class="o">÷</button>
<button>7</button><button>8</button><button>9</button><button class="o">×</button>
<button>4</button><button>5</button><button>6</button><button class="o">−</button>
<button>1</button><button>2</button><button>3</button><button class="o">+</button>
<button style="grid-column:span 2">0</button><button>.</button><button class="eq">=</button>
</div></div></body></html>'''
CHART = r'''<!doctype html><html><head><title>분기별 매출</title><meta name="addi-icon" content="📊">
<style>body{margin:0;padding:24px;background:var(--addi-bg);color:var(--addi-text);font-family:system-ui,sans-serif}
h2{margin:0 0 4px;font-size:20px}p{margin:0 0 18px;color:var(--addi-muted);font-size:13px}
.card{background:var(--addi-surface);border:1px solid var(--addi-border);border-radius:14px;padding:18px}
svg{width:100%;height:auto}text{fill:var(--addi-muted);font-size:12px}.v{fill:var(--addi-text);font-weight:600}
</style></head><body><h2>2026년 분기별 매출</h2><p>단위: 억 원 · 전년 대비 증가</p><div class="card">
<svg viewBox="0 0 460 260"><g stroke="var(--addi-border)"><line x1="40" y1="220" x2="450" y2="220"/><line x1="40" y1="160" x2="450" y2="160" stroke-dasharray="3 4"/><line x1="40" y1="100" x2="450" y2="100" stroke-dasharray="3 4"/><line x1="40" y1="40" x2="450" y2="40" stroke-dasharray="3 4"/></g>
<text x="30" y="224" text-anchor="end">0</text><text x="30" y="164" text-anchor="end">20</text><text x="30" y="104" text-anchor="end">40</text><text x="30" y="44" text-anchor="end">60</text>
<g fill="var(--addi-accent)"><rect x="70" y="148" width="56" height="72" rx="6"/><rect x="170" y="118" width="56" height="102" rx="6"/><rect x="270" y="91" width="56" height="129" rx="6"/><rect x="370" y="55" width="56" height="165" rx="6"/></g>
<text class="v" x="98" y="140" text-anchor="middle">24</text><text class="v" x="198" y="110" text-anchor="middle">34</text><text class="v" x="298" y="83" text-anchor="middle">43</text><text class="v" x="398" y="47" text-anchor="middle">55</text>
<text x="98" y="242" text-anchor="middle">1분기</text><text x="198" y="242" text-anchor="middle">2분기</text><text x="298" y="242" text-anchor="middle">3분기</text><text x="398" y="242" text-anchor="middle">4분기</text></svg></div></body></html>'''


def robot_png():
    import io
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (512, 512), (236, 235, 254))
    d = ImageDraw.Draw(im)
    d.ellipse((96, 430, 416, 480), fill=(210, 208, 240))
    d.rounded_rectangle((150, 250, 362, 440), 40, fill=(91, 76, 240))
    d.rounded_rectangle((130, 90, 382, 270), 60, fill=(120, 108, 255))
    d.ellipse((185, 150, 235, 200), fill="white"); d.ellipse((277, 150, 327, 200), fill="white")
    d.ellipse((200, 165, 222, 187), fill=(31, 30, 28)); d.ellipse((292, 165, 314, 187), fill=(31, 30, 28))
    d.arc((215, 190, 297, 240), 20, 160, fill="white", width=6)
    d.line((256, 90, 256, 45), fill=(91, 76, 240), width=8); d.ellipse((240, 28, 272, 60), fill=(255, 196, 60))
    d.ellipse((150, 215, 180, 235), fill=(255, 160, 180)); d.ellipse((332, 215, 362, 235), fill=(255, 160, 180))
    d.rounded_rectangle((90, 280, 140, 380), 25, fill=(120, 108, 255)); d.rounded_rectangle((372, 280, 422, 380), 25, fill=(120, 108, 255))
    d.rounded_rectangle((215, 300, 297, 360), 14, fill=(47, 180, 255))
    b = io.BytesIO(); im.save(b, "PNG"); return b.getvalue()


_ROBOT = robot_png()
_png = mock_server.png
mock_server.png = lambda w=64, h=64, rgb=(91, 76, 240): _ROBOT if (w, h, rgb) == (64, 64, (91, 76, 240)) else _png(w, h, rgb)

MARK_JS = """(boxes) => {
  document.querySelectorAll('.__hl').forEach(e => e.remove());
  for (const b of boxes) {
    const d = document.createElement('div'); d.className = '__hl';
    Object.assign(d.style, {position:'fixed', left:(b.x-4)+'px', top:(b.y-4)+'px', width:(b.w+8)+'px', height:(b.h+8)+'px',
      border:'3px solid #e5484d', borderRadius:'8px', zIndex:2147483647, pointerEvents:'none',
      boxShadow:'0 0 0 2px rgba(255,255,255,.8)'});
    if (b.n) {
      const c = document.createElement('div'); c.textContent = b.n;
      const left = b.x < 16 ? 2 : -15, top = b.y < 16 ? 2 : -15;
      Object.assign(c.style, {position:'absolute', left:left+'px', top:top+'px', width:'26px', height:'26px', borderRadius:'50%',
        background:'#e5484d', color:'#fff', font:'bold 15px sans-serif', display:'flex', alignItems:'center',
        justifyContent:'center', boxShadow:'0 1px 3px rgba(0,0,0,.3)'});
      d.appendChild(c);
    }
    document.body.appendChild(d);
  }
}"""

SHOTS = []
SUBS = []   # (찾을 글, 바꿀 글): 테스트 환경 경로·주소를 사용자가 보게 될 Windows 표기로

SANITIZE_JS = """(subs) => {
  const fix = t => { for (const [a, b] of subs) t = t.split(a).join(b); return t; };
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let n; while ((n = w.nextNode())) { const v = fix(n.nodeValue); if (v !== n.nodeValue) n.nodeValue = v; }
  for (const el of document.querySelectorAll('input, textarea')) { const v = fix(el.value); if (v !== el.value) el.value = v; }
}"""


def shot(pg, name, marks=(), clip=None, pad=12, toast=False):
    pg.evaluate(SANITIZE_JS, SUBS)
    pg.evaluate("(on) => { const t = document.querySelector('#toast'); if (t) t.style.visibility = on ? '' : 'hidden'; }", toast)
    boxes = []
    for i, m in enumerate(marks, 1):
        if isinstance(m, tuple):
            loc, n = m
        else:
            loc, n = m, str(i)
        if isinstance(loc, str):
            loc = pg.locator(loc)
        bb = loc.first.bounding_box()
        if bb:
            boxes.append({"x": bb["x"], "y": bb["y"], "w": bb["width"], "h": bb["height"], "n": n})
    pg.evaluate(MARK_JS, boxes)
    time.sleep(0.15)
    kw = {}
    if clip is not None:
        loc = clip if not isinstance(clip, str) else pg.locator(clip)
        bb = loc.first.bounding_box()
        vw = pg.viewport_size
        x, y = max(0, bb["x"] - pad - 16), max(0, bb["y"] - pad - 16)
        kw["clip"] = {"x": x, "y": y, "width": min(vw["width"] - x, bb["width"] + 2 * pad + 32),
                      "height": min(vw["height"] - y, bb["height"] + 2 * pad + 32)}
    pg.screenshot(path=str(OUT / f"{name}.png"), **kw)
    pg.evaluate(MARK_JS, [])
    pg.evaluate("() => { const t = document.querySelector('#toast'); if (t) t.style.visibility = ''; }")
    SHOTS.append(name)
    print("shot", name, flush=True)


def main():
    mock, murl = mock_server.start()
    core = server.Core()
    core.cfg.update({"base_url": murl})
    srv = server.make_server(core)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    core.connect()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    host = murl.split("//")[1].rstrip("/")
    SUBS.append((str(core.home / "pylibs"), "C:\\Users\\홍길동\\AppData\\Local\\ADDi+\\pylibs"))
    SUBS.extend([(murl.rstrip("/"), "http://llm.add.ai"), (host, "llm.add.ai"), ("/usr/local/bin/python", "C:\\Program Files\\Python313\\python.exe"),
                 ("Python 3.13.18", "Python 3.13")])
    tmp = Path(tempfile.mkdtemp())
    memo = tmp / "3분기_예산메모.txt"
    memo.write_text("3분기 예산은 1억 2천만 원이다.", encoding="utf-8")
    pic = tmp / "현장사진.png"
    pic.write_bytes(mock_server.png(120, 80, (220, 38, 38)))
    app_html = tmp / "unit.html"
    app_html.write_text("""<!doctype html><html><head><title>단위 변환기</title><meta name="addi-icon" content="📐">
<style>body{background:var(--addi-bg);color:var(--addi-text);font-family:sans-serif;padding:30px}
button{background:var(--addi-accent);color:#fff;border:0;padding:8px 14px;border-radius:8px}
input{padding:6px;border:1px solid var(--addi-border);border-radius:6px}</style></head>
<body><h2>📐 단위 변환기</h2><p><input value="10"> inch → <b>25.4 cm</b></p>
<button id=b>AI에게 설명 듣기</button><pre id=o></pre>
<script>b.onclick=async()=>{o.textContent=await addi.chat('안녕 앱');}</script>
</body></html>""", encoding="utf-8")
    errors = []

    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(core.launch_url(url))
        pg.wait_for_selector("#conn-dot.ok", timeout=10000)

        # ── 첫 화면
        shot(pg, "g01_home", ["#tabs", "#btn-new", "#composer", "#btn-addapp", "#btn-settings", ".side-foot"])

        # ── 설정: 연결
        pg.click("#btn-settings")
        pg.wait_for_selector("#s-roles *")
        pg.evaluate("document.querySelector('#s-url').value='http://llm.add.ai'")
        shot(pg, "g02_settings_conn", ["#s-url", "#s-connect", "#s-key", "#s-status", "#s-roles"], clip="#settings .dialog")
        pg.click("#s-probe")
        pg.wait_for_selector(".probe", timeout=20000)
        pg.locator("#s-probe-out").scroll_into_view_if_needed()
        time.sleep(0.3)
        shot(pg, "g02b_probe", ["#s-probe", "#s-probe-out"], clip="#settings .dialog")
        pg.keyboard.press("Escape")

        # ── 대화
        pg.fill("#input", "주간 보고서 잘 쓰는 요령 알려줘")
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".msg.ai .md table", timeout=10000)
        pg.wait_for_selector("#btn-send:not([hidden])")
        pg.wait_for_selector("#input.suggest", timeout=10000)
        pg.click(".msg.ai details.think summary")
        time.sleep(0.3)
        shot(pg, "g03_chat_answer", [".msg.ai details.think", ".msg.ai .md", ".msg.ai .tools", "#input", ".conv"])
        pg.focus("#input")
        shot(pg, "g04_suggest", ["#input"], clip="#composer", pad=8)
        pg.keyboard.press("Tab")
        time.sleep(0.2)
        shot(pg, "g04b_suggest_filled", ["#input"], clip="#composer", pad=8)
        pg.fill("#input", "")

        # 첨부
        pg.click("#btn-new")
        pg.set_input_files("#file-input", [str(memo), str(pic)])
        pg.wait_for_function("document.querySelectorAll('#attach-list .fchip:not(.busy)').length === 2")
        pg.fill("#input", "이 사진 무슨 색이야?")
        shot(pg, "g05_attach", ["#btn-attach", "#attach-list", "#route-hint"], clip="#composer", pad=10)
        pg.click("#btn-send")
        pg.wait_for_function("[...document.querySelectorAll('.msg.ai .mname')].some(e => e.textContent.includes('Gemma'))")
        pg.wait_for_selector("#btn-send:not([hidden])")
        # 그림
        pg.fill("#input", "귀여운 로봇 마스코트 그려줘")
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".gen-img", timeout=10000)
        pg.wait_for_selector("#btn-send:not([hidden])")
        time.sleep(0.4)
        shot(pg, "g06_image", [".gen-img"])
        # / 명령
        pg.fill("#input", "/")
        pg.wait_for_selector("#slash-menu:not([hidden]) .slash-item")
        shot(pg, "g07_slash", ["#slash-menu"])
        pg.fill("#input", "")
        # 다크
        pg.click("#btn-theme")
        time.sleep(0.3)
        shot(pg, "g09_dark", ["#btn-theme"])
        pg.click("#btn-theme")

        # ── 코딩
        ws = Path(tempfile.mkdtemp(prefix="my-project_"))
        (ws / "README.md").write_text("# 데모 프로젝트\n", encoding="utf-8")
        SUBS.insert(0, (str(ws), "C:\\work\\my-project"))
        SUBS.insert(0, (ws.name, "my-project"))
        pg.click(".tab[data-id=code]")
        shot(pg, "g10_code_home", ["#c-pick", "#c-path"])
        pg.fill("#c-path", str(ws))
        pg.click("#c-path-go")
        pg.wait_for_selector("#c-ws:not([hidden])")
        pg.fill("#c-input", "hello.py 만들고 실행해줘")
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".tcard.approve", timeout=10000)
        time.sleep(0.3)
        shot(pg, "g11_code_approve", ["#c-ws", "#c-mode", ".tcard.approve", ".tcard.approve .btn.primary"])
        pg.click(".tcard.approve .btn.primary")
        pg.wait_for_selector(".tcard.approve .ask b:text('실행')", timeout=10000)
        time.sleep(0.2)
        shot(pg, "g11b_code_cmd", [".tcard.approve"])
        pg.click(".tcard.approve .btn.primary")
        pg.wait_for_selector(".turn-bar", timeout=10000)
        pg.wait_for_selector("#c-send:not([hidden])")
        pg.locator(".tcard .ts", has_text="python hello.py").click()
        time.sleep(0.3)
        shot(pg, "g12_code_done", [".turn-bar", ".turn-bar .btn"])
        pg.once("dialog", lambda d: d.accept())
        pg.click(".turn-bar .btn")
        pg.wait_for_selector(".notice:text('되돌림')")
        pg.select_option("#c-mode", "auto")
        pg.fill("#c-input", "매출 차트 만들어줘")
        pg.keyboard.press("Enter")
        pg.wait_for_selector("#c-panel:not([hidden]) #p-view iframe", timeout=15000)
        pg.frame_locator("#p-view iframe").locator("h2").filter(has_text="분기별 매출").wait_for(timeout=5000)
        pg.wait_for_selector("#c-send:not([hidden])")
        time.sleep(0.5)
        shot(pg, "g13_code_preview", ["#c-panel", ".made"])
        pg.click(".seg2 button[data-p=files]")
        pg.wait_for_selector(".p-file:has-text('make_chart.py')")
        pg.click(".p-file:has-text('make_chart.py')")
        pg.wait_for_selector("#p-run:not([hidden])")
        pg.click("#p-run")
        pg.wait_for_function("document.querySelector('#t-out').textContent.includes('종료 코드 0')", timeout=15000)
        time.sleep(0.3)
        shot(pg, "g14_code_terminal", [".seg2", "#p-run", "#t-out"])

        # ── 아티팩트: 대화로 만들기 → 오른쪽 패널 → 탭에 추가
        pg.click(".tab[data-id=chat]")
        pg.click("#btn-new")
        pg.fill("#input", "간단한 계산기 앱 만들어줘")
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".msg.ai .art-card", timeout=15000)
        pg.frame_locator("#a-view iframe").locator("#d").wait_for(timeout=5000)
        pg.wait_for_selector("#btn-send:not([hidden])")
        time.sleep(0.5)
        shot(pg, "g15_chat_artifact", [".msg.ai .art-card", "#a-view", "#a-seg", "#a-add"])
        pg.click("#a-seg button[data-a=code]")
        time.sleep(0.3)
        shot(pg, "g15b_artifact_code", ["#a-seg", "#a-copy", "#a-save", "#a-reload"], clip="#a-panel", pad=0)
        pg.click("#a-seg button[data-a=view]")
        pg.click("#a-add")
        pg.wait_for_selector(".tab .nm:text('계산기')")
        time.sleep(0.5)
        shot(pg, "g15c_artifact_added", [".tab:has(.nm:text('계산기'))", "#a-add"], toast=True)
        pg.click("#btn-new")
        pg.fill("#input", "분기별 매출 24, 34, 43, 55억을 막대 차트로 그려줘")
        pg.keyboard.press("Enter")
        pg.frame_locator("#a-view iframe").locator("svg").wait_for(timeout=15000)
        pg.wait_for_selector("#btn-send:not([hidden])")
        time.sleep(0.5)
        shot(pg, "g15d_chart_artifact", [".msg.ai .art-card", "#a-view"])
        pg.click("#a-close")
        # ── 문서 파일 내보내기: 슬라이드 → Word·Excel·PDF
        pg.click("#btn-new")
        pg.fill("#input", "이번 주 업무 내용을 발표 자료로 만들어줘")
        pg.wait_for_function("document.querySelector('#route-hint').textContent.includes('슬라이드')", timeout=5000)
        shot(pg, "g35_doc_ask", ["#input", "#route-hint"])
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".msg.ai .doc-card", timeout=15000)
        pg.wait_for_selector("#btn-send:not([hidden])")
        time.sleep(0.4)
        card = pg.locator(".msg.ai .doc-card").last
        shot(pg, "g35b_doc_slides", [".msg.ai .md ol", card.locator(".btn").first, card.locator(".btn.primary")])
        for i, ask in enumerate(("워드 문서로도 만들어줘", "예산 집행 현황을 엑셀로 줘", "PDF로도 뽑아줘"), 2):
            pg.fill("#input", ask)
            pg.keyboard.press("Enter")
            pg.wait_for_function(f"document.querySelectorAll('.msg.ai .doc-card').length === {i}", timeout=15000)
            pg.wait_for_selector("#btn-send:not([hidden])")
        time.sleep(0.4)
        pg.locator(".msg.ai .doc-card").last.scroll_into_view_if_needed()
        cards = pg.locator(".msg.ai .doc-card")
        shot(pg, "g35c_doc_formats", [cards.nth(2), cards.nth(3)])
        pg.fill("#input", "/")
        pg.wait_for_selector("#slash-menu:not([hidden]) .slash-item")
        items = pg.locator("#slash-menu .slash-item")
        shot(pg, "g35d_doc_slash", [items.filter(has_text="슬라이드"), items.filter(has_text="워드"),
                                    items.filter(has_text="엑셀"), items.filter(has_text="PDF")])
        pg.fill("#input", "")
        # 실제로 만든 파일 모습(g35e)은 tests/guide_doc_files.py로 그린다(LibreOffice 필요)
        # ── 수식 답변 · 화면 넓게 보기
        pg.click("#btn-new")
        pg.fill("#input", "근의 공식 알려줘")
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".msg.ai .md .katex", timeout=10000)
        pg.wait_for_selector("#btn-send:not([hidden])")
        time.sleep(0.3)
        shot(pg, "g32_math", [".msg.ai .md .katex-display"], clip=".msg.ai", pad=10)
        pg.click(".view.on .side-toggle")
        pg.click(".view.on .wide-toggle")
        time.sleep(0.4)
        shot(pg, "g33_layout", [".view.on .side-toggle", ".view.on .wide-toggle"])
        pg.click(".view.on .side-toggle")
        pg.click(".view.on .wide-toggle")
        # ── Python 라이브러리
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
        pg.fill("#py-links", "")
        pg.click(".py-adv summary")
        pg.evaluate("document.querySelector('#py-log').hidden = true")
        pg.fill("#py-pkgs", "pandas openpyxl")
        time.sleep(0.3)
        shot(pg, "g34_pylibs", ["#py-status", "#py-pkgs", "#py-install", "#py-list .share-row", "#py-open"], clip="#settings .dialog")
        pg.fill("#py-pkgs", "")
        pg.keyboard.press("Escape")
        pg.click(".tab[data-id=chat]")
        # 메일 앱
        pg.click(".tab[data-id=mail]")
        fr = pg.frame_locator(".view.on iframe")
        fr.locator("#draft").fill("다음 주 화요일 회의 2시로 변경")
        fr.locator("#go").click()
        fr.locator("#subject").filter(has_text="회의").wait_for(timeout=10000)
        time.sleep(0.3)
        shot(pg, "g16_mail_app", [".tab[data-id=mail]"])
        # 파일로 추가
        pg.click("#btn-addapp")
        pg.wait_for_selector("#app-drop")
        pg.set_input_files("#app-file", str(app_html))
        pg.wait_for_function("document.querySelector('#app-name').value === '단위 변환기'")
        shot(pg, "g17_add_app", ["#app-drop", "#app-name", "#app-save"], clip=".modal:not([hidden]) .dialog")
        pg.click("#app-save")
        pg.wait_for_selector(".tab.on .nm:text('단위 변환기')")
        fr = pg.frame_locator(".view.on iframe")
        fr.locator("#b").click()
        fr.locator("#o").filter(has_text="안녕하세요").wait_for(timeout=10000)
        shot(pg, "g18_custom_app", [".tab.on"])

        # ── 배포
        pg.click("#btn-settings")
        pg.click(".th[data-sec=apps]")
        row = pg.locator(".app-row", has_text="단위 변환기")
        row.locator("button[title='내보내기·공유']").click()
        pg.wait_for_selector(".menu")
        shot(pg, "g19_share_menu", [row.locator("button[title='내보내기·공유']"), pg.locator(".menu")])
        pg.click(".menu button:has-text('.html 파일로')")
        pg.wait_for_selector("#toast.show", timeout=10000)
        SUBS.append((str(Path.home() / "Downloads"), "C:\\Users\\홍길동\\Downloads"))
        shot(pg, "g20_export_toast", ["#toast"], toast=True)
        share = tempfile.mkdtemp(prefix="ADDi-apps_")
        SUBS.insert(0, (share, "\\\\파일서버\\공유\\ADDi-apps"))
        pg.fill("#share-dir", share)
        pg.click("#share-save")
        pg.wait_for_selector("#share-list .empty-note")
        pg.evaluate("document.querySelector('#share-dir').value='\\\\\\\\파일서버\\\\공유\\\\ADDi-apps'")
        pg.locator("#share-h").scroll_into_view_if_needed()
        shot(pg, "g21_share_dir", ["#share-dir", "#share-pick", "#share-save"], clip="#settings .dialog")
        pg.fill("#share-dir", share)
        row.locator("button[title='내보내기·공유']").click()
        pg.click(".menu button:has-text('공유 폴더에 올리기')")
        pg.wait_for_selector("#publish:not([hidden])")
        pg.fill("#pub-desc", "길이·무게 단위를 바꿔 주는 앱")
        time.sleep(0.3)
        shot(pg, "g22_publish", ["#pub-desc", "#pub-ver", "#pub-go"], clip="#publish .dialog")
        pg.click("#pub-go")
        pg.wait_for_selector(".share-row:has-text('단위 변환기'):has-text('설치됨')")
        # 다른 사람이 올린 앱 하나 더(김철수)
        other = Path(share) / "meeting-notes"
        other.mkdir()
        (other / "app.html").write_text("<!doctype html><title>회의록 정리</title><meta name='addi-icon' content='🗒'><body>회의록</body>", encoding="utf-8")
        (other / "app.json").write_text(json.dumps({"share_id": "meeting-notes", "name": "회의록 정리", "icon": "🗒",
                                                    "version": "2.0", "author": "김철수", "description": "회의록을 붙여 넣으면 할 일·결정 사항만 뽑아 줍니다.",
                                                    "requires": [], "updated": "2026-12-09 10:00"}, ensure_ascii=False), encoding="utf-8")
        d = Path(share) / next(x.name for x in Path(share).iterdir() if x.name != "meeting-notes")
        info = json.loads((d / "app.json").read_text(encoding="utf-8"))
        info["version"] = "1.1"
        (d / "app.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
        pg.click("#share-refresh")
        pg.wait_for_selector(".share-row button:has-text('업데이트 v1.1')")
        pg.locator("#share-list").scroll_into_view_if_needed()
        time.sleep(0.3)
        shot(pg, "g23_share_list", [".share-row:has-text('회의록') button", ".share-row button:has-text('업데이트')"], clip="#settings .dialog")
        pg.keyboard.press("Escape")

        # ── MCP
        pg.click("#btn-settings")
        pg.click(".th[data-sec=mcp]")
        pg.wait_for_selector(".cat-card:has-text('파일 탐색')")
        time.sleep(0.3)
        shot(pg, "g24_mcp_catalog", ["#mcp-catalog"], clip="#settings .dialog")
        pg.click(".cat-card:has-text('파일 탐색')")
        pg.wait_for_selector("#cat-form:not([hidden]) input[data-key=folder]")
        pg.fill("#cat-form input[data-key=folder]", "C:\\Users\\홍길동\\Documents\\보고서")
        shot(pg, "g25_mcp_catalog_form", ["#cat-form input[data-key=folder]", "#cat-form .btn.primary"], clip="#cat-form")
        pg.click("#cat-form .icon-btn")
        mock_mcp = ROOT / "tests" / "mock_mcp.py"
        SUBS.insert(0, (str(mock_mcp), "C:\\tools\\calc_server.py"))
        SUBS.insert(0, (json.dumps(str(mock_mcp))[1:-1], "C:\\\\tools\\\\calc_server.py"))
        SUBS.insert(0, (sys.executable, "python"))
        pg.click("#mcp-add summary")
        pg.fill("#mcp-json", json.dumps({"mcpServers": {"calc": {"command": "python", "args": [str(mock_mcp)]}}}, indent=1).replace('"python"', json.dumps(sys.executable)))
        pg.wait_for_selector("#mcp-preview.ok-text")
        pg.click("#mcp-test")
        pg.wait_for_selector("#mcp-test-out .status-box.ok", timeout=20000)
        pg.evaluate("document.querySelector('#mcp-add').scrollIntoView({block: 'start'})")
        time.sleep(0.3)
        shot(pg, "g26_mcp_paste_test", ["#mcp-json", "#mcp-preview", "#mcp-test", "#mcp-test-out", "#mcp-save"], clip="#settings .dialog")
        pg.fill("#mcp-json", json.dumps({"mcpServers": {"calc": {"command": sys.executable, "args": [str(mock_mcp)]}}}))
        pg.click("#mcp-save")
        pg.wait_for_selector(".mcp-row:has-text('연결됨')", timeout=20000)
        pg.locator(".mcp-row").first.scroll_into_view_if_needed()
        time.sleep(0.3)
        shot(pg, "g27_mcp_connected", [".mcp-row:has-text('calc')", pg.locator(".mcp-row label:has-text('자동 허용')")], clip="#settings .dialog")
        pg.keyboard.press("Escape")
        pg.click(".tab[data-id=chat]")
        pg.click("#btn-new")
        pg.fill("#input", "2랑 3 더해줘")
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".msg.ai .tcard.approve", timeout=10000)
        time.sleep(0.3)
        ap = ".msg.ai .tcard.approve"
        shot(pg, "g28_mcp_approve", ["#mcp-badge", pg.locator(ap + " .btn.primary"), pg.locator(ap + " .btn").nth(1), pg.locator(ap + " .btn.danger")])
        pg.click(ap + " .btn.primary")
        pg.wait_for_function("[...document.querySelectorAll('.msg.ai .md')].some(e => e.textContent.includes('결과는 5'))", timeout=10000)
        pg.wait_for_selector("#btn-send:not([hidden])")
        time.sleep(0.3)
        shot(pg, "g29_mcp_result", [".msg.ai .chat-tools"])

        # 앱에서 MCP
        tool_app = """<!doctype html><html><head><title>계산 도구 앱</title><meta name="addi-icon" content="🔌">
<style>body{background:var(--addi-bg);color:var(--addi-text);font-family:sans-serif;padding:30px}
button{background:var(--addi-accent);color:#fff;border:0;padding:8px 14px;border-radius:8px}</style></head>
<body><h2>🔌 MCP 도구를 쓰는 앱</h2><button id=c>2 + 3 계산 (calc/add 도구)</button><pre id=r></pre>
<script>c.onclick=async()=>{r.textContent='결과 = '+await addi.callTool('calc/add',{a:2,b:3});};</script></body></html>"""
        core.apps.add("계산 도구 앱", tool_app, "🔌", app_id="app_tools")
        pg.evaluate("refreshTabs()")
        pg.click(".tab[data-id=app_tools]")
        fr = pg.frame_locator(".view.on iframe")
        fr.locator("#c").click()
        pg.wait_for_selector(".view.on .app-tools .tcard.approve", timeout=10000)
        time.sleep(0.3)
        shot(pg, "g30_app_tool_approve", [".view.on .app-tools .tcard.approve"])
        pg.click(".view.on .app-tools .tcard.approve .btn.primary")
        fr.locator("#r").filter(has_text="결과 = 5").wait_for(timeout=10000)

        # MATLAB
        from test_mcp import fake_matlab_install
        fk = fake_matlab_install(Path(tempfile.mkdtemp()))
        os.environ["APPDATA"] = fk["appdata"]
        SUBS.insert(0, (fk["appdata"], "C:\\Users\\홍길동\\AppData\\Roaming"))
        SUBS.insert(0, ("/MathWorks/Agentic Toolkits/v1/bin/matlab-mcp-server", "\\MathWorks\\Agentic Toolkits\\v1\\bin\\matlab-mcp-server.exe"))
        pg.click("#btn-settings")
        pg.click(".th[data-sec=mcp]")
        pg.click("#mcp-add summary")
        pg.click("#mcp-kind button[data-k=matlab]")
        pg.wait_for_selector("#ml-detect.ok")
        pg.evaluate("document.querySelector('#mcp-add').scrollIntoView({block: 'start'})")
        time.sleep(0.3)
        shot(pg, "g31_matlab", ["#mcp-kind button[data-k=matlab]", "#ml-detect", "#ml-server", "#ml-session", "#mcp-save"], clip="#settings .dialog")
        pg.keyboard.press("Escape")

        # 시크릿
        pg.click(".tab[data-id=chat]")
        pg.click("#btn-incog")
        pg.fill("#input", "이건 기록에 안 남지?")
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".msg.ai .md", timeout=10000)
        pg.wait_for_selector("#btn-send:not([hidden])")
        time.sleep(0.3)
        shot(pg, "g08_incognito", ["#btn-incog", "#incog-banner"])
        pg.click("#btn-incog")
        b.close()
    srv.shutdown()
    mock.shutdown()
    print("errors:", errors or "없음")


if __name__ == "__main__":
    main()
