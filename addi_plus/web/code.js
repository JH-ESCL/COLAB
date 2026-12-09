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
  const open = isEdit || (!it.ok && !running) || opts.open;
  body.hidden = !open || !body.children.length;
  const card = h("div", { class: "tcard" },
    h("div", { class: "th2", onclick: () => { if (body.children.length) body.hidden = !body.hidden; } },
      h("span", { class: "ti", text: it.icon || "🔧" }), h("span", { class: "ts", text: it.summary || it.name, title: it.summary || "" }), st),
    body);
  return card;
}
function approveCard(ev) {
  const card = toolCard(ev, { running: false, open: true });
  card.classList.add("approve");
  $(".st", card).textContent = "승인 대기"; $(".st", card).className = "st";
  if (ev.name === "run_command") { const b = $(".tb2", card); b.innerHTML = ""; b.append(h("pre", { text: "> " + ev.command })); b.hidden = false; }
  const note = h("input", { placeholder: "거부할 때 이유나 다른 방법을 적어도 됩니다 (선택)" });
  const label = ev.name === "run_command" ? "이 명령을 실행할까요?" : ev.name === "write_file" ? "이 파일을 쓸까요?" : "이렇게 고칠까요?";
  const send = async decision => {
    $$("button", ask).forEach(b => b.disabled = true);
    try { await api("code/approve", { body: { run_id: C.run.id, call_id: ev.id, decision, note: note.value } }); }
    catch (e) { toast(e.message); }
  };
  const ask = h("div", { class: "ask" }, h("b", { text: label }),
    h("button", { class: "btn primary", text: "허용", onclick: () => send("yes") }),
    h("button", { class: "btn", text: ev.name === "run_command" ? "명령 실행 항상 허용" : "파일 수정 항상 허용", title: "이 작업(대화) 동안 다시 묻지 않음", onclick: () => send("always") }),
    h("button", { class: "btn danger", text: "거부", onclick: () => send("no") }), note);
  card.append(ask);
  setTimeout(() => $(".btn.primary", ask).focus(), 50);
  return card;
}
function turnBar(turn, files) {
  const bar = h("div", { class: "turn-bar" }, h("span", { text: `✏️ 바꾼 파일 ${files.length}개` }),
    h("span", { class: "files" }, files.join(", ")),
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
  let cur = null, curText = "", curThink = "", raf = 0, err = "";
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
          cards[ev.id] = c; setStatus("다음 단계 생각하는 중…"); cScroll(); break;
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
}
function notifyApproval() {
  if (activeTab !== "code") toast("코딩 탭에서 승인을 기다리고 있습니다.", 4000);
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
