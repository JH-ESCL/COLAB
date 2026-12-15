"""단독 HTML 앱(수식 변환기·논문 읽기 도우미)을 ADDi+ 기본 앱(builtin_apps/)으로 옮긴다.

단독 파일은 그대로 두고, ADDi+ 안에서 돌 때만 쓰는 부분을 덧붙인다.
  - 앱 탭은 격리된 창(sandbox, 별도 출처)이라 localStorage를 못 쓴다 → addi.store
  - 앱 탭은 바깥 서버에 직접 접속할 수 없다(보안: connect-src) → 논문 도우미의 LLM 호출은 addi.chatStream
    (ADDi+에 연결된 서버·API 키·모델 설정을 그대로 씀)
  - 복사는 addi.copy, 어두운 테마는 ADDi+ 테마를 따른다
같은 파일을 ADDi+ 밖(브라우저로 직접 열기)에서 열면 예전처럼 동작한다.

단독 앱을 고친 뒤 다시 옮기려면:
  python tools/embed_standalone_apps.py <수식변환기.html> <논문_읽기_도우미.html>
"""
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "builtin_apps"


def sub(text: str, old: str, new: str, count: int = 1) -> str:
    n = text.count(old)
    if n != count:
        raise SystemExit(f"바꿀 곳을 {count}곳 찾아야 하는데 {n}곳 찾았습니다:\n{old[:200]}")
    return text.replace(old, new)


def add_head(text: str, icon: str, css: str) -> str:
    text = sub(text, "</title>", f'</title>\n<meta name="addi-icon" content="{icon}">')
    i = text.find("</head>")
    if i < 0:
        raise SystemExit("</head>가 없습니다.")
    return text[:i] + f"<style>/* ADDi+ 어두운 테마 */\n{css.strip()}\n</style>\n" + text[i:]


# ------------------------------------------------------------------ 수식 변환기
EQ_DARK = """
html[data-theme=dark]{--bg:#1c1c1e;--fg:#ececec;--muted:#a3a3a8;--line:#343437;--soft:#2c2c2f;
  --accent:#8b80ff;--accent-soft:#2f2c4d;--err:#ff6b6b;--ok:#5ad17a;color-scheme:dark}
html[data-theme=dark] .card,html[data-theme=dark] .seg button,html[data-theme=dark] textarea,
html[data-theme=dark] input,html[data-theme=dark] select,html[data-theme=dark] .btn,
html[data-theme=dark] .palette .keys button,html[data-theme=dark] .chip{background:#242426;border-color:#3a3a3e;color:var(--fg)}
html[data-theme=dark] .seg button.on{background:var(--accent-soft);color:var(--accent)}
html[data-theme=dark] .btn.primary{background:var(--accent);border-color:var(--accent);color:#fff}
html[data-theme=dark] .palette .keys button:hover,html[data-theme=dark] .chip:hover{background:var(--accent-soft);border-color:#4b4680}
html[data-theme=dark] .toast{background:#ececec;color:#1c1c1e}
"""

EQ_PRE = """/* ADDi+ 기본 앱으로 돌 때: 저장은 addi.store, 복사는 addi.copy (앱 탭에서는 localStorage를 못 씀) */
var EQ_ADDI=!!(window.addi&&window.parent!==window),EQ_CACHE={};
window.__eqMain=function(){
"use strict";"""

EQ_STORE_OLD = 'function store(k,v){try{if(v===undefined)return localStorage.getItem("eqconv."+k);'
EQ_STORE_NEW = ('function store(k,v){if(EQ_ADDI){if(v===undefined)return Object.prototype.hasOwnProperty.call(EQ_CACHE,k)?EQ_CACHE[k]:null;'
                'EQ_CACHE[k]=String(v);addi.store.set(k,String(v)).catch(function(){});return;}'
                'try{if(v===undefined)return localStorage.getItem("eqconv."+k);')

EQ_COPY_OLD = "function copyText(s){\n"
EQ_COPY_NEW = "function copyText(s){\n  if(EQ_ADDI){addi.copy(String(s));return;}\n"

EQ_END_OLD = 'var lt=store("tab");if(lt&&$("tab-"+lt))showTab(lt);\n})();'
EQ_END_NEW = '''var lt=store("tab");if(lt&&$("tab-"+lt))showTab(lt);
};
(function(){
  var go=function(){window.__eqMain()};
  if(!EQ_ADDI)return go();
  var keys=["tab","mode","unit","hist"];
  Promise.all(keys.map(function(k){return addi.store.get(k,null).then(function(v){if(v!==null&&v!==undefined)EQ_CACHE[k]=String(v)},function(){})})).then(go,go);
})();'''


def eqconv(src: str) -> str:
    t = add_head(src, "∑", EQ_DARK)
    t = sub(t, '(function(){\n"use strict";\nvar $=function(id)', EQ_PRE + "\nvar $=function(id)")
    t = sub(t, EQ_STORE_OLD, EQ_STORE_NEW)
    t = sub(t, EQ_COPY_OLD, EQ_COPY_NEW)
    t = sub(t, EQ_END_OLD, EQ_END_NEW)
    return t


# ------------------------------------------------------------------ 논문 읽기 도우미
PAPER_DARK = """
html[data-theme=dark]{--bg:#1c1c1e;--panel:#242426;--soft:#2c2c2f;--line:#343437;--text:#ececec;--muted:#a3a3a8;
  --accent:#8b80ff;--accent-soft:#2f2c4d;--danger:#ff6b6b;--ok:#5ad17a;--warn:#f0b35a;color-scheme:dark}
html[data-theme=dark] button,html[data-theme=dark] input[type=text],html[data-theme=dark] input[type=password],
html[data-theme=dark] input[type=number],html[data-theme=dark] select,html[data-theme=dark] textarea,
html[data-theme=dark] header,html[data-theme=dark] .vbar,html[data-theme=dark] .side,html[data-theme=dark] #selPop,
html[data-theme=dark] .msg.bot,html[data-theme=dark] .dlg{background:#242426}
html[data-theme=dark] button.primary{background:var(--accent);border-color:var(--accent);color:#fff}
html[data-theme=dark] button.ghost{background:transparent}
html[data-theme=dark] .viewer{background:#151517}
html[data-theme=dark] .tag.ai{background:#1f3a29}
html[data-theme=dark] #toast{background:#ececec;color:#1c1c1e}
"""

PAPER_SHIM_AFTER = 'const baseName = () => (S.fileName || "논문").replace(/\\.pdf$/i, "");\n'
PAPER_SHIM = r'''
/* ================================================================ ADDi+ 기본 앱으로 돌 때
   - LLM은 ADDi+에 연결된 서버·API 키·모델 설정을 그대로 쓴다(addi.chatStream). 서버 주소·키는 묻지 않는다.
   - 앱 탭은 격리된 창이라 localStorage 대신 addi.store에 저장한다. */
const ADDI = !!(window.addi && window.parent !== window);
let ADDI_ROLES = {};
const LS = (() => {
  if (!ADDI) return {ready: Promise.resolve(),
    getItem: k => { try { return localStorage.getItem(k); } catch { return null; } },
    setItem: (k, v) => { try { localStorage.setItem(k, v); } catch {} }};
  const cache = {};
  const keys = ["paperHelper.cfg", "paperHelper.docs"];
  return {ready: Promise.all(keys.map(k => addi.store.get(k, null).then(v => { if (v != null) cache[k] = String(v); }, () => {}))),
    getItem: k => cache[k] ?? null,
    setItem: (k, v) => { cache[k] = String(v); addi.store.set(k, String(v)).catch(() => {}); }};
})();
function addiFirst(role) {
  if (role === "vision") return `<option value="">${ADDI_ROLES.vision ? `ADDi+ 이미지 모델 (${esc(ADDI_ROLES.vision)})` : "대화 모델과 같게"}</option>`;
  return `<option value="">ADDi+ 대화 모델${ADDI_ROLES.chat ? ` (${esc(ADDI_ROLES.chat)})` : ""}</option>`;
}
const modelLabel = () => cfg.model || (ADDI ? (ADDI_ROLES.chat || "ADDi+ 대화 모델") : "");
function abortErr() { return new DOMException("중지했습니다", "AbortError"); }
async function addiChat({messages, model, onToken, signal, maxTok, temperature}) {
  if (signal?.aborted) throw abortErr();
  const mt = +(maxTok || cfg.maxTok), req = {messages, model: model || cfg.model || "chat", temperature: temperature ?? +cfg.temp};
  if (mt > 0) req.max_tokens = mt;
  let got = false, thinking = false, stopped = false;
  const job = addi.chatStream(req,
    (tok, full) => { got = true; const s = stripThink(full); onToken?.(s.text, s.thinking); },
    () => { if (!got && !thinking) { thinking = true; onToken?.("", true); } });
  const onAbort = () => { stopped = true; job.stop(); };
  signal?.addEventListener("abort", onAbort);
  try {
    let out;
    try { out = await job; }
    catch (e) {
      if (stopped) throw abortErr();
      const m = String(e?.message || e);
      if (/context|too long|max_model_len|maximum.*token/i.test(m))
        throw new Error("입력이 모델 컨텍스트 길이를 넘었습니다. 설정에서 ‘한 번에 보낼 글자 수’를 줄여 주세요.\n" + m.slice(0, 200));
      throw new Error(m);
    }
    if (stopped) throw abortErr();
    return stripThink(String(out || "")).text.trim();
  } finally { signal?.removeEventListener("abort", onAbort); }
}
function addiSetup() {
  $("#setModal h2").textContent = "AI 설정";
  $("#setModal .hint").textContent = "ADDi+에 연결된 LLM 서버를 씁니다. 서버 주소·API 키는 ADDi+ 설정에서 바꿉니다.";
  $("#sUrl").closest(".row").style.display = "none";
  $("#sKey").closest(".row").style.display = "none";
}
'''


def paper(src: str) -> str:
    t = add_head(src, "📄", PAPER_DARK)
    t = sub(t, PAPER_SHIM_AFTER, PAPER_SHIM_AFTER + PAPER_SHIM)
    # 설정 읽기·저장
    t = sub(t, 'let cfg = Object.assign({}, DEF, JSON.parse(localStorage.getItem(CFG_KEY) || "{}"));\nlet sessionKey = cfg.key || "";',
            'let cfg = Object.assign({}, DEF);\nlet sessionKey = "";\n'
            'const cfgReady = LS.ready.then(() => { try { Object.assign(cfg, JSON.parse(LS.getItem(CFG_KEY) || "{}")); } catch {} sessionKey = cfg.key || ""; });')
    t = sub(t, "  localStorage.setItem(CFG_KEY, JSON.stringify(c));", "  LS.setItem(CFG_KEY, JSON.stringify(c));")
    t = sub(t, 'JSON.parse(localStorage.getItem(STORE_KEY) || "{}")', 'JSON.parse(LS.getItem(STORE_KEY) || "{}")', 2)
    t = sub(t, "    localStorage.setItem(STORE_KEY, JSON.stringify(all));", "    LS.setItem(STORE_KEY, JSON.stringify(all));")
    # LLM
    t = sub(t, "async function chat({messages, model, onToken, signal, maxTok, temperature}) {\n",
            "async function chat({messages, model, onToken, signal, maxTok, temperature}) {\n"
            "  if (ADDI) return addiChat({messages, model, onToken, signal, maxTok, temperature});\n")
    t = sub(t, "async function listModels() {\n",
            "async function listModels() {\n"
            "  if (ADDI) {\n"
            "    const r = await addi.models(); ADDI_ROLES = r.roles || {};\n"
            "    if (!r.connected) throw new Error(\"ADDi+가 LLM 서버에 연결되어 있지 않습니다. ADDi+ 설정을 확인하세요.\");\n"
            "    return (r.models || []).slice().sort((a, b) => a.localeCompare(b));\n"
            "  }\n")
    t = sub(t, "const model = (img && cfg.vision) || cfg.model;",
            'const model = (img && (cfg.vision || (ADDI && ADDI_ROLES.vision ? "vision" : ""))) || cfg.model;')
    t = sub(t, "async function copyText(text) {\n", "async function copyText(text) {\n  if (ADDI) { addi.copy(String(text)); return; }\n")
    # 설정 창
    t = sub(t, """fillModelSelect($("#sModel"), [], cfg.model, cfg.model ? "" : '<option value="">(목록 불러오기를 누르세요)</option>');""",
            """fillModelSelect($("#sModel"), [], cfg.model, ADDI ? addiFirst("chat") : cfg.model ? "" : '<option value="">(목록 불러오기를 누르세요)</option>');""")
    t = sub(t, """fillModelSelect($("#sVision"), [], cfg.vision, '<option value="">대화 모델과 같게</option>');\n  $("#sLang")""",
            """fillModelSelect($("#sVision"), [], cfg.vision, ADDI ? addiFirst("vision") : '<option value="">대화 모델과 같게</option>');\n  $("#sLang")""")
    t = sub(t, "  if (cfg.url) loadModels(true);", "  if (ADDI || cfg.url) loadModels(true);")
    t = sub(t, """    fillModelSelect($("#sModel"), ms, keep.m || pickChat(ms), "");
    fillModelSelect($("#sVision"), ms, keep.v, '<option value="">대화 모델과 같게</option>');
    if (!keep.v) {""",
            """    fillModelSelect($("#sModel"), ms, ADDI ? keep.m : keep.m || pickChat(ms), ADDI ? addiFirst("chat") : "");
    fillModelSelect($("#sVision"), ms, keep.v, ADDI ? addiFirst("vision") : '<option value="">대화 모델과 같게</option>');
    if (!keep.v && !ADDI) {""")
    t = sub(t, 'msg.textContent = quiet ? "서버에 연결하지 못했습니다. 주소를 확인하고 ‘목록 불러오기’를 누르세요." : e.message;',
            'msg.textContent = quiet && !ADDI ? "서버에 연결하지 못했습니다. 주소를 확인하고 ‘목록 불러오기’를 누르세요." : e.message;')
    t = sub(t, 'c.textContent = ok ? `● ${cfg.model || "연결됨"}` : "● LLM 연결 안 됨";',
            'c.textContent = ok ? `● ${modelLabel() || "연결됨"}` : "● LLM 연결 안 됨";')
    t = sub(t, '$("#conn").textContent = "● " + (cfg.model || "모델 미선택");', '$("#conn").textContent = "● " + (modelLabel() || "모델 미선택");')
    t = sub(t, "st.textContent = `완료 · 모델 ${cfg.model}`", "st.textContent = `완료 · 모델 ${modelLabel()}`")
    # 첫 실행
    t = sub(t, "(async () => {\n  if (cfg.model) {",
            "(async () => {\n  await cfgReady;\n"
            "  if (ADDI) {\n"
            "    addiSetup();\n"
            "    try { await listModels(); setConn(true); }\n"
            "    catch (e) { setConn(false); $(\"#conn\").title = e.message; }\n"
            "    return;\n"
            "  }\n"
            "  if (cfg.model) {")
    return t


def main(argv):
    if len(argv) != 3:
        print(__doc__)
        return 2
    eq, pp = (Path(a).read_text(encoding="utf-8") for a in argv[1:])
    (OUT / "eqconv.html").write_text(eqconv(eq), encoding="utf-8", newline="\n")
    (OUT / "paperhelper.html").write_text(paper(pp), encoding="utf-8", newline="\n")
    print("만들었습니다:", OUT / "eqconv.html", OUT / "paperhelper.html")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
