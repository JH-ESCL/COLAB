"""대충 적은 메모 → 깔끔한 이메일 (로컬 LLM 사용) GUI.

실행: python app.py
"""
from __future__ import annotations

import json
import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

sys.path.insert(0, str(Path(__file__).resolve().parent))
from llm_client import LLMError, chat, list_models  # noqa: E402
from prompt import LANGUAGES, TONES, build_messages, split_subject  # noqa: E402
import theme  # noqa: E402

CONFIG_PATH = Path(os.environ.get("EMAIL_WRITER_CONFIG", Path.home() / ".email_writer.json"))

DEFAULTS = {
    "base_url": "http://llm.add.ai",
    "api_key": "",
    "model": "",
    "save_key": False,
    "tone": "격식 (비즈니스)",
    "language": "한국어",
    "sender": "",
    "temperature": 0.4,
}


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg: dict) -> None:
    data = dict(cfg)
    if not data.get("save_key"):
        data["api_key"] = ""
    try:
        CONFIG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(CONFIG_PATH, 0o600)
        except OSError:
            pass
    except OSError:
        pass


AUTHOR = "SJH"  # 제작자

# 사내 서버 기준 기본 모델(앞에 있을수록 우선): 빠른 Qwen36 → 문장력 좋은 Gemma.
# 임베딩·OCR·이미지 생성 모델은 이메일 작성에 쓰지 않는다.
CHAT_PREF = ("qwen36", "qwen3", "qwen", "gemma4", "gemma", "llama", "mistral")
NOT_CHAT = ("bge", "e5", "embed", "gte", "nomic", "ocr", "z-image", "zimage", "image-server", "diffusion",
            "whisper", "rerank")


def default_model(models: list[str]) -> str:
    def norm(x: str) -> str:
        return "".join(c for c in x.lower() if c.isalnum())
    cands = [m for m in models if not any(x in m.lower() for x in NOT_CHAT)] or models
    for k in CHAT_PREF:
        for m in cands:
            if k in norm(m):
                return m
    return cands[0]


class EmailWriterApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg = load_config()
        self.events: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None
        self.stop_flag = threading.Event()
        self.raw_output = ""

        root.title(f"메일 다듬기 — Local LLM Email Writer  ·  제작: {AUTHOR}")
        root.geometry("1100x760")
        root.minsize(820, 600)
        self._setup_style()
        self._build()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(50, self._poll)

    # ---------- UI ----------
    def _setup_style(self):
        mode = self.cfg.get("theme") or ("dark" if theme.system_prefers_dark() else "light")
        self.fonts = theme.apply(self.root, mode)

    def toggle_theme(self):
        theme.set_mode(self.root, "light" if theme.MODE == "dark" else "dark")
        self.cfg["theme"] = theme.MODE
        save_config(self._collect_cfg())
        self.theme_btn.configure(text=self._theme_label())

    @staticmethod
    def _theme_label() -> str:
        return "☀ 라이트 모드" if theme.MODE == "dark" else "🌙 다크 모드"

    def _build(self):
        F = theme.FONTS
        pad = {"padx": 6, "pady": 5}

        # --- 상단 바 ---
        bar = ttk.Frame(self.root, style="Bar.TFrame", padding=(18, 12))
        bar.pack(fill="x")
        ttk.Label(bar, text="✉  메일 다듬기", style="Brand.TLabel").pack(side="left")
        ttk.Label(bar, text="대충 적은 메모를 깔끔한 이메일로 — 로컬 LLM", style="Card.Muted.TLabel").pack(
            side="left", padx=12)
        ttk.Label(bar, text=f"제작: {AUTHOR}", style="Card.Muted.TLabel").pack(side="right")
        self.theme_btn = ttk.Button(bar, text=self._theme_label(), style="Ghost.TButton", command=self.toggle_theme)
        self.theme_btn.pack(side="right", padx=(0, 12))
        ttk.Separator(self.root).pack(fill="x")

        outer = ttk.Frame(self.root, padding=(14, 12, 14, 10))
        outer.pack(fill="both", expand=True)

        # --- 연결 설정 ---
        conn = theme.card(outer, padding=(16, 12))
        conn.pack(fill="x")
        conn.columnconfigure(1, weight=3)
        conn.columnconfigure(3, weight=2)
        ttk.Label(conn, text="LLM 연결", style="Card.Head.TLabel").grid(row=0, column=0, columnspan=5, sticky="w",
                                                                     pady=(0, 4))

        ttk.Label(conn, text="서버 주소", style="Card.Field.TLabel").grid(row=1, column=0, sticky="w", **pad)
        self.url_var = tk.StringVar(value=self.cfg["base_url"])
        ttk.Entry(conn, textvariable=self.url_var).grid(row=1, column=1, sticky="ew", **pad)

        ttk.Label(conn, text="API Key", style="Card.Field.TLabel").grid(row=1, column=2, sticky="w", **pad)
        self.key_var = tk.StringVar(value=self.cfg["api_key"])
        self.key_entry = ttk.Entry(conn, textvariable=self.key_var, show="•")
        self.key_entry.grid(row=1, column=3, sticky="ew", **pad)
        self.show_key = tk.BooleanVar(value=False)
        ttk.Checkbutton(conn, text="보기", variable=self.show_key, style="Card.TCheckbutton",
                        command=lambda: self.key_entry.config(show="" if self.show_key.get() else "•")
                        ).grid(row=1, column=4, sticky="w", padx=(6, 0))

        ttk.Label(conn, text="모델", style="Card.Field.TLabel").grid(row=2, column=0, sticky="w", **pad)
        self.model_var = tk.StringVar(value=self.cfg["model"])
        self.model_box = ttk.Combobox(conn, textvariable=self.model_var)
        self.model_box.grid(row=2, column=1, sticky="ew", **pad)

        btns = ttk.Frame(conn, style="Plain.TFrame")
        btns.grid(row=2, column=2, columnspan=3, sticky="w", **pad)
        ttk.Button(btns, text="모델 목록 불러오기", style="Soft.TButton", command=self.fetch_models).pack(side="left")
        self.save_key_var = tk.BooleanVar(value=bool(self.cfg.get("save_key")))
        ttk.Checkbutton(btns, text="API Key 저장", variable=self.save_key_var, style="Card.TCheckbutton").pack(
            side="left", padx=12)

        # --- 옵션 ---
        opts = ttk.Frame(outer, padding=(2, 12, 0, 2))
        opts.pack(fill="x")
        self.tone_var = tk.StringVar(value=self.cfg["tone"])
        self.lang_var = tk.StringVar(value=self.cfg["language"])
        self.recipient_var = tk.StringVar()
        self.sender_var = tk.StringVar(value=self.cfg["sender"])
        for label, widget in (
            ("어조", ttk.Combobox(opts, textvariable=self.tone_var, values=list(TONES), state="readonly", width=16)),
            ("언어", ttk.Combobox(opts, textvariable=self.lang_var, values=list(LANGUAGES), state="readonly", width=9)),
            ("받는 사람", ttk.Entry(opts, textvariable=self.recipient_var, width=18)),
            ("보내는 사람", ttk.Entry(opts, textvariable=self.sender_var, width=18)),
        ):
            ttk.Label(opts, text=label, style="Field.TLabel").pack(side="left")
            widget.pack(side="left", padx=(6, 18))
            widget.lift()

        # --- 하단 상태줄 (먼저 배치해서 창이 작아도 보이게) ---
        self.status_var = tk.StringVar(value="준비됨 — 서버 주소/키/모델을 입력하고 메모를 적어주세요.")
        bottom = ttk.Frame(outer)
        bottom.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Label(bottom, textvariable=self.status_var, style="Status.TLabel").pack(side="left")

        # --- 입력/출력 ---
        panes = ttk.PanedWindow(outer, orient="horizontal")
        panes.pack(fill="both", expand=True, pady=(10, 0))

        left = theme.card(panes, padding=16)
        ttk.Label(left, text="대충 적은 내용", style="Card.Head.TLabel").pack(anchor="w")
        ttk.Label(left, text="생각나는 대로 적으세요. 순서·맞춤법은 신경 쓰지 않아도 됩니다.",
                  style="Card.Muted.TLabel").pack(anchor="w", pady=(2, 0))
        self.input_text = ScrolledText(left, height=8, wrap="word", undo=True)
        theme.style_text(self.input_text, pad=(14, 12))
        self.input_text.pack(fill="both", expand=True, pady=(10, 10))
        ttk.Label(left, text="추가 요청 (선택, 예: 3문단 이내, 일정 재확인 강조)", style="Card.Muted.TLabel").pack(anchor="w")
        self.extra_var = tk.StringVar()
        ttk.Entry(left, textvariable=self.extra_var).pack(fill="x", pady=(4, 12))
        lbtns = ttk.Frame(left, style="Plain.TFrame")
        lbtns.pack(fill="x")
        self.gen_btn = ttk.Button(lbtns, text="✉  이메일 생성  (Ctrl+Enter)", style="Accent.TButton",
                                  command=self.generate)
        self.gen_btn.pack(side="left")
        self.stop_btn = ttk.Button(lbtns, text="중지", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=8)
        ttk.Button(lbtns, text="입력 지우기", style="Ghost.TButton",
                   command=lambda: self.input_text.delete("1.0", "end")).pack(side="right")
        panes.add(left, weight=1)

        right = theme.card(panes, padding=16)
        ttk.Label(right, text="완성된 이메일", style="Card.Head.TLabel").pack(anchor="w")
        ttk.Label(right, text="결과를 바로 고쳐 쓸 수 있습니다.", style="Card.Muted.TLabel").pack(anchor="w", pady=(2, 0))
        subj = ttk.Frame(right, style="Plain.TFrame")
        subj.pack(fill="x", pady=(10, 8))
        ttk.Label(subj, text="제목", style="Card.Field.TLabel").pack(side="left")
        self.subject_var = tk.StringVar()
        ttk.Entry(subj, textvariable=self.subject_var, font=F["text_b"]).pack(
            side="left", fill="x", expand=True, padx=(10, 0))
        self.output_text = ScrolledText(right, height=8, wrap="word", undo=True)
        theme.style_text(self.output_text, subtle=True, pad=(16, 14))
        self.output_text.pack(fill="both", expand=True)
        rbtns = ttk.Frame(right, style="Plain.TFrame")
        rbtns.pack(fill="x", pady=(12, 0))
        ttk.Button(rbtns, text="전체 복사", style="Soft.TButton", command=self.copy_all).pack(side="left")
        ttk.Button(rbtns, text="본문만 복사", command=self.copy_body).pack(side="left", padx=8)
        ttk.Button(rbtns, text="다시 생성", command=self.generate).pack(side="right")
        panes.add(right, weight=1)

        self.root.bind_all("<Control-Return>", lambda e: (self.generate(), "break")[1])

    # ---------- helpers ----------
    def _conn(self):
        return self.url_var.get(), self.key_var.get(), self.model_var.get()

    def _set_busy(self, busy: bool):
        self.gen_btn.config(state="disabled" if busy else "normal")
        self.stop_btn.config(state="normal" if busy else "disabled")

    def _collect_cfg(self) -> dict:
        return {
            "base_url": self.url_var.get().strip(),
            "api_key": self.key_var.get().strip(),
            "model": self.model_var.get().strip(),
            "save_key": self.save_key_var.get(),
            "tone": self.tone_var.get(),
            "language": self.lang_var.get(),
            "sender": self.sender_var.get().strip(),
            "temperature": self.cfg.get("temperature", 0.4),
            "theme": theme.MODE,
        }

    def _run_bg(self, fn):
        self.worker = threading.Thread(target=fn, daemon=True)
        self.worker.start()

    # ---------- actions ----------
    def fetch_models(self):
        url, key, _ = self._conn()
        self.status_var.set("모델 목록을 불러오는 중…")

        def work():
            try:
                self.events.put(("models", list_models(url, key)))
            except LLMError as e:
                self.events.put(("error", str(e)))
            except Exception as e:  # noqa: BLE001
                self.events.put(("error", f"알 수 없는 오류: {e}"))

        self._run_bg(work)

    def generate(self):
        if self.worker and self.worker.is_alive():
            return
        draft = self.input_text.get("1.0", "end").strip()
        if not draft:
            messagebox.showwarning("입력 필요", "이메일로 만들 내용을 입력하세요.")
            return
        url, key, model = self._conn()
        if not model.strip():
            messagebox.showwarning("모델 필요", "모델 이름을 입력하거나 '모델 목록 불러오기'를 누르세요.")
            return
        save_config(self._collect_cfg())
        messages = build_messages(draft, self.tone_var.get(), self.lang_var.get(),
                                  self.recipient_var.get(), self.sender_var.get(), self.extra_var.get())
        self.subject_var.set("")
        self.output_text.delete("1.0", "end")
        self.raw_output = ""
        self.stop_flag.clear()
        self._set_busy(True)
        self.status_var.set(f"'{model}' 모델로 작성 중…")
        temp = float(self.cfg.get("temperature", 0.4))

        def work():
            try:
                text = chat(url, key, model, messages, temperature=temp,
                            on_token=lambda t: self.events.put(("token", t)),
                            should_stop=self.stop_flag.is_set)
                self.events.put(("done", text))
            except LLMError as e:
                self.events.put(("error", str(e)))
            except Exception as e:  # noqa: BLE001
                self.events.put(("error", f"알 수 없는 오류: {e}"))

        self._run_bg(work)

    def stop(self):
        self.stop_flag.set()
        self.status_var.set("중지 요청됨…")

    def _poll(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "token":
                    self.raw_output += payload
                    self.output_text.insert("end", payload)
                    self.output_text.see("end")
                elif kind == "done":
                    subject, body = split_subject(payload or self.raw_output)
                    self.subject_var.set(subject)
                    self.output_text.delete("1.0", "end")
                    self.output_text.insert("1.0", body)
                    self._set_busy(False)
                    self.status_var.set("완료 — 결과를 수정한 뒤 복사해 사용하세요."
                                        if not self.stop_flag.is_set() else "중지됨")
                elif kind == "models":
                    self.model_box.config(values=payload)
                    if payload and self.model_var.get() not in payload:
                        self.model_var.set(default_model(payload))
                    self.status_var.set(f"모델 {len(payload)}개를 불러왔습니다.")
                elif kind == "error":
                    self._set_busy(False)
                    self.status_var.set("오류: " + payload)
                    messagebox.showerror("오류", payload)
        except queue.Empty:
            pass
        self.root.after(50, self._poll)

    def _copy(self, text: str, what: str):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.status_var.set(f"{what}을(를) 클립보드에 복사했습니다.")

    def copy_all(self):
        subject = self.subject_var.get().strip()
        body = self.output_text.get("1.0", "end").strip()
        self._copy((f"제목: {subject}\n\n" if subject else "") + body, "제목+본문")

    def copy_body(self):
        self._copy(self.output_text.get("1.0", "end").strip(), "본문")

    def on_close(self):
        save_config(self._collect_cfg())
        self.root.destroy()


def main():
    root = tk.Tk()
    EmailWriterApp(root)
    if "--smoke-test" in sys.argv:  # 빌드 검증용: 창을 띄운 뒤 자동 종료
        root.after(1500, root.destroy)
    root.mainloop()


if __name__ == "__main__":
    main()
