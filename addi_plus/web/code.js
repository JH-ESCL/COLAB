/* ADDi+ 코딩 탭 — 작업 폴더에서 AI가 파일을 읽고·고치고·명령을 실행한다 (app.js의 도우미 함수 사용) */
"use strict";
const C = { list: [], cur: null, sess: null, run: null };

async function cLoadList() { C.list = await api("convs?kind=code"); cRenderList(); }
function cRenderList() {
  const box = $("#c-list"), q = $("#c-search").value.trim().toLowerCase();
  box.innerHTML = "";
  const items = C.list.filter(c => !q || c.title.toLowerCase().includes(q));
  if (!items.length) box.append(h("div", { class: "conv-group", text: q ? "검색 결과 없음" : "아직 작업이 없습니다" }));
  for (const c of items) {
    box.append(h("div", { class: "conv" + (C.cur === c.id ? " on" : ""), onclick: () => cOpen(c.id) },
      h("span", { class: "t", text: (c.pinned ? "📌 " : "") + c.title }),
      h("button", { class: "more", text: "⋯", onclick: e => { e.stopPropagation(); cMenu(c, e); } })));
  }
}
$("#c-search").oninput = cRenderList;
function cMenu(c, e) {
  popMenu(e.clientX, e.clientY, [
    ["이름 바꾸기", async () => { const t = prompt("작업 이름", c.title); if (!t || !t.trim()) return; await api("convs/" + c.id, { method: "PATCH", body: { title: t.trim() } }); cLoadList(); }],
    [c.pinned ? "고정 해제" : "맨 위에 고정", async () => { await api("convs/" + c.id, { method: "PATCH", body: { pinned: c.pinned ? 0 : 1 } }); cLoadList(); }],
    ["목록에서 삭제 (파일은 그대로)", async () => { if (!confirm(`'${c.title}' 작업 기록을 지울까요?\n작업 폴더의 파일은 지워지지 않습니다.`)) return; await api("convs/" + c.id, { method: "DELETE" }); if (C.cur === c.id) cHome(); cLoadList(); }, "danger"],
  ]);
}

function cHome() {
  if (C.run) return;
  C.cur = null; C.sess = null;
  $("#c-msgs").innerHTML = ""; $("#c-empty").hidden = false; $("#c-ws").hidden = true;
  $("#c-panel").hidden = true; $("#c-panel-btn").hidden = true;
  $("#c-title").textContent = "코딩"; $("#c-input").placeholder = "먼저 작업 폴더를 고르세요";
  $("#c-input").disabled = true; $("#c-send").disabled = true;
  const rec = $("#c-recent"); rec.innerHTML = "";
  const recent = S.config.recent_folders || [];
  if (recent.length) {
    rec.append(h("div", { class: "muted small", text: "최근 폴더" }));
    for (const r of recent) rec.append(h("button", { class: "rf", text: "📁 " + r, onclick: () => cNew(r) }));
  }
  cRenderList();
}
$("#c-new").onclick = () => cHome();

async function cPick() {
  const b = $("#c-pick"); b.disabled = true;
  try {
    const r = await api("pick_folder", { body: { initial: (S.config.recent_folders || [])[0] || "" } });
    if (r.path) await cNew(r.path);
  } catch (e) { toast("폴더 선택 창을 열 수 없습니다. 경로를 직접 붙여 넣어 주세요."); $("#c-path").focus(); }
  b.disabled = false;
}
$("#c-pick").onclick = cPick;
$("#c-path-go").onclick = () => { const p = $("#c-path").value.trim().replace(/^"|"$/g, ""); if (p) cNew(p); };
$("#c-path").onkeydown = e => { if (e.key === "Enter") $("#c-path-go").click(); };

async function cNew(path) {
  try {
    const s = await api("code/new", { body: { workspace: path } });
    S.config.recent_folders = [s.workspace, ...(S.config.recent_folders || []).filter(x => x !== s.workspace)].slice(0, 8);
    await cLoadList(); await cOpen(s.id);
    $("#c-input").focus();
  } catch (e) { toast(e.message, 3500); }
}

async function cOpen(id) {
  if (C.run) { toast("작업이 끝난 뒤에 바꿀 수 있습니다."); return; }
  const s = await api("code/" + id);
  C.cur = id; C.sess = s;
  $("#c-empty").hidden = true;
  $("#c-title").textContent = s.title;
  const ws = $("#c-ws"); ws.hidden = false; $("span", ws).textContent = s.workspace.split(/[\\/]/).filter(Boolean).pop() || s.workspace; ws.title = s.workspace + "\n(눌러서 탐색기로 열기)";
  $("#c-input").disabled = false; $("#c-send").disabled = false;
  $("#c-input").placeholder = "할 일을 적으세요  (Enter 보내기 · Shift+Enter 줄바꿈)";
  $("#c-panel-btn").hidden = false;
  P.path = null; $("#p-name").textContent = ""; $("#t-out").textContent = "";
  $("#p-view").innerHTML = '<div class="p-empty">AI가 만든 결과물(HTML·그림·차트·표·문서)이 여기에 나타납니다.<br>‘파일’에서 골라 볼 수도 있습니다.</div>';
  if (!$("#c-panel").hidden) pTab("files");
  cRender(); cRenderList(); cScroll(true);
}
$("#c-ws").onclick = () => C.sess && api("open_folder", { body: { path: C.sess.workspace } }).catch(e => toast(e.message));

/* 기록 그리기 */
function cRender() {
  const box = $("#c-msgs"); box.innerHTML = "";
  const ui = C.sess.ui, changed = C.sess.changed || {};
  let turn = null;
  const flush = () => { if (turn !== null && changed[turn] && changed[turn].length) box.append(turnBar(turn, changed[turn])); };
  for (const it of ui) {
    if (it.type === "user") { flush(); turn = it.turn; }
    box.append(cItem(it));
  }
  flush();
}
function cItem(it) {
  switch (it.type) {
    case "user": return h("div", { class: "msg user" }, h("div", { class: "bubble", text: it.text }));
    case "text": return aiText(it.text, it.think);
    case "tool": return toolCard(it);
    case "error": return h("div", { class: "err", text: "⚠ " + it.text });
    case "undo": return h("div", { class: "notice", text: `↩ 되돌림: ${it.files.join(", ") || "(변경 없음)"}` });
    default: return h("div", { class: "notice", text: it.text || "" });
  }
}
function aiText(text, think) {
  const el = h("div", { class: "msg ai" });
  if (think) el.append(h("details", { class: "think" }, h("summary", { text: "생각 과정" }), h("div", { class: "tb", text: think })));
  const md = h("div", { class: "md" }); setMD(md, text); el.append(md);
  return el;
}
function diffEl(text) {
  const d = h("div", { class: "diff" });
  for (const ln of (text || "").split("\n")) {
    if (!ln) continue;
    const cls = ln.startsWith("+++") || ln.startsWith("---") ? "f" : ln[0] === "+" ? "a" : ln[0] === "-" ? "d" : ln.startsWith("@@") ? "h" : "";
    d.append(h("div", { class: cls, text: ln }));
  }
  return d;
}
function toolCard(it, opts = {}) {
  const running = opts.running, isEdit = it.name === "edit_file" || it.name === "write_file";
  const st = running ? h("span", { class: "st" }, h("span", { class: "spin", style: "display:inline-block;vertical-align:-2px" }))
    : h("span", { class: "st " + (it.ok ? "ok" : "bad"), text: it.denied ? "거부됨" : it.ok ? (it.name === "run_command" ? "완료" : "✓") : (it.code !== undefined ? `종료 코드 ${it.code}` : "실패") });
  const body = h("div", { class: "tb2" });
  if (isEdit && it.diff) body.append(diffEl(it.diff));
  if (it.output && !(isEdit && it.ok)) body.append(h("pre", { text: it.output }));
  if (it.name === "run_command" && it.command && !it.output) body.append(h("pre", { text: "> " + it.command }));
  if (it.mcp && it.args && it.args !== "{}") body.prepend(h("pre", { class: "args", text: it.args }));
  const open = isEdit || (!it.ok && !running) || opts.open;
  body.hidden = !open || !body.children.length;
  const card = h("div", { class: "tcard" },
    h("div", { class: "th2", onclick: () => { if (body.children.length) body.hidden = !body.hidden; } },
      h("span", { class: "ti", text: it.icon || "🔧" }), h("span", { class: "ts", text: it.summary || it.name, title: it.summary || "" }),
      isEdit && it.path && it.ok ? h("button", { class: "pv-chip", text: "👁 보기", onclick: e => { e.stopPropagation(); pOpen(it.path); } }) : null,
      st),
    body);
  if (it.files && it.files.length) card.append(madeRow(it.files));
  if (it.app && it.ok) card.append(appRow(it.app));
  return card;
}
function madeRow(files) {
  const row = h("div", { class: "made" }, h("span", { text: "생긴·바뀐 파일:" }));
  for (const f of files.slice(0, 8)) row.append(h("button", { class: "pv-chip", text: fileIcon(f) + " " + f, onclick: () => pOpen(f) }));
  if (files.length > 8) row.append(h("span", { text: `외 ${files.length - 8}개` }));
  return row;
}
function appRow(app) {
  return h("div", { class: "app-made" }, h("span", { class: "ai-ico", text: app.icon || "🧩" }),
    h("span", {}, h("b", { text: app.name }), h("span", { class: "muted", text: app.updated ? " 앱을 고쳤습니다" : " 앱을 탭에 추가했습니다" })),
    h("button", { class: "btn primary", text: "열기", onclick: () => openAppTab(app.id) }));
}
function approveCard(ev, runId) {
  const card = toolCard(ev, { running: false, open: true });
  card.classList.add("approve");
  $(".st", card).textContent = "승인 대기"; $(".st", card).className = "st";
  if (ev.name === "run_command") { const b = $(".tb2", card); b.innerHTML = ""; b.append(h("pre", { text: "> " + ev.command })); b.hidden = false; }
  if (ev.mcp) $(".tb2", card).hidden = false;
  const note = h("input", { placeholder: "거부할 때 이유나 다른 방법을 적어도 됩니다 (선택)" });
  const label = ev.mcp ? "이 MCP 도구를 사용할까요?" : ev.name === "run_command" ? "이 명령을 실행할까요?" : ev.name === "write_file" ? "이 파일을 쓸까요?" : "이렇게 고칠까요?";
  const send = async decision => {
    $$("button", ask).forEach(b => b.disabled = true);
    try { await api("approve", { body: { run_id: runId || C.run.id, call_id: ev.id, decision, note: note.value } }); }
    catch (e) { toast(e.message); }
  };
  const ask = h("div", { class: "ask" }, h("b", { text: label }),
    h("button", { class: "btn primary", text: "허용", onclick: () => send("yes") }),
    h("button", { class: "btn", text: ev.mcp ? "이 도구 항상 허용" : ev.name === "run_command" ? "명령 실행 항상 허용" : "파일 수정 항상 허용", title: ev.mcp ? "ADDi+를 끌 때까지 이 도구는 다시 묻지 않음" : "이 작업(대화) 동안 다시 묻지 않음", onclick: () => send("always") }),
    h("button", { class: "btn danger", text: "거부", onclick: () => send("no") }), note);
  card.append(ask);
  setTimeout(() => $(".btn.primary", ask).focus(), 50);
  return card;
}
function turnBar(turn, files) {
  const bar = h("div", { class: "turn-bar" }, h("span", { text: `✏️ 바꾼 파일 ${files.length}개` }),
    h("span", { class: "files" }, files.flatMap((f, i) => [i ? ", " : "", h("span", { class: "fl", text: f, title: "미리보기", onclick: () => pOpen(f) })])),
    h("button", { class: "btn", text: "↩ 되돌리기", onclick: async () => {
      if (!confirm(`이 요청에서 바꾼 파일 ${files.length}개를 원래대로 되돌릴까요?\n${files.join("\n")}`)) return;
      try { const r = await api("code/undo", { body: { id: C.cur, turn } }); C.sess = { ...C.sess, ...r.session }; cRender(); toast(`${r.files.length}개 파일을 되돌렸습니다.`); }
      catch (e) { toast(e.message); }
    } }));
  return bar;
}
function cScroll(force) { const s = $("#c-scroll"); if (force || s.scrollHeight - s.scrollTop - s.clientHeight < 160) s.scrollTop = s.scrollHeight; }

/* 보내기 */
async function cSend() {
  const input = $("#c-input"), text = input.value.trim();
  if (!text || C.run || !C.cur) return;
  input.value = ""; cGrow();
  const box = $("#c-msgs");
  box.append(h("div", { class: "msg user" }, h("div", { class: "bubble", text })));
  const status = h("div", { class: "status-line" }, h("span", { class: "spin" }), h("span", { text: "생각하는 중…" }));
  box.append(status); cScroll(true);
  const ctrl = new AbortController();
  C.run = { id: "", ctrl };
  cBusy(true);
  let cur = null, curText = "", curThink = "", raf = 0, err = "", lastView = "";
  const noteView = f => { if (f && isViewable(f) && viewRank(f) >= viewRank(lastView)) lastView = f; if (f && P.path === f) pRender(); };
  const cards = {};
  const newBlock = () => {
    cur = h("div", { class: "msg ai" });
    cur._think = h("details", { class: "think", hidden: true }, h("summary", { text: "생각 과정" }), h("div", { class: "tb" }));
    cur._md = h("div", { class: "md cursor" });
    cur.append(cur._think, cur._md); box.insertBefore(cur, status);
    curText = ""; curThink = "";
  };
  const paint = () => {
    raf = 0; if (!cur) return;
    setMD(cur._md, curText.replace(/<tool_call>[\s\S]*?(<\/tool_call>|$)/g, "").trim());
    $(".tb", cur._think).textContent = curThink; cur._think.hidden = !curThink; cScroll();
  };
  const sched = () => { if (!raf) raf = requestAnimationFrame(paint); };
  const setStatus = t => { $("span:last-child", status).textContent = t; status.hidden = false; box.append(status); };
  try {
    await sse("code/run", { id: C.cur, text, mode: $("#c-mode").value, model: $("#c-model").value }, ev => {
      switch (ev.t) {
        case "run": C.run.id = ev.run_id; break;
        case "step": setStatus(ev.n > 1 ? `다음 단계 생각하는 중… (${ev.n}단계)` : "생각하는 중…"); break;
        case "think": if (!cur) newBlock(); curThink += ev.v; sched(); break;
        case "retro": if (cur) { curThink += curText; curText = ""; sched(); } break;
        case "text": if (!cur) newBlock(); curText += ev.v; status.hidden = true; sched(); break;
        case "text_end":
          if (cur) { cancelAnimationFrame(raf); paint(); cur._md.classList.remove("cursor"); if (!curText.replace(/<tool_call>[\s\S]*?(<\/tool_call>|$)/g, "").trim() && !curThink) cur.remove(); }
          cur = null; break;
        case "approve": { status.hidden = true; const c = approveCard(ev); cards[ev.id] = c; box.insertBefore(c, status); cScroll(true); notifyApproval(); break; }
        case "tool_start": {
          const c = toolCard(ev, { running: true });
          if (cards[ev.id]) cards[ev.id].replaceWith(c); else box.insertBefore(c, status);
          cards[ev.id] = c; setStatus(ev.name === "run_command" ? "명령 실행 중…" : "작업 중…"); cScroll(); break;
        }
        case "tool": {
          const c = toolCard(ev);
          if (cards[ev.id]) cards[ev.id].replaceWith(c); else box.insertBefore(c, status);
          cards[ev.id] = c; setStatus("다음 단계 생각하는 중…"); cScroll();
          if (ev.ok && ev.app) { const v = $(`.view[data-app="${CSS.escape(ev.app.id)}"]`); if (v) v.remove(); refreshTabs().catch(() => {}); toast(`${ev.app.icon} ${ev.app.name} 앱을 탭에 ${ev.app.updated ? "업데이트" : "추가"}했습니다`); }
          if (ev.ok && ev.path) noteView(ev.path);
          for (const f of (ev.files || []).slice().reverse()) noteView(f);
          break;
        }
        case "notice": box.insertBefore(h("div", { class: "notice", text: "ℹ " + ev.v }), status); break;
        case "error": err = ev.v; break;
        case "done": break;
      }
    }, ctrl.signal);
  } catch (e) { if (e.name !== "AbortError") err = e.message; }
  cancelAnimationFrame(raf);
  C.run = null; cBusy(false); status.remove();
  try { C.sess = { ...(await api("code/" + C.cur)) }; cRender(); } catch { /* 무시 */ }
  if (err && !C.sess.ui.some(u => u.type === "error" && u.text === err)) box.append(h("div", { class: "err", text: "⚠ " + err }));
  cScroll(true);
  await cLoadList();
  const me = C.list.find(c => c.id === C.cur); if (me) $("#c-title").textContent = me.title;
  if (lastView) pOpen(lastView);
  if (P.tab === "files") pFiles();
}
function notifyApproval(tab = "code") {
  if (activeTab !== tab) toast(`${tab === "code" ? "코딩" : "대화"} 탭에서 승인을 기다리고 있습니다.`, 4000);
}
function cBusy(on) { $("#c-send").hidden = on; $("#c-stop").hidden = !on; }
$("#c-send").onclick = cSend;
$("#c-stop").onclick = async () => {
  if (!C.run) return;
  try { await api("code/stop", { body: { run_id: C.run.id } }); } catch { /* 무시 */ }
  setTimeout(() => C.run && C.run.ctrl.abort(), 4000);
};
const cInput = $("#c-input");
function cGrow() { cInput.style.height = "auto"; cInput.style.height = Math.min(cInput.scrollHeight, 240) + "px"; }
cInput.addEventListener("input", cGrow);
cInput.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); cSend(); } });

/* 모델·권한 */
function cRenderModels() {
  const sel = $("#c-model"), prev = sel.value || LS.get("codeModel", "chat");
  sel.innerHTML = "";
  sel.append(h("option", { value: "chat", text: `기본 (${S.roles.chat || "없음"})` }));
  for (const m of S.chat_models) if (m !== S.roles.chat) sel.append(h("option", { value: m, text: m }));
  sel.value = [...sel.options].some(o => o.value === prev) ? prev : "chat";
  $("#c-mode").value = S.config.code_mode || "ask";
  $("#c-py").textContent = "🐍 " + (S.python || "Python 확인 중");
  $("#c-hint").textContent = S.config.tool_mode === "text" ? "도구 호출: 글 방식" : "";
}
$("#c-model").onchange = () => LS.set("codeModel", $("#c-model").value);
$("#c-mode").onchange = () => { S.config.code_mode = $("#c-mode").value; api("settings", { body: { code_mode: $("#c-mode").value } }).catch(() => {}); };

/* app.js의 상태 갱신에 맞춰 다시 그리기 */
const _renderModelPick = renderModelPick;
renderModelPick = function () { _renderModelPick(); cRenderModels(); };
(async function cBoot() {
  for (let i = 0; i < 50 && !S.config.base_url; i++) await new Promise(r => setTimeout(r, 100));
  cRenderModels(); cHome(); cLoadList().catch(() => {});
})();


/* ================================================================ 미리보기 패널 + 터미널 */
const P = { path: null, tab: "view", exec: null };
const EXT = p => (p.match(/\.([^.\/\\]+)$/) || [, ""])[1].toLowerCase();
const IMG_EXT = ["png", "jpg", "jpeg", "gif", "webp", "bmp", "ico"];
const PAGE_EXT = ["html", "htm", "svg"];
const TEXT_EXT = ["py", "js", "mjs", "ts", "tsx", "jsx", "json", "css", "txt", "log", "yaml", "yml", "ini", "toml", "xml", "ps1", "bat", "cmd", "sh",
  "java", "kt", "c", "h", "cpp", "cs", "go", "rs", "sql", "r", "vue", "env", "gitignore", "cfg", "conf", "srt"];
function viewRank(p) {  // 결과물로 먼저 보여 줄 순서: 웹 페이지 > 그림 > PDF > 문서 > 표
  if (!p) return -1; const e = EXT(p);
  return PAGE_EXT.includes(e) ? 5 : IMG_EXT.includes(e) ? 4 : e === "pdf" ? 3 : e === "md" ? 2 : isViewable(p) ? 1 : 0;
}
function isViewable(p) { const e = EXT(p); return PAGE_EXT.includes(e) || IMG_EXT.includes(e) || ["md", "csv", "tsv", "pdf"].includes(e); }
function fileIcon(p) {
  const e = EXT(p);
  if (PAGE_EXT.includes(e)) return "🌐"; if (IMG_EXT.includes(e)) return "🖼"; if (e === "py") return "🐍";
  if (["csv", "tsv", "xlsx", "xls"].includes(e)) return "📊"; if (e === "md") return "📝"; if (e === "pdf") return "📕";
  return "📄";
}
const pURL = p => C.sess.preview + p.split("/").map(encodeURIComponent).join("/") + "?v=" + Date.now();

function pShow() { $("#c-panel").hidden = false; }
$("#c-panel-btn").onclick = () => { const pn = $("#c-panel"); pn.hidden = !pn.hidden; if (!pn.hidden && !P.path) pTab("files"); };
$("#p-close").onclick = () => { $("#c-panel").hidden = true; };
for (const b of $$("#c-panel .seg2 button")) b.onclick = () => pTab(b.dataset.p);
function pTab(t) {
  P.tab = t;
  for (const b of $$("#c-panel .seg2 button")) b.classList.toggle("on", b.dataset.p === t);
  $("#p-view").hidden = t !== "view"; $("#p-files").hidden = t !== "files";
  if (t === "files") pFiles();
}
function pOpen(path) {
  if (!C.sess) return;
  P.path = path; pShow(); pTab("view"); pRender();
}
$("#p-reload").onclick = () => { if (P.tab === "files") pFiles(); else if (P.path) pRender(); };
$("#p-open").onclick = () => C.sess && api("code/open", { body: { id: C.cur, path: P.path || "." } }).catch(e => toast(e.message));

async function pRender() {
  const box = $("#p-view"), path = P.path;
  if (!path) return;
  const e = EXT(path);
  $("#p-name").textContent = path; $("#p-name").title = path;
  const run = runCmdFor(path);
  $("#p-run").hidden = !run;
  box.innerHTML = "";
  if (PAGE_EXT.includes(e)) {
    box.append(h("iframe", { src: pURL(path), sandbox: "allow-scripts allow-forms allow-modals allow-popups allow-downloads", title: path }));
  } else if (IMG_EXT.includes(e)) {
    box.append(h("div", { class: "pv-img" }, h("img", { src: pURL(path), alt: path })));
  } else if (e === "pdf") {
    box.append(h("iframe", { src: pURL(path), title: path }));
  } else if (["md", "csv", "tsv"].includes(e) || TEXT_EXT.includes(e) || !e) {
    let text;
    try {
      const r = await fetch(pURL(path));
      if (!r.ok) throw new Error(r.status === 404 ? "파일이 없습니다 (지워졌거나 이름이 바뀜)" : "HTTP " + r.status);
      text = await r.text();
    } catch (x) { box.append(h("div", { class: "p-empty", text: "열 수 없습니다: " + x.message })); return; }
    if (P.path !== path) return;
    if (e === "md") { const md = h("div", { class: "md" }); setMD(md, text); box.append(md); }
    else if (e === "csv" || e === "tsv") box.append(csvTable(text, e === "tsv" ? "\t" : ","));
    else {
      const code = h("code", { class: TEXT_EXT.includes(e) ? "language-" + ({ py: "python", ps1: "powershell", bat: "dos", cmd: "dos", sh: "bash", yml: "yaml", h: "c", cs: "csharp", kt: "kotlin", rs: "rust" }[e] || e) : "" });
      code.textContent = text.length > 400000 ? text.slice(0, 400000) + "\n… (앞부분만 표시)" : text;
      const pre = h("pre", { class: "pv-code" }, code);
      if (text.length < 200000) try { hljs.highlightElement(code); } catch { /* 모르는 언어 */ }
      box.append(pre);
    }
  } else {
    box.append(h("div", { class: "p-empty" }, `${path}`, h("br"), "이 형식은 ADDi+ 안에서 볼 수 없습니다.", h("br"),
      h("button", { class: "btn", style: "margin-top:12px", text: "↗ 기본 프로그램으로 열기", onclick: () => $("#p-open").click() })));
  }
}
function csvTable(text, sep) {
  const rows = [];
  let row = [], cell = "", q = false;
  for (let i = 0; i < text.length && rows.length < 1001; i++) {
    const ch = text[i];
    if (q) { if (ch === '"') { if (text[i + 1] === '"') { cell += '"'; i++; } else q = false; } else cell += ch; }
    else if (ch === '"') q = true;
    else if (ch === sep) { row.push(cell); cell = ""; }
    else if (ch === "\n" || ch === "\r") { if (ch === "\r" && text[i + 1] === "\n") i++; row.push(cell); rows.push(row); row = []; cell = ""; }
    else cell += ch;
  }
  if (cell || row.length) { row.push(cell); rows.push(row); }
  const t = h("table", { class: "pv-table" });
  rows.forEach((r, i) => t.append(h("tr", {}, r.map(c => h(i ? "td" : "th", { text: c, title: c })))));
  const wrap = h("div", {}, t);
  if (rows.length > 1000) wrap.append(h("div", { class: "p-empty", text: "앞 1,000줄만 표시" }));
  return wrap;
}
function runCmdFor(path) {
  const e = EXT(path), q = `"${path}"`;
  if (e === "py") return `python ${q}`;
  if (e === "js" || e === "mjs") return `node ${q}`;
  if (e === "ps1") return `& ".\\${path.replace(/\//g, "\\")}"`;
  if (e === "bat" || e === "cmd") return `cmd /c ${q}`;
  if (e === "sh") return `bash ${q}`;
  return "";
}
$("#p-run").onclick = () => { const c = runCmdFor(P.path || ""); if (c) tRun(c); };

async function pFiles() {
  if (!C.sess) return;
  const list = $("#p-list"); list.innerHTML = '<div class="p-empty">불러오는 중…</div>';
  try {
    const r = await api("code/files?id=" + C.cur);
    P.files = r.files; pFilterFiles();
    if (r.truncated) list.append(h("div", { class: "muted small", text: "파일이 많아 3,000개까지만 표시" }));
  } catch (e) { list.innerHTML = ""; list.append(h("div", { class: "err", text: e.message })); }
}
function pFilterFiles() {
  const list = $("#p-list"), q = $("#p-filter").value.trim().toLowerCase();
  list.innerHTML = "";
  const items = (P.files || []).filter(f => !q || f.toLowerCase().includes(q)).slice(0, 800);
  if (!items.length) list.append(h("div", { class: "p-empty", text: q ? "일치하는 파일 없음" : "빈 폴더입니다" }));
  for (const f of items) {
    const i = f.lastIndexOf("/");
    list.append(h("div", { class: "p-file" + (f === P.path ? " on" : ""), onclick: () => pOpen(f), title: f },
      h("span", { text: fileIcon(f) }), h("span", {}, i >= 0 ? h("span", { class: "dir", text: f.slice(0, i + 1) }) : null, f.slice(i + 1))));
  }
}
$("#p-filter").oninput = pFilterFiles;

/* 터미널: 사용자가 직접 명령 실행 (승인 없이, 작업 폴더에서) */
const tOut = $("#t-out");
function tWrite(text, cls) {
  const s = h("span", { class: cls || "", text });
  tOut.append(s);
  while (tOut.textContent.length > 200000 && tOut.firstChild) tOut.firstChild.remove();
  tOut.scrollTop = tOut.scrollHeight;
}
async function tRun(cmd) {
  if (!C.sess || P.exec) return;
  if (C.run) { toast("AI가 작업 중입니다. 끝난 뒤에 실행하세요."); return; }
  pShow(); $(".term").classList.remove("folded");
  const id = Math.random().toString(36).slice(2, 10);
  P.exec = id;
  $("#t-go").hidden = true; $("#t-stop").hidden = false; $("#t-status").textContent = "실행 중…";
  tWrite(`\n> ${cmd}\n`, "cmd");
  try {
    const r = await api("code/exec", { body: { id: C.cur, command: cmd, exec_id: id } });
    tWrite(r.output.replace(/\s+$/, "") + "\n");
    tWrite(`[종료 코드 ${r.code} · ${(r.ms / 1000).toFixed(1)}초]\n`, r.code === 0 ? "ok" : "err");
    $("#t-status").textContent = r.code === 0 ? "완료" : `종료 코드 ${r.code}`;
    const v = r.files.filter(isViewable).sort((a, b) => viewRank(b) - viewRank(a))[0];
    if (v) pOpen(v); else if (P.path && r.files.includes(P.path)) pRender();
    if (r.files.length) tWrite(`생긴·바뀐 파일: ${r.files.join(", ")}\n`, "cmd");
  } catch (e) { tWrite(e.message + "\n", "err"); $("#t-status").textContent = "실패"; }
  P.exec = null; $("#t-go").hidden = false; $("#t-stop").hidden = true;
  try { C.sess = { ...C.sess, ...(await api("code/" + C.cur)) }; cRender(); cScroll(true); } catch { /* 무시 */ }
}
$("#t-go").onclick = () => { const v = $("#t-in").value.trim(); if (v) { tHist.unshift(v); tHi = -1; $("#t-in").value = ""; tRun(v); } };
$("#t-stop").onclick = () => P.exec && api("code/exec_stop", { body: { exec_id: P.exec } });
$("#t-clear").onclick = () => { tOut.textContent = ""; };
$("#t-toggle").onclick = () => $(".term").classList.toggle("folded");
const tHist = []; let tHi = -1;
$("#t-in").addEventListener("keydown", e => {
  if (e.key === "Enter" && !e.isComposing) $("#t-go").click();
  else if (e.key === "ArrowUp" && tHist.length) { tHi = Math.min(tHi + 1, tHist.length - 1); $("#t-in").value = tHist[tHi]; e.preventDefault(); }
  else if (e.key === "ArrowDown") { tHi = Math.max(tHi - 1, -1); $("#t-in").value = tHi < 0 ? "" : tHist[tHi]; e.preventDefault(); }
});

/* 패널 너비 조절 */
(function () {
  const pn = $("#c-panel"), w = LS.get("panelW", null);
  if (w) pn.style.setProperty("--panel-w", w + "px");
  $("#p-resize").addEventListener("mousedown", e => {
    e.preventDefault(); document.body.classList.add("resizing");
    const right = pn.getBoundingClientRect().right;
    const move = ev => { const nw = Math.max(320, Math.min(right - ev.clientX, innerWidth * 0.75)); pn.style.setProperty("--panel-w", nw + "px"); };
    const up = () => {
      document.body.classList.remove("resizing"); removeEventListener("mousemove", move); removeEventListener("mouseup", up);
      LS.set("panelW", parseInt(getComputedStyle(pn).width, 10));
    };
    addEventListener("mousemove", move); addEventListener("mouseup", up);
  });
})();
