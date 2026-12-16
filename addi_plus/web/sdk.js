/* ADDi+ 앱 SDK — HTML 앱 탭 안에 자동으로 들어간다.
 *
 *   const text = await addi.chat("질문");                         // 대화 모델로 답 받기
 *   await addi.chat({ messages: [...], system: "...", model: "chat" | "vision" | "모델ID", temperature: 0.3 });
 *   const job = addi.chatStream({ prompt: "질문" }, (tok, full) => out.textContent = full);
 *   await job;  job.stop();                                     // 실시간 출력 / 멈추기
 *   const img = await addi.image("a cute robot");               // {b64, mime} 그림 그리기
 *   await addi.models();  addi.theme;  addi.onTheme(fn);
 *   addi.copy(text);  addi.toast(msg);  await addi.saveFile("이름.txt", 내용);   // 언제나 저장 위치를 물음
 *   await addi.download(내용 또는 Blob, "결과.csv", "text/csv")   // '다른 이름으로 저장' 창 (<a download>도 자동으로 이렇게 저장됨)
 *   await addi.store.set("key", 값);  await addi.store.get("key", 기본값);
 *   addi.imagePart(dataUrl)  → 비전 모델용 메시지 조각
 *
 *   MCP 도구(설정 → MCP에 연결한 서버)
 *   await addi.tools()                                           // [{name, server, tool, description, inputSchema}]
 *   await addi.callTool("filesystem/read_text_file", {path: "…"}) // 도구 직접 호출 → 결과 글(쓸 때마다 사용자 승인)
 *   await addi.chat({ prompt: "…", tools: true })                // AI가 필요한 MCP 도구를 골라 쓰며 답함
 *
 *   문서 검색(‘문서 검색’ 탭에 등록한 폴더)
 *   await addi.docs.search("출장비 규정", {k: 8})                 // [{name, path, loc, text, score, id}] 관련 조각
 *   const r = await addi.docs.ask("출장비 한도는?", {history: [[질문, 답]]}, (tok, full) => …)
 *                                                                // {answer, sources:[{n, name, loc, text}], cited:[1,2]}
 *   await addi.docs.status()                                     // 등록 폴더·색인 진행 상황
 *   tools: ["filesystem", "matlab/model_read"]                   // 쓸 서버·도구만 고르기,  onTool: ev => …  // 도구 사용 알림
 *
 *   앱 폴더의 파일(%LOCALAPPDATA%\ADDi+\apps\<앱 ID>\ — 설정 파일 등을 넣어 두면 앱이 읽음)
 *   await addi.files.list()                    // [{name, size, mtime}]  (하위 폴더는 "conf/a.json"처럼)
 *   await addi.files.read("settings.json")     // 글(UTF-8·BOM·ANSI 모두)   파일이 없으면 오류
 *   await addi.files.json("settings.json", {}) // JSON으로 읽기, 없으면 기본값
 *   await addi.files.dataUrl("logo.png")       // <img src>에 바로 넣을 data: 주소
 *   await addi.files.bytes("data.bin")         // Uint8Array
 *   await addi.files.write("settings.json", {a: 1})   // 문자열·객체(JSON)·Blob·Uint8Array. index.html·실행 파일은 못 씀
 *   await addi.files.remove("old.txt")
 *   addi.files.onChange(list => …)            // 누가 폴더의 파일을 바꾸면(메모장 저장 등) 알림
 *
 *   동영상(‘동영상 편집’ 탭과 같은 ffmpeg 엔진)
 *   await addi.video.status()                 // {ffmpeg, media:[{id, name, kind, duration, width, height, has_audio}], media_base}
 *   await addi.video.pick()                   // '파일 열기' 창에서 동영상·소리·그림 고르기 → {added:[…]}
 *   await addi.video.upload(file, (done, total) => …)   // File/Blob 올리기 → 미디어 정보
 *   const job = await addi.video.render({ format: "mp4", width: 1280, height: 720, clips: [{media: id, in: 0, out: 5}] })
 *   await addi.video.job(job.id)              // {state: "running"|"done"|"error"|"cancelled", progress, path}
 */
(function () {
  "use strict";
  if (window.addi) return;
  var pend = {}, seq = 0;
  var themeFns = [], fileFns = [];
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
    light: { bg: "#ffffff", surface: "#ffffff", subtle: "#f0efec", border: "#e3e1dc", text: "#1f1e1c", muted: "#6b6861", accent: "#5b4cf0", "accent-soft": "#ecebfe", danger: "#d64545" },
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
    if (d.type === "files") { fileFns.forEach(function (fn) { try { fn(d.files || []); } catch (e) { console.error(e); } }); return; }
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
    imagePart: function (dataUrl) { return { type: "image_url", image_url: { url: dataUrl } }; },
    docs: {
      status: function () { return call("docs", { op: "status" }); },
      search: function (query, opts) { opts = opts || {}; return call("docs", { op: "search", query: String(query), k: opts.k, roots: opts.roots }); },
      ask: function (question, opts, onToken, onEvent) {
        opts = opts || {}; var full = "";
        var p = call("docs", { op: "ask", question: String(question), roots: opts.roots, history: opts.history, model: opts.model }, function (ev) {
          if (ev.t === "text") { full += ev.v; if (onToken) onToken(ev.v, full); }
          else if (ev.t === "retro") { full = ""; if (onToken) onToken("", full); }
          if (onEvent) { try { onEvent(ev); } catch (e) { console.error(e); } }
        });
        p.stop = function () { return call("stop", { id: p.requestId }); };
        return p;
      },
      chunk: function (id) { return call("docs", { op: "chunk", id: id }); },
      // 아래는 ‘문서 검색’ 앱에서만 쓸 수 있음
      add: function (path) { return call("docs", { op: "add", path: String(path) }); },
      remove: function (path) { return call("docs", { op: "remove", path: String(path) }); },
      pick: function () { return call("docs", { op: "pick" }); },
      scan: function (roots) { return call("docs", { op: "scan", roots: roots }); },
      stop: function () { return call("docs", { op: "stop" }); },
      settings: function (s) { return call("docs", { op: "settings", settings: s }); },
      open: function (path, folder) { return call("docs", { op: "open", path: String(path), folder: !!folder }); }
    },
    files: {
      list: function () { return call("files", { op: "list" }).then(function (r) { return r.files; }); },
      read: function (name) { return call("files", { op: "read", name: String(name) }).then(function (r) { return r.text; }); },
      json: function (name, def) {
        var hasDef = arguments.length > 1;
        return call("files", { op: "read", name: String(name) }).then(function (r) {
          try { return JSON.parse(r.text); } catch (e) { throw new Error("‘" + name + "’ JSON 형식 오류: " + e.message); }
        }, function (e) { if (hasDef && /파일이 없습니다/.test(e.message)) return def; throw e; });
      },
      bytes: function (name) {
        return call("files", { op: "read", name: String(name), as: "b64" }).then(function (r) {
          var s = atob(r.b64), u = new Uint8Array(s.length);
          for (var i = 0; i < s.length; i++) u[i] = s.charCodeAt(i);
          return u;
        });
      },
      dataUrl: function (name, type) {
        return call("files", { op: "read", name: String(name), as: "b64" }).then(function (r) {
          return "data:" + (type || mimeOf(String(name))) + ";base64," + r.b64;
        });
      },
      write: function (name, content) {
        name = String(name);
        if (content instanceof Blob) return content.arrayBuffer().then(function (buf) { return call("files", { op: "write", name: name, b64: b64of(buf) }); });
        if (content instanceof ArrayBuffer || ArrayBuffer.isView(content)) {
          var buf = content instanceof ArrayBuffer ? content : content.buffer.slice(content.byteOffset, content.byteOffset + content.byteLength);
          return call("files", { op: "write", name: name, b64: b64of(buf) });
        }
        var text = typeof content === "string" ? content : JSON.stringify(content, null, 2);
        return call("files", { op: "write", name: name, text: text });
      },
      remove: function (name) { return call("files", { op: "delete", name: String(name) }); },
      onChange: function (fn) { if (typeof fn === "function") fileFns.push(fn); }
    },
    video: {
      status: function () { return call("video", { op: "status" }); },
      pick: function () { return call("video", { op: "pick" }); },
      proxy: function (id) { return call("video", { op: "proxy", id: id }); },
      render: function (project, opts) {
        opts = opts || {};
        return call("video", { op: "render", project: project, overlays: opts.overlays || [], name: opts.name || "", ask: opts.ask !== false });
      },
      job: function (id) { return call("video", { op: "job", id: id }); },
      cancel: function (id) { return call("video", { op: "cancel", id: id }); },
      upload: function (file, onProgress) {         // 큰 파일도 8MB씩 나눠 올린다
        var CH = 8 * 1024 * 1024, total = file.size || 0;
        function up(x) { return call("video", { op: "upload", upload: x }); }
        return up({ op: "start", name: file.name || "video.mp4" }).then(function (r) {
          var id = r.id, off = 0;
          function next() {
            if (off >= total) return up({ op: "finish", id: id });
            var part = file.slice(off, Math.min(total, off + CH));
            return part.arrayBuffer().then(function (buf) {
              return up({ op: "chunk", id: id, offset: off, b64: b64of(buf) });
            }).then(function (res) { off = res.size; if (onProgress) { try { onProgress(off, total); } catch (e) { console.error(e); } } return next(); });
          }
          return next().catch(function (e) { up({ op: "cancel", id: id }).catch(function () {}); throw e; });
        });
      },
      // 아래는 ‘동영상 편집’ 앱에서만 쓸 수 있음
      add: function (paths) { return call("video", { op: "add", paths: [].concat(paths) }); },
      remove: function (id) { return call("video", { op: "remove", id: id }); },
      open: function (path, folder) { return call("video", { op: "open", path: String(path), folder: !!folder }); }
    }
  };
  window.addi = addi;
  call("theme").then(applyTheme, function () {});

  /* 다운로드 가로채기: 앱 창(WebView2)·격리된 iframe에서는 브라우저 다운로드가 막히므로
     <a download>·blob:·data: 링크로 받는 파일을 ADDi+가 '다른 이름으로 저장' 창으로 저장한다. */
  var EXT = { "text/csv": ".csv", "application/json": ".json", "text/plain": ".txt", "text/html": ".html",
              "image/png": ".png", "image/jpeg": ".jpg", "image/svg+xml": ".svg", "application/pdf": ".pdf",
              "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx" };
  function mimeOf(name) {
    var ext = (name.split(".").pop() || "").toLowerCase();
    var M = { png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", gif: "image/gif", svg: "image/svg+xml", webp: "image/webp",
              ico: "image/x-icon", json: "application/json", txt: "text/plain", csv: "text/csv", css: "text/css", pdf: "application/pdf",
              mp3: "audio/mpeg", wav: "audio/wav", mp4: "video/mp4", woff2: "font/woff2", ttf: "font/ttf" };
    return M[ext] || "application/octet-stream";
  }
  function isFileUrl(href) { return /^(blob:|data:)/i.test(href || ""); }
  function b64of(buf) {
    var bytes = new Uint8Array(buf), out = "", i, CH = 0x8000;
    for (i = 0; i < bytes.length; i += CH) out += String.fromCharCode.apply(null, bytes.subarray(i, i + CH));
    return btoa(out);
  }
  function download(href, name) {
    return fetch(href).then(function (r) { return r.blob(); }).then(function (blob) {
      var type = (blob.type || "").split(";")[0];
      if (!name) name = "내보내기" + (EXT[type] || "");
      else if (name.indexOf(".") < 0 && EXT[type]) name += EXT[type];
      return blob.arrayBuffer().then(function (buf) { return call("saveFile", { name: name, b64: b64of(buf), ask: true }); });
    }).catch(function (e) { addi.toast("파일을 저장하지 못했습니다: " + e.message); });
  }
  function grab(a) {
    if (!a || !a.getAttribute) return false;
    var href = a.getAttribute("href") || "";
    if (!(a.hasAttribute("download") || isFileUrl(href))) return false;
    if (!href || href.charAt(0) === "#" || /^javascript:/i.test(href)) return false;
    download(a.href, a.getAttribute("download") || "");
    return true;
  }
  addi.download = function (data, name, type) {      // addi.download(문자열|Blob, "이름.csv", "text/csv")
    var blob = data instanceof Blob ? data : new Blob([data], { type: type || "text/plain" });
    var url = URL.createObjectURL(blob);
    return download(url, name).then(function (r) { setTimeout(function () { URL.revokeObjectURL(url); }, 1000); return r; });
  };
  document.addEventListener("click", function (e) {
    var a = e.target && e.target.closest ? e.target.closest("a") : null;
    if (a && grab(a)) e.preventDefault();
  }, true);
  var origClick = HTMLAnchorElement.prototype.click;      // 화면에 붙이지 않은 a를 코드로 click() 하는 흔한 방식
  HTMLAnchorElement.prototype.click = function () {
    if (!this.isConnected && grab(this)) return;
    return origClick.apply(this, arguments);
  };
  var origOpen = window.open;
  window.open = function (u) {
    if (isFileUrl(String(u || ""))) { download(String(u), ""); return null; }
    return origOpen.apply(window, arguments);
  };
})();
