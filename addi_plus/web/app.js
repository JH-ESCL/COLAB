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
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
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
let activeTab = LS.get("tab", "chat");

async function loadState() {
  S = await api("state");
  applyTheme();
  renderTabs();
  renderConn();
  renderModelPick();
  $("#author").textContent = S.author; $("#ver").textContent = "v" + S.version; $("#home-path").textContent = "데이터 폴더: " + S.home;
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
    v = h("section", { class: "view", "data-app": activeTab }, frame);
    $("#app-views").append(v);
  }
  v.classList.add("on");
}
function tabMenu(t, e) {
  const items = [["탭 숨기기", () => setHidden(t.id, true)]];
  if (!t.builtin) {
    items.push(["다시 불러오기", () => { const v = $(`.view[data-app="${CSS.escape(t.id)}"]`); if (v) v.remove(); showView(); }]);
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
  curConv = null; curMsgs = [];
  $("#chat-title").textContent = "새 대화";
  renderMsgs(); renderConvs(); $("#input").focus();
}
$("#btn-new").onclick = newChat;

async function openConv(id) {
  if (busy) { toast("답변이 끝난 뒤에 바꿀 수 있습니다."); return; }
  const c = await api("convs/" + id);
  curConv = id; curMsgs = c.messages;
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
  setMD(body, m.content || "");
  for (const f of m.files || []) if (f.kind === "image") el.append(genImg(f));
  if (m.meta && m.meta.finish === "length") el.append(h("div", { class: "muted small", text: "⚠ 답변이 길이 제한으로 잘렸습니다." }));
  if (m.meta && m.meta.finish === "stopped") el.append(h("div", { class: "muted small", text: "⏹ 중간에 멈춘 답변입니다." }));
  const tools = h("div", { class: "tools" }, h("button", { text: "복사", onclick: () => copy(m.content) }));
  if (isLast) tools.append(h("button", { text: "다시 생성", onclick: () => regen(m) }));
  el.append(tools);
  return el;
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
  try { const r = await api("save", { body }); toast("저장했습니다: " + r.path, 3500); }
  catch (e) { toast("저장 실패: " + e.message); }
}

/* 마크다운 */
marked.setOptions({ gfm: true, breaks: true });
function setMD(el, text) {
  el.innerHTML = DOMPurify.sanitize(marked.parse(text || ""), { ADD_ATTR: ["target"] });
  for (const pre of $$("pre", el)) {
    const code = $("code", pre);
    if (!code) continue;
    const lang = (code.className.match(/language-([\w+-]+)/) || [])[1];
    try { hljs.highlightElement(code); } catch { /* 모르는 언어 */ }
    if (lang) { pre.classList.add("has-lang"); pre.prepend(h("span", { class: "lang", text: lang })); }
    pre.append(h("button", { class: "copy", text: "복사", onclick: () => copy(code.textContent) }));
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
  const text = opts.text !== undefined ? opts.text : $("#input").value.trim();
  if (pending.some(f => f.busy)) { toast("파일을 올리는 중입니다…"); return; }
  const files = opts.regen_from ? [] : pending.map(f => f.id);
  if (!opts.regen_from && !text && !files.length) return;
  if (!S.connected && !opts.regen_from) {
    toast("LLM 서버에 연결되지 않았습니다. 설정을 확인하세요.");
  }
  const body = { conv_id: curConv, text, files, model: $("#model-pick").value, ...opts };
  if (!opts.regen_from && !opts.edit_id) {
    curMsgs.push({ id: "tmp", role: "user", content: text, files: pending.map(f => ({ ...f })) });
    $("#input").value = ""; autoGrow(); pending.length = 0; renderPending();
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
  let answer = "", thinking = "", raf = 0, failed = "";
  const paint = () => { raf = 0; setMD(md, answer); md.classList.add("cursor"); tb.textContent = thinking; scrollBottom(); };
  const schedule = () => { if (!raf) raf = requestAnimationFrame(paint); };
  try {
    await sse("chat", body, ev => {
      switch (ev.t) {
        case "meta":
          busy.convId = curConv = ev.conv_id; $("#chat-title").textContent = ev.title;
          if (!convs.some(c => c.id === ev.conv_id)) loadConvs();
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
        case "error": failed = ev.v; break;
      }
    }, ctrl.signal);
  } catch (e) {
    if (e.name !== "AbortError") failed = e.message;
  }
  cancelAnimationFrame(raf);
  busy = null; setBusy(false);
  if (curConv) {
    try { const c = await api("convs/" + curConv); curMsgs = c.messages; } catch { /* 무시 */ }
  }
  renderMsgs();
  if (failed) $("#msgs").append(h("div", { class: "err", text: "⚠ " + failed }));
  scrollBottom(true);
  loadConvs();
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
function autoGrow() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 240) + "px"; }
input.addEventListener("input", () => { autoGrow(); updateRouteHint(); });
input.addEventListener("keydown", e => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
});

function updateRouteHint() {
  const sel = $("#model-pick").value, hint = $("#route-hint");
  if (sel !== "auto") { hint.textContent = ""; return; }
  const hasImg = pending.some(f => f.kind === "image");
  const wantsImg = /그려\s?줘|그림\s?(을\s)?(그려|만들어)|이미지\s?(를\s)?(생성|만들어)/.test(input.value);
  if (wantsImg && S.roles.image && !hasImg) hint.textContent = `🎨 그림 그리기 → ${S.roles.image}`;
  else if (hasImg && S.roles.vision) hint.textContent = `🖼 이미지 → ${S.roles.vision}`;
  else hint.textContent = S.roles.chat ? `→ ${S.roles.chat}` : "";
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
      const f = await api("upload", { body: { name: file.name, b64: await readB64(file) } });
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
function closeModal(el) { el.closest(".modal").hidden = true; }
document.addEventListener("click", e => { if (e.target.matches("[data-close]")) closeModal(e.target); if (e.target.classList.contains("modal")) e.target.hidden = true; });
document.addEventListener("keydown", e => { if (e.key === "Escape") $$(".modal").forEach(m => m.hidden = true); });
$("#btn-settings").onclick = () => openSettings("conn");
for (const b of $$(".th")) b.onclick = () => showSec(b.dataset.sec);
function showSec(sec) {
  for (const b of $$(".th")) b.classList.toggle("on", b.dataset.sec === sec);
  for (const s of $$("#settings .sec")) s.hidden = s.dataset.sec !== sec;
}
function openSettings(sec) {
  $("#s-url").value = S.config.base_url || "";
  $("#s-key").value = ""; $("#s-key").placeholder = S.config.has_key ? "저장된 키 사용 중 (바꾸려면 입력)" : "비워 두면 키 없이 연결";
  $("#s-savekey").checked = !!S.config.save_key;
  $("#s-ctx").value = S.config.context || 0;
  renderSettingsStatus(); renderRoles(); renderAppList(); $("#s-probe-out").innerHTML = "";
  showSec(sec || "conn"); openModal("settings");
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
  const body = { roles, context: parseInt($("#s-ctx").value || "0", 10) || 0, save_key: $("#s-savekey").checked };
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
      h("span", { class: "an" }, t.name, h("small", { text: t.builtin ? "기본 탭" : `HTML 앱 · ${t.added || ""}${t.bundled ? " · 기본 제공" : ""}` })),
      h("button", { class: "icon-btn", text: "↑", title: "위로", disabled: i === 0, onclick: () => moveTab(t.id, -1) }),
      h("button", { class: "icon-btn", text: "↓", title: "아래로", disabled: i === S.tabs.length - 1, onclick: () => moveTab(t.id, 1) }),
      t.id === "chat" ? h("span", { style: "width:58px" }) :
        h("button", { class: "btn", text: t.hidden ? "보이기" : "숨기기", onclick: () => setHidden(t.id, !t.hidden) }),
      t.builtin ? h("span", { style: "width:52px" }) : h("button", { class: "btn danger", text: "삭제", onclick: () => removeApp(t) })));
  });
}
$("#s-addapp").onclick = () => openAddApp();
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
  if (!/\.html?$/i.test(file.name)) { toast("HTML 파일(.html)을 골라 주세요."); return; }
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
    toast(`'${r.app.name}' 앱을 추가했습니다.`);
  } catch (e) { toast(e.message, 3500); }
};

/* ================================================================ 앱 브리지 (HTML 앱 ↔ ADDi+) */
const bridgeStreams = new Map();
function frameOf(win) { return $$(".app-frame").find(f => f.contentWindow === win); }
function postTheme(frame) {
  try { frame.contentWindow.postMessage({ __addi: 1, type: "theme", theme: currentTheme() }, "*"); } catch { /* 아직 로드 전 */ }
}
window.addEventListener("message", async e => {
  const frame = frameOf(e.source), d = e.data;
  if (!frame || !d || d.__addi !== 1 || !d.method) return;
  const appId = frame.closest(".view").dataset.app;
  const reply = msg => e.source.postMessage({ __addi: 1, id: d.id, ...msg }, "*");
  const p = d.params || {};
  try {
    switch (d.method) {
      case "chat": case "chatStream": {
        const sid = appId + ":" + d.id; let text = "", think = "", err = "";
        const ctrl = new AbortController(); bridgeStreams.set(d.id, { sid, ctrl });
        await sse("bridge/chat", { ...p, stream_id: sid }, ev => {
          if (ev.t === "text") text += ev.v;
          else if (ev.t === "think") think += ev.v;
          else if (ev.t === "retro") { think += text; text = ""; }
          else if (ev.t === "error") err = ev.v;
          if (d.method === "chatStream") reply({ event: ev });
        }, ctrl.signal).catch(x => { if (x.name !== "AbortError") err = x.message; });
        bridgeStreams.delete(d.id);
        if (err && !text) reply({ error: err }); else reply({ result: text.trim(), think });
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
        const r = await api("save", { body: { name: String(p.name || "파일.txt"), b64 } });
        toast("저장했습니다: " + r.path, 3500); reply({ result: r.path }); break;
      }
      case "storeGet": reply({ result: LS.get(`app:${appId}:${p.key}`, p.default ?? null) }); break;
      case "storeSet": LS.set(`app:${appId}:${p.key}`, p.value); reply({ result: true }); break;
      default: reply({ error: "알 수 없는 요청: " + d.method });
    }
  } catch (x) { reply({ error: x.message }); }
});

/* ================================================================ 시작 */
async function boot() {
  try { await loadState(); } catch (e) { toast("ADDi+ 서버에 연결할 수 없습니다: " + e.message, 6000); return; }
  await loadConvs();
  newChat();
  // 서버 연결은 백그라운드에서 진행되므로 잠시 상태를 다시 확인한다
  let tries = 0;
  const poll = setInterval(async () => {
    tries++;
    try { const st = await api("state"); if (st.connected || st.error || tries > 20) { S = st; renderConn(); renderModelPick(); clearInterval(poll); } } catch { /* 무시 */ }
  }, 1000);
  setInterval(() => api("ping").catch(() => {}), 30000); api("ping").catch(() => {});
}
boot();
