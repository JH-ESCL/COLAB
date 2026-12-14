"""WebM → MP4 변환기 (Windows용 독립 프로그램).

실행: python app.py [파일 ...]
- 파일을 창(또는 exe 아이콘) 위로 끌어다 놓거나 [파일 추가]로 고른다.
- 변환은 함께 들어 있는 ffmpeg 로 한다(인터넷·설치 필요 없음).
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402
import theme  # noqa: E402

AUTHOR = "SJH"
CONFIG_PATH = Path(os.environ.get("WEBM_CONVERTER_CONFIG", Path.home() / ".webm_converter.json"))
DEFAULTS = {"quality": core.DEFAULT_QUALITY, "out_mode": "same", "out_dir": "", "open_after": True, "theme": ""}

try:  # 창 위로 파일 끌어다 놓기 (없으면 그 기능만 빠짐)
    from tkinterdnd2 import DND_FILES, TkinterDnD
except Exception:  # noqa: BLE001
    TkinterDnD = None
    DND_FILES = None


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg: dict):
    try:
        CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def open_folder(path: Path, select: Path | None = None):
    try:
        if sys.platform == "win32":
            if select is not None and select.exists():
                subprocess.Popen(["explorer", "/select,", str(select)])
            else:
                os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except OSError:
        pass


class Item:
    def __init__(self, path: Path):
        self.path = path
        self.status = "대기"  # 대기 / 변환 중 / 완료 / 실패 / 취소
        self.progress = 0.0
        self.output: Path | None = None
        self.error = ""
        self.iid = ""


class ConverterApp:
    def __init__(self, root: tk.Tk, files: list[str] | None = None):
        self.root = root
        self.cfg = load_config()
        self.items: list[Item] = []
        self.events: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None
        self.job: core.Job | None = None
        self.stop_all = threading.Event()
        self.on_batch_done = None  # 스모크 테스트용 콜백
        try:
            self.ffmpeg = core.find_ffmpeg()
        except core.ConvertError:
            self.ffmpeg = ""

        root.title(f"{core.APP_NAME}  v{core.APP_VERSION}")
        root.geometry("860x600")
        root.minsize(680, 460)
        mode = self.cfg.get("theme") or ("dark" if theme.system_prefers_dark() else "light")
        theme.apply(root, mode)
        theme.on_change(self._extra_styles)
        self._build()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(100, self._poll)
        if not self.ffmpeg:
            self.status_var.set("ffmpeg 를 찾지 못했어요. 프로그램을 다시 내려받아 주세요.")
        if files:
            self.add_files(files)

    # ------------------------------------------------------------ 화면
    def _extra_styles(self):
        s = ttk.Style(self.root)
        s.configure("Card.TRadiobutton", background=theme.SURFACE, foreground=theme.TEXT,
                    indicatorbackground=theme.SURFACE, indicatorforeground=theme.ACCENT, focusthickness=0,
                    upperbordercolor=theme.BORDER_STRONG, lowerbordercolor=theme.BORDER_STRONG)
        s.map("Card.TRadiobutton", background=[("active", theme.SURFACE)],
              indicatorbackground=[("selected", theme.ACCENT_SOFT), ("active", theme.HOVER)])
        s.configure("Hint.TLabel", background=theme.SURFACE, foreground=theme.FAINT, font=theme.FONTS["small"])
        if hasattr(self, "tree"):
            self.tree.tag_configure("done", foreground=theme.ACCENT)
            self.tree.tag_configure("fail", foreground=theme.DANGER)
            self.tree.tag_configure("muted", foreground=theme.MUTED)

    def _theme_label(self) -> str:
        return "☀ 라이트 모드" if theme.MODE == "dark" else "🌙 다크 모드"

    def toggle_theme(self):
        theme.set_mode(self.root, "light" if theme.MODE == "dark" else "dark")
        self.cfg["theme"] = theme.MODE
        self.theme_btn.configure(text=self._theme_label())

    def _build(self):
        pad = {"padx": 6, "pady": 5}

        bar = ttk.Frame(self.root, style="Bar.TFrame", padding=(18, 12))
        bar.pack(fill="x")
        ttk.Label(bar, text="🎬  WebM → MP4 변환기", style="Brand.TLabel").pack(side="left")
        ttk.Label(bar, text=f"v{core.APP_VERSION}", style="Badge.TLabel").pack(side="left", padx=(10, 0))
        ttk.Label(bar, text=f"제작: {AUTHOR}", style="Card.Muted.TLabel").pack(side="right")
        self.theme_btn = ttk.Button(bar, text=self._theme_label(), style="Ghost.TButton", command=self.toggle_theme)
        self.theme_btn.pack(side="right", padx=(0, 12))
        ttk.Separator(self.root).pack(fill="x")

        outer = ttk.Frame(self.root, padding=(14, 12, 14, 10))
        outer.pack(fill="both", expand=True)

        # --- 하단: 진행 상황 + 실행 버튼 (먼저 배치해 창이 작아도 보이게) ---
        bottom = ttk.Frame(outer)
        bottom.pack(side="bottom", fill="x", pady=(10, 0))
        self.total_bar = ttk.Progressbar(bottom, mode="determinate", maximum=1000)
        self.total_bar.pack(fill="x", pady=(0, 8))
        row = ttk.Frame(bottom)
        row.pack(fill="x")
        self.status_var = tk.StringVar(value="WebM 파일을 추가한 뒤 [변환 시작]을 누르세요.")
        ttk.Label(row, textvariable=self.status_var, style="Status.TLabel").pack(side="left")
        self.start_btn = ttk.Button(row, text="▶  변환 시작", style="Accent.TButton", command=self.start)
        self.start_btn.pack(side="right")
        self.cancel_btn = ttk.Button(row, text="취소", command=self.cancel, state="disabled")
        self.cancel_btn.pack(side="right", padx=(0, 8))
        ttk.Button(row, text="📂 저장 폴더 열기", command=self.open_output_folder).pack(side="right", padx=(0, 8))

        # --- 설정 카드 ---
        opts = theme.card(outer, padding=(16, 12))
        opts.pack(side="bottom", fill="x", pady=(10, 0))
        opts.columnconfigure(2, weight=1)
        ttk.Label(opts, text="화질", style="Card.Field.TLabel").grid(row=0, column=0, sticky="w", **pad)
        self.quality_var = tk.StringVar(value=self.cfg["quality"] if self.cfg["quality"] in core.QUALITIES
                                        else core.DEFAULT_QUALITY)
        ttk.Combobox(opts, textvariable=self.quality_var, values=list(core.QUALITIES), state="readonly",
                     width=16).grid(row=0, column=1, sticky="w", **pad)
        ttk.Label(opts, text="이미 MP4용 형식(H.264)인 영상은 화질 손실 없이 그대로 옮겨요.",
                  style="Hint.TLabel").grid(row=0, column=2, columnspan=3, sticky="w", **pad)

        ttk.Label(opts, text="저장 위치", style="Card.Field.TLabel").grid(row=1, column=0, sticky="w", **pad)
        self.out_mode = tk.StringVar(value=self.cfg["out_mode"])
        ttk.Radiobutton(opts, text="원본과 같은 폴더", value="same", variable=self.out_mode,
                        style="Card.TRadiobutton", command=self._sync_out).grid(row=1, column=1, sticky="w", **pad)
        dirrow = ttk.Frame(opts, style="Plain.TFrame")
        dirrow.grid(row=1, column=2, columnspan=3, sticky="ew", **pad)
        ttk.Radiobutton(dirrow, text="다른 폴더:", value="dir", variable=self.out_mode,
                        style="Card.TRadiobutton", command=self._sync_out).pack(side="left")
        self.out_dir = tk.StringVar(value=self.cfg["out_dir"])
        self.out_entry = ttk.Entry(dirrow, textvariable=self.out_dir)
        self.out_entry.pack(side="left", fill="x", expand=True, padx=(6, 6))
        self.out_btn = ttk.Button(dirrow, text="찾아보기…", command=self.pick_out_dir)
        self.out_btn.pack(side="left")
        self.open_after = tk.BooleanVar(value=bool(self.cfg["open_after"]))
        ttk.Checkbutton(opts, text="끝나면 저장 폴더 열기", variable=self.open_after,
                        style="Card.TCheckbutton").grid(row=2, column=1, columnspan=2, sticky="w", **pad)
        self._sync_out()

        # --- 파일 목록 카드 ---
        lst = theme.card(outer, padding=(16, 12))
        lst.pack(fill="both", expand=True)
        head = ttk.Frame(lst, style="Plain.TFrame")
        head.pack(fill="x", pady=(0, 8))
        ttk.Label(head, text="변환할 파일", style="Card.Head.TLabel").pack(side="left")
        ttk.Button(head, text="목록 비우기", style="Ghost.TButton", command=self.clear).pack(side="right")
        ttk.Button(head, text="선택 삭제", style="Ghost.TButton", command=self.remove_selected).pack(
            side="right", padx=(0, 4))
        self.add_btn = ttk.Button(head, text="＋ 파일 추가", style="Soft.TButton", command=self.pick_files)
        self.add_btn.pack(side="right", padx=(0, 8))

        body = ttk.Frame(lst, style="Plain.TFrame")
        body.pack(fill="both", expand=True)
        cols = ("name", "size", "status", "out")
        self.tree = ttk.Treeview(body, columns=cols, show="headings", selectmode="extended")
        for c, text, w, anchor, stretch in (
            ("name", "파일", 300, "w", True), ("size", "크기", 80, "e", False),
            ("status", "상태", 130, "center", False), ("out", "저장된 파일", 200, "w", True),
        ):
            self.tree.heading(c, text=text, anchor=anchor)
            self.tree.column(c, width=w, anchor=anchor, stretch=stretch)
        sb = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<Delete>", lambda e: self.remove_selected())
        self.tree.bind("<Double-1>", self._on_double)
        self._extra_styles()

        hint = "파일을 이 창으로 끌어다 놓아도 돼요 · 완료된 줄을 두 번 누르면 파일 위치가 열려요"
        if not self._enable_drop():
            hint = "[＋ 파일 추가]로 WebM 파일을 고르세요 · 완료된 줄을 두 번 누르면 파일 위치가 열려요"
        ttk.Label(lst, text=hint, style="Hint.TLabel").pack(anchor="w", pady=(8, 0))

    def _enable_drop(self) -> bool:
        if DND_FILES is None or not hasattr(self.root, "drop_target_register"):
            return False
        try:
            for w in (self.root, self.tree):
                w.drop_target_register(DND_FILES)
                w.dnd_bind("<<Drop>>", self._on_drop)
            return True
        except Exception:  # noqa: BLE001
            return False

    def _on_drop(self, event):
        self.add_files(self.root.tk.splitlist(event.data))
        return event.action

    def _sync_out(self):
        st = "normal" if self.out_mode.get() == "dir" else "disabled"
        self.out_entry.configure(state=st)
        self.out_btn.configure(state=st)

    # ------------------------------------------------------------ 목록
    def pick_files(self):
        files = filedialog.askopenfilenames(
            title="변환할 파일 고르기",
            filetypes=[("WebM 동영상", "*.webm"), ("동영상", " ".join("*" + e for e in core.VIDEO_EXTS)),
                       ("모든 파일", "*.*")])
        if files:
            self.add_files(files)

    def pick_out_dir(self):
        d = filedialog.askdirectory(title="저장할 폴더 고르기", initialdir=self.out_dir.get() or None)
        if d:
            self.out_dir.set(d)
            self.out_mode.set("dir")
            self._sync_out()

    def add_files(self, files):
        added, skipped = 0, 0
        known = {it.path.resolve() for it in self.items}
        for f in files:
            p = Path(f)
            if p.is_dir():
                cands = sorted(x for x in p.iterdir() if x.suffix.lower() == ".webm")
            else:
                cands = [p]
            for c in cands:
                if not c.is_file() or c.suffix.lower() not in core.VIDEO_EXTS:
                    skipped += 1
                    continue
                if c.resolve() in known:
                    continue
                known.add(c.resolve())
                it = Item(c)
                try:
                    size = core.format_size(c.stat().st_size)
                except OSError:
                    size = "-"
                it.iid = self.tree.insert("", "end", values=(c.name, size, "대기", ""), tags=("muted",))
                self.items.append(it)
                added += 1
        msg = f"{added}개 파일을 추가했어요." if added else "추가된 파일이 없어요."
        if skipped:
            msg += f" (동영상이 아닌 {skipped}개는 뺐어요)"
        self.status_var.set(msg)

    def remove_selected(self):
        busy = self.busy
        for iid in self.tree.selection():
            it = self._item(iid)
            if it and (not busy or it.status != "변환 중"):
                self.items.remove(it)
                self.tree.delete(iid)

    def clear(self):
        if self.busy:
            self.status_var.set("변환 중에는 목록을 비울 수 없어요. 먼저 취소하세요.")
            return
        self.items.clear()
        self.tree.delete(*self.tree.get_children())
        self.total_bar["value"] = 0

    def _item(self, iid) -> Item | None:
        return next((it for it in self.items if it.iid == iid), None)

    def _on_double(self, event):
        it = self._item(self.tree.identify_row(event.y))
        if it and it.output:
            open_folder(it.output.parent, it.output)
        elif it and it.error:
            messagebox.showerror("변환 실패", f"{it.path.name}\n\n{it.error}", parent=self.root)

    def _render(self, it: Item):
        if not self.tree.exists(it.iid):
            return
        status = it.status
        if it.status == "변환 중":
            status = f"변환 중 {it.progress * 100:4.0f}%"
        tag = {"완료": "done", "실패": "fail", "대기": "muted", "취소": "muted"}.get(it.status, "")
        vals = list(self.tree.item(it.iid, "values"))
        vals[2] = status
        vals[3] = it.output.name if it.output else (it.error[:60] if it.error else "")
        self.tree.item(it.iid, values=vals, tags=(tag,) if tag else ())

    # ------------------------------------------------------------ 변환
    @property
    def busy(self) -> bool:
        return self.worker is not None and self.worker.is_alive()

    def _out_dir(self) -> Path | None:
        if self.out_mode.get() != "dir":
            return None
        d = self.out_dir.get().strip()
        return Path(d) if d else None

    def start(self):
        if self.busy:
            return
        if not self.ffmpeg:
            messagebox.showerror("ffmpeg 없음", "변환 도구(ffmpeg)를 찾지 못했어요.", parent=self.root)
            return
        if self.out_mode.get() == "dir" and not self.out_dir.get().strip():
            messagebox.showwarning("저장 위치", "저장할 폴더를 골라 주세요.", parent=self.root)
            return
        todo = [it for it in self.items if it.status in ("대기", "실패", "취소")]
        if not todo:
            self.status_var.set("변환할 파일이 없어요. [＋ 파일 추가]로 파일을 고르세요.")
            return
        for it in todo:
            it.status, it.progress, it.error, it.output = "대기", 0.0, "", None
            self._render(it)
        self.stop_all.clear()
        self.batch = todo
        self.start_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal")
        self.total_bar["value"] = 0
        quality, out_dir = self.quality_var.get(), self._out_dir()
        self.worker = threading.Thread(target=self._work, args=(todo, quality, out_dir), daemon=True)
        self.worker.start()

    def _work(self, todo: list[Item], quality: str, out_dir: Path | None):
        for it in todo:
            if self.stop_all.is_set():
                self.events.put(("state", it, "취소", ""))
                continue
            if it not in self.items:  # 도중에 목록에서 지운 파일
                continue
            try:
                dst = core.output_path(it.path, out_dir)
                self.job = core.Job(self.ffmpeg, it.path, dst, quality)
                self.events.put(("state", it, "변환 중", ""))
                out = self.job.run(lambda f, it=it: self.events.put(("progress", it, f)))
                it.output = out
                self.events.put(("state", it, "완료", ""))
            except core.Cancelled:
                self.events.put(("state", it, "취소", ""))
            except Exception as e:  # noqa: BLE001
                self.events.put(("state", it, "실패", str(e) or type(e).__name__))
            finally:
                self.job = None
        self.events.put(("done",))

    def cancel(self):
        self.stop_all.set()
        job = self.job
        if job:
            job.cancel()
        self.status_var.set("취소하는 중…")

    def _poll(self):
        try:
            while True:
                ev = self.events.get_nowait()
                if ev[0] == "progress":
                    _, it, f = ev
                    it.progress = f
                    self._render(it)
                elif ev[0] == "state":
                    _, it, st, err = ev
                    it.status, it.error = st, err
                    if st == "완료":
                        it.progress = 1.0
                    self._render(it)
                    if st == "변환 중":
                        n = self.batch.index(it) + 1 if it in self.batch else 0
                        self.status_var.set(f"변환 중 ({n}/{len(self.batch)}) — {it.path.name}")
                elif ev[0] == "done":
                    self._finish()
                self._update_total()
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def _update_total(self):
        batch = getattr(self, "batch", None)
        if not batch:
            return
        done = sum(1.0 if it.status in ("완료", "실패", "취소") else it.progress for it in batch)
        self.total_bar["value"] = 1000 * done / len(batch)

    def _finish(self):
        self.start_btn.configure(state="normal")
        self.cancel_btn.configure(state="disabled")
        ok = [it for it in self.batch if it.status == "완료"]
        fail = [it for it in self.batch if it.status == "실패"]
        cancelled = [it for it in self.batch if it.status == "취소"]
        parts = [f"완료 {len(ok)}개"]
        if fail:
            parts.append(f"실패 {len(fail)}개 (줄을 두 번 누르면 이유가 보여요)")
        if cancelled:
            parts.append(f"취소 {len(cancelled)}개")
        self.status_var.set(" · ".join(parts))
        if ok and self.open_after.get() and not self.stop_all.is_set() and self.on_batch_done is None:
            open_folder(ok[-1].output.parent, ok[-1].output if len(ok) == 1 else None)
        if self.on_batch_done:
            self.on_batch_done(self.batch)

    def open_output_folder(self):
        d = self._out_dir()
        if d is None:
            done = [it for it in self.items if it.output]
            target = done[-1].output.parent if done else (self.items[-1].path.parent if self.items else None)
        else:
            target = d
        if target and target.exists():
            open_folder(target)
        else:
            self.status_var.set("열 폴더가 아직 없어요.")

    def _collect_cfg(self) -> dict:
        return {"quality": self.quality_var.get(), "out_mode": self.out_mode.get(),
                "out_dir": self.out_dir.get().strip(), "open_after": bool(self.open_after.get()),
                "theme": theme.MODE}

    def on_close(self):
        if self.busy:
            if not messagebox.askyesno("변환 중", "변환을 멈추고 끝낼까요?", parent=self.root):
                return
            self.cancel()
            self.worker.join(10)
        save_config(self._collect_cfg())
        self.root.destroy()


def make_root() -> tk.Tk:
    if TkinterDnD is not None:
        try:
            return TkinterDnD.Tk()
        except Exception:  # noqa: BLE001
            pass
    return tk.Tk()


def smoke_test() -> int:
    """빌드 검증: 창을 띄우고 작은 WebM 을 실제로 변환해 본 뒤 종료(성공 0, 실패 1)."""
    tmp = Path(tempfile.mkdtemp(prefix="webm_smoke_"))
    src = tmp / "테스트 영상.webm"
    ff = core.find_ffmpeg()
    subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc2=s=321x241:r=30:d=2",
                    "-f", "lavfi", "-i", "sine=f=440:d=2",
                    "-c:v", "libvpx-vp9", "-b:v", "500k", "-c:a", "libopus", str(src)],
                   check=True, stdin=subprocess.DEVNULL, creationflags=core._NO_WINDOW)
    root = make_root()
    app = ConverterApp(root, [str(src)])
    result = {"code": 1}

    def done(batch):
        it = batch[0]
        if it.status == "완료" and it.output and it.output.stat().st_size > 1000:
            info = core.probe(ff, it.output)
            if info.vcodec == "h264" and info.acodec == "aac" and (info.width, info.height) == (320, 240):
                result["code"] = 0
        if sys.stdout:  # --windowed exe 에서는 stdout 이 없다
            print("smoke:", it.status, it.output, it.error, flush=True)
        root.after(300, root.destroy)

    app.on_batch_done = done
    root.after(800, app.start)
    root.after(90_000, root.destroy)  # 안전장치
    root.mainloop()
    return result["code"]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if "--smoke-test" in sys.argv:
        global CONFIG_PATH
        CONFIG_PATH = Path(tempfile.gettempdir()) / "webm_smoke_cfg.json"
        sys.exit(smoke_test())
    root = make_root()
    ConverterApp(root, args)
    root.mainloop()


if __name__ == "__main__":
    main()
