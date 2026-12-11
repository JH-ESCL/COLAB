"""폴더 노트북: 폴더 안 문서를 근거로 답하는 로컬 LLM 문서 도우미 (NotebookLM 방식).

실행: python app.py
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

sys.path.insert(0, str(Path(__file__).resolve().parent))
import answer  # noqa: E402
import studio  # noqa: E402
from studio import AUTHOR  # noqa: E402
import icons  # noqa: E402
import theme  # noqa: E402
import llm_client as llm  # noqa: E402
from index_store import STATUS_LABEL, Conn, Notebook, app_home  # noqa: E402
from retriever import Retriever  # noqa: E402

NONE = "(사용 안 함)"
SAME = "(대화 모델과 같음)"
AUTO = "자동"
OLLAMA_AUTO_CAP = 32768
CTX_PRESETS = [AUTO, "8192", "16384", "32768", "65536", "131072", "262144"]
CONFIG_PATH = Path(os.environ.get("FOLDER_NOTEBOOK_CONFIG", Path.home() / ".folder_notebook.json"))
DEFAULTS = {"base_url": "http://llm.add.ai", "api_key": "", "save_key": False, "chat_model": "",
            "embed_model": "", "vision_model": "", "last_folder": "", "context": AUTO}
FILTERS = ["전체", "읽은 문서", "DRM 전체", "DRM · 메모 없음", "이미지·동영상", "메모 있음"]


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg: dict):
    data = dict(cfg)
    if not data.get("save_key"):
        data["api_key"] = ""
    try:
        CONFIG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(CONFIG_PATH, 0o600)
    except OSError:
        pass


def open_path(path: Path):
    try:
        if os.name == "nt":
            os.startfile(str(path))  # noqa: S606 — 파수 뷰어/Office 등 기본 프로그램으로 연다
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except OSError as e:
        messagebox.showerror("파일 열기", f"파일을 열 수 없습니다: {e}")


def short_path(p, limit: int = 34) -> str:
    """긴 폴더 경로는 가운데를 줄여서 보여 준다."""
    s = str(Path(p))
    return s if len(s) <= limit else s[: limit // 3] + "…" + s[-(limit - limit // 3 - 1):]


# 사내 서버 모델 기준 기본값(앞에 있을수록 우선). 이름은 대소문자·기호를 무시하고 비교한다.
#   대화: Qwen36-35B-A3B(MoE라 빠르고 긴 문맥에 강함) → Gemma-4-31B-IT
#   임베딩: BGE-M3(한국어·긴 입력에 강함) → Multilingual-E5-Large
#   비전(이미지 설명): Gemma-4-31B-IT(이미지 이해 가능)
CHAT_PREF = ("qwen36", "qwen3.6", "qwen3", "qwen", "gemma4", "gemma-4", "gemma", "llama", "mistral")
EMBED_PREF = ("bge-m3", "bgem3", "bge", "multilingual-e5", "e5-large", "e5", "embed", "gte", "nomic")
VISION_PREF = ("gemma4", "gemma-4", "gemma3", "gemma-3", "vl", "vision", "llava")
NOT_CHAT = EMBED_PREF + ("ocr", "z-image", "zimage", "image-server", "diffusion", "sdxl", "flux", "whisper",
                         "rerank")


def _norm(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def _has(name: str, key: str) -> bool:
    return key in name.lower() or _norm(key) in _norm(name)


def pick(models: list[str], keys: tuple[str, ...], exclude: tuple[str, ...] = ()) -> str:
    """keys 순서대로 우선해서, 이름에 key가 들어간 첫 모델을 고른다(exclude가 들어간 모델은 제외)."""
    cands = [m for m in models if not any(x in m.lower() for x in exclude)]
    for k in keys:
        for m in cands:
            if _has(m, k):
                return m
    return ""


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg = load_config()
        self.events: queue.Queue = queue.Queue()
        self.conn = Conn()
        self.nb: Notebook | None = None
        self.retriever: Retriever | None = None
        self.stop_index = threading.Event()
        self.stop_answer = threading.Event()
        self.index_thread: threading.Thread | None = None
        self.answer_thread: threading.Thread | None = None
        self.history: list[tuple[str, str]] = []
        self.answer_hits: list = []
        self.unchecked: set[str] = set()
        self.msg_no = 0

        root.title(f"폴더 노트북 — 로컬 LLM 문서 도우미  ·  제작: {AUTHOR}")
        try:  # 창·작업표시줄 아이콘 (exe 안에서는 PyInstaller 임시 폴더에서 찾음)
            base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
            self._icon_imgs = [tk.PhotoImage(file=str(base / "assets" / n)) for n in ("icon.png", "icon_small.png")]
            root.iconphoto(True, *self._icon_imgs)
            self._brand_small = self._icon_imgs[1].subsample(3)   # 상단 바용 약 21px
            self._brand_big = self._icon_imgs[1].subsample(2)     # 로그인 화면용 32px
        except tk.TclError:
            self._brand_small = self._brand_big = None
        root.geometry("1280x800")
        root.minsize(1000, 620)
        self._style()
        self.icons = icons.make_all(root)
        self.login_frame = self._build_login()
        self.main_frame = None
        self.login_frame.pack(fill="both", expand=True)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._after_id = root.after(50, self._poll)

    # ================================================================ 공통
    def _style(self):
        mode = self.cfg.get("theme") or ("dark" if theme.system_prefers_dark() else "light")
        fonts = theme.apply(self.root, mode)
        self.font = fonts["body"]
        self.font_b = fonts["body_b"]
        self.font_big = fonts["h1"]

    def toggle_theme(self):
        mode = "light" if theme.MODE == "dark" else "dark"
        theme.set_mode(self.root, mode)
        self.cfg["theme"] = mode
        save_config(self.cfg)
        self._sync_theme_buttons()

    def _theme_button(self, parent, style="Ghost.TButton"):
        b = ttk.Button(parent, style=style, command=self.toggle_theme)
        self._theme_btns = getattr(self, "_theme_btns", []) + [b]
        self._sync_theme_buttons()
        return b

    def _sync_theme_buttons(self):
        label = "☀ 라이트 모드" if theme.MODE == "dark" else "🌙 다크 모드"
        for b in getattr(self, "_theme_btns", []):
            if b.winfo_exists():
                b.configure(text=label)

    def _bg(self, fn, *args):
        t = threading.Thread(target=fn, args=args, daemon=True)
        t.start()
        return t

    def _err(self, kind: str, fn):
        def wrapped(*a):
            try:
                fn(*a)
            except llm.LLMError as e:
                self.events.put((kind + "_error", str(e)))
            except Exception as e:  # noqa: BLE001
                self.events.put((kind + "_error", f"{type(e).__name__}: {e}"))
        return wrapped

    # ================================================================ 로그인(연결) 화면
    def _build_login(self):
        f = ttk.Frame(self.root, padding=24)
        box = theme.card(f, padding=(36, 30))
        box.place(relx=0.5, rely=0.45, anchor="center")
        ttk.Label(box, text="  폴더 노트북", style="Card.Title.TLabel", image=self._brand_big or self.icons["folder"], compound="left"
                  ).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(box, text="사내 로컬 LLM 서버에 연결합니다. 문서는 PC 밖으로 나가지 않습니다.",
                  style="Card.Muted.TLabel").grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 16))
        pad = {"padx": 6, "pady": 6}

        ttk.Label(box, text="서버 주소", style="Card.Field.TLabel").grid(row=2, column=0, sticky="w", **pad)
        self.url_var = tk.StringVar(value=self.cfg["base_url"])
        ttk.Entry(box, textvariable=self.url_var, width=46).grid(row=2, column=1, sticky="ew", **pad)
        ttk.Button(box, text="자동 찾기", command=self.discover).grid(row=2, column=2, sticky="ew", **pad)

        ttk.Label(box, text="API Key", style="Card.Field.TLabel").grid(row=3, column=0, sticky="w", **pad)
        self.key_var = tk.StringVar(value=self.cfg["api_key"])
        self.key_entry = ttk.Entry(box, textvariable=self.key_var, show="•", width=46)
        self.key_entry.grid(row=3, column=1, sticky="ew", **pad)
        self.show_key = tk.BooleanVar(value=False)
        ttk.Checkbutton(box, style="Card.TCheckbutton", text="보기", variable=self.show_key,
                        command=lambda: self.key_entry.config(show="" if self.show_key.get() else "•")
                        ).grid(row=3, column=2, sticky="w", **pad)

        self.connect_btn = ttk.Button(box, text="연결", style="Soft.TButton", command=self.connect)
        self.connect_btn.grid(row=4, column=1, sticky="w", **pad)
        self.save_key_var = tk.BooleanVar(value=bool(self.cfg.get("save_key")))
        ttk.Checkbutton(box, style="Card.TCheckbutton", text="API Key 저장", variable=self.save_key_var).grid(row=4, column=1, sticky="e", **pad)

        ttk.Separator(box).grid(row=5, column=0, columnspan=3, sticky="ew", pady=16)
        self.chat_var = tk.StringVar(value=self.cfg["chat_model"])
        self.embed_var = tk.StringVar(value=self.cfg["embed_model"] or NONE)
        self.vision_var = tk.StringVar(value=self.cfg["vision_model"] or NONE)
        self.model_boxes = []
        for r, (label, var, hint) in enumerate([
            ("대화 모델", self.chat_var, "질문에 답할 모델 (예: qwen3, qwen2.5)"),
            ("임베딩 모델", self.embed_var, "선택: 의미 검색용 (예: bge-m3). 없으면 키워드 검색만"),
            ("비전 모델", self.vision_var, "선택: 이미지 설명용. Gemma처럼 이미지를 이해하는 모델은 '대화 모델과 같음'"),
        ], start=6):
            ttk.Label(box, text=label, style="Card.Field.TLabel").grid(row=r * 2, column=0, sticky="w", **pad)
            cb = ttk.Combobox(box, textvariable=var, width=44)
            cb.grid(row=r * 2, column=1, sticky="ew", **pad)
            ttk.Label(box, text=hint, style="Card.Muted.TLabel").grid(row=r * 2 + 1, column=1, sticky="w", padx=4)
            self.model_boxes.append(cb)

        ttk.Label(box, text="컨텍스트 길이", style="Card.Field.TLabel").grid(row=18, column=0, sticky="w", **pad)
        ctxrow = ttk.Frame(box, style="Plain.TFrame")
        ctxrow.grid(row=18, column=1, sticky="ew", **pad)
        self.ctx_var = tk.StringVar(value=str(self.cfg.get("context", AUTO)))
        ttk.Combobox(ctxrow, textvariable=self.ctx_var, values=CTX_PRESETS, width=10).pack(side="left")
        self.ctx_info = tk.StringVar(value="토큰 단위. 클수록 한 번에 더 많은 문서를 봅니다(NotebookLM 방식)")
        ttk.Label(ctxrow, textvariable=self.ctx_info, style="Card.Muted.TLabel").pack(side="left", padx=8)
        self.detected_ctx: int | None = None
        self.model_boxes[0].bind("<<ComboboxSelected>>", lambda e: self._detect_ctx())

        self.start_btn = ttk.Button(box, text="시작하기  →", style="Accent.TButton", command=self.start, state="disabled")
        self.start_btn.grid(row=19, column=1, sticky="e", pady=(16, 4))
        self.login_status = tk.StringVar(value="서버 주소와 API Key를 입력하고 [연결]을 누르세요. 주소를 모르면 [자동 찾기].")
        ttk.Label(box, textvariable=self.login_status, style="Card.Muted.TLabel", wraplength=560).grid(
            row=20, column=0, columnspan=3, sticky="w", pady=(8, 0))
        ttk.Label(f, text=f"제작: {AUTHOR}", style="Muted.TLabel").place(relx=1.0, rely=1.0, anchor="se")
        self._theme_button(f, style="TButton").place(relx=1.0, rely=0.0, anchor="ne")
        self.root.bind("<Return>", lambda e: self.connect() if self.login_frame.winfo_ismapped() else None)
        return f

    def discover(self):
        host = self.url_var.get().strip() or "localhost"
        self.login_status.set(f"{host.split('//')[-1].split(':')[0] or 'localhost'}에서 LLM 서버를 찾는 중…")
        key = self.key_var.get()
        self._bg(self._err("login", lambda: self.events.put(("discovered", llm.discover_servers(host, key)))))

    def connect(self):
        self.connect_btn.config(state="disabled")
        self.login_status.set("연결 확인 중…")
        url, key = self.url_var.get(), self.key_var.get()
        self._bg(self._err("login", lambda: self.events.put(("connected", llm.list_models(url, key)))))

    def _on_connected(self, models: list[str]):
        self.connect_btn.config(state="normal")
        chat_models = [m for m in models]
        self.model_boxes[0].config(values=chat_models)
        self.model_boxes[1].config(values=[NONE] + models)
        self.model_boxes[2].config(values=[NONE] + models)
        self.model_boxes[2].config(values=[NONE, SAME] + models)
        if self.chat_var.get() not in models:
            self.chat_var.set(pick(models, CHAT_PREF, NOT_CHAT) or pick(models, ("",), NOT_CHAT)
                              or (models[0] if models else ""))
        if self.embed_var.get() not in models:
            self.embed_var.set(pick(models, EMBED_PREF) or NONE)
        if self.vision_var.get() not in models and self.vision_var.get() != SAME:
            vl = pick(models, VISION_PREF, ("ocr",))
            # 대화 모델이 이미 Gemma(이미지 이해 가능)면 같은 모델을 비전에도 사용
            if vl and vl == self.chat_var.get():
                vl = SAME
            self.vision_var.set(vl or NONE)
        self._detect_ctx()
        self.start_btn.config(state="normal")
        self.login_status.set(f"연결 성공 — 모델 {len(models)}개. 모델을 확인하고 [시작하기]를 누르세요.")

    def _detect_ctx(self):
        url, key, model = self.url_var.get(), self.key_var.get(), self.chat_var.get().strip()
        if not model:
            return
        self.ctx_info.set(f"{model}의 컨텍스트 길이 확인 중…")

        def work():
            try:
                n = llm.detect_context_length(url, key, model)
                kind = llm.server_kind(url, key)
            except Exception:  # noqa: BLE001
                n, kind = None, "openai"
            self.events.put(("ctx", model, n, kind))

        self._bg(work)

    def _ctx_tokens(self) -> int:
        v = self.ctx_var.get().strip().replace(",", "")
        if v.isdigit() and int(v) >= 2048:
            return int(v)
        return self.detected_ctx or 32768

    def start(self):
        chat = self.chat_var.get().strip()
        if not chat or chat == NONE:
            messagebox.showwarning("모델 필요", "대화 모델을 선택하세요.")
            return
        val = lambda v: "" if v.get().strip() in ("", NONE) else v.get().strip()  # noqa: E731
        vision = chat if self.vision_var.get() == SAME else val(self.vision_var)
        self.conn = Conn(self.url_var.get().strip(), self.key_var.get().strip(), chat, val(self.embed_var), vision,
                         self._ctx_tokens())
        self.cfg.update(base_url=self.conn.base_url, api_key=self.conn.api_key, save_key=self.save_key_var.get(),
                        chat_model=chat, embed_model=self.conn.embed_model,
                        vision_model=SAME if self.vision_var.get() == SAME else self.conn.vision_model,
                        context=self.ctx_var.get().strip() or AUTO)
        save_config(self.cfg)
        self.login_frame.pack_forget()
        if self.main_frame is None:
            self.main_frame = self._build_main()
        self.main_frame.pack(fill="both", expand=True)
        c = self.conn
        badge = f"● {c.chat_model} · {c.context_tokens // 1024}K"
        badge += f" · 임베딩 {c.embed_model}" if c.embed_model else " · 키워드 검색"
        if c.vision_model and c.vision_model != c.chat_model:
            badge += f" · 비전 {c.vision_model}"
        self.conn_label.set(badge)
        if self.nb is None and self.cfg.get("last_folder") and Path(self.cfg["last_folder"]).is_dir():
            self.open_folder(self.cfg["last_folder"])

    def back_to_login(self):
        if self.index_thread and self.index_thread.is_alive():
            messagebox.showinfo("색인 중", "색인이 끝난 뒤에 연결 설정을 바꿀 수 있습니다.")
            return
        self.main_frame.pack_forget()
        self.login_frame.pack(fill="both", expand=True)

    # ================================================================ 메인 화면
    def _build_main(self):
        f = ttk.Frame(self.root)
        bar = ttk.Frame(f, style="Bar.TFrame", padding=(16, 10))
        bar.pack(fill="x")
        ttk.Label(bar, text=" 폴더 노트북", image=self._brand_small or self.icons["folder"], compound="left",
                  style="Brand.TLabel").pack(side="left")
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=14)
        ttk.Button(bar, text="폴더 열기", style="Accent.TButton", command=self.choose_folder).pack(side="left")
        self.rescan_btn = ttk.Button(bar, text="다시 색인", command=self.rescan, state="disabled")
        self.rescan_btn.pack(side="left", padx=(8, 0))
        self.stop_btn = ttk.Button(bar, text="중지", command=self.stop_index.set, state="disabled")
        self.stop_btn.pack(side="left", padx=(6, 0))
        self.folder_label = tk.StringVar(value="폴더를 선택하세요")
        ttk.Label(bar, textvariable=self.folder_label, style="Card.Field.TLabel").pack(side="left", padx=14)
        ttk.Button(bar, text="연결 설정", style="Ghost.TButton", command=self.back_to_login).pack(side="right")
        self._theme_button(bar).pack(side="right")
        self.conn_label = tk.StringVar()
        ttk.Label(bar, textvariable=self.conn_label, style="Badge.TLabel").pack(side="right", padx=10)
        ttk.Separator(f).pack(fill="x")

        body = ttk.Frame(f, padding=(12, 10, 12, 8))
        body.pack(fill="both", expand=True)
        prog = ttk.Frame(body)
        prog.pack(side="bottom", fill="x", pady=(8, 0))
        self.progress = ttk.Progressbar(prog, mode="determinate", length=200)
        self.progress.pack(side="left", pady=2)
        self.status = tk.StringVar(value="")
        ttk.Label(prog, text=f"제작: {AUTHOR}", style="Status.TLabel").pack(side="right")
        ttk.Label(prog, textvariable=self.status, style="Status.TLabel").pack(side="left", padx=10)

        panes = ttk.PanedWindow(body, orient="horizontal")
        panes.pack(fill="both", expand=True)
        panes.add(self._build_sources(panes), weight=2)
        panes.add(self._build_chat(panes), weight=4)
        panes.add(self._build_viewer(panes), weight=2)
        self.panes = panes
        f.bind("<Map>", lambda e: self.root.after(50, self._place_sashes), add="+")
        return f

    def _place_sashes(self):
        w = self.panes.winfo_width()
        if w > 900 and not getattr(self, "_sash_done", False):
            self._sash_done = True
            self.panes.sashpos(0, int(w * 0.30))
            self.panes.sashpos(1, int(w * 0.72))

    # ---------------------------------------------------------------- 왼쪽: 소스
    def _build_sources(self, parent):
        f = theme.card(parent)
        ttk.Label(f, text="소스", style="Card.Head.TLabel").pack(anchor="w")
        flt = ttk.Frame(f, style="Plain.TFrame")
        flt.pack(fill="x", pady=(8, 8))
        self.filter_var = tk.StringVar(value=FILTERS[0])
        cb = ttk.Combobox(flt, textvariable=self.filter_var, values=FILTERS, state="readonly", width=14)
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: self.refresh_tree())
        self.name_filter = tk.StringVar()
        e = ttk.Entry(flt, textvariable=self.name_filter)
        e.pack(side="left", fill="x", expand=True, padx=(4, 0))
        self.name_filter.trace_add("write", lambda *a: self.refresh_tree())

        wrap = ttk.Frame(f, style="Card.TFrame", padding=1)
        wrap.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(wrap, columns=("use", "state"), selectmode="browse")
        self.tree.heading("#0", text="파일")
        self.tree.heading("use", text="사용")
        self.tree.heading("state", text="상태")
        self.tree.column("#0", width=190, minwidth=120, stretch=True)
        self.tree.column("use", width=38, minwidth=38, anchor="center", stretch=False)
        self.tree.column("state", width=128, minwidth=90, stretch=False)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        @theme.on_change
        def _tree_colors():
            self.tree.tag_configure("drm", foreground=theme.DRM)
            self.tree.tag_configure("stale", foreground=theme.WARN)
            self.tree.tag_configure("muted", foreground=theme.FAINT)
        self.tree.bind("<Double-1>", self._on_tree_double)
        self.tree.bind("<Button-1>", self._on_tree_click, add="+")
        self.tree.bind("<Button-3>", self._on_tree_menu)
        self.tree.bind("<Return>", lambda e: self._open_memo_selected())

        btns = ttk.Frame(f, style="Plain.TFrame")
        btns.pack(fill="x", pady=(8, 0))
        ttk.Button(btns, text="모두 사용", command=lambda: self._set_all(True)).pack(side="left")
        ttk.Button(btns, text="모두 해제", command=lambda: self._set_all(False)).pack(side="left", padx=4)
        ttk.Button(btns, text="메모", style="Soft.TButton", command=self._open_memo_selected).pack(side="right")
        self.summary = tk.StringVar(value="")
        ttk.Label(f, textvariable=self.summary, style="Card.Muted.TLabel", wraplength=320).pack(anchor="w", pady=(8, 0))
        ttk.Label(f, image=self.icons["drm"], compound="left",
                  text=" = DRM 파일. 더블클릭해서 내용 메모를 남기면 질문할 때 함께 검색됩니다.",
                  style="Card.Muted.TLabel", wraplength=320).pack(anchor="w", pady=(2, 0))

        self.menu = tk.Menu(self.root, tearoff=False)
        self.menu.add_command(label="메모 추가/편집", command=self._open_memo_selected)
        self.menu.add_command(label="내용 보기", command=lambda: self._show_file_in_viewer(self._selected_rel()))
        self.menu.add_command(label="파일 열기", command=lambda: self._open_selected_file())
        self.menu.add_command(label="사용/해제 전환", command=lambda: self._toggle(self._selected_rel()))
        return f

    def _file_state(self, r) -> tuple[str, str, tuple]:
        st = r["status"]
        if st == "drm":
            if r["memo"]:
                if Notebook.memo_is_stale(r):
                    return "drm", "DRM · 메모 확인 필요", ("stale",)
                return "drm", "DRM · 메모 있음", ("drm",)
            return "drm", "DRM · 메모 없음", ("drm",)
        icon = {"image": "image", "video": "video"}.get(st) or r["kind"]
        if st == "ok":
            label = f"{r['n_chunks']}조각" + (" · 메모" if r["memo"] else "")
            return icon, label, ()
        label = STATUS_LABEL.get(st, st)
        if st in ("image", "video") and r["caption"]:
            label += " · AI 설명"
        if r["memo"]:
            label += " · 메모"
        return icon, label, ("muted",) if st in ("empty", "unsupported") else ()

    def _match_filter(self, r) -> bool:
        flt, name = self.filter_var.get(), self.name_filter.get().strip().lower()
        if name and name not in r["rel"].lower():
            return False
        return {
            "전체": True, "읽은 문서": r["status"] == "ok", "DRM 전체": r["status"] == "drm",
            "DRM · 메모 없음": r["status"] == "drm" and not r["memo"],
            "이미지·동영상": r["status"] in ("image", "video"), "메모 있음": bool(r["memo"]),
        }.get(flt, True)

    def refresh_tree(self):
        if self.nb is None:
            return
        sel = self._selected_rel()
        open_dirs = {i for i in self._all_items() if self.tree.item(i, "open")}
        self.tree.delete(*self.tree.get_children())
        rows = self.nb.files()
        dirs = {}
        for r in rows:
            if not self._match_filter(r):
                continue
            parent = ""
            parts = r["rel"].split("/")
            for k in range(1, len(parts)):
                key = "dir:" + "/".join(parts[:k])
                if key not in dirs:
                    self.tree.insert(parent, "end", iid=key, text=" " + parts[k - 1], image=self.icons["folder"],
                                     open=(key in open_dirs) or not open_dirs, values=("", ""))
                    dirs[key] = True
                parent = key
            icon, label, tags = self._file_state(r)
            self.tree.insert(parent, "end", iid="f:" + r["rel"], text=" " + parts[-1], image=self.icons.get(icon, self.icons["other"]),
                             values=("☐" if r["rel"] in self.unchecked else "☑", label), tags=tags)
        if sel and self.tree.exists("f:" + sel):
            self.tree.selection_set("f:" + sel)
            self.tree.see("f:" + sel)
        n = len(rows)
        drm = [r for r in rows if r["status"] == "drm"]
        memo = sum(1 for r in drm if r["memo"])
        media = sum(1 for r in rows if r["status"] in ("image", "video"))
        used = n - len(self.unchecked & {r["rel"] for r in rows})
        self.summary.set(f"파일 {n}개 (답변에 사용 {used}) · 읽은 문서 {sum(1 for r in rows if r['status'] == 'ok')} · "
                         f"DRM {len(drm)} (메모 {memo}) · 이미지·동영상 {media}")

    def _all_items(self, parent=""):
        for i in self.tree.get_children(parent):
            yield i
            yield from self._all_items(i)

    def _selected_rel(self) -> str | None:
        sel = self.tree.selection()
        return sel[0][2:] if sel and sel[0].startswith("f:") else None

    def _on_tree_click(self, e):
        if self.tree.identify_column(e.x) == "#1":
            item = self.tree.identify_row(e.y)
            if item.startswith("f:"):
                self._toggle(item[2:])
                return "break"
        return None

    def _on_tree_double(self, e):
        item = self.tree.identify_row(e.y)
        if item.startswith("f:") and self.tree.identify_column(e.x) != "#1":
            self.open_memo(item[2:])
            return "break"
        return None

    def _on_tree_menu(self, e):
        item = self.tree.identify_row(e.y)
        if item.startswith("f:"):
            self.tree.selection_set(item)
            self.menu.tk_popup(e.x_root, e.y_root)

    def _toggle(self, rel):
        if not rel:
            return
        self.unchecked.symmetric_difference_update({rel})
        self.refresh_tree()

    def _set_all(self, on: bool):
        self.unchecked = set() if on else {r["rel"] for r in self.nb.files()} if self.nb else set()
        self.refresh_tree()

    def _open_selected_file(self):
        rel = self._selected_rel()
        if rel and self.nb:
            open_path(self.nb.abspath(rel))

    def _open_memo_selected(self):
        rel = self._selected_rel()
        if rel:
            self.open_memo(rel)

    # ---------------------------------------------------------------- 메모 창
    def open_memo(self, rel: str):
        r = self.nb.file(rel) if self.nb else None
        if r is None:
            return
        win = tk.Toplevel(self.root)
        win.title(f"메모 — {r['name']}")
        win.transient(self.root)
        win.geometry("560x460")
        body = ttk.Frame(win, padding=20)
        body.pack(fill="both", expand=True)
        icon, label, _ = self._file_state(r)
        head = ttk.Frame(body)
        head.pack(fill="x")
        ttk.Label(head, image=self.icons.get(icon, self.icons["other"])).pack(side="left")
        ttk.Label(head, text=" " + r["name"], style="Head.TLabel").pack(side="left")
        mtime = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["mtime"]))
        info = f"경로: {r['rel']}\n상태: {label}{' — ' + r['reason'] if r['reason'] else ''}\n크기: {r['size']:,} 바이트 · 수정: {mtime}"
        ttk.Label(body, text=info, style="Muted.TLabel", justify="left").pack(anchor="w", pady=(6, 6))
        if r["status"] == "drm":
            tip = "DRM이 걸린 파일이라 내용을 읽지 않습니다. 이 파일에 무엇이 들어 있는지 간단히 적어 두면 질문할 때 함께 검색되고, 답변에 '사용자 메모'로 표시됩니다."
        else:
            tip = "이 파일에 대한 메모를 남기면 질문할 때 함께 검색됩니다."
        if Notebook.memo_is_stale(r):
            tip = "⚠ 메모를 쓴 뒤 파일이 바뀌었습니다. 내용이 맞는지 확인하고 다시 저장하세요.\n" + tip
        ttk.Label(body, text=tip, wraplength=520, justify="left").pack(anchor="w")
        if r["caption"]:
            ttk.Label(body, text="AI 이미지 설명: " + r["caption"], style="Muted.TLabel", wraplength=520,
                      justify="left").pack(anchor="w", pady=(6, 0))
        txt = tk.Text(body, height=8, wrap="word", undo=True)
        theme.style_text(txt)
        txt.pack(fill="both", expand=True, pady=(8, 8))
        txt.insert("1.0", r["memo"] or "")
        txt.focus_set()
        btns = ttk.Frame(body)
        btns.pack(fill="x")

        def save(_e=None):
            self.save_memo(rel, txt.get("1.0", "end"))
            win.destroy()
            return "break"

        def delete():
            if messagebox.askyesno("메모 삭제", "이 파일의 메모를 삭제할까요?", parent=win):
                self.save_memo(rel, "")
                win.destroy()

        ttk.Button(btns, text="파일 열기", command=lambda: open_path(self.nb.abspath(rel))).pack(side="left")
        ttk.Button(btns, text="닫기", command=win.destroy).pack(side="right")
        ttk.Button(btns, text="저장 (Ctrl+Enter)", style="Accent.TButton", command=save).pack(side="right", padx=6)
        if r["memo"]:
            ttk.Button(btns, text="메모 삭제", command=delete).pack(side="right")
        txt.bind("<Control-Return>", save)
        win.bind("<Escape>", lambda e: win.destroy())
        self.memo_window = win  # 테스트에서 접근
        self.memo_text = txt
        self.memo_save = save
        return win

    def save_memo(self, rel: str, memo: str):
        self.nb.set_memo(rel, memo)
        self.refresh_tree()
        self.status.set(f"메모 저장: {rel}" if memo.strip() else f"메모 삭제: {rel}")
        self._bg(self._err("index", self._reload_retriever), True)

    def _reload_retriever(self, embed: bool = False):
        if embed and self.conn.embed_model:
            try:
                self.nb.embed_pending(self.conn)
            except llm.LLMError as e:
                self.events.put(("status", f"임베딩 실패, 키워드 검색 사용: {e}"))
        self.events.put(("retriever", Retriever(self.nb.chunks())))

    # ---------------------------------------------------------------- 가운데: 대화
    def _build_chat(self, parent):
        f = theme.card(parent)
        top = ttk.Frame(f, style="Plain.TFrame")
        top.pack(fill="x")
        ttk.Label(top, text="대화", style="Card.Head.TLabel").pack(side="left")
        ttk.Button(top, text="대화 지우기", style="Ghost.TButton", command=self.clear_chat).pack(side="right")
        bar = ttk.Frame(f, style="Plain.TFrame")
        bar.pack(fill="x", pady=(8, 0))
        ttk.Label(bar, text="만들기", style="Card.Muted.TLabel").pack(side="left", padx=(0, 8))
        self.studio_btns = []
        for kind in ("mindmap", "infographic", "report", "slides"):
            b = ttk.Button(bar, text=studio.KINDS[kind][0], style="Soft.TButton",
                           command=lambda k=kind: self.studio_dialog(k))
            b.pack(side="left", padx=(0, 6))
            self.studio_btns.append(b)
        self.chat = ScrolledText(f, wrap="word", state="disabled", cursor="arrow")
        theme.style_text(self.chat, subtle=True, pad=(16, 12))
        self.chat.pack(fill="both", expand=True, pady=(10, 10))
        F = theme.FONTS

        @theme.on_change
        def _chat_colors():
            self.chat.tag_configure("q", foreground=theme.ACCENT, font=F["text_b"], spacing1=16, spacing3=4)
            self.chat.tag_configure("a", foreground=theme.TEXT, spacing1=4, spacing3=2, lmargin1=2, lmargin2=2)
            self.chat.tag_configure("cite", foreground=theme.ACCENT, font=F["small_b"])
            self.chat.tag_configure("src", foreground=theme.MUTED, font=F["small"], spacing1=4)
            self.chat.tag_configure("srclink", foreground=theme.ACCENT, font=F["small"], underline=True)
            self.chat.tag_configure("hint", foreground=theme.MUTED, spacing1=3)
        self._chat_insert("폴더를 열면 안의 문서를 읽어 색인합니다. 그다음 질문하면 문서 내용을 근거로 출처 번호와 함께 답합니다.\n"
                          "예) \"3분기 예산 얼마였지?\", \"A사 계약 언제 만료돼?\", \"이 폴더 문서들 요약해줘\"\n"
                          "자료 만들기: 위 [마인드맵][인포그래픽][보고서][슬라이드] 버튼, 또는 \"예산 내용을 슬라이드로 만들어줘\"처럼 요청\n", "hint")
        inp = ttk.Frame(f, style="Plain.TFrame")
        inp.pack(fill="x")
        self.input = tk.Text(inp, height=3, wrap="word")
        theme.style_text(self.input, pad=(12, 10))
        self.input.pack(side="left", fill="x", expand=True)
        col = ttk.Frame(inp, style="Plain.TFrame")
        col.pack(side="left", padx=(8, 0), fill="y")
        self.ask_btn = ttk.Button(col, text="질문하기", style="Accent.TButton", command=self.ask)
        self.ask_btn.pack(fill="x")
        self.ask_stop_btn = ttk.Button(col, text="중지", command=self.stop_answer.set, state="disabled")
        self.ask_stop_btn.pack(fill="x", pady=(6, 0))
        self.input.bind("<Return>", lambda e: (self.ask(), "break")[1])
        self.input.bind("<Shift-Return>", lambda e: None)
        ttk.Label(f, text="Enter: 질문 · Shift+Enter: 줄바꿈 · 답변의 [번호]를 누르면 오른쪽에 원문이 표시됩니다.",
                  style="Card.Muted.TLabel").pack(anchor="w", pady=(6, 0))
        return f

    def _chat_insert(self, text, *tags):
        self.chat.config(state="normal")
        self.chat.insert("end", text, tags)
        self.chat.config(state="disabled")
        self.chat.see("end")

    def clear_chat(self):
        self.history.clear()
        self.chat.config(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.config(state="disabled")

    def _begin_turn(self, label: str):
        self.msg_no += 1
        self._chat_insert(("\n" if self.chat.index("end-1c") != "1.0" else "") + label + "\n", "q")
        self.chat.config(state="normal")
        self.chat.mark_set(f"ans{self.msg_no}", "end-1c")
        self.chat.mark_gravity(f"ans{self.msg_no}", "left")
        self.chat.config(state="disabled")
        self.stop_answer.clear()
        self.ask_btn.config(state="disabled")
        self.ask_stop_btn.config(state="normal")
        for b in self.studio_btns:
            b.config(state="disabled")

    def _end_turn(self):
        self.ask_btn.config(state="normal")
        self.ask_stop_btn.config(state="disabled")
        for b in self.studio_btns:
            b.config(state="normal")

    def _busy(self) -> bool:
        return bool(self.answer_thread and self.answer_thread.is_alive())

    def _allowed(self):
        return ({r["rel"] for r in self.nb.files()} - self.unchecked) if self.unchecked else None

    def _query_vec(self, retriever, text):
        if retriever.has_vectors and self.conn.embed_model:
            try:
                return llm.embed(self.conn.base_url, self.conn.api_key, self.conn.embed_model, [text])[0]
            except llm.LLMError:
                return None
        return None

    def ask(self):
        q = self.input.get("1.0", "end").strip()
        if not q or self._busy():
            return
        if self.retriever is None:
            messagebox.showinfo("색인 필요", "먼저 폴더를 열고 색인이 끝날 때까지 기다려 주세요.")
            return
        kind = studio.detect_request(q)
        if kind:  # '…마인드맵으로 만들어줘' 같은 요청 → 스튜디오로
            self.input.delete("1.0", "end")
            self.generate_artifact(kind, studio.topic_of(q), request_text=q)
            return
        self.input.delete("1.0", "end")
        self._begin_turn("Q. " + q)
        self.status.set("관련 문서를 모으는 중…")
        self.answer_thread = self._bg(self._err("answer", self._answer_worker), q, list(self.history), self._allowed(),
                                      self.retriever)

    def _answer_worker(self, q, history, allowed, retriever):
        sq = answer.search_query(q, history)
        qvec = self._query_vec(retriever, sq)
        budget = answer.context_budget(self.conn.context_tokens)
        for attempt in range(4):
            hits, mode = answer.build_context(retriever, sq, budget, allowed, qvec)
            files = len({h.rel for h in hits})
            chars = sum(len(h.text) for h in hits)
            what = f"문서 전체({files}개 파일)" if mode == "전체" else f"관련 조각 {len(hits)}개({files}개 파일)"
            self.events.put(("status", f"{what}, 약 {chars:,}자를 읽고 답변 작성 중… ({self.conn.chat_model})"))
            msgs = answer.build_messages(q, hits, history)
            filt = llm.ThinkFilter()

            def on_tok(t):
                out = filt.feed(t)
                if out:
                    self.events.put(("tok", out))

            try:
                raw = llm.chat(self.conn.base_url, self.conn.api_key, self.conn.chat_model, msgs,
                               on_token=on_tok, should_stop=self.stop_answer.is_set, num_ctx=self.conn.context_tokens)
                break
            except llm.ContextTooLong:
                if attempt == 3:
                    raise
                budget = min(budget, chars) // 2  # 서버 컨텍스트가 설정보다 작음 → 실제 보낸 양의 절반으로 재시도
                self.events.put(("status", f"컨텍스트 초과 → 분량을 줄여 다시 시도({budget:,}자)"))
        rest = filt.flush()
        if rest:
            self.events.put(("tok", rest))
        self.events.put(("answer", q, llm.strip_think(raw), hits, what))

    # ---------------------------------------------------------------- 스튜디오(마인드맵/인포그래픽/보고서/슬라이드)
    def studio_dialog(self, kind: str):
        if self._busy():
            return
        if self.retriever is None:
            messagebox.showinfo("색인 필요", "먼저 폴더를 열고 색인이 끝날 때까지 기다려 주세요.")
            return
        name = studio.KINDS[kind][0]
        win = tk.Toplevel(self.root)
        win.title(f"{name} 만들기")
        win.transient(self.root)
        body = ttk.Frame(win, padding=20)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=f"{name} 만들기", style="Head.TLabel").pack(anchor="w")
        used = len(self.nb.files()) - len(self.unchecked)
        ttk.Label(body, text=f"'사용'에 체크된 소스 {used}개의 내용을 근거로 만듭니다.", style="Muted.TLabel").pack(anchor="w", pady=(2, 10))
        ttk.Label(body, text="주제 (비우면 선택된 소스 전체를 종합)").pack(anchor="w")
        topic = tk.StringVar(value=self.input.get("1.0", "end").strip())
        ent = ttk.Entry(body, textvariable=topic, width=56)
        ent.pack(fill="x", pady=(2, 8))
        ent.focus_set()
        nvar = tk.IntVar(value=7)
        if kind == "slides":
            row = ttk.Frame(body)
            row.pack(anchor="w", pady=(0, 8))
            ttk.Label(row, text="슬라이드 수(표지 제외)").pack(side="left")
            ttk.Spinbox(row, from_=3, to=15, textvariable=nvar, width=5).pack(side="left", padx=6)
        out = {"mindmap": "HTML(브라우저로 열림)", "infographic": "HTML(브라우저로 열림, 인쇄/PDF 저장 가능)",
               "report": "Word 문서(.docx)", "slides": "PowerPoint(.pptx)"}[kind]
        ttk.Label(body, text=f"결과: {out} · 저장 위치: {studio.output_dir()}", style="Muted.TLabel", wraplength=480).pack(anchor="w")

        def go(_e=None):
            t = topic.get().strip()
            win.destroy()
            self.input.delete("1.0", "end")
            self.generate_artifact(kind, t, n_slides=int(nvar.get() or 7))

        btns = ttk.Frame(body)
        btns.pack(fill="x", pady=(12, 0))
        ttk.Button(btns, text="취소", command=win.destroy).pack(side="right")
        ttk.Button(btns, text="만들기", style="Accent.TButton", command=go).pack(side="right", padx=6)
        win.bind("<Return>", go)
        win.bind("<Escape>", lambda e: win.destroy())
        self.studio_window, self.studio_go = win, go  # 테스트용
        return win

    def generate_artifact(self, kind: str, topic: str, n_slides: int = 7, request_text: str = ""):
        if self._busy():
            return
        name = studio.KINDS[kind][0]
        self._begin_turn(f"[{name} 만들기] " + (request_text or (topic or "선택된 소스 전체")))
        self.status.set(f"{name}에 쓸 자료를 모으는 중…")
        self.answer_thread = self._bg(self._err("artifact", self._artifact_worker), kind, topic, n_slides,
                                      self._allowed(), self.retriever)

    def _artifact_worker(self, kind, topic, n_slides, allowed, retriever):
        name = studio.KINDS[kind][0]
        qvec = self._query_vec(retriever, topic) if topic else None
        budget = answer.context_budget(self.conn.context_tokens)
        for attempt in range(4):
            hits = studio.gather_context(retriever, topic, allowed, budget, qvec)
            if not hits:
                raise llm.LLMError("근거로 쓸 자료가 없습니다. 소스 선택을 확인하세요.")
            chars = sum(len(h.text) for h in hits)
            self.events.put(("status", f"{name} 만드는 중… (자료 {len(hits)}개, 약 {chars:,}자 · {self.conn.chat_model})"))
            try:
                path, data = studio.generate(
                    kind, self.conn, hits, topic, n_slides,
                    on_progress=lambda n: self.events.put(("status", f"{name} 만드는 중… 모델 출력 {n:,}자")),
                    should_stop=self.stop_answer.is_set, root=self.nb.folder)
                break
            except llm.ContextTooLong:
                if attempt == 3:
                    raise
                budget = min(budget, chars) // 2
                self.events.put(("status", f"컨텍스트 초과 → 분량을 줄여 다시 시도({budget:,}자)"))
        self.events.put(("artifact", kind, path, data, hits))

    def _render_artifact(self, kind, path: Path, data, hits):
        name = studio.KINDS[kind][0]
        no = self.msg_no
        self.chat.config(state="normal")
        self.chat.delete(f"ans{no}", "end-1c")
        self.chat.insert("end", f"{name}을(를) 만들었습니다: ", ("a",))
        self.chat.insert("end", f"{data.get('title', name)}\n", ("a", "q"))
        for label, tag, fn in (("파일 열기", f"open{no}", lambda e, p=path: open_path(p)),
                               ("폴더 열기", f"dir{no}", lambda e, p=path: open_path(p.parent))):
            self.chat.insert("end", label, ("srclink", tag))
            self.chat.tag_bind(tag, "<Button-1>", fn)
            self.chat.insert("end", "    ", ("src",))
        self.chat.insert("end", f"\n{path}\n", ("src",))
        used = sorted(studio._collect_used(data))
        if used:
            self.chat.insert("end", "근거  ", ("src",))
            for k in used[:12]:
                tag = f"s{no}_{k}"
                self.chat.insert("end", f"[{k}] {answer.source_label(hits[k - 1])}", ("srclink", tag))
                self.chat.tag_bind(tag, "<Button-1>", lambda e, kk=k, hh=hits: self.show_source(hh, kk))
                self.chat.insert("end", "   ", ("src",))
            if len(used) > 12:
                self.chat.insert("end", f"외 {len(used) - 12}개", ("src",))
            self.chat.insert("end", "\n", ("src",))
        self.chat.config(state="disabled")
        self.chat.see("end")
        self.answer_hits = hits
        self._fill_source_list(hits, used)
        self.last_artifact = path

    def _render_answer(self, q, text, hits):
        text = answer.normalize_citations(text)
        no = self.msg_no
        self.chat.config(state="normal")
        self.chat.delete(f"ans{no}", "end-1c")
        pos = 0
        for m in answer.CITE_RE.finditer(text):
            self.chat.insert("end", text[pos:m.start()], ("a",))
            k = int(m.group(1))
            if 1 <= k <= len(hits):
                tag = f"c{no}_{k}"
                self.chat.insert("end", m.group(0), ("a", "cite", tag))
                self.chat.tag_bind(tag, "<Button-1>", lambda e, n=no, kk=k, hh=hits: self.show_source(hh, kk))
                self.chat.tag_bind(tag, "<Enter>", lambda e: self.chat.config(cursor="hand2"))
                self.chat.tag_bind(tag, "<Leave>", lambda e: self.chat.config(cursor="arrow"))
            else:
                self.chat.insert("end", m.group(0), ("a",))
            pos = m.end()
        self.chat.insert("end", text[pos:] + "\n", ("a",))
        cited = answer.cited_numbers(text, len(hits))
        if cited:
            self.chat.insert("end", "출처  ", ("src",))
            for k in cited:
                tag = f"s{no}_{k}"
                self.chat.insert("end", f"[{k}] {answer.source_label(hits[k - 1])}", ("srclink", tag))
                self.chat.tag_bind(tag, "<Button-1>", lambda e, kk=k, hh=hits: self.show_source(hh, kk))
                self.chat.insert("end", "   ", ("src",))
            self.chat.insert("end", "\n", ("src",))
        self.chat.config(state="disabled")
        self.chat.see("end")
        self.history.append((q, text))
        self.answer_hits = hits
        self._fill_source_list(hits, cited)
        if cited:
            self.show_source(hits, cited[0])

    # ---------------------------------------------------------------- 오른쪽: 출처 보기
    def _build_viewer(self, parent):
        f = theme.card(parent)
        ttk.Label(f, text="출처 보기", style="Card.Head.TLabel").pack(anchor="w")
        self.src_list = tk.Listbox(f, height=8)
        theme.style_text(self.src_list, font=theme.FONTS["small"])
        self.src_list.pack(fill="x", pady=(8, 10))
        self.src_list.bind("<<ListboxSelect>>", self._on_src_select)
        self.src_title = tk.StringVar(value="답변의 [번호]를 누르면 근거 원문이 여기에 표시됩니다.")
        ttk.Label(f, textvariable=self.src_title, style="Card.Head.TLabel", wraplength=300).pack(anchor="w")
        self.viewer = ScrolledText(f, wrap="word", state="disabled")
        theme.style_text(self.viewer, subtle=True, font=theme.FONTS["body"], pad=(12, 10))
        self.viewer.pack(fill="both", expand=True, pady=(6, 10))
        theme.on_change(lambda: self.viewer.tag_configure("loc", foreground=theme.ACCENT,
                                                           font=theme.FONTS["small_b"], spacing1=10))
        b = ttk.Frame(f, style="Plain.TFrame")
        b.pack(fill="x")
        self.view_rel = None
        ttk.Button(b, text="파일 열기", command=lambda: self.view_rel and open_path(self.nb.abspath(self.view_rel))).pack(side="left")
        ttk.Button(b, text="메모", command=lambda: self.view_rel and self.open_memo(self.view_rel)).pack(side="left", padx=6)
        return f

    def _fill_source_list(self, hits, cited):
        self.src_list.delete(0, "end")
        for k, h in enumerate(hits, 1):
            mark = "●" if k in cited else "○"
            self.src_list.insert("end", f"{mark} [{k}] {answer.source_label(h)}")

    def _on_src_select(self, _e):
        sel = self.src_list.curselection()
        if sel and self.answer_hits:
            self.show_source(self.answer_hits, sel[0] + 1)

    def _set_viewer(self, title, parts):
        self.src_title.set(title)
        self.viewer.config(state="normal")
        self.viewer.delete("1.0", "end")
        for loc, text in parts:
            if loc:
                self.viewer.insert("end", loc + "\n", ("loc",))
            self.viewer.insert("end", text.strip() + "\n")
        self.viewer.config(state="disabled")
        self.viewer.see("1.0")

    def show_source(self, hits, k):
        h = hits[k - 1]
        self.view_rel = h.rel
        self._set_viewer(f"[{k}] {answer.source_label(h)}", [(h.loc, h.text)])
        self.src_list.selection_clear(0, "end")
        if k - 1 < self.src_list.size():
            self.src_list.selection_set(k - 1)
        if self.tree.exists("f:" + h.rel):
            self.tree.selection_set("f:" + h.rel)
            self.tree.see("f:" + h.rel)

    def _show_file_in_viewer(self, rel):
        if not rel or not self.nb:
            return
        r = self.nb.file(rel)
        rows = self.nb.file_chunks(rel)
        self.view_rel = rel
        parts = [(row["loc"] or "본문", row["text"]) for row in rows]
        if not parts:
            parts = [("", f"{STATUS_LABEL.get(r['status'], r['status'])}: {r['reason'] or '읽은 내용 없음'}")]
        self._set_viewer(f"{r['name']} — {STATUS_LABEL.get(r['status'], r['status'])}", parts)

    # ---------------------------------------------------------------- 폴더/색인
    def choose_folder(self):
        d = filedialog.askdirectory(title="문서 폴더 선택", initialdir=self.cfg.get("last_folder") or str(Path.home()))
        if d:
            self.open_folder(d)

    def open_folder(self, folder):
        if self.index_thread and self.index_thread.is_alive():
            messagebox.showinfo("색인 중", "현재 색인이 끝난 뒤에 다른 폴더를 열 수 있습니다.")
            return
        if self.nb:
            self.nb.close()
        self.nb = Notebook(folder)
        self.retriever = None
        self.unchecked = set()
        self.clear_chat()
        self.cfg["last_folder"] = str(Path(folder))
        save_config(self.cfg)
        self.folder_label.set(short_path(folder))
        self.refresh_tree()
        self.rescan()

    def rescan(self):
        if not self.nb or (self.index_thread and self.index_thread.is_alive()):
            return
        self.stop_index.clear()
        self.rescan_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.status.set("폴더를 확인하는 중…")

        def work():
            stats = self.nb.scan(self.conn, lambda i, n, m: self.events.put(("progress", i, n, m)), self.stop_index)
            self.events.put(("indexed", stats, Retriever(self.nb.chunks())))

        self.index_thread = self._bg(self._err("index", work))

    # ================================================================ 이벤트 처리
    def _poll(self):
        try:
            while True:
                ev = self.events.get_nowait()
                kind = ev[0]
                if kind == "connected":
                    self._on_connected(ev[1])
                elif kind == "discovered":
                    self._on_discovered(ev[1])
                elif kind == "login_error":
                    self.connect_btn.config(state="normal")
                    self.login_status.set("연결 실패: " + ev[1])
                elif kind == "progress":
                    _, i, n, m = ev
                    self.progress.config(maximum=max(n, 1), value=i)
                    self.status.set(f"[{i}/{n}] {m}")
                elif kind == "indexed":
                    self._on_indexed(ev[1], ev[2])
                elif kind == "retriever":
                    self.retriever = ev[1]
                elif kind == "index_error":
                    self.rescan_btn.config(state="normal")
                    self.stop_btn.config(state="disabled")
                    self.status.set("색인 오류: " + ev[1])
                    messagebox.showerror("색인 오류", ev[1])
                elif kind == "status":
                    self.status.set(ev[1])
                elif kind == "tok":
                    t = ev[1]
                    if llm.RESET in t:  # 지금까지 나온 건 생각 과정 → 지운다
                        self.chat.config(state="normal")
                        self.chat.delete(f"ans{self.msg_no}", "end-1c")
                        self.chat.config(state="disabled")
                        t = t.rsplit(llm.RESET, 1)[1]
                    if t:
                        self._chat_insert(t, "a")
                elif kind == "ctx":
                    _, model, n, skind = ev
                    if model == self.chat_var.get().strip():
                        self.server_is_ollama = skind == "ollama"
                        if self.server_is_ollama:
                            # Ollama는 num_ctx만큼 메모리를 잡으므로 '자동'은 최대 32768로 제한
                            self.detected_ctx = min(n or OLLAMA_AUTO_CAP, OLLAMA_AUTO_CAP)
                            self.ctx_info.set(f"Ollama 서버 · 모델 최대 {n:,} 토큰 → '자동'이면 {self.detected_ctx:,} "
                                              "(GPU 메모리가 넉넉하면 더 크게 입력)" if n else
                                              f"Ollama 서버 → '자동'이면 {OLLAMA_AUTO_CAP:,}")
                        else:
                            self.detected_ctx = n
                            self.ctx_info.set(f"서버에서 확인: {n:,} 토큰 ('자동'이면 이 값 사용)" if n else
                                              "서버에서 확인하지 못함 → '자동'이면 32768. 실제 값을 알면 직접 입력하세요")
                elif kind == "artifact":
                    self._render_artifact(ev[1], ev[2], ev[3], ev[4])
                    self._end_turn()
                    self.status.set(f"{studio.KINDS[ev[1]][0]} 저장: {ev[2]}")
                elif kind == "artifact_error":
                    self._end_turn()
                    self._chat_insert("\n⚠ 만들기 실패: " + ev[1] + "\n", "hint")
                    self.status.set("오류: " + ev[1])
                elif kind == "answer":
                    self._render_answer(ev[1], ev[2], ev[3])
                    self._end_turn()
                    self.status.set(f"답변 완료 — 참고: {ev[4]}" + (" (중지됨)" if self.stop_answer.is_set() else ""))
                elif kind == "answer_error":
                    self._end_turn()
                    self._chat_insert("\n⚠ 오류: " + ev[1] + "\n", "hint")
                    self.status.set("오류: " + ev[1])
        except queue.Empty:
            pass
        self._after_id = self.root.after(40, self._poll)

    def _on_discovered(self, found):
        if not found:
            self.login_status.set("응답하는 LLM 서버를 찾지 못했습니다. 서버 주소(IP:포트)를 관리자에게 확인하세요. "
                                  "흔한 포트: Ollama 11434, LM Studio 1234, vLLM 8000, llama.cpp 8080")
            return
        url, name, models = next(((u, n, m) for u, n, m in found if m), found[0])
        self.url_var.set(url)
        lines = ", ".join(f"{n}({u.split('//')[1].split('/')[0]})" for u, n, _ in found)
        self.login_status.set(f"찾은 서버: {lines} → {name} 주소를 입력했습니다. [연결]을 누르세요.")

    def _on_indexed(self, stats, retriever):
        self.retriever = retriever
        self.rescan_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.progress.config(value=0)
        self.refresh_tree()
        msg = (f"색인 완료 — 파일 {stats['total']}개 (새로 읽음 {stats['updated']}, 삭제 {stats['removed']}), "
               f"DRM {stats['drm']}개 · 검색: {'의미+키워드' if retriever.has_vectors else '키워드'}")
        if stats["errors"]:
            msg += " · " + " / ".join(stats["errors"])
        self.status.set(msg)

    def on_close(self):
        try:
            self.root.after_cancel(self._after_id)
        except (tk.TclError, AttributeError):
            pass
        self.stop_index.set()
        self.stop_answer.set()
        save_config(self.cfg)
        self.root.destroy()


def main():
    if "--self-test" in sys.argv:
        import selftest
        out = sys.argv[sys.argv.index("--self-test") + 1] if len(sys.argv) > sys.argv.index("--self-test") + 1 \
            else str(app_home() / "selftest.txt")
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        ok = selftest.run(out)
        if "--no-gui" in sys.argv:
            sys.exit(0 if ok else 1)
    root = tk.Tk()
    App(root)
    if "--smoke-test" in sys.argv or "--self-test" in sys.argv:
        root.after(1500, root.destroy)
    root.mainloop()


if __name__ == "__main__":
    main()
