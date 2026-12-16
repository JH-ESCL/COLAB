/* ADDi+ 화면 — 탭(대화·코딩·HTML 앱), 대화, 설정, 앱 브리지 */
"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const h = (tag, attrs = {}, ...kids) => {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "text") el.textContent = v;
    else if (v !== undefined && v !== null && v !== false) el.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null) el.append(k.nodeType ? k : document.createTextNode(k));
  return el;
};
const TOKEN = window.ADDI_TOKEN;
const LS = {
  get(k, d) { try { const v = localStorage.getItem("addi:" + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem("addi:" + k, JSON.stringify(v)); } catch { /* 저장 불가 */ } },
};

async function api(path, opts = {}) {
  const init = { method: opts.method || (opts.body ? "POST" : "GET"), headers: { "X-ADDi-Token": TOKEN } };
  if (opts.body !== undefined) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(opts.body); }
  const r = await fetch("/api/" + path, init);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) { const er = new Error(data.error || `HTTP ${r.status}`); er.data = data; er.status = r.status; throw er; }
  return data;
}

async function sse(path, body, onEvent, signal) {
  const r = await fetch("/api/" + path, {
    method: "POST", headers: { "X-ADDi-Token": TOKEN, "Content-Type": "application/json" },
    body: JSON.stringify(body), signal,
  });
  if (!r.ok) { const d = await r.json().catch(() => ({})); throw new Error(d.error || `HTTP ${r.status}`); }
  const reader = r.body.getReader(), dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
      if (chunk.startsWith("data:")) { try { onEvent(JSON.parse(chunk.slice(5))); } catch (e) { console.error(e); } }
    }
  }
}

function toast(msg, ms = 2200) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove("show"), ms);
}
const fileURL = (id, dl) => `/api/files/${id}?k=${encodeURIComponent(TOKEN)}${dl ? "&download=1" : ""}`;
const esc = s => String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/* ================================================================ 상태 */
let S = { tabs: [], models: [], roles: {}, chat_models: [], config: {} };
let activeTab = (location.hash.match(/tab=([\w-]+)/) || [])[1] || LS.get("tab", "chat");   // ADDiPlus.exe --tab <앱 id>

async function loadState() {
  S = await api("state");
  applyTheme();
  renderTabs();
  renderConn();
  renderModelPick();
  renderMcpBadge();
  document.title = "ADDi+ v" + S.version; $(".brand").title = "ADDi+ v" + S.version; $("#ver").textContent = "v" + S.version; $("#home-path").textContent = "데이터 폴더: " + S.home;
}

/* ================================================================ 테마 */
const darkMQ = matchMedia("(prefers-color-scheme: dark)");
function currentTheme() {
  const t = S.config.theme || "system";
  return t === "system" ? (darkMQ.matches ? "dark" : "light") : t;
}
function applyTheme() {
  const t = currentTheme();
  document.documentElement.dataset.theme = t;
  $("#hlcss").href = `/vendor/hl-${t}.css`;
  $("#btn-theme").textContent = t === "dark" ? "☀" : "☾";
  $("#btn-theme").title = t === "dark" ? "밝은 화면" : "어두운 화면";
  for (const f of $$(".app-frame")) postTheme(f);
}
darkMQ.addEventListener("change", applyTheme);
$("#btn-theme").onclick = async () => {
  const next = currentTheme() === "dark" ? "light" : "dark";
  S.config.theme = next; applyTheme();
  api("settings", { body: { theme: next } }).catch(() => {});
};

/* ================================================================ 탭 */
function renderTabs() {
  const box = $("#tabs"); box.innerHTML = "";
  const visible = S.tabs.filter(t => !t.hidden);
  if (!visible.some(t => t.id === activeTab)) activeTab = "chat";
  for (const t of visible) {
    box.append(h("button", {
      class: "tab" + (t.id === activeTab ? " on" : ""), title: t.name, "data-id": t.id,
      onclick: () => switchTab(t.id),
      oncontextmenu: e => { e.preventDefault(); tabMenu(t, e); },
    }, h("span", { class: "ic", text: t.icon }), h("span", { class: "nm", text: t.name })));
  }
  // 지워진 앱의 iframe 정리
  for (const f of $$(".view[data-app]")) if (!S.tabs.some(t => t.id === f.dataset.app)) f.remove();
  showView();
}
function switchTab(id) { activeTab = id; LS.set("tab", id); renderTabs(); }
function showView() {
  for (const v of $$(".view")) v.classList.remove("on");
  const builtin = $(`.view[data-view="${activeTab}"]`);
  if (builtin) { builtin.classList.add("on"); if (activeTab === "chat") $("#input").focus(); return; }
  let v = $(`.view[data-app="${CSS.escape(activeTab)}"]`);
  if (!v) {
    const frame = h("iframe", {
      class: "app-frame", src: `/apps/${encodeURIComponent(activeTab)}/`,
      sandbox: "allow-scripts allow-forms allow-modals allow-popups allow-downloads",
      allow: "clipboard-write",
    });
    frame.addEventListener("load", () => postTheme(frame));
    v = h("section", { class: "view", "data-app": activeTab, "data-fresh": "1" }, frame);   // 앱 폴더 지켜보기의 기준점
    $("#app-views").append(v);
    setTimeout(() => appWatchTick(), 0);     // 앱 폴더 지켜보기 기준점을 바로 잡는다
  }
  v.classList.add("on");
}
function tabMenu(t, e) {
  const items = [["탭 숨기기", () => setHidden(t.id, true)]];
  if (!t.builtin) {
    items.push(["다시 불러오기", () => { const v = $(`.view[data-app="${CSS.escape(t.id)}"]`); if (v) v.remove(); showView(); }]);
    items.push(["📂 앱 폴더 열기", () => openAppFolder(t)]);
    items.push(["🧑‍💻 코딩 탭에서 AI로 고치기", () => editAppWithAI(t)]);
    if (t.bundled && t.modified) items.push(["↺ 원래 버전으로 되돌리기", () => restoreApp(t)]);
    items.push(["앱 삭제", () => removeApp(t), "danger"]);
  }
  if (t.id === "chat") items.length = 0;
  items.push(["앱 관리…", () => openSettings("apps")]);
  popMenu(e.clientX, e.clientY, items);
}
async function setHidden(id, hide) {
  const hidden = S.tabs.filter(t => t.hidden).map(t => t.id).filter(x => x !== id);
  if (hide) hidden.push(id);
  const r = await api("tabs", { body: { hidden } });
  S.tabs = r.tabs; renderTabs(); renderAppList();
}
async function moveTab(id, dir) {
  const order = S.tabs.map(t => t.id);
  const i = order.indexOf(id), j = i + dir;
  if (j < 0 || j >= order.length) return;
  [order[i], order[j]] = [order[j], order[i]];
  const r = await api("tabs", { body: { order } });
  S.tabs = r.tabs; renderTabs(); renderAppList();
}
async function removeApp(t) {
  if (!confirm(`'${t.name}' 앱을 삭제할까요?\n앱 파일이 지워집니다(다시 추가할 수 있습니다).`)) return;
  const r = await api("apps/" + encodeURIComponent(t.id), { method: "DELETE" });
  S.tabs = r.tabs; if (activeTab === t.id) activeTab = "chat";
  renderTabs(); renderAppList(); toast(`'${t.name}' 앱을 삭제했습니다.`);
}

function popMenu(x, y, items) {
  closeMenu();
  const m = h("div", { class: "menu" }, items.map(([label, fn, cls]) =>
    h("button", { class: cls || "", text: label, onclick: () => { closeMenu(); fn(); } })));
  document.body.append(m);
  const r = m.getBoundingClientRect();
  m.style.left = Math.min(x, innerWidth - r.width - 8) + "px";
  m.style.top = Math.min(y, innerHeight - r.height - 8) + "px";
  setTimeout(() => document.addEventListener("click", closeMenu, { once: true }), 0);
}
function closeMenu() { $$(".menu").forEach(m => m.remove()); }

/* ================================================================ 연결 표시 */
function renderConn() {
  const dot = $("#conn-dot"), txt = $("#conn-text");
  dot.className = "dot " + (S.connected ? "ok" : (S.error ? "bad" : ""));
  txt.textContent = S.connected ? `${hostOf(S.config.base_url)} · 모델 ${S.models.length}개`
    : (S.error ? "서버 연결 안 됨 — 눌러서 설정" : "연결 확인 중…");
}
const hostOf = u => { try { return new URL(u.includes("://") ? u : "http://" + u).host; } catch { return u; } };
$(".side-foot").onclick = () => openSettings("conn");

function renderModelPick() {
  const sel = $("#model-pick"), prev = sel.value || LS.get("model", "auto");
  sel.innerHTML = "";
  sel.append(h("option", { value: "auto", text: "자동 (추천)" }));
  for (const m of S.chat_models) {
    const role = Object.entries(S.roles).find(([, v]) => v === m);
    sel.append(h("option", { value: m, text: m + (role && ["chat", "vision"].includes(role[0]) ? ` · ${S.role_labels[role[0]]}` : "") }));
  }
  if (S.roles.image) sel.append(h("option", { value: "image", text: `그림 그리기 · ${S.roles.image}` }));
  if (S.roles.chat) sel.append(h("option", { value: "app", text: "🧩 아티팩트 만들기" }));
  sel.value = [...sel.options].some(o => o.value === prev) ? prev : "auto";
  updateRouteHint();
}
$("#model-pick").onchange = () => { LS.set("model", $("#model-pick").value); updateRouteHint(); };

/* ================================================================ 대화 목록 */
let convs = [], curConv = null, curMsgs = [];
async function loadConvs() { convs = await api("convs"); renderConvs(); }
function renderConvs() {
  const box = $("#conv-list"), q = $("#conv-search").value.trim().toLowerCase();
  box.innerHTML = "";
  const now = new Date(), day = 864e5, today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const groups = [["고정", c => c.pinned], ["오늘", c => c.updated * 1000 >= today], ["어제", c => c.updated * 1000 >= today - day],
    ["지난 7일", c => c.updated * 1000 >= today - 7 * day], ["지난 30일", c => c.updated * 1000 >= today - 30 * day], ["이전", () => true]];
  const used = new Set();
  for (const [name, test] of groups) {
    const items = convs.filter(c => !used.has(c.id) && test(c) && (!q || c.title.toLowerCase().includes(q)));
    if (!items.length) continue;
    box.append(h("div", { class: "conv-group", text: name }));
    for (const c of items) {
      used.add(c.id);
      box.append(h("div", { class: "conv" + (curConv === c.id ? " on" : ""), onclick: () => openConv(c.id) },
        h("span", { class: "t", text: (c.pinned ? "📌 " : "") + c.title }),
        h("button", { class: "more", text: "⋯", title: "더 보기", onclick: e => { e.stopPropagation(); convMenu(c, e); } })));
    }
  }
  if (!box.children.length) box.append(h("div", { class: "conv-group", text: q ? "검색 결과 없음" : "아직 대화가 없습니다" }));
}
$("#conv-search").oninput = renderConvs;
function convMenu(c, e) {
  popMenu(e.clientX, e.clientY, [
    ["이름 바꾸기", async () => {
      const t = prompt("대화 이름", c.title); if (!t || !t.trim()) return;
      await api("convs/" + c.id, { method: "PATCH", body: { title: t.trim() } }); await loadConvs();
      if (curConv === c.id) $("#chat-title").textContent = t.trim();
    }],
    [c.pinned ? "고정 해제" : "맨 위에 고정", async () => { await api("convs/" + c.id, { method: "PATCH", body: { pinned: c.pinned ? 0 : 1 } }); loadConvs(); }],
    ["삭제", async () => {
      if (!confirm(`'${c.title}' 대화를 삭제할까요?`)) return;
      await api("convs/" + c.id, { method: "DELETE" });
      if (curConv === c.id) newChat(); loadConvs();
    }, "danger"],
  ]);
}

/* ================================================================ 대화 */
let busy = null;   // {ctrl, convId}
const pending = []; // 첨부 [{id?, name, kind, busy, note}]

function newChat() {
  if (busy) return;
  leaveIncog();
  curConv = null; curMsgs = []; suggestSeq++; setSuggestion(""); closeArtifact();
  $("#chat-title").textContent = incog ? "🕶 시크릿 대화" : "새 대화";
  renderMsgs(); renderConvs(); $("#input").focus();
}
$("#btn-new").onclick = newChat;

async function openConv(id) {
  if (busy) { toast("답변이 끝난 뒤에 바꿀 수 있습니다."); return; }
  if (incog) setIncog(false);
  const c = await api("convs/" + id);
  curConv = id; curMsgs = c.messages; suggestSeq++; setSuggestion(""); closeArtifact();
  $("#chat-title").textContent = c.title;
  renderMsgs(); renderConvs(); scrollBottom(true);
}

function renderMsgs() {
  const box = $("#msgs"); box.innerHTML = "";
  $("#empty").hidden = curMsgs.length > 0;
  const lastAi = [...curMsgs].reverse().find(m => m.role === "assistant");
  for (const m of curMsgs) box.append(m.role === "user" ? userEl(m) : aiEl(m, m === lastAi));
}

function fileChip(f, removable) {
  const icon = { image: "🖼", text: "📄", drm: "🔒", empty: "📄", unsupported: "❔" }[f.kind] || "📄";
  const chip = h("span", { class: "fchip" + (f.busy ? " busy" : "") + (["drm", "unsupported"].includes(f.kind) || (f.kind === "empty") ? " warn" : ""),
    title: [f.name, f.note].filter(Boolean).join("\n") },
    f.kind === "image" && f.id ? h("img", { src: fileURL(f.id), alt: "" }) : h("span", { class: "fi", text: f.busy ? "⏳" : icon }),
    h("span", { class: "fn", text: f.name }));
  if (removable) chip.append(h("button", { class: "x", text: "✕", title: "빼기", onclick: () => { pending.splice(pending.indexOf(f), 1); renderPending(); } }));
  return chip;
}

function userEl(m) {
  const el = h("div", { class: "msg user", "data-id": m.id });
  if (m.files && m.files.length) el.append(h("div", { class: "files" }, m.files.map(f => fileChip(f))));
  if (m.content) el.append(h("div", { class: "bubble", text: m.content }));
  el.append(h("div", { class: "tools" },
    h("button", { text: "복사", onclick: () => copy(m.content) }),
    h("button", { text: "고치기", onclick: () => editMsg(m) })));
  return el;
}

function aiEl(m, isLast) {
  const el = h("div", { class: "msg ai", "data-id": m.id || "" });
  el.append(h("div", { class: "who" }, h("div", { class: "av", text: "A+" }), h("span", { class: "mname", text: m.model || "ADDi+" })));
  const think = h("details", { class: "think", hidden: !m.think }, h("summary", { text: "생각 과정" }), h("div", { class: "tb", text: m.think || "" }));
  el.append(think);
  const body = h("div", { class: "md" });
  el.append(body);
  const mt = m.meta || {};
  if (mt.tools && mt.tools.length) el.insertBefore(h("div", { class: "chat-tools" }, mt.tools.map(t => toolCard(t))), body);
  setMD(body, m.content || "", { art: true });
  if (mt.app) el.append(appRow(mt.app));
  if (mt.artifact) el.append(artCard(mt.artifact, m.id));
  if (mt.doc) el.append(docCard(mt.doc));
  for (const f of m.files || []) if (f.kind === "image") el.append(genImg(f));
  if (m.meta && m.meta.finish === "length") el.append(h("div", { class: "muted small", text: "⚠ 답변이 길이 제한으로 잘렸습니다." }));
  if (m.meta && m.meta.finish === "stopped") el.append(h("div", { class: "muted small", text: "⏹ 중간에 멈춘 답변입니다." }));
  const tools = h("div", { class: "tools" }, h("button", { text: "복사", onclick: () => copy(m.content) }));
  if (isLast) tools.append(h("button", { text: "다시 생성", onclick: () => regen(m) }));
  el.append(tools);
  return el;
}

// 슬라이드(.pptx)·Word(.docx) 결과: 저장(다른 이름으로 저장 창) · 열기(PowerPoint·Word로 바로)
function docCard(d) {
  const kind = { pptx: `슬라이드 ${d.count || 0}장`, xlsx: `Excel · 시트 ${d.count || 0}개`, pdf: "PDF 문서", md: "Markdown 문서", csv: "CSV 표" }[d.format] || "Word 문서";
  const app = { pptx: "PowerPoint", xlsx: "Excel", pdf: "PDF 보기 프로그램", csv: "Excel", md: "기본 프로그램" }[d.format] || "Word";
  const kb = d.size ? ` · ${Math.max(1, Math.round(d.size / 1024))}KB` : "";
  return h("div", { class: "art-card doc-card", "data-file": d.file || "" },
    h("span", { class: "a-ic", text: d.icon || "📄" }),
    h("span", { class: "a-tx" }, h("b", { text: d.name || "문서" }), h("span", { text: (d.version > 1 ? `버전 ${d.version} · ` : "") + kind + kb })),
    h("button", { class: "btn small", text: "열기", title: app + "로 열기",
      onclick: async () => { try { await api("files/open", { body: { file_id: d.file } }); } catch (e) { toast("열지 못했습니다: " + e.message); } } }),
    h("button", { class: "btn small primary", text: "저장", title: "저장할 위치 고르기", onclick: () => saveToDownloads({ file_id: d.file }) }));
}

function genImg(f) {
  const wrap = h("div", {});
  wrap.append(h("img", { class: "gen-img", src: fileURL(f.id), alt: f.note || "생성된 그림", title: f.note || "",
    onclick: () => { const lb = h("div", { class: "lightbox", onclick: () => lb.remove() }, h("img", { src: fileURL(f.id) })); document.body.append(lb); } }));
  wrap.append(h("div", { class: "tools", style: "opacity:1" },
    h("button", { text: "다운로드 폴더에 저장", onclick: () => saveToDownloads({ file_id: f.id }) })));
  return wrap;
}

async function saveToDownloads(body) {
  try { const r = await api("save", { body: { ask: true, ...body } }); if (!r.cancelled) toast("저장했습니다: " + r.path, 4000); }
  catch (e) { toast("저장 실패: " + e.message); }
}

/* 마크다운 */
marked.setOptions({ gfm: true, breaks: true });
// **굵게**: 표준 규칙은 `**F(x)**는`처럼 문장부호 뒤에 한글이 붙으면 굵게로 보지 않아 ** 가 그대로 보인다 → 느슨하게 처리
marked.use({ extensions: [{
  name: "strongLoose", level: "inline",
  start(src) { const i = src.indexOf("**"); return i < 0 ? undefined : i; },
  tokenizer(src) {
    const m = /^\*\*(?![\s*])([^\n]*?[^\s*])\*\*(?!\*)/.exec(src);
    if (m) return { type: "strongLoose", raw: m[0], tokens: this.lexer.inlineTokens(m[1]) };
  },
  renderer(t) { return "<strong>" + this.parser.parseInline(t.tokens) + "</strong>"; },
}] });

// 수식: $…$, $$…$$, \(…\), \[…\] → KaTeX (코드 블록·인라인 코드 안은 그대로)
function extractMath(text) {
  const out = [];
  if (typeof katex === "undefined" || !/[$\\]/.test(text)) return { text, out };
  const put = (tex, display) => {
    let html;
    try { html = katex.renderToString(tex.trim(), { displayMode: display, throwOnError: false, output: "htmlAndMathml" }); }
    catch { return null; }
    out.push(html); return `MATHPH${out.length - 1}END`;
  };
  const parts = text.split(/(```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)|`[^`\n]*`)/);
  for (let i = 0; i < parts.length; i += 2) {
    parts[i] = parts[i]
      .replace(/\$\$([\s\S]+?)\$\$/g, (m, t) => { const p = put(t, true); return p ? `\n\n${p}\n\n` : m; })
      .replace(/\\\[([\s\S]+?)\\\]/g, (m, t) => { const p = put(t, true); return p ? `\n\n${p}\n\n` : m; })
      .replace(/\\\(([\s\S]+?)\\\)/g, (m, t) => put(t, false) || m)
      // $x$: 여는 $ 뒤·닫는 $ 앞은 공백이 아니고, 닫는 $ 뒤에 숫자가 없어야 함 ($5와 $10 같은 금액 제외)
      .replace(/(^|[^\\$])\$(?![\s$])([^\n$]*?[^\s\\$])\$(?!\d)/g, (m, pre, t) => { const p = put(t, false); return p ? pre + p : m; });
  }
  return { text: parts.join(""), out };
}
function setMD(el, text, opt = {}) {
  const math = extractMath(text || "");
  let html = DOMPurify.sanitize(marked.parse(math.text), { ADD_ATTR: ["target"] });
  if (math.out.length) html = html.replace(/MATHPH(\d+)END/g, (m, i) => math.out[+i] ?? m);
  el.innerHTML = html;
  for (const pre of $$("pre", el)) {
    const code = $("code", pre);
    if (!code) continue;
    const lang = (code.className.match(/language-([\w+-]+)/) || [])[1];
    try { hljs.highlightElement(code); } catch { /* 모르는 언어 */ }
    if (lang) { pre.classList.add("has-lang"); pre.prepend(h("span", { class: "lang", text: lang })); }
    pre.append(h("button", { class: "copy", text: "복사", onclick: () => copy(code.textContent) }));
    if (opt.art && artLike(lang, code.textContent))
      pre.append(h("button", { class: "art-run", text: "▶ 미리보기", title: "아티팩트로 실행해 보기",
        onclick: () => openArtifact({ name: artTitle(code.textContent) || "미리보기", icon: lang === "svg" ? "🖼" : "📄", inline: true }, null, code.textContent) }));
  }
  for (const a of $$("a", el)) { a.target = "_blank"; a.rel = "noopener"; }
}

function copy(text) {
  const done = () => toast("복사했습니다.");
  if (navigator.clipboard && window.isSecureContext !== false) navigator.clipboard.writeText(text).then(done, () => fallbackCopy(text, done));
  else fallbackCopy(text, done);
}
function fallbackCopy(text, done) {
  const ta = h("textarea", { style: "position:fixed;opacity:0" }); ta.value = text; document.body.append(ta);
  ta.select(); try { document.execCommand("copy"); done(); } catch { toast("복사하지 못했습니다."); } ta.remove();
}

function scrollBottom(force) {
  const s = $("#scroll");
  if (force || s.scrollHeight - s.scrollTop - s.clientHeight < 140) s.scrollTop = s.scrollHeight;
}

/* 보내기 */
async function send(opts = {}) {
  if (busy) return;
  suggestSeq++; setSuggestion("");
  const text = opts.text !== undefined ? opts.text : $("#input").value.trim();
  if (pending.some(f => f.busy)) { toast("파일을 올리는 중입니다…"); return; }
  const files = opts.regen_from ? [] : pending.map(f => f.id);
  if (!opts.regen_from && !text && !files.length) return;
  if (!S.connected && !opts.regen_from) {
    toast("LLM 서버에 연결되지 않았습니다. 설정을 확인하세요.");
  }
  const body = { conv_id: curConv, text, files, model: $("#model-pick").value, incognito: incog, ...opts };
  if (!opts.regen_from && !opts.edit_id) {
    curMsgs.push({ id: "tmp", role: "user", content: text, files: pending.map(f => ({ ...f })) });
    $("#input").value = ""; autoGrow(); pending.length = 0; renderPending(); updateRouteHint();
  }
  renderMsgs();
  const m = { role: "assistant", content: "", think: "", model: "" };
  const el = aiEl(m, false);
  $(".tools", el).hidden = true;
  const md = $(".md", el), think = $("details.think", el), tb = $(".tb", think);
  const status = h("div", { class: "status-line" }, h("span", { class: "spin" }), h("span", { text: "생각하는 중…" }));
  el.insertBefore(status, md);
  $("#msgs").append(el); $("#empty").hidden = true; scrollBottom(true);

  const ctrl = new AbortController();
  busy = { ctrl, convId: curConv };
  setBusy(true);
  let answer = "", thinking = "", raf = 0, failed = "", runId = "";
  const tbox = h("div", { class: "chat-tools" }), cards = {};
  el.insertBefore(tbox, md);
  const paint = () => { raf = 0; setMD(md, answer, { art: true }); md.classList.add("cursor"); tb.textContent = thinking; scrollBottom(); };
  const schedule = () => { if (!raf) raf = requestAnimationFrame(paint); };
  try {
    await sse("chat", body, ev => {
      switch (ev.t) {
        case "meta":
          busy.convId = curConv = ev.conv_id; $("#chat-title").textContent = incog ? "🕶 " + ev.title : ev.title;
          if (!incog && !convs.some(c => c.id === ev.conv_id)) loadConvs();
          break;
        case "model": $(".mname", el).textContent = ev.v; break;
        case "status": $("span:last-child", status).textContent = ev.v; break;
        case "think":
          thinking += ev.v; think.hidden = false; $("span:last-child", status).textContent = "생각하는 중…";
          if (!think.dataset.touched) think.open = true;
          schedule(); break;
        case "retro": thinking += answer; answer = ""; think.hidden = false; schedule(); break;
        case "text":
          if (!answer && think.open && !think.dataset.touched) think.open = false;
          answer += ev.v; status.hidden = true; schedule(); break;
        case "image": el.insertBefore(genImg(ev.file), $(".tools", el)); status.hidden = true; break;
        case "run": runId = ev.run_id; break;
        case "approve": { status.hidden = true; const c = approveCard(ev, runId); cards[ev.id] = c; tbox.append(c); scrollBottom(true); notifyApproval("chat"); break; }
        case "tool_start": case "tool": {
          const c = toolCard(ev, { running: ev.t === "tool_start" });
          if (cards[ev.id]) cards[ev.id].replaceWith(c); else tbox.append(c);
          cards[ev.id] = c; status.hidden = false;
          $("span:last-child", status).textContent = ev.t === "tool_start" ? "도구 실행 중…" : "결과를 보고 답하는 중…"; scrollBottom(); break;
        }
        case "artifact":
          status.hidden = true;
          if (ev.tabs) { S.tabs = ev.tabs; const v = $(`.view[data-app="${CSS.escape(ev.artifact.app_id)}"]`); if (v) v.remove(); renderTabs(); }
          openArtifact(ev.artifact, ev.msg_id); break;
        case "doc": status.hidden = true; el.insertBefore(docCard(ev.doc), $(".tools", el)); break;
        case "app":
          S.tabs = ev.tabs; if (ev.app.updated) { const v = $(`.view[data-app="${CSS.escape(ev.app.id)}"]`); if (v) v.remove(); }
          renderTabs(); renderAppList(); toast(`${ev.app.icon} ${ev.app.name} 앱을 ${ev.app.updated ? "고쳤습니다" : "탭에 추가했습니다"}`); break;
        case "notice": el.insertBefore(h("div", { class: "notice", text: "ℹ " + ev.v }), md); break;
        case "error": failed = ev.v; break;
      }
    }, ctrl.signal);
  } catch (e) {
    if (e.name !== "AbortError") failed = e.message;
  }
  cancelAnimationFrame(raf);
  busy = null; setBusy(false);
  if (curConv) {
    try { const c = await api("convs/" + curConv + (incog ? "?incognito=1" : "")); curMsgs = c.messages; } catch { /* 무시 */ }
  }
  renderMsgs();
  if (failed) $("#msgs").append(h("div", { class: "err", text: "⚠ " + failed }));
  scrollBottom(true);
  if (!incog) loadConvs();
  refreshTabs().catch(() => {});   // MCP 도구 수·새 앱 반영
  if (!failed) loadSuggestion();
}
// 사용자가 생각 과정을 직접 열고 닫으면 자동으로 접지 않는다
document.addEventListener("click", e => { const s = e.target.closest && e.target.closest("details.think > summary"); if (s) s.parentElement.dataset.touched = "1"; });

function setBusy(on) {
  $("#btn-send").hidden = on; $("#btn-stop").hidden = !on;
}
$("#btn-send").onclick = () => send();
$("#btn-stop").onclick = async () => {
  if (!busy) return;
  try { await api("stop", { body: { id: busy.convId || "" } }); } catch { /* 무시 */ }
  setTimeout(() => busy && busy.ctrl.abort(), 1500);
};
function regen(m) { send({ text: "", regen_from: m.id }); }
function editMsg(m) {
  if (busy) return;
  const t = prompt("질문 고치기 (이후 대화는 지워집니다)", m.content);
  if (t === null || !t.trim()) return;
  const idx = curMsgs.indexOf(m);
  curMsgs = curMsgs.slice(0, idx).concat([{ ...m, content: t.trim() }]);
  send({ text: t.trim(), edit_id: m.id, files: (m.files || []).map(f => f.id) });
}

const input = $("#input");
/* 답변이 끝나면 입력창에 '다음에 물어볼 말' 추천 (Tab 또는 → 로 채우기) */
const INPUT_PH = input.placeholder;
let suggestion = "", suggestSeq = 0;
function setSuggestion(t) {
  suggestion = t || "";
  input.placeholder = suggestion ? `${suggestion}    ⇥ Tab` : INPUT_PH;
  input.classList.toggle("suggest", !!suggestion);
}
async function loadSuggestion() {
  const seq = ++suggestSeq, conv = curConv;
  setSuggestion("");
  if (!conv || S.config.suggest === false) return;
  try {
    const r = await api("suggest", { body: { conv_id: conv, incognito: incog } });
    if (seq === suggestSeq && conv === curConv && !busy && !input.value) setSuggestion(r.text);
  } catch { /* 추천은 없어도 됨 */ }
}
function autoGrow() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 240) + "px"; }
input.addEventListener("input", () => { autoGrow(); updateRouteHint(); });
input.addEventListener("keydown", e => {
  if (suggestion && !input.value && !e.isComposing && (e.key === "Tab" || e.key === "ArrowRight") && !e.shiftKey) {
    e.preventDefault(); input.value = suggestion; setSuggestion(""); autoGrow(); updateRouteHint(); return;
  }
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
});

let routeSeq = 0, routeTimer = 0;
function updateRouteHint() {
  const sel = $("#model-pick").value, hint = $("#route-hint");
  if (sel !== "auto") { hint.textContent = ""; return; }
  const hasImg = pending.some(f => f.kind === "image");
  const text = input.value;
  const plain = () => hasImg && S.roles.vision ? `🖼 이미지 → ${S.roles.vision}` : (S.roles.chat ? `→ ${S.roles.chat}` : "");
  if (!text.trim()) { hint.textContent = plain(); return; }
  clearTimeout(routeTimer);
  const seq = ++routeSeq;
  routeTimer = setTimeout(async () => {
    let r;
    try { r = await api("route", { body: { text, conv_id: curConv, incognito: incog, has_img: hasImg } }); } catch { return; }
    if (seq !== routeSeq) return;
    if (!r.sure && S.roles.chat) hint.textContent = "🤖 요청을 보고 알맞은 기능을 골라 답함";
    else if (r.kind === "app" && S.roles.chat) hint.textContent = "🧩 아티팩트로 만들어 옆에서 실행";
    else if (r.kind === "app_edit" && S.roles.chat) hint.textContent = `🧩 ${r.prev ? "‘" + r.prev + "’" : "방금 만든 아티팩트"} 고치기`;
    else if (r.kind === "pptx" && S.roles.chat) hint.textContent = "📊 슬라이드(PowerPoint 파일)로 만들기";
    else if (r.kind === "docx" && S.roles.chat) hint.textContent = "📄 Word 문서 파일로 만들기";
    else if (r.kind === "xlsx" && S.roles.chat) hint.textContent = "📗 Excel 파일로 만들기";
    else if (r.kind === "pdf" && S.roles.chat) hint.textContent = "📕 PDF 파일로 만들기";
    else if (r.kind === "md" && S.roles.chat) hint.textContent = "📝 Markdown 파일로 만들기";
    else if (r.kind === "csv" && S.roles.chat) hint.textContent = "🧾 CSV 파일로 만들기";
    else if (r.kind === "doc_edit" && S.roles.chat) hint.textContent = `📄 ${r.prev ? "‘" + r.prev + "’" : "방금 만든 문서"} 고치기`;
    else if (r.kind === "image" && S.roles.image) hint.textContent = `🎨 그림 그리기 → ${S.roles.image}`;
    else hint.textContent = plain();
  }, 180);
}

/* 첨부 */
$("#btn-attach").onclick = () => $("#file-input").click();
$("#file-input").onchange = e => { addFiles([...e.target.files]); e.target.value = ""; };
const comp = $("#composer");
for (const ev of ["dragenter", "dragover"]) comp.addEventListener(ev, e => { e.preventDefault(); comp.classList.add("drag"); });
for (const ev of ["dragleave", "drop"]) comp.addEventListener(ev, () => comp.classList.remove("drag"));
comp.addEventListener("drop", e => { e.preventDefault(); addFiles([...e.dataTransfer.files]); });
$(".chat").addEventListener("dragover", e => e.preventDefault());
$(".chat").addEventListener("drop", e => { e.preventDefault(); if (!comp.contains(e.target)) addFiles([...e.dataTransfer.files]); });
input.addEventListener("paste", e => {
  const files = [...(e.clipboardData || {}).files || []];
  if (files.length) { e.preventDefault(); addFiles(files.map((f, i) => f.name && f.name !== "image.png" ? f : new File([f], `붙여넣은_이미지_${Date.now()}_${i}.png`, { type: f.type }))); }
});

function readB64(file) {
  return new Promise((res, rej) => {
    const r = new FileReader();
    r.onload = () => res(String(r.result).split(",")[1] || "");
    r.onerror = () => rej(r.error); r.readAsDataURL(file);
  });
}
async function addFiles(files) {
  for (const file of files) {
    if (file.size > 60 * 1024 * 1024) { toast(`${file.name}: 60MB를 넘는 파일은 첨부할 수 없습니다.`); continue; }
    const item = { name: file.name, kind: /^image\//.test(file.type) ? "image" : "text", busy: true };
    pending.push(item); renderPending();
    try {
      const f = await api("upload", { body: { name: file.name, b64: await readB64(file), incognito: incog } });
      Object.assign(item, f, { busy: false });
      if (f.note) toast(`${f.name}: ${f.note}`, 3500);
    } catch (e) {
      pending.splice(pending.indexOf(item), 1); toast(`${file.name}: ${e.message}`);
    }
    renderPending();
  }
}
function renderPending() {
  const box = $("#attach-list"); box.innerHTML = "";
  for (const f of pending) box.append(fileChip(f, true));
  updateRouteHint();
}

/* 첫 화면 추천 질문 */
const CHIPS = ["회의록을 핵심만 요약해 줘", "이 엑셀 데이터를 분석해 줘", "파이썬으로 폴더 안 파일 이름 바꾸는 코드", "보고서 문장을 매끄럽게 다듬어 줘", "귀여운 로봇 마스코트 그려줘"];
for (const c of CHIPS) $("#chips").append(h("button", { class: "chip", text: c, onclick: () => { input.value = c; autoGrow(); updateRouteHint(); input.focus(); } }));

/* ================================================================ 설정 */
function openModal(id) { $("#" + id).hidden = false; }
function closeModal(el) { el.closest(".modal").hidden = true; refreshTabs().catch(() => {}); }
document.addEventListener("click", e => { if (e.target.matches("[data-close]")) closeModal(e.target); if (e.target.classList.contains("modal")) e.target.hidden = true; });
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && $$(".modal").some(m => !m.hidden)) { $$(".modal").forEach(m => m.hidden = true); refreshTabs().catch(() => {}); }
});
$("#btn-settings").onclick = () => openSettings("conn");
for (const b of $$(".th")) b.onclick = () => { showSec(b.dataset.sec); if (b.dataset.sec === "py") loadPy(); };
function showSec(sec) {
  for (const b of $$(".th")) b.classList.toggle("on", b.dataset.sec === sec);
  for (const s of $$("#settings .sec")) s.hidden = s.dataset.sec !== sec;
}
function openSettings(sec) {
  $("#s-url").value = S.config.base_url || "";
  $("#s-key").value = ""; $("#s-key").placeholder = S.config.has_key ? "저장된 키 사용 중 (바꾸려면 입력)" : "비워 두면 키 없이 연결";
  $("#s-savekey").checked = !!S.config.save_key;
  $("#s-ctx").value = S.config.context || 0;
  $("#s-suggest").checked = S.config.suggest !== false;
  renderSettingsStatus(); renderRoles(); renderAppList(); $("#s-probe-out").innerHTML = "";
  if (sec === "apps") loadShare();
  showSec(sec || "conn"); openModal("settings");
  if (sec === "mcp") { loadMcp(); loadCatalog(); }
  if (sec === "py") loadPy();
}
function renderSettingsStatus() {
  const b = $("#s-status");
  b.className = "status-box " + (S.connected ? "ok" : (S.error ? "bad" : ""));
  b.textContent = S.connected ? `✓ 연결됨 · 서버 종류: ${S.kind} · 모델 ${S.models.length}개` : (S.error ? "✕ " + S.error : "연결 정보 없음");
}
function renderRoles() {
  const box = $("#s-roles"); box.innerHTML = "";
  if (!S.models.length) return;
  const grid = h("div", { class: "roles-grid" });
  for (const [r, label] of Object.entries(S.role_labels)) {
    const sel = h("select", { "data-role": r }, h("option", { value: "", text: "(사용 안 함)" }),
      S.models.map(m => h("option", { value: m.id, text: m.id + (m.ctx ? ` (${Math.round(m.ctx / 1024)}K)` : "") })));
    sel.value = S.roles[r] || "";
    grid.append(h("span", { text: label }), sel);
  }
  box.append(h("label", { text: "역할별 모델" }), grid);
}
$("#s-connect").onclick = async () => {
  const b = $("#s-connect"); b.disabled = true; b.textContent = "연결 중…";
  try {
    const body = { base_url: $("#s-url").value.trim(), save_key: $("#s-savekey").checked };
    if ($("#s-key").value) body.api_key = $("#s-key").value;
    S = await api("connect", { body });
    $("#s-url").value = S.config.base_url;
    renderSettingsStatus(); renderRoles(); renderConn(); renderModelPick();
  } catch (e) { $("#s-status").className = "status-box bad"; $("#s-status").textContent = "✕ " + e.message; }
  b.disabled = false; b.textContent = "연결";
};
$("#s-save").onclick = async () => {
  const roles = {}; for (const s of $$("#s-roles select")) roles[s.dataset.role] = s.value;
  const body = { roles, context: parseInt($("#s-ctx").value || "0", 10) || 0, save_key: $("#s-savekey").checked, suggest: $("#s-suggest").checked };
  if ($("#s-key").value) body.api_key = $("#s-key").value;
  S = await api("settings", { body });
  if ($("#s-url").value.trim() && $("#s-url").value.trim() !== S.config.base_url) { $("#s-connect").click(); return; }
  renderConn(); renderModelPick(); toast("저장했습니다."); $("#settings").hidden = true;
};
async function runProbe(full) {
  const out = $("#s-probe-out");
  out.innerHTML = ""; out.append(h("div", { class: "status-line", style: "margin-top:12px" }, h("span", { class: "spin" }), h("span", { text: full ? "전체 진단 중… (그림 그리기까지 1~2분 걸릴 수 있음)" : "서버 진단 중…" })));
  try {
    const r = await api("probe" + (full ? "?full=1" : ""));
    S = r.state; renderSettingsStatus(); renderRoles(); renderConn(); renderModelPick();
    out.innerHTML = "";
    setTimeout(() => out.scrollIntoView({ block: "end", behavior: "smooth" }), 50);
    out.append(h("div", { class: "probe" }, r.checks.map(c => h("div", {},
      h("span", { text: c.ok ? "✅" : "⚠️" }), h("b", { text: c.name }), h("span", { class: "d", text: String(c.detail) }),
      h("span", { class: "ms", text: c.ms ? c.ms + "ms" : "" })))));
  } catch (e) { out.innerHTML = ""; out.append(h("div", { class: "err", text: e.message })); }
}
$("#s-probe").onclick = () => runProbe(false);
$("#s-probe-full").onclick = () => runProbe(true);

/* 앱 관리 */
function renderAppList() {
  const box = $("#app-list"); if (!box) return; box.innerHTML = "";
  S.tabs.forEach((t, i) => {
    box.append(h("div", { class: "app-row" },
      h("span", { class: "ai", text: t.icon }),
      h("span", { class: "an" }, t.name, h("small", { text: t.builtin ? "기본 탭" :
        `HTML 앱${t.version ? " v" + t.version : ""}${t.author ? " · " + t.author : ""} · ${t.added || ""}${t.bundled ? " · 기본 제공" : ""}${t.modified ? " · 직접 고침" : ""}${t.share_id ? " · 공유됨" : ""}` })),
      t.builtin ? h("span", { style: "width:34px" }) : h("button", { class: "icon-btn", text: "✏️", title: "앱 고치기·폴더 열기", onclick: e => editMenu(e, t) }),
      t.builtin ? h("span", { style: "width:34px" }) : h("button", { class: "icon-btn", text: "📤", title: "내보내기·공유", onclick: e => shareMenu(e, t) }),
      h("button", { class: "icon-btn", text: "↑", title: "위로", disabled: i === 0, onclick: () => moveTab(t.id, -1) }),
      h("button", { class: "icon-btn", text: "↓", title: "아래로", disabled: i === S.tabs.length - 1, onclick: () => moveTab(t.id, 1) }),
      t.id === "chat" ? h("span", { style: "width:58px" }) :
        h("button", { class: "btn", text: t.hidden ? "보이기" : "숨기기", onclick: () => setHidden(t.id, !t.hidden) }),
      t.builtin ? h("span", { style: "width:52px" }) : h("button", { class: "btn danger", text: "삭제", onclick: () => removeApp(t) })));
  });
}
$("#s-addapp").onclick = () => openAddApp();

/* ================================================================ 앱 배포: 내보내기·가져오기·공유 폴더 */
function shareMenu(e, t) {
  popMenu(e.clientX, e.clientY, [
    ["📄 .html 파일로 내보내기", () => exportApp(t, "html")],
    ["📦 MCP 설정까지 .zip으로 내보내기", () => exportApp(t, "zip")],
    ["☁️ 공유 폴더에 올리기", () => openPublish(t)],
  ]);
}
async function exportApp(t, format) {
  try {
    const r = await api(`apps/${encodeURIComponent(t.id)}/export`, { body: { format } });
    toast(`내보냈습니다: ${r.path}` + (r.blanked.length ? `\n(보안을 위해 비운 값: ${r.blanked.join(", ")} — 받는 사람이 직접 넣어야 합니다)` : ""), 6000);
  } catch (er) { toast(er.message, 4000); }
}
function missingNote(missing) {
  if (!missing || !missing.length) return;
  toast(`이 앱은 MCP 서버 ‘${missing.join(", ")}’을(를) 씁니다. 설정 → MCP에서 연결하세요.`, 7000);
}
let pubApp = null;
async function openPublish(t) {
  if (!S.config.share_dir) { openSettings("apps"); $("#share-dir").focus(); toast("먼저 공유 폴더를 정하세요."); return; }
  pubApp = t;
  $("#pub-app").innerHTML = "";
  $("#pub-app").append(h("span", { class: "ai", text: t.icon }), h("b", { text: t.name }),
    h("span", { class: "muted small", text: t.version ? ` 지금 v${t.version}` : " 처음 올림" }));
  $("#pub-desc").value = t.description || ""; $("#pub-ver").value = "";
  $("#pub-req").textContent = "";
  try {
    const r = await api("apps/requires", { body: { app_id: t.id } });
    if (r.requires.length) $("#pub-req").textContent = `🔌 이 앱이 쓰는 MCP 서버: ${r.requires.join(", ")} — 받는 사람 PC에도 연결돼 있어야 합니다.`;
  } catch { /* 무시 */ }
  openModal("publish"); $("#pub-desc").focus();
}
$("#pub-go").onclick = async () => {
  const body = { app_id: pubApp.id, description: $("#pub-desc").value.trim(), version: $("#pub-ver").value.trim() };
  const go = async overwrite => {
    const r = await api("share/publish", { body: { ...body, overwrite } });
    S.tabs = r.tabs; renderAppList(); renderShare(r.apps); $("#publish").hidden = true;
    toast(`‘${r.published.name}’ v${r.published.version}을(를) 공유 폴더에 올렸습니다.`, 4000);
  };
  try { await go(false); }
  catch (er) {
    if (er.data && er.data.confirm && confirm(er.message)) { try { await go(true); } catch (e2) { toast(e2.message, 4500); } }
    else toast(er.message, 4500);
  }
};
async function loadShare() {
  $("#share-dir").value = S.config.share_dir || "";
  if (!S.config.share_dir) { renderShare(null); return; }
  $("#share-list").innerHTML = ""; $("#share-list").append(h("div", { class: "muted empty-note", text: "공유 폴더를 읽는 중…" }));
  try { renderShare((await api("share")).apps); }
  catch (er) { $("#share-list").innerHTML = ""; $("#share-list").append(h("div", { class: "status-box bad", text: er.message })); }
}
let shareItems = [];
function renderShare(items) {
  if (items !== undefined) shareItems = items || [];
  const box = $("#share-list"); box.innerHTML = "";
  $("#share-q").hidden = $("#share-refresh").hidden = !S.config.share_dir;
  if (!S.config.share_dir) { box.append(h("div", { class: "muted empty-note", text: "공유 폴더를 정하면 팀 앱 목록이 여기 나옵니다." })); return; }
  const q = $("#share-q").value.trim().toLowerCase();
  const list = shareItems.filter(a => !q || `${a.name} ${a.description} ${a.author}`.toLowerCase().includes(q));
  if (!list.length) box.append(h("div", { class: "muted empty-note", text: shareItems.length ? "검색 결과가 없습니다." : "아직 올라온 앱이 없습니다. 내 앱의 📤 → ‘공유 폴더에 올리기’로 첫 앱을 올려 보세요." }));
  for (const a of list) {
    const btn = a.update ? h("button", { class: "btn primary", text: `업데이트 v${a.version}`, onclick: () => installShared(a) })
      : a.installed ? h("button", { class: "btn", text: "열기", onclick: () => { $("#settings").hidden = true; openAppTab(a.local_id); } })
      : h("button", { class: "btn primary", text: "설치", onclick: () => installShared(a) });
    box.append(h("div", { class: "share-row" },
      h("span", { class: "ai", text: a.icon || "🧩" }),
      h("div", { class: "share-txt" },
        h("div", {}, h("b", { text: a.name }), h("span", { class: "muted small", text: ` v${a.version} · ${a.author || "?"} · ${a.updated || ""}` }),
          a.installed && !a.update ? h("span", { class: "tag ok", text: "설치됨" }) : null,
          a.update ? h("span", { class: "tag", text: `내 버전 v${a.installed}` }) : null),
        a.description ? h("div", { class: "muted small", text: a.description }) : null,
        (a.requires || []).length ? h("div", { class: "small", text: "🔌 필요한 MCP: " + a.requires.join(", ") }) : null),
      btn,
      a.mine ? h("button", { class: "icon-btn", text: "🗑", title: "공유 폴더에서 내리기(내가 올린 앱)", onclick: async () => {
        if (!confirm(`‘${a.name}’을(를) 공유 폴더에서 내릴까요? 이미 설치한 사람의 앱은 남습니다.`)) return;
        try { renderShare((await api("share/" + encodeURIComponent(a.id), { method: "DELETE" })).apps); } catch (er) { toast(er.message); }
      } }) : null));
  }
}
async function installShared(a) {
  try {
    const r = await api("share/install", { body: { id: a.id } });
    S.tabs = r.tabs; renderTabs(); renderAppList(); renderShare(r.apps); checkShareUpdates.count = 0;
    toast(`‘${r.app.name}’ v${r.app.version}을(를) ${a.update ? "업데이트" : "설치"}했습니다.`, 3500);
    missingNote(r.missing);
  } catch (er) { toast(er.message, 4500); }
}
$("#share-q").oninput = () => renderShare();
$("#share-refresh").onclick = loadShare;
$("#share-pick").onclick = async () => {
  try { const r = await api("pick_folder", { body: { initial: $("#share-dir").value } }); if (r.path) $("#share-dir").value = r.path; } catch (er) { toast(er.message); }
};
$("#share-save").onclick = async () => {
  try {
    const r = await api("share/dir", { body: { dir: $("#share-dir").value.trim() } });
    S.config.share_dir = r.dir; renderShare(r.apps);
    toast(r.dir ? `공유 폴더를 정했습니다 — 앱 ${r.apps.length}개` : "공유 폴더를 해제했습니다.");
  } catch (er) { toast(er.message, 4500); }
};
$("#app-goto-share").onclick = e => { e.preventDefault(); $("#addapp").hidden = true; openSettings("apps"); $("#share-h").scrollIntoView({ block: "start" }); };
/* 시작할 때: 설치한 공유 앱에 새 버전이 있으면 알림 */
async function checkShareUpdates() {
  if (!S.config.share_dir) return;
  try {
    const r = await api("share");
    const ups = r.apps.filter(a => a.update);
    checkShareUpdates.count = ups.length;
    if (ups.length) toast(`🔔 공유 앱 업데이트 ${ups.length}개: ${ups.map(a => a.name).join(", ")} — 설정 → 앱 관리`, 6000);
  } catch { /* 공유 폴더가 안 보이면 조용히 넘어감 */ }
}
$("#btn-addapp").onclick = () => openAddApp();

let newAppHTML = "";
const EMOJIS = ["🧩", "✉️", "📊", "📝", "📅", "🔍", "🧮", "🗂", "📈", "🛠", "🌐", "🎨", "📚", "⚙️", "🤖", "💡"];
for (const e of EMOJIS) $("#emoji-pick").append(h("button", { text: e, onclick: () => { $("#app-icon").value = e; } }));
function openAddApp() {
  newAppHTML = ""; $("#app-name").value = ""; $("#app-icon").value = "🧩"; $("#app-save").disabled = true;
  const d = $("#app-drop"); d.className = "drop"; d.innerHTML = "HTML 파일을 끌어다 놓거나 <u>클릭해서 선택</u>";
  openModal("addapp");
}
const drop = $("#app-drop");
drop.onclick = () => $("#app-file").click();
$("#app-file").onchange = e => { if (e.target.files[0]) readAppFile(e.target.files[0]); e.target.value = ""; };
for (const ev of ["dragenter", "dragover"]) drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add("drag"); });
for (const ev of ["dragleave", "drop"]) drop.addEventListener(ev, () => drop.classList.remove("drag"));
drop.addEventListener("drop", e => { e.preventDefault(); if (e.dataTransfer.files[0]) readAppFile(e.dataTransfer.files[0]); });
async function readAppFile(file) {
  if (/\.zip$/i.test(file.name)) {          // 내보낸 .zip(앱 + MCP 설정) = 플러그인으로 설치
    try {
      const r = await api("plugins", { body: { name: file.name, b64: await readB64(file) } });
      S.tabs = r.tabs; renderTabs(); renderAppList(); $("#addapp").hidden = true;
      toast(`‘${r.plugin.name}’을(를) 설치했습니다${r.plugin.mcp && r.plugin.mcp.length ? ` (MCP ${r.plugin.mcp.length}개 포함 — 토큰 등은 설정 → MCP에서 확인)` : ""}.`, 5000);
      const app = (r.tabs || []).find(t => t.id.startsWith(`plg_${r.plugin.id}_`)) || null;
      if (app) switchTab(app.id);
    } catch (e) { toast(e.message, 4500); }
    return;
  }
  if (!/\.html?$/i.test(file.name)) { toast("앱 파일(.html 또는 .zip)을 골라 주세요."); return; }
  if (file.size > 15 * 1024 * 1024) { toast("15MB 이하의 HTML만 추가할 수 있습니다."); return; }
  newAppHTML = await file.text();
  const title = (newAppHTML.match(/<title>([\s\S]*?)<\/title>/i) || [])[1];
  const icon = (newAppHTML.match(/<meta\s+name=["']addi-icon["']\s+content=["']([^"']+)["']/i) || [])[1];
  $("#app-name").value = (title || file.name.replace(/\.html?$/i, "")).trim().slice(0, 30);
  if (icon) $("#app-icon").value = icon;
  drop.className = "drop has"; drop.textContent = `✓ ${file.name} (${(file.size / 1024).toFixed(0)}KB)`;
  $("#app-save").disabled = false;
}
$("#app-save").onclick = async () => {
  try {
    const r = await api("apps", { body: { name: $("#app-name").value.trim(), icon: $("#app-icon").value.trim(), html: newAppHTML } });
    S.tabs = r.tabs; $("#addapp").hidden = true; switchTab(r.app.id); renderAppList();
    toast(`'${r.app.name}' 앱을 ${r.updated ? "새 버전으로 바꿨습니다" : "추가했습니다"}.`);
    missingNote(r.missing);
  } catch (e) { toast(e.message, 3500); }
};

/* ================================================================ 앱 브리지 (HTML 앱 ↔ ADDi+) */
const bridgeStreams = new Map();
const DOCS_APP = "docsearch", DOCS_ADMIN = ["add", "remove", "pick", "scan", "stop", "settings", "open"];
const VIDEO_APP = "videoedit", VIDEO_ADMIN = ["add", "remove", "open"];
/* 다른 앱이 문서 검색 색인(등록 폴더의 문서 내용)을 읽을 때는 앱마다 한 번 허락을 받는다 */
const DOCS_READ = ["search", "ask", "chunk"];
function docsAllowed(appId, frame) {
  if (appId === DOCS_APP || LS.get("docs_ok:" + appId, false)) return;
  const t = (S.tabs || []).find(x => x.id === appId);
  const name = t ? t.name : (frame.title || "이 앱");
  if (!confirm(`‘${name}’이(가) 문서 검색에 등록한 폴더의 문서 내용을 읽으려고 합니다.\n믿을 수 있는 앱일 때만 허락하세요. 허락할까요?`))
    throw new Error("문서 검색 접근을 허락받지 못했습니다.");
  LS.set("docs_ok:" + appId, true);
}
/* 동영상 편집 앱이 아니면 원본 파일의 전체 경로(사용자 이름·폴더 이름)를 알려 주지 않는다 */
function hidePaths(x) {
  if (Array.isArray(x)) return x.map(hidePaths);
  if (x && typeof x === "object") {
    const o = {};
    for (const [k, v] of Object.entries(x)) if (k !== "path") o[k] = hidePaths(v);
    return o;
  }
  return x;
}
function frameOf(win) { return $$(".app-frame").find(f => f.contentWindow === win); }
function postTheme(frame) {
  try { frame.contentWindow.postMessage({ __addi: 1, type: "theme", theme: currentTheme() }, "*"); } catch { /* 아직 로드 전 */ }
}
/* 앱이 MCP 도구를 쓸 때: 앱 탭 위에 승인 카드·진행 표시 */
function appToolEvent(frame, ev, runId) {
  const view = frame.closest(".art-panel") || frame.closest(".view");
  let box = $(".app-tools", view);
  if (!box) { box = h("div", { class: "app-tools" }); view.append(box); }
  if (ev.t === "approve") {
    box.querySelector(`[data-call="${CSS.escape(ev.id)}"]`)?.remove();
    const card = approveCard(ev, runId); card.dataset.call = ev.id;
    box.append(card);
    if (view.dataset.app && activeTab !== view.dataset.app) {
      const t = S.tabs.find(x => x.id === view.dataset.app);
      toast(`‘${t ? t.name : "앱"}’ 탭에서 MCP 도구 승인을 기다리고 있습니다.`, 4500);
    }
  } else if (ev.t === "tool_start") {
    box.querySelector(`[data-call="${CSS.escape(ev.id)}"]`)?.remove();
    box.append(h("div", { class: "app-tool-run", "data-call": ev.id }, h("span", { class: "spin" }), " 🔌 " + (ev.summary || ev.name)));
  } else if (ev.t === "tool") {
    box.querySelector(`[data-call="${CSS.escape(ev.id)}"]`)?.remove();
  } else if (ev.t === "end") {
    box.innerHTML = "";
  }
}
window.addEventListener("message", async e => {
  const frame = frameOf(e.source), d = e.data;
  if (!frame || !d || d.__addi !== 1 || !d.method) return;
  const appId = frame.dataset.app || frame.closest(".view").dataset.app;
  const reply = msg => e.source.postMessage({ __addi: 1, id: d.id, ...msg }, "*");
  const p = d.params || {};
  try {
    switch (d.method) {
      case "chat": case "chatStream": {
        const sid = appId + ":" + d.id; let text = "", think = "", err = "", runId = "";
        const ctrl = new AbortController(); bridgeStreams.set(d.id, { sid, ctrl });
        await sse("bridge/chat", { ...p, stream_id: sid }, ev => {
          if (ev.t === "text") text += ev.v;
          else if (ev.t === "think") think += ev.v;
          else if (ev.t === "retro") { think += text; text = ""; }
          else if (ev.t === "error") err = ev.v;
          else if (ev.t === "run") runId = ev.run_id;
          appToolEvent(frame, ev, runId);
          if (d.method === "chatStream" || /^(tool|tool_start|approve)$/.test(ev.t)) reply({ event: ev });
        }, ctrl.signal).catch(x => { if (x.name !== "AbortError") err = x.message; });
        bridgeStreams.delete(d.id); appToolEvent(frame, { t: "end" });
        if (err && !text) reply({ error: err }); else reply({ result: text.trim(), think });
        break;
      }
      case "docs": {        // addi.docs.*: 문서 검색(등록한 폴더 색인). 폴더 관리는 '문서 검색' 앱에서만
        const op = String(p.op || "");
        if (DOCS_ADMIN.includes(op) && appId !== DOCS_APP) throw new Error("문서 폴더 관리는 ‘문서 검색’ 앱에서만 할 수 있습니다.");
        if (DOCS_READ.includes(op)) docsAllowed(appId, frame);
        if (op === "ask") {
          const sid = appId + ":" + d.id; let text = "", err = "", sources = [], done = null;
          const ctrl = new AbortController(); bridgeStreams.set(d.id, { sid, ctrl });
          await sse("docs/ask", { ...p, stream_id: sid }, ev => {
            if (ev.t === "text") text += ev.v;
            else if (ev.t === "retro") text = "";
            else if (ev.t === "sources") sources = ev.v;
            else if (ev.t === "done") done = ev;
            else if (ev.t === "error") err = ev.v;
            reply({ event: ev });
          }, ctrl.signal).catch(x => { if (x.name !== "AbortError") err = x.message; });
          bridgeStreams.delete(d.id);
          if (err && !text) reply({ error: err });
          else reply({ result: { answer: done ? done.answer : text.trim(), sources, cited: done ? done.cited : [] } });
          break;
        }
        const routes = { status: ["docs/status"], add: ["docs/folders", { add: p.path }], remove: ["docs/folders", { remove: p.path }],
          pick: ["docs/pick", {}], scan: ["docs/scan", { roots: p.roots }], stop: ["docs/stop", {}], settings: ["docs/settings", p.settings || {}],
          search: ["docs/search", { query: p.query, k: p.k, roots: p.roots }], open: ["docs/open", { path: p.path, folder: !!p.folder }],
          chunk: ["docs/chunk?id=" + encodeURIComponent(p.id)] };
        const rt = routes[op];
        if (!rt) throw new Error("알 수 없는 문서 검색 요청: " + op);
        reply({ result: await api(rt[0], rt[1] ? { body: rt[1] } : {}) });
        break;
      }
      case "video": {       // addi.video.*: 동영상 편집(파일 등록·미리보기·MP4 등 내보내기). 경로로 등록·지우기·열기는 '동영상 편집' 앱에서만
        const op = String(p.op || "");
        if (VIDEO_ADMIN.includes(op) && appId !== VIDEO_APP) throw new Error("이 기능은 ‘동영상 편집’ 앱에서만 쓸 수 있습니다.");
        const routes = { status: ["video/status"], pick: ["video/pick", {}], add: ["video/add", { paths: p.paths }],
          remove: ["video/remove", { id: p.id }], upload: ["video/upload", p.upload || {}], proxy: ["video/proxy", { id: p.id }],
          render: ["video/render", { project: p.project, overlays: p.overlays, name: p.name, ask: true }],
          job: ["video/job?id=" + encodeURIComponent(p.id || "")], cancel: ["video/cancel", { id: p.id }],
          open: ["video/open", { path: p.path, folder: !!p.folder }] };
        const rt = routes[op];
        if (!rt) throw new Error("알 수 없는 동영상 요청: " + op);
        const vr = await api(rt[0], rt[1] ? { body: rt[1] } : {});
        reply({ result: appId === VIDEO_APP ? vr : hidePaths(vr) });
        break;
      }
      case "files": {       // addi.files.*: 앱이 자기 폴더(apps/<앱 ID>/)의 설정 파일 등을 읽고 씀. 다른 앱 폴더는 못 봄
        const t = (S.tabs || []).find(x => x.id === appId);
        if (!t || t.builtin) throw new Error("앱 폴더 파일은 탭에 추가한 앱에서만 쓸 수 있습니다.");
        const base = `apps/${encodeURIComponent(appId)}/files`, op = String(p.op || "");
        if (op === "list") { const r = await api(base); reply({ result: { files: r.files } }); break; }
        if (op === "read") { reply({ result: await api(base + "/read", { body: { name: p.name, as: p.as === "b64" ? "b64" : "text" } }) }); break; }
        if (op === "write" || op === "delete") {
          const body = { name: p.name }; if (op === "write") { if (p.b64 !== undefined) body.b64 = p.b64; else body.text = String(p.text ?? ""); }
          const r = await api(`${base}/${op}`, { body });
          APPWATCH.quiet.add(appId);        // 앱이 스스로 바꾼 것은 onChange로 다시 알리지 않는다
          reply({ result: r }); break;
        }
        throw new Error("알 수 없는 파일 요청: " + op);
      }
      case "tools": { const r = await api("bridge/tools"); reply({ result: r.tools }); break; }
      case "callTool": {
        const sid = appId + ":" + d.id; let result = null, err = "", runId = "";
        await sse("bridge/tool", { name: p.name, args: p.args, stream_id: sid }, ev => {
          if (ev.t === "run") runId = ev.run_id;
          else if (ev.t === "result") result = ev.v;
          else if (ev.t === "error") err = ev.v;
          appToolEvent(frame, ev, runId);
        }).catch(x => { err = x.message; });
        appToolEvent(frame, { t: "end" });
        if (err) reply({ error: err }); else reply({ result });
        break;
      }
      case "stop": {
        const s = bridgeStreams.get(p.id);
        if (s) { api("stop", { body: { id: s.sid } }).catch(() => {}); setTimeout(() => s.ctrl.abort(), 1500); }
        reply({ result: true }); break;
      }
      case "image": { const r = await api("bridge/image", { body: p }); reply({ result: r }); break; }
      case "models": reply({ result: { roles: S.roles, models: S.models.map(m => m.id), connected: S.connected } }); break;
      case "theme": reply({ result: currentTheme() }); break;
      case "copy": copy(String(p.text || "")); reply({ result: true }); break;
      case "toast": toast(String(p.text || "").slice(0, 200)); reply({ result: true }); break;
      case "saveFile": {
        let b64 = p.b64;
        if (!b64) b64 = btoa(unescape(encodeURIComponent(String(p.content ?? ""))));
        // 앱이 저장할 때는 언제나 저장 위치를 묻는다(앱이 몰래 다운로드 폴더에 파일을 두지 못하게)
        const r = await api("save", { body: { name: String(p.name || "파일.txt"), b64, ask: true } });
        if (r.cancelled) { reply({ result: null }); break; }
        toast("저장했습니다: " + r.path, 4000); reply({ result: r.path }); break;
      }
      case "storeGet": reply({ result: LS.get(`app:${appId}:${p.key}`, p.default ?? null) }); break;
      case "storeSet": LS.set(`app:${appId}:${p.key}`, p.value); reply({ result: true }); break;
      default: reply({ error: "알 수 없는 요청: " + d.method });
    }
  } catch (x) { reply({ error: x.message }); }
});

/* ================================================================ 앱 폴더 지켜보기
   %LOCALAPPDATA%\ADDi+\apps\<앱 ID>\ 를 사용자가 직접 고치면 바로 반영한다.
   - 폴더에 index.html을 가진 새 폴더를 넣으면 → 탭 목록에 나타남
   - 보고 있는 앱의 index.html을 고쳐 저장하면 → 그 탭을 다시 불러옴
   - 설정 파일 등 나머지 파일이 바뀌면 → 앱에 addi.files.onChange로 알림 */
const APPWATCH = { apps: "", html: {}, files: {}, quiet: new Set(), busy: false };
async function appWatchTick() {
  if (APPWATCH.busy || document.hidden || !S || !S.tabs) return;
  const t = S.tabs.find(x => x.id === activeTab && !x.builtin);
  APPWATCH.busy = true;
  try {
    const r = await api("apps/watch" + (t ? "?id=" + encodeURIComponent(t.id) : ""));
    if (r.apps !== APPWATCH.apps) {      // 처음 한 번도 맞춰 본다(화면을 연 사이에 폴더가 생겼을 수 있음)
      const before = new Set(S.tabs.map(x => x.id));
      const tr = await api("tabs"); S.tabs = tr.tabs; renderTabs(); renderAppList();
      const added = S.tabs.filter(x => !before.has(x.id));
      if (added.length) toast(`앱 폴더에서 새 앱을 찾았습니다: ${added.map(x => x.icon + " " + x.name).join(", ")}`, 4500);
    }
    APPWATCH.apps = r.apps;
    if (t && r.html) {
      const v = $(`.view[data-app="${CSS.escape(t.id)}"]`);
      const prevHtml = APPWATCH.html[t.id], prevFiles = APPWATCH.files[t.id];
      APPWATCH.html[t.id] = r.html; APPWATCH.files[t.id] = r.files;
      if (v && v.dataset.fresh) { delete v.dataset.fresh; APPWATCH.quiet.delete(t.id); }   // 방금 새로 연 탭은 이미 최신
      else if (prevHtml && prevHtml !== r.html && v) {
        v.remove(); showView(); toast(`‘${t.name}’ 앱 파일이 바뀌어 다시 불러왔습니다.`, 3000);
      } else if (prevFiles !== undefined && prevFiles !== r.files && v) {
        if (APPWATCH.quiet.has(t.id)) APPWATCH.quiet.delete(t.id);
        else {
          const fl = await api(`apps/${encodeURIComponent(t.id)}/files`).catch(() => ({ files: [] }));
          const f = $(".app-frame", v);
          try { f.contentWindow.postMessage({ __addi: 1, type: "files", files: fl.files }, "*"); } catch { /* 로드 전 */ }
        }
      } else APPWATCH.quiet.delete(t.id);
    }
  } catch { /* 다음에 다시 */ }
  APPWATCH.busy = false;
}
setInterval(appWatchTick, 2000);
window.addEventListener("focus", () => appWatchTick());

/* 앱 고치기: 폴더 열기 · 코딩 탭에서 AI로 고치기 · 기본 앱 되돌리기 */
async function openAppFolder(t) {
  try { const r = await api(`apps/${encodeURIComponent(t.id)}/folder`, { body: {} }); toast("앱 폴더를 열었습니다: " + r.dir, 4000); }
  catch (er) { toast(er.message, 4000); }
}
async function editAppWithAI(t) {
  if (!t.dir) return;
  $("#settings").hidden = true;
  switchTab("code");
  await cNew(t.dir);
  const inp = $("#c-input");
  if (inp && !inp.value) inp.value = `이 폴더는 ADDi+ ‘${t.name}’ 앱입니다(index.html). `;
  inp?.focus();
}
async function restoreApp(t) {
  if (!confirm(`‘${t.name}’ 앱을 ADDi+에 들어 있는 원래 버전으로 되돌릴까요?\n직접 고친 index.html 내용이 사라집니다(폴더의 다른 파일은 그대로).`)) return;
  try {
    const r = await api(`apps/${encodeURIComponent(t.id)}/restore`, { body: {} });
    S.tabs = r.tabs; const v = $(`.view[data-app="${CSS.escape(t.id)}"]`); if (v) v.remove();
    renderTabs(); renderAppList(); toast(`‘${t.name}’ 앱을 원래대로 되돌렸습니다.`);
  } catch (er) { toast(er.message, 4000); }
}
function editMenu(e, t) {
  const items = [
    ["📂 앱 폴더 열기 (설정 파일 넣기·index.html 직접 고치기)", () => openAppFolder(t)],
    ["🧑‍💻 코딩 탭에서 AI로 고치기", () => editAppWithAI(t)],
  ];
  if (t.bundled && t.modified) items.push(["↺ 원래 버전으로 되돌리기", () => restoreApp(t), "danger"]);
  popMenu(e.clientX, e.clientY, items);
}

/* ================================================================ 아티팩트 (대화에서 만든 앱·페이지·차트) */
const ART = { cur: null, sdk: null };
function artLike(lang, src) {
  const t = (src || "").trim().toLowerCase();
  if (t.length < 40) return false;
  if (lang === "svg" || ((lang === "xml" || !lang) && t.startsWith("<svg"))) return t.includes("</svg>");
  return (lang === "html" || lang === "xml" || !lang) && /^(<!doctype html|<html)/.test(t) && t.includes("</html>");
}
function artTitle(src) { const m = /<title[^>]*>([^<]{1,40})<\/title>/i.exec(src || ""); return m ? m[1].trim() : ""; }
function artCard(a, msgId) {
  const sub = (a.updated ? `버전 ${a.version || 2} · ` : "") + (a.app_id ? "탭에 추가됨 · " : "") + "클릭해서 열기";
  const card = h("button", { class: "art-card", "data-file": a.file || "", title: "오른쪽 패널에서 열기",
    onclick: () => openArtifact(a, msgId) },
    h("span", { class: "a-ic", text: a.icon || "🧩" }),
    h("span", { class: "a-tx" }, h("b", { text: a.name || "아티팩트" }), h("span", { text: sub })),
    h("span", { class: "a-go", text: "열기 ›" }));
  if (ART.cur && ART.cur.info.file && ART.cur.info.file === a.file) card.classList.add("on");
  return card;
}
async function artSDK() {
  if (ART.sdk === null) { try { ART.sdk = await (await fetch("/static/sdk.js")).text(); } catch { ART.sdk = ""; } }
  return ART.sdk;
}
function artDoc(src, sdk) {
  let html = src.trim();
  if (/^<svg/i.test(html)) html = `<!doctype html><html><head><meta charset="utf-8"><style>html,body{margin:0;height:100%;background:#fff}body{display:grid;place-items:center}svg{max-width:100%;max-height:100vh;height:auto}</style></head><body>${html}</body></html>`;
  // 아티팩트가 fetch·XHR 등으로 바깥 서버에 데이터를 보내지 못하게(LLM·문서 검색은 ADDi+가 대신 부름)
  const csp = `<meta http-equiv="Content-Security-Policy" content="connect-src blob: data:; form-action 'none'">`;
  const tag = csp + (sdk ? `<script>${sdk.replace(/<\/script/gi, "<\\/script")}</script>` : "");
  const m = /<head[^>]*>/i.exec(html);
  return m ? html.slice(0, m.index + m[0].length) + tag + html.slice(m.index + m[0].length) : tag + html;
}
async function openArtifact(info, msgId, src) {
  const pn = $("#a-panel");
  let html = src;
  if (html === undefined && info.file) {
    try { const r = await fetch(fileURL(info.file)); if (!r.ok) throw new Error(); html = await r.text(); }
    catch { toast("아티팩트 파일을 찾지 못했습니다."); return; }
  }
  if (html === undefined && info.app_id) { openAppTab(info.app_id); return; }   // 예전 버전에서 바로 탭에 넣은 앱
  ART.cur = { info: { ...info }, msgId, html, conv: curConv };
  $("#a-ico").textContent = info.icon || "🧩";
  $("#a-name").textContent = info.name || "아티팩트";
  $("#a-ver").textContent = (info.inline ? "답변의 코드" : (info.version > 1 ? `버전 ${info.version}` : "새로 만듦")) + ` · ${(html.length / 1024).toFixed(1)}KB`;
  $("code", $("#a-code")).textContent = html;
  delete $("code", $("#a-code")).dataset.highlighted;
  artTab("view");
  artAddBtn();
  pn.hidden = false;
  await artRun();
  for (const c of $$(".art-card")) c.classList.toggle("on", !!info.file && c.dataset.file === info.file);
}
async function artRun() {
  const cur = ART.cur; if (!cur) return;
  const sdk = await artSDK();
  const frame = h("iframe", { class: "app-frame art-frame", title: cur.info.name || "아티팩트",
    sandbox: "allow-scripts allow-forms allow-modals allow-popups allow-downloads", allow: "clipboard-write",
    "data-app": cur.info.app_id || "art-" + (cur.conv || "tmp") });
  frame.srcdoc = artDoc(cur.html, sdk);
  frame.addEventListener("load", () => postTheme(frame));
  $("#a-view").replaceChildren(frame);
}
function artTab(which) {
  for (const b of $$("#a-seg button")) b.classList.toggle("on", b.dataset.a === which);
  $("#a-view").hidden = which !== "view"; $("#a-code").hidden = which !== "code";
  if (which === "code") { const c = $("code", $("#a-code")); if (!c.dataset.highlighted) try { hljs.highlightElement(c); } catch { /* 무시 */ } }
}
function artAddBtn() {
  const b = $("#a-add"), a = ART.cur.info;
  b.classList.toggle("done", !!a.app_id);
  b.textContent = a.app_id ? "탭에서 열기 ›" : "＋ 탭에 추가";
}
function closeArtifact() {
  ART.cur = null; $("#a-panel").hidden = true; $("#a-view").replaceChildren();
  for (const c of $$(".art-card.on")) c.classList.remove("on");
}
for (const b of $$("#a-seg button")) b.onclick = () => artTab(b.dataset.a);
$("#a-close").onclick = closeArtifact;
$("#a-reload").onclick = () => { artTab("view"); artRun(); };
$("#a-copy").onclick = () => ART.cur && copy(ART.cur.html);
$("#a-save").onclick = () => {
  const c = ART.cur; if (!c) return;
  if (c.info.file) saveToDownloads({ file_id: c.info.file });
  else saveToDownloads({ name: (c.info.name || "artifact") + ".html", b64: btoa(unescape(encodeURIComponent(c.html))) });
};
$("#a-add").onclick = async () => {
  const c = ART.cur; if (!c) return;
  if (c.info.app_id) { openAppTab(c.info.app_id); return; }
  try {
    let app;
    if (c.msgId && c.info.file) {
      const r = await api("artifact/app", { body: { conv_id: c.conv, msg_id: c.msgId, incognito: incog } });
      app = r.app; c.info = { ...c.info, ...r.artifact };
      const m = curMsgs.find(x => x.id === c.msgId); if (m && m.meta) m.meta.artifact = r.artifact;
      S.tabs = r.tabs;
    } else {
      const r = await api("apps", { body: { name: c.info.name || "새 앱", icon: c.info.icon || "🧩", html: artDoc(c.html, "") } });
      app = r.app; c.info.app_id = app.id;
      await refreshTabs();
    }
    const v = $(`.view[data-app="${CSS.escape(app.id)}"]`); if (v) v.remove();
    renderTabs(); renderAppList(); artAddBtn();
    if (c.msgId) renderMsgs();
    toast(`${app.icon} ${app.name} — ${app.updated ? "탭의 앱을 이 버전으로 바꿨습니다" : "왼쪽 탭에 추가했습니다"}.`, 3500);
  } catch (e) { toast("추가하지 못했습니다: " + e.message, 3500); }
};
(function () {
  const pn = $("#a-panel"), w = LS.get("artW", null);
  if (w) pn.style.setProperty("--panel-w", w + "px");
  $("#a-resize").addEventListener("mousedown", e => {
    e.preventDefault(); document.body.classList.add("resizing");
    const right = pn.getBoundingClientRect().right;
    const move = ev => { const nw = Math.max(320, Math.min(right - ev.clientX, innerWidth * 0.75)); pn.style.setProperty("--panel-w", nw + "px"); };
    const up = () => {
      document.body.classList.remove("resizing"); removeEventListener("mousemove", move); removeEventListener("mouseup", up);
      LS.set("artW", parseInt(getComputedStyle(pn).width, 10));
    };
    addEventListener("mousemove", move); addEventListener("mouseup", up);
  });
})();

/* ================================================================ 시작 */
async function boot() {
  api("ping").catch(() => {});      // 화면이 떴다는 신호 (실행 감시가 기다림)
  try { await loadState(); } catch (e) { toast("ADDi+ 서버에 연결할 수 없습니다: " + e.message, 6000); return; }
  renderWindowNote();
  await loadConvs();
  newChat();
  setTimeout(checkShareUpdates, 2500);
  // 서버 연결은 백그라운드에서 진행되므로 잠시 상태를 다시 확인한다
  let tries = 0;
  const poll = setInterval(async () => {
    tries++;
    try { const st = await api("state"); if (st.connected || st.error || tries > 20) { S = st; renderConn(); renderModelPick(); clearInterval(poll); } } catch { /* 무시 */ }
  }, 1000);
  setInterval(() => api("ping").catch(() => {}), 30000); api("ping").catch(() => {});
}
boot();


/* ================================================================ 시크릿 대화 */
let incog = false;
function setIncog(on) {
  if (busy) { toast("답변이 끝난 뒤에 바꿀 수 있습니다."); return; }
  if (!on) leaveIncog();
  incog = on;
  document.body.classList.toggle("incog", on);
  $("#incog-banner").hidden = !on;
  $("#btn-incog").classList.toggle("on", on);
  $("#btn-incog").textContent = on ? "🕶 시크릿 끄기" : "🕶 시크릿";
  curConv = null; curMsgs = []; pending.length = 0; renderPending();
  $("#chat-title").textContent = on ? "🕶 시크릿 대화" : "새 대화";
  renderMsgs(); renderConvs(); $("#input").focus();
}
function leaveIncog() {
  if (!incog) return;
  const ids = pending.filter(f => f.id).map(f => f.id);
  if (ids.length) api("incognito_files", { body: { ids } }).catch(() => {});
  if (curConv) api("convs/" + curConv + "?incognito=1", { method: "DELETE" }).catch(() => {});
  curConv = null; curMsgs = [];
}
$("#btn-incog").onclick = () => setIncog(!incog);
window.addEventListener("beforeunload", leaveIncog);

/* ================================================================ 앱 탭 열기 */
async function refreshTabs() {
  const st = await api("state");
  S.tabs = st.tabs; S.commands = st.commands; S.mcp_tools = st.mcp_tools;
  renderTabs(); renderAppList(); renderMcpBadge();
}
async function openAppTab(id) {
  const v = $(`.view[data-app="${CSS.escape(id)}"]`); if (v) v.remove();   // 고친 내용이 보이도록 새로 연다
  try { await refreshTabs(); } catch { /* 무시 */ }
  if (!S.tabs.some(t => t.id === id)) { toast("앱이 지워졌습니다."); return; }
  switchTab(id);
}
function renderMcpBadge() {
  const b = $("#mcp-badge"); if (!b) return;
  b.hidden = !S.mcp_tools; b.textContent = `🔌 도구 ${S.mcp_tools || 0}`;
  b.onclick = () => openSettings("mcp");
}

/* ================================================================ MCP·플러그인 설정 */
let mcpKind = "json", mcpTimer = 0;
for (const b of $$("#mcp-kind button")) b.onclick = () => {
  mcpKind = b.dataset.k;
  for (const x of $$("#mcp-kind button")) x.classList.toggle("on", x === b);
  for (const d of $$("#mcp-add > div[data-k]")) d.hidden = d.dataset.k !== mcpKind;
  if (mcpKind === "matlab") detectMatlab();
};
async function detectMatlab() {
  const box = $("#ml-detect");
  box.className = "status-box"; box.textContent = "MATLAB·Agentic Toolkit을 찾는 중…";
  let r;
  try { r = await api("mcp/matlab"); } catch (e) { box.textContent = e.message; return; }
  $("#ml-server").value = r.server || "";
  const sel = $("#ml-root"); sel.innerHTML = "";
  sel.append(h("option", { value: "", text: "PATH의 MATLAB (자동)" }));
  for (const m of r.matlab_roots) sel.append(h("option", { value: m, text: m }));
  if (r.matlab_roots.length) sel.value = r.matlab_roots[0];
  const kits = Object.keys(r.tools);
  $("#ml-kits").innerHTML = "";
  if (!kits.length) $("#ml-kits").textContent = "툴킷 없음 — MATLAB 기본 도구 5개만 연결됩니다.";
  for (const k of kits) $("#ml-kits").append(h("label", { class: "check small" }, h("input", { type: "checkbox", checked: true, "data-kit": k }), " " + k));
  box.innerHTML = "";
  if (r.found) {
    box.className = "status-box ok";
    box.append(`✓ MATLAB MCP Server를 찾았습니다. 툴킷 ${kits.length}개, 스킬 폴더 ${r.skills.length}개, MATLAB ${r.matlab_roots.length}개`);
  } else {
    box.className = "status-box bad";
    box.append("MATLAB MCP Server를 찾지 못했습니다. MathWorks ",
      h("a", { href: "https://github.com/matlab/simulink-agentic-toolkit", target: "_blank", text: "Simulink Agentic Toolkit" }),
      " 안내대로 설치 프로그램(agentic-toolkit-installer.exe)을 실행한 뒤 다시 열거나, 아래에 실행 파일 경로를 직접 넣으세요.");
  }
}
$("#ml-session").onchange = () => { $("#ml-new").hidden = $("#ml-session").value === "existing"; };
const lines = v => v.split(/\r?\n/).map(x => x.trim()).filter(Boolean);
function mcpBody() {
  if (mcpKind === "json") return { text: $("#mcp-json").value.trim() };
  if (mcpKind === "stdio") return { name: $("#mcp-name-s").value.trim() || "server", command: $("#mcp-cmd").value.trim(),
    args: lines($("#mcp-args").value), env: Object.fromEntries(lines($("#mcp-env").value).map(l => [l.split("=")[0].trim(), l.split("=").slice(1).join("=").trim()])) };
  return { name: $("#mcp-name-h").value.trim() || "server", url: $("#mcp-url").value.trim(),
    headers: Object.fromEntries(lines($("#mcp-headers").value).map(l => [l.split(":")[0].trim(), l.split(":").slice(1).join(":").trim()])) };
}
const cmdLine = c => c.url ? c.url : [c.command, ...(c.args || [])].join(" ");
/* 시험 연결: 저장하지 않고 서버를 한 번 켜서 도구 목록을 받아 본다 */
async function mcpTest(body, out, btn) {
  out.innerHTML = ""; out.append(h("div", { class: "status-box", text: "시험 연결 중… (npx·uvx는 처음에 내려받느라 1~2분 걸릴 수 있습니다)" }));
  if (btn) btn.disabled = true;
  try {
    const r = await api("mcp/test", { body });
    out.innerHTML = "";
    for (const x of r.results) out.append(h("div", { class: "status-box " + (x.ok ? "ok" : "bad") },
      x.ok ? `✓ ${x.name}: 연결 성공${x.server ? " (" + x.server + ")" : ""} — 도구 ${x.tools.length}개: ${x.tools.slice(0, 12).join(", ")}${x.tools.length > 12 ? " …" : ""}`
           : `✗ ${x.name}: ${x.error}`,
      !x.ok && x.log ? h("pre", { class: "mcp-log", text: x.log }) : null,
      !x.ok ? needHint(x.error) : null));
  } catch (e) { out.innerHTML = ""; out.append(h("div", { class: "status-box bad", text: e.message })); }
  if (btn) btn.disabled = false;
}
$("#mcp-test").onclick = () => {
  if (mcpKind === "matlab") { toast("MATLAB은 ‘추가하고 연결’ 후 목록에서 상태를 확인하세요."); return; }
  mcpTest(mcpBody(), $("#mcp-test-out"), $("#mcp-test"));
};
let previewT = 0;
$("#mcp-json").oninput = () => {
  clearTimeout(previewT);
  const v = $("#mcp-json").value.trim(), out = $("#mcp-preview");
  if (!v) { out.textContent = ""; return; }
  previewT = setTimeout(async () => {
    try {
      const r = await api("mcp/parse", { body: { text: v } });
      out.className = "small ok-text";
      out.textContent = "인식됨 → " + Object.entries(r.servers).map(([n, c]) => `${n}: ${cmdLine(c)}`).join("  ·  ");
    } catch (e) { out.className = "small err-text"; out.textContent = e.message; }
  }, 350);
};
$("#mcp-save").onclick = async () => {
  if (mcpKind === "matlab") {
    try {
      const r = await api("mcp/matlab", { body: { server: $("#ml-server").value.trim(), session: $("#ml-session").value,
        matlab_root: $("#ml-root").value, work_folder: $("#ml-work").value.trim(), display: $("#ml-display").value,
        kits: $$("#ml-kits input[data-kit]").filter(x => x.checked).map(x => x.dataset.kit) } });
      toast("MATLAB 서버를 추가했습니다 — 연결 중… (MATLAB은 첫 도구 사용 때 켜집니다)", 4000);
      $("#mcp-add").open = false; renderMcp(r);
    } catch (e) { toast(e.message, 4500); }
    return;
  }
  try {
    const r = await api("mcp", { body: mcpBody() });
    toast(`추가했습니다: ${r.added.join(", ")} — 연결 중…`);
    $("#mcp-add").open = false; $("#mcp-json").value = ""; $("#mcp-preview").textContent = ""; $("#mcp-test-out").innerHTML = "";
    renderMcp(r); loadCatalog();
  } catch (e) { toast(e.message, 4000); }
};

/* ---------------- 추천 MCP 목록 */
let CAT = { catalog: [], prereqs: {} };
const NEED = { node: ["Node.js", "npx"], uv: ["uv", "uvx"] };
function needHint(err) {
  const tool = /Node\.js/.test(err || "") ? "node" : /uv\(/.test(err || "") ? "uv" : "";
  return tool ? installBtn(tool) : null;
}
function installBtn(tool) {
  const [label] = NEED[tool];
  return h("button", { class: "btn small-btn", text: `${label} 설치하기`, onclick: e => installTool(tool, e.target) });
}
async function installTool(tool, btn) {
  const label = NEED[tool][0];
  if (!CAT.prereqs.winget) {
    toast(`이 PC에서는 자동 설치가 안 됩니다. 열리는 안내 페이지에서 ${label}를 설치한 뒤 ADDi+를 다시 시작하세요.`, 5000);
    window.open(tool === "node" ? "https://nodejs.org/ko/download" : "https://docs.astral.sh/uv/getting-started/installation/", "_blank");
    return;
  }
  if (!confirm(`${label}를 설치할까요?\n(Windows의 winget으로 설치합니다. 몇 분 걸릴 수 있고, 관리자 확인 창이 뜰 수 있습니다.)`)) return;
  if (btn) { btn.disabled = true; btn.textContent = `${label} 설치 중…`; }
  toast(`${label} 설치 중… 끝나면 알려드릴게요.`, 4000);
  try {
    const r = await api("mcp/install", { body: { tool } });
    if (r.prereqs) CAT.prereqs = r.prereqs;
    if (r.ok) { toast(`✓ ${label} 설치 완료 — 바로 쓸 수 있습니다.`, 4000); loadMcp(); }
    else { toast(`${label} 설치를 끝내지 못했습니다. 안내 페이지를 엽니다.`, 5000); window.open(r.page, "_blank"); }
  } catch (e) { toast(e.message, 4000); }
  if (btn) { btn.disabled = false; btn.textContent = `${label} 설치하기`; }
  renderCatalog();
}
const hasTool = need => !need || need === "none" || !!CAT.prereqs[NEED[need][1]];
async function loadCatalog() {
  try { CAT = await api("mcp/catalog"); renderCatalog(); } catch (e) { $("#mcp-catalog").textContent = e.message; }
}
function renderCatalog() {
  const box = $("#mcp-catalog"); box.innerHTML = "";
  const cards = [...CAT.catalog, { id: "__matlab", name: "MATLAB·Simulink", icon: "📐", desc: "MathWorks Agentic Toolkit 자동 찾기·연결", fields: [] }];
  for (const c of cards) {
    const miss = c.needs && !hasTool(c.needs);
    box.append(h("button", { class: "cat-card" + (c.added ? " added" : ""), title: c.desc, onclick: () => openCatForm(c) },
      h("span", { class: "cat-ico", text: c.icon }),
      h("span", { class: "cat-txt" }, h("b", { text: c.name }), h("span", { class: "muted small", text: c.desc })),
      c.added ? h("span", { class: "tag ok", text: "추가됨" }) : miss ? h("span", { class: "tag", text: NEED[c.needs][0] + " 필요" }) : null));
  }
}
function openCatForm(c) {
  const f = $("#cat-form");
  if (c.id === "__matlab") {
    f.hidden = true; $("#mcp-add").open = true;
    $('#mcp-kind button[data-k="matlab"]').click(); $("#mcp-add").scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  f.hidden = false; f.innerHTML = "";
  const inputs = {};
  const fields = c.fields.map(fd => {
    const inp = h("input", { type: fd.type === "secret" ? "password" : "text", placeholder: fd.placeholder || "", "data-key": fd.key });
    inputs[fd.key] = inp;
    const pick = fd.type === "folder" ? h("button", { class: "btn", text: "폴더 고르기…", onclick: async () => {
      try { const r = await api("pick_folder", { body: { initial: inp.value } }); if (r.path) inp.value = r.path; } catch (e) { toast(e.message); }
    } }) : null;
    return [h("label", { text: fd.label + (fd.required ? " *" : "") }), pick ? h("div", { class: "row" }, inp, pick) : inp];
  }).flat();
  const values = () => Object.fromEntries(Object.entries(inputs).map(([k, v]) => [k, v.value.trim()]));
  const out = h("div");
  const miss = c.needs && !hasTool(c.needs);
  const testBtn = h("button", { class: "btn", text: "시험 연결", onclick: () => mcpTest({ catalog: c.id, values: values() }, out, testBtn) });
  f.append(...[
    h("div", { class: "cat-head" }, h("span", { class: "cat-ico", text: c.icon }), h("b", { text: c.name }), h("div", { class: "spacer" }),
      h("button", { class: "icon-btn", text: "✕", title: "닫기", onclick: () => { f.hidden = true; } })),
    h("div", { class: "muted small", text: c.desc }),
    miss ? h("div", { class: "status-box bad" }, `이 서버는 ${NEED[c.needs][0]}가 필요합니다. `, installBtn(c.needs)) : null,
    ...fields,
    !c.fields.length ? h("div", { class: "muted small", text: "입력할 것이 없습니다. 바로 추가하세요." }) : null,
    out,
    h("div", { class: "row end" }, testBtn, h("button", { class: "btn primary", text: c.added ? "다시 설정하고 연결" : "추가하고 연결", onclick: async () => {
      try {
        const r = await api("mcp/catalog", { body: { id: c.id, values: values() } });
        toast(`‘${c.name}’을(를) 추가했습니다 — 연결 중…${c.needs !== "none" ? " (처음엔 1~2분 걸릴 수 있음)" : ""}`, 4000);
        f.hidden = true; renderMcp(r); loadCatalog();
      } catch (e) { toast(e.message, 4000); }
    } }))].filter(Boolean));
  const first = Object.values(inputs)[0]; if (first) first.focus();
  f.scrollIntoView({ behavior: "smooth", block: "nearest" });
}
async function loadMcp() {
  try {
    const [m, p] = await Promise.all([api("mcp"), api("plugins")]);
    renderMcp(m); renderPlugins(p.plugins);
    if (!CAT.catalog.length) loadCatalog();
  } catch (e) { $("#mcp-list").textContent = e.message; }
}
function renderMcp(r) {
  const box = $("#mcp-list"); box.innerHTML = "";
  const warn = $("#mcp-warn"); warn.innerHTML = "";
  const needNode = r.servers.some(s => /찾을 수 없습니다.*Node/.test(s.error));
  const needUv = r.servers.some(s => /찾을 수 없습니다.*uv/.test(s.error));
  if (needNode) warn.append(h("div", { class: "status-box bad" }, "⚠ 일부 MCP 서버는 Node.js가 필요합니다. ", installBtn("node")));
  if (needUv) warn.append(h("div", { class: "status-box bad" }, "⚠ 일부 MCP 서버는 uv(파이썬 도구)가 필요합니다. ", installBtn("uv")));
  if (!r.servers.length) box.append(h("div", { class: "muted empty-note", text: "아직 연결한 MCP 서버가 없습니다." }));
  for (const s of r.servers) {
    const st = !s.enabled ? ["꺼짐", ""] : { on: ["연결됨", "ok"], connecting: ["연결 중…", ""], error: ["오류", "bad"], off: ["대기", ""] }[s.status] || [s.status, ""];
    const detail = h("div", { class: "mcp-detail", hidden: true },
      h("div", { class: "muted small", text: s.type === "http" ? s.config.url : [s.config.command, ...(s.config.args || [])].join(" ") }),
      s.tools.length ? h("ul", { class: "mcp-tools" }, s.tools.map(t => h("li", {}, h("b", { text: t.name }), h("span", { class: "muted", text: " " + t.description })))) : null,
      s.log ? h("pre", { class: "mcp-log", text: s.log }) : null);
    const row = h("div", { class: "mcp-row" },
      h("div", { class: "mcp-top" },
        h("span", { class: "dot " + st[1] }),
        h("b", { text: s.name }),
        s.plugin ? h("span", { class: "tag", text: "플러그인 " + s.plugin }) : null,
        h("span", { class: "muted small", text: `${st[0]}${s.status === "on" ? ` · 도구 ${s.tools.length}개` : ""}${s.skills ? ` · 스킬 ${s.skills}개` : ""}${s.server ? " · " + s.server : ""}` }),
        h("div", { class: "spacer" }),
        h("label", { class: "check small", title: "AI가 이 서버 도구를 쓸 때 묻지 않음" },
          h("input", { type: "checkbox", checked: s.autoApprove, onchange: e => mcpToggle(s.name, { auto: e.target.checked }) }), "자동 허용"),
        h("label", { class: "check small" },
          h("input", { type: "checkbox", checked: s.enabled, onchange: e => mcpToggle(s.name, { enabled: e.target.checked }) }), "사용"),
        h("button", { class: "icon-btn", text: "⋯", title: "더 보기", onclick: e => popMenu(e.clientX, e.clientY, [
          ["도구·로그 보기", () => { detail.hidden = !detail.hidden; }],
          ["다시 연결", async () => { toast("다시 연결하는 중…"); try { const x = await api(`mcp/${encodeURIComponent(s.name)}/restart`, { body: {} }); renderMcp(x); toast(x.ok ? "연결했습니다." : "연결 실패: " + x.error, 4000); refreshTabs(); } catch (er) { toast(er.message); } }],
          ...(s.plugin ? [] : [["삭제", async () => { if (!confirm(`MCP 서버 '${s.name}'을(를) 삭제할까요?`)) return; renderMcp(await api("mcp/" + encodeURIComponent(s.name), { method: "DELETE" })); refreshTabs(); }, "danger"]]),
        ]) })),
      s.error && s.enabled ? h("div", { class: "err small", text: s.error }) : null,
      detail);
    box.append(row);
  }
  clearTimeout(mcpTimer);
  const waiting = r.servers.some(s => s.enabled && (s.status === "connecting" || s.status === "off"));
  if (waiting && !$("#settings").hidden && (renderMcp.polls = (renderMcp.polls || 0) + 1) < 90) mcpTimer = setTimeout(loadMcp, 1000);
  else { renderMcp.polls = 0; refreshTabs().catch(() => {}); }
}
async function mcpToggle(name, body) {
  try { renderMcp(await api(`mcp/${encodeURIComponent(name)}/toggle`, { body })); } catch (e) { toast(e.message); }
}
function renderPlugins(list) {
  const box = $("#plugin-list"); box.innerHTML = "";
  if (!list.length) box.append(h("div", { class: "muted empty-note", text: "설치한 플러그인이 없습니다." }));
  for (const p of list) {
    const parts = [p.mcp.length && `MCP ${p.mcp.length}`, p.apps.length && `앱 ${p.apps.length}`, p.commands.length && `/명령 ${p.commands.length}`].filter(Boolean).join(" · ");
    box.append(h("div", { class: "mcp-row" }, h("div", { class: "mcp-top" },
      h("span", { class: "ai-ico", text: p.icon }), h("b", { text: p.name }), h("span", { class: "muted small", text: `v${p.version} ${parts ? "· " + parts : ""}` }),
      h("div", { class: "spacer" }),
      h("label", { class: "check small" }, h("input", { type: "checkbox", checked: p.enabled, onchange: async e => {
        try { const r = await api("plugins/" + p.id, { body: { enabled: e.target.checked } }); S.tabs = r.tabs; renderTabs(); renderPlugins(r.plugins); loadMcp(); } catch (er) { toast(er.message); }
      } }), "사용"),
      h("button", { class: "icon-btn", text: "🗑", title: "삭제", onclick: async () => {
        if (!confirm(`플러그인 '${p.name}'을(를) 삭제할까요? 함께 설치된 앱·MCP 서버도 지워집니다.`)) return;
        try { const r = await api("plugins/" + p.id, { method: "DELETE" }); S.tabs = r.tabs; renderTabs(); loadMcp(); } catch (er) { toast(er.message); }
      } })),
      p.description ? h("div", { class: "muted small", text: p.description }) : null));
  }
}
$("#plugin-install").onclick = () => $("#plugin-file").click();
$("#plugin-file").onchange = async e => {
  const f = e.target.files[0]; e.target.value = "";
  if (!f) return;
  try {
    const r = await api("plugins", { body: { name: f.name, b64: await readB64(f) } });
    S.tabs = r.tabs; renderTabs(); toast(`플러그인 '${r.plugin.name}'을(를) 설치했습니다.`); loadMcp();
  } catch (er) { toast(er.message, 4000); }
};
for (const b of $$(".th")) if (b.dataset.sec === "mcp") b.addEventListener("click", () => { loadMcp(); loadCatalog(); });
for (const b of $$(".th")) if (b.dataset.sec === "apps") b.addEventListener("click", loadShare);

/* ================================================================ / 명령 */
const BUILTIN_CMDS = [
  { name: "앱", description: "HTML 앱을 아티팩트로 만들어 바로 실행", prompt: "{{input}} 앱 만들어줘" },
  { name: "그림", description: "그림 그리기", prompt: "{{input}} 그림 그려줘" },
  { name: "슬라이드", description: "발표 자료를 PowerPoint 파일로", prompt: "{{input}} 슬라이드로 만들어줘" },
  { name: "워드", description: "Word 문서 파일로 정리", prompt: "{{input}} 워드 문서로 만들어줘" },
  { name: "엑셀", description: "표·차트를 Excel 파일로", prompt: "{{input}} 엑셀 파일로 만들어줘" },
  { name: "PDF", description: "PDF 문서 파일로", prompt: "{{input}} PDF로 만들어줘" },
  { name: "요약", description: "핵심만 세 줄로 요약", prompt: "다음 내용을 핵심만 세 줄로 요약해 줘:\n{{input}}" },
  { name: "번역", description: "한↔영 번역", prompt: "다음 글을 자연스럽게 번역해 줘 (한국어면 영어로, 그 외는 한국어로):\n{{input}}" },
];
let slash = { ta: null, items: [], i: 0 };
function slashItems(q) {
  const all = [...(S.commands || []), ...BUILTIN_CMDS.filter(b => !(S.commands || []).some(c => c.name === b.name))];
  return all.filter(c => c.name.toLowerCase().startsWith(q.toLowerCase())).slice(0, 12);
}
function slashUpdate(ta) {
  const m = /^\/(\S*)$/.exec(ta.value);
  const menu = $("#slash-menu");
  if (!m) { menu.hidden = true; slash.ta = null; return; }
  slash = { ta, items: slashItems(m[1]), i: 0 };
  if (!slash.items.length) { menu.hidden = true; return; }
  slashRender();
  const r = ta.closest(".composer").getBoundingClientRect();
  menu.style.left = r.left + "px"; menu.style.width = Math.min(r.width, 460) + "px";
  menu.style.bottom = (window.innerHeight - r.top + 6) + "px";
  menu.hidden = false;
}
function slashRender() {
  const menu = $("#slash-menu"); menu.innerHTML = "";
  slash.items.forEach((c, i) => menu.append(h("div", { class: "slash-item" + (i === slash.i ? " on" : ""), onmousedown: e => { e.preventDefault(); slashPick(i); } },
    h("b", { text: "/" + c.name }), h("span", { class: "muted", text: " " + (c.description || "") }), c.plugin ? h("span", { class: "tag", text: c.plugin }) : null)));
}
function slashPick(i) {
  const c = slash.items[i], ta = slash.ta; if (!c || !ta) return;
  const [before, after = ""] = c.prompt.split("{{input}}");
  ta.value = before + after; ta.focus();
  ta.setSelectionRange(before.length, before.length);
  $("#slash-menu").hidden = true; slash.ta = null;
  ta.dispatchEvent(new Event("input"));
}
for (const id of ["#input", "#c-input"]) {
  const ta = $(id); if (!ta) continue;
  ta.addEventListener("input", () => slashUpdate(ta));
  ta.addEventListener("blur", () => setTimeout(() => { if (document.activeElement !== ta) $("#slash-menu").hidden = true; }, 150));
}
document.addEventListener("keydown", e => {    // 문서 캡처 단계: 입력창의 Enter(보내기)보다 먼저 받는다
  const ta = e.target;
  {
    if ($("#slash-menu").hidden || !slash.ta || slash.ta !== ta) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); slash.i = (slash.i + (e.key === "ArrowDown" ? 1 : slash.items.length - 1)) % slash.items.length; slashRender(); }
    else if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); e.stopImmediatePropagation(); slashPick(slash.i); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); $("#slash-menu").hidden = true; }
  }
}, true);

// ---------------------------------------------------------------- Python 라이브러리 (코딩 탭용 pip)
async function loadPy(data) {
  try { data = data || await api("pylibs"); } catch (e) { toast(e.message); return; }
  $("#py-status").className = "status-box ok";
  $("#py-status").textContent = (data.python || "Python") + "  ·  설치 폴더: " + data.dir;
  if (document.activeElement !== $("#py-links")) $("#py-links").value = data.links || "";
  if (document.activeElement !== $("#py-index")) $("#py-index").value = data.index || "";
  const m = /(\d+\.\d+)/.exec(data.python || ""); if (m) $("#py-ver").textContent = m[1];
  if (data.links || data.index) $(".py-adv").open = true;
  const box = $("#py-list"); box.innerHTML = "";
  $("#py-count").textContent = data.items.length ? `${data.items.length}개` : "";
  if (!data.items.length) box.append(h("div", { class: "muted empty-note", text: "아직 설치한 라이브러리가 없습니다." }));
  for (const it of data.items) {
    box.append(h("div", { class: "share-row" },
      h("span", { class: "ai", text: "📦" }),
      h("div", { class: "share-txt" },
        h("div", {}, h("b", { text: it.name }), h("span", { class: "muted small", text: " " + it.version })),
        it.summary ? h("div", { class: "muted small", text: it.summary }) : null),
      h("button", { class: "icon-btn", text: "🗑", title: "제거", onclick: async () => {
        if (!confirm(`‘${it.name}’을(를) 제거할까요?`)) return;
        try { loadPy(await api("pylibs/" + encodeURIComponent(it.name), { method: "DELETE" })); toast(`${it.name} 제거함`); } catch (e) { toast(e.message); }
      } })));
  }
}
$("#py-install").onclick = async () => {
  const b = $("#py-install"), log = $("#py-log"), pk = $("#py-pkgs").value.trim();
  if (!pk) { $("#py-pkgs").focus(); return; }
  b.disabled = true; b.textContent = "설치 중…";
  log.hidden = false; log.className = "py-log"; log.textContent = "pip install " + pk + " …\n(큰 라이브러리는 몇 분 걸릴 수 있습니다)";
  try {
    const r = await api("pylibs/install", { body: { packages: pk, links: $("#py-links").value.trim(), index: $("#py-index").value.trim() } });
    log.textContent = r.log || (r.ok ? "완료" : "실패");
    log.className = "py-log " + (r.ok ? "ok" : "bad");
    if (r.ok) { $("#py-pkgs").value = ""; toast("설치했습니다. 코딩 탭에서 바로 import할 수 있습니다."); }
    loadPy(r);
  } catch (e) { log.textContent = e.message; log.className = "py-log bad"; }
  b.disabled = false; b.textContent = "설치";
};
$("#py-pkgs").addEventListener("keydown", e => { if (e.key === "Enter" && !e.isComposing) $("#py-install").click(); });
$("#py-links-pick").onclick = async () => {
  try { const r = await api("pick_folder", { body: { initial: $("#py-links").value } }); if (r.path) { $("#py-links").value = r.path; savePyCfg(); } } catch (e) { toast(e.message); }
};
function savePyCfg() {
  api("settings", { body: { pip_links: $("#py-links").value.trim(), pip_index: $("#py-index").value.trim() } }).then(r => { S = r; }).catch(() => {});
}
for (const id of ["#py-links", "#py-index"]) $(id).addEventListener("change", savePyCfg);
$("#py-open").onclick = () => api("pylibs/open", { body: {} }).catch(e => toast(e.message));
$("#py-refresh").onclick = () => loadPy();

// 앱 창(WebView2)이 안 떠서 브라우저로 열렸을 때 안내 + 정보 탭에서 다시 시도
function renderWindowNote() {
  const why = { no_webview2: "이 PC에서 앱 창(Microsoft Edge WebView2)을 쓸 수 없어 브라우저로 열었습니다.",
    white_window: "앱 창이 흰 화면으로 멈춰 브라우저로 열었습니다. 다음부터 바로 브라우저로 엽니다.",
    browser_saved: "이 PC에서는 브라우저로 엽니다." }[S.window_note];
  const box = $("#win-note");
  if (box) box.hidden = !why;
  if (!why) return;
  if (S.window_note !== "browser_saved") toast(why + " 이 창(탭)을 닫으면 ADDi+도 종료됩니다.", 8000);
  if (box) $("#win-note-txt").textContent = why;
}
$("#win-retry").onclick = async () => {
  try { await api("window_retry", { body: {} }); S.window_note = ""; renderWindowNote(); toast("다음에 ADDi+를 실행하면 앱 창을 다시 시도합니다."); } catch (e) { toast(e.message); }
};

// ---------------------------------------------------------------- 화면 배치: 목록 접기/펴기 · 넓게 보기
const NARROW = { chat: 860, code: 1100 };          // 이보다 좁으면 목록을 겹쳐 띄움
function layoutPref(view, key) { try { return localStorage.getItem(`addi.${key}.${view}`); } catch { return null; } }
function setLayoutPref(view, key, v) { try { localStorage.setItem(`addi.${key}.${view}`, v); } catch { /* 저장 안 됨 */ } }
function applyLayout() {
  for (const v of $$(".view[data-view=chat], .view[data-view=code]")) {
    const name = v.dataset.view, narrow = window.innerWidth < NARROW[name];
    const wasNarrow = v.classList.contains("narrow");
    v.classList.toggle("narrow", narrow);
    if (narrow && !wasNarrow) v.classList.add("side-off");                 // 좁아지면 접어 둠
    else if (!narrow) v.classList.toggle("side-off", layoutPref(name, "side") === "off");
    v.classList.toggle("wide", layoutPref(name, "wide") === "on");
  }
}
function toggleSide(v) {
  const off = !v.classList.contains("side-off");
  v.classList.toggle("side-off", off);
  if (!v.classList.contains("narrow")) setLayoutPref(v.dataset.view, "side", off ? "off" : "on");
}
function toggleWide(v) {
  const on = !v.classList.contains("wide");
  v.classList.toggle("wide", on);
  setLayoutPref(v.dataset.view, "wide", on ? "on" : "off");
}
for (const v of $$(".view[data-view=chat], .view[data-view=code]")) {
  $(".side-toggle", v).onclick = () => toggleSide(v);
  $(".wide-toggle", v).onclick = () => toggleWide(v);
  $(".side-scrim", v).onclick = () => v.classList.add("side-off");
  // 좁은 창에서 겹쳐 뜬 목록: 항목을 고르면 닫음
  $(".side", v).addEventListener("click", e => {
    if (v.classList.contains("narrow") && e.target.closest(".conv, .btn.primary")) setTimeout(() => v.classList.add("side-off"), 0);
  });
}
document.addEventListener("keydown", e => {
  if (!(e.ctrlKey || e.metaKey) || e.altKey || (e.key || "").toLowerCase() !== "b") return;
  const v = $(".view.on[data-view=chat], .view.on[data-view=code]");
  if (!v) return;
  e.preventDefault();
  (e.shiftKey ? toggleWide : toggleSide)(v);
});
window.addEventListener("resize", applyLayout);
applyLayout();
