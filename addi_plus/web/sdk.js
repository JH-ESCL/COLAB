/* ADDi+ 앱 SDK — HTML 앱 탭 안에 자동으로 들어간다.
 *
 *   const text = await addi.chat("질문");                         // 대화 모델로 답 받기
 *   await addi.chat({ messages: [...], system: "...", model: "chat" | "vision" | "모델ID", temperature: 0.3 });
 *   const job = addi.chatStream({ prompt: "질문" }, (tok, full) => out.textContent = full);
 *   await job;  job.stop();                                     // 실시간 출력 / 멈추기
 *   const img = await addi.image("a cute robot");               // {b64, mime} 그림 그리기
 *   await addi.models();  addi.theme;  addi.onTheme(fn);
 *   addi.copy(text);  addi.toast(msg);  await addi.saveFile("이름.txt", 내용);
 *   await addi.store.set("key", 값);  await addi.store.get("key", 기본값);
 *   addi.imagePart(dataUrl)  → 비전 모델용 메시지 조각
 *
 *   MCP 도구(설정 → MCP에 연결한 서버)
 *   await addi.tools()                                           // [{name, server, tool, description, inputSchema}]
 *   await addi.callTool("filesystem/read_text_file", {path: "…"}) // 도구 직접 호출 → 결과 글(쓸 때마다 사용자 승인)
 *   await addi.chat({ prompt: "…", tools: true })                // AI가 필요한 MCP 도구를 골라 쓰며 답함
 *   tools: ["filesystem", "matlab/model_read"]                   // 쓸 서버·도구만 고르기,  onTool: ev => …  // 도구 사용 알림
 */
(function () {
  "use strict";
  if (window.addi) return;
  var pend = {}, seq = 0;
  var themeFns = [];
  function call(method, params, onEvent) {
    var id = "r" + (++seq) + "_" + Date.now();
    var p = new Promise(function (res, rej) {
      pend[id] = { res: res, rej: rej, onEvent: onEvent };
      window.parent.postMessage({ __addi: 1, id: id, method: method, params: params || {} }, "*");
    });
    p.requestId = id;
    return p;
  }
  var VARS = {
    light: { bg: "#f7f7f5", surface: "#ffffff", subtle: "#f0efec", border: "#e3e1dc", text: "#1f1e1c", muted: "#6b6861", accent: "#5b4cf0", "accent-soft": "#ecebfe", danger: "#d64545" },
    dark: { bg: "#1c1c1e", surface: "#242426", subtle: "#2c2c2f", border: "#343437", text: "#ececec", muted: "#a3a3a8", accent: "#8b80ff", "accent-soft": "#2f2c4d", danger: "#ff6b6b" }
  };
  function applyTheme(t) {
    t = t === "dark" ? "dark" : "light";
    addi.theme = t;
    var root = document.documentElement;
    root.setAttribute("data-theme", t);
    root.style.colorScheme = t;
    var v = VARS[t];
    for (var k in v) root.style.setProperty("--addi-" + k, v[k]);
    themeFns.forEach(function (fn) { try { fn(t); } catch (e) { console.error(e); } });
  }
  window.addEventListener("message", function (e) {
    if (e.source !== window.parent) return;
    var d = e.data;
    if (!d || d.__addi !== 1) return;
    if (d.type === "theme") { applyTheme(d.theme); return; }
    var p = pend[d.id];
    if (!p) return;
    if (d.event) { if (p.onEvent) p.onEvent(d.event); return; }
    delete pend[d.id];
    if (d.error) p.rej(new Error(d.error)); else p.res(d.result);
  });
  function norm(opts) { return typeof opts === "string" ? { prompt: opts } : (opts || {}); }
  function split(opts) {          // 함수(onTool)는 postMessage로 못 보내므로 따로 뗀다
    opts = norm(opts); var o = {}, k;
    for (k in opts) if (k !== "onTool") o[k] = opts[k];
    return { params: o, onTool: typeof opts.onTool === "function" ? opts.onTool : null };
  }
  function toolEv(fn, ev) {
    if (fn && (ev.t === "tool_start" || ev.t === "tool" || ev.t === "approve")) { try { fn(ev); } catch (e) { console.error(e); } }
  }
  var addi = {
    version: 1,
    theme: "light",
    chat: function (opts) {
      var x = split(opts);
      return call("chat", x.params, function (ev) { toolEv(x.onTool, ev); });
    },
    chatStream: function (opts, onToken, onThink) {
      var full = "", x = split(opts);
      var p = call("chatStream", x.params, function (ev) {
        toolEv(x.onTool, ev);
        if (ev.t === "text") { full += ev.v; if (onToken) onToken(ev.v, full); }
        else if (ev.t === "retro") { full = ""; if (onToken) onToken("", full); }
        else if (ev.t === "think" && onThink) onThink(ev.v);
      });
      p.stop = function () { return call("stop", { id: p.requestId }); };
      return p;
    },
    image: function (prompt, size) { return call("image", { prompt: prompt, size: size }); },
    models: function () { return call("models"); },
    tools: function () { return call("tools"); },
    callTool: function (name, args) { return call("callTool", { name: String(name), args: args || {} }); },
    copy: function (text) { return call("copy", { text: String(text) }); },
    toast: function (text) { return call("toast", { text: String(text) }); },
    saveFile: function (name, content, b64) { return call("saveFile", b64 ? { name: name, b64: content } : { name: name, content: String(content) }); },
    store: {
      get: function (key, def) { return call("storeGet", { key: key, default: def }); },
      set: function (key, value) { return call("storeSet", { key: key, value: value }); }
    },
    onTheme: function (fn) { themeFns.push(fn); fn(addi.theme); },
    imagePart: function (dataUrl) { return { type: "image_url", image_url: { url: dataUrl } }; }
  };
  window.addi = addi;
  call("theme").then(applyTheme, function () {});
})();
