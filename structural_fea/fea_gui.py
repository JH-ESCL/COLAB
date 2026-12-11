#!/usr/bin/env python3
"""STEP 3D 구조해석 GUI.

실행:  python fea_gui.py            (또는  python fea_gui.py 모델.step)
순서:  STEP 열기 → 목록에서 면 선택 → 지지·하중 추가 → 해석 실행 → 3D 결과 확인 → 결과 저장
"""
import contextlib, io, json, os, queue, subprocess, sys, threading, traceback
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText

import numpy as np
import matplotlib
matplotlib.use("TkAgg")
from matplotlib import colors, cm as mcm
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.backends.backend_agg import FigureCanvasAgg
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

import step_fea as S

HERE = os.path.dirname(os.path.abspath(__file__))
MATERIALS = {   # 대표값 (설계에는 규격·시험값 사용)
    "구조용강 SS275": dict(E=205000, nu=0.30, density=7.85e-9, yield_=275),
    "스테인리스 STS304": dict(E=193000, nu=0.29, density=8.00e-9, yield_=205),
    "알루미늄 6061-T6": dict(E=68900, nu=0.33, density=2.70e-9, yield_=276),
    "티타늄 Ti-6Al-4V": dict(E=113800, nu=0.34, density=4.43e-9, yield_=880),
}
GDIR = {"-Z (아래)": (0, 0, -1), "+Z": (0, 0, 1), "-Y": (0, -1, 0), "+Y": (0, 1, 0), "-X": (-1, 0, 0), "+X": (1, 0, 0)}
BLUE, ORANGE, YELLOW, GREY = (0.15, 0.35, 0.95, 1), (0.95, 0.40, 0.12, 1), (1.0, 0.85, 0.0, 1), (0.78, 0.78, 0.78, 1)


def pick_font():
    from matplotlib import font_manager
    import logging
    logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
    have = {f.name for f in font_manager.fontManager.ttflist}
    for n in ["Malgun Gothic", "AppleGothic", "NanumGothic", "Noto Sans CJK KR", "Noto Sans KR", "WenQuanYi Zen Hei"]:
        if n in have:
            matplotlib.rcParams["font.family"] = n; break
    matplotlib.rcParams["axes.unicode_minus"] = False


class QueueWriter(io.TextIOBase):
    def __init__(self, q): self.q = q
    def write(self, s):
        if s.strip(): self.q.put(("log", s.rstrip()))
        return len(s)


def num(text, what):
    try:
        return float(str(text).replace(",", ""))
    except ValueError:
        raise ValueError(f"{what}: 숫자를 입력하세요 (입력값 '{text}')")


def sel_text(sel):
    if "faces" in sel: return "면 " + ", ".join(map(str, sel["faces"]))
    if "plane" in sel: return f"{sel['plane'][0]} = {sel['plane'][1]} 평면"
    if "box" in sel: return "상자 " + ", ".join(f"{v:g}" for v in sel["box"])
    return str(sel)


class App:
    def __init__(self, root, step=None):
        self.root = root
        root.title("STEP 3D 구조해석"); root.geometry("1460x920"); root.minsize(1100, 680)
        self.q = queue.Queue(); self.busy = False
        self.mesh = None; self.res = None; self.stale = False
        self.supports, self.loads = [], []
        self.mode = tk.StringVar(value="model")
        self.view = (25, -55); self.ax = None
        pick_font()
        self._build()
        root.after(100, self._poll)
        self.redraw()
        if step: self.open_step(step)

    # ------------------------------------------------------------------ 화면 구성
    def _build(self):
        st = ttk.Style()
        try: st.theme_use("clam")
        except tk.TclError: pass
        st.configure("Run.TButton", font=("", 11, "bold"), padding=(16, 6), foreground="white", background="#1a7f37")
        st.map("Run.TButton", background=[("active", "#156b2e"), ("disabled", "#9bbfa5")])
        st.configure("Treeview", rowheight=22)

        tb = ttk.Frame(self.root, padding=(8, 6)); tb.pack(fill="x")
        ttk.Button(tb, text="STEP 열기…", command=self.ask_open).pack(side="left")
        ttk.Button(tb, text="예제 열기", command=self.open_example).pack(side="left", padx=(4, 0))
        ttk.Separator(tb, orient="vertical").pack(side="left", fill="y", padx=8)
        ttk.Label(tb, text="요소 크기 (mm)").pack(side="left")
        self.size_var = tk.StringVar(value="자동")
        ttk.Entry(tb, textvariable=self.size_var, width=7).pack(side="left", padx=4)
        ttk.Button(tb, text="다시 분할", command=self.remesh).pack(side="left")
        ttk.Separator(tb, orient="vertical").pack(side="left", fill="y", padx=8)
        ttk.Button(tb, text="조건 불러오기…", command=self.load_cfg).pack(side="left")
        ttk.Button(tb, text="조건 저장…", command=self.save_cfg).pack(side="left", padx=4)
        ttk.Separator(tb, orient="vertical").pack(side="left", fill="y", padx=8)
        self.run_btn = ttk.Button(tb, text="▶  해석 실행", style="Run.TButton", command=self.run_analysis)
        self.run_btn.pack(side="left")
        ttk.Button(tb, text="결과 저장…", command=self.export).pack(side="left", padx=4)
        # 아래쪽: 기록창과 상태줄 (먼저 배치해 항상 보이게)
        self.log = ScrolledText(self.root, height=5, font=("Consolas", 9), state="disabled", background="#f6f6f4")
        self.log.pack(side="bottom", fill="x")
        sbar = ttk.Frame(self.root, padding=(8, 3)); sbar.pack(side="bottom", fill="x")
        self.status = tk.StringVar(value="STEP 파일을 열거나 '예제 열기'로 시작하세요.")
        ttk.Label(sbar, textvariable=self.status, foreground="#222", font=("", 10, "bold")).pack(side="left")
        self.prog = ttk.Progressbar(sbar, mode="indeterminate", length=160); self.prog.pack(side="right")

        pw = ttk.PanedWindow(self.root, orient="horizontal"); pw.pack(fill="both", expand=True)
        self.root.after(200, lambda: pw.sashpos(0, 540))
        left = ttk.Frame(pw, padding=6, width=470); right = ttk.Frame(pw)
        pw.add(left, weight=0); pw.add(right, weight=1)

        lf = ttk.LabelFrame(left, text="① 면 선택  —  클릭 (Ctrl·Shift 로 여러 개), 노란색으로 표시됩니다", padding=4)
        lf.pack(fill="both", expand=True)
        self.tree = self._table(lf, ("id", "area", "cen", "nrm", "use"), ["면", "면적 mm²", "중심 (x, y, z)", "법선", "사용"],
                                [40, 80, 150, 110, 70], height=9, select="extended")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.redraw())

        self.nb = ttk.Notebook(left); self.nb.pack(fill="both", expand=True, pady=(6, 0))
        self._tab_material(); self._tab_support(); self._tab_load(); self._tab_result()

        ctl = ttk.Frame(right, padding=(6, 4)); ctl.pack(fill="x")
        ttk.Label(ctl, text="표시").pack(side="left")
        for k, t in [("model", "모델·경계조건"), ("vm", "von Mises 응력"), ("u", "변위")]:
            ttk.Radiobutton(ctl, text=t, value=k, variable=self.mode, command=self.redraw).pack(side="left", padx=3)
        ttk.Separator(ctl, orient="vertical").pack(side="left", fill="y", padx=8)
        ttk.Label(ctl, text="변형 배율").pack(side="left")
        self.scale_var = tk.StringVar(value="자동")
        e = ttk.Entry(ctl, textvariable=self.scale_var, width=7); e.pack(side="left", padx=3)
        e.bind("<Return>", lambda ev: self.redraw())
        self.ids_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(ctl, text="면 번호", variable=self.ids_var, command=self.redraw).pack(side="left", padx=6)
        ctl2 = ttk.Frame(right, padding=(6, 0)); ctl2.pack(fill="x")
        ttk.Label(ctl2, text="시점").pack(side="left", padx=(0, 4))
        for t, v in [("등각", (25, -55)), ("뒤·아래", (-20, 125)), ("정면", (0, -90)), ("윗면", (90, -90)), ("옆면", (0, 0))]:
            ttk.Button(ctl2, text=t, width=7, command=lambda v=v: self.set_view(*v)).pack(side="left", padx=1)

        self.fig = Figure(figsize=(9, 7), dpi=100)
        self.canvas = FigureCanvasTkAgg(self.fig, master=right)
        ttk.Label(right, text="마우스 왼쪽 드래그: 회전   |   오른쪽 드래그: 확대·축소   |   툴바의 저장 버튼: 지금 화면을 그림으로 저장",
                  foreground="#666").pack(side="bottom", anchor="w", padx=8)
        NavigationToolbar2Tk(self.canvas, right).update()
        self.canvas.get_tk_widget().pack(fill="both", expand=True)


    def _table(self, parent, cols, heads, widths, height=6, select="browse"):
        fr = ttk.Frame(parent); fr.pack(fill="both", expand=True)
        t = ttk.Treeview(fr, columns=cols, show="headings", height=height, selectmode=select)
        for c, h, w in zip(cols, heads, widths):
            t.heading(c, text=h); t.column(c, width=w, anchor="center", stretch=True)
        sb = ttk.Scrollbar(fr, command=t.yview); t.configure(yscrollcommand=sb.set)
        t.pack(side="left", fill="both", expand=True); sb.pack(side="right", fill="y")
        return t

    def _tab_material(self):
        f = ttk.Frame(self.nb, padding=10); self.nb.add(f, text="② 재료")
        self.mat_name = tk.StringVar(value="구조용강 SS275")
        ttk.Label(f, text="재료").grid(row=0, column=0, sticky="w")
        cb = ttk.Combobox(f, textvariable=self.mat_name, values=list(MATERIALS) + ["사용자 정의"], state="readonly", width=26)
        cb.grid(row=0, column=1, columnspan=2, sticky="w", pady=3)
        cb.bind("<<ComboboxSelected>>", lambda e: self._apply_material())
        self.mvars = {}
        for r, (k, lab, unit) in enumerate([("E", "탄성계수 E", "MPa"), ("nu", "포아송비 ν", ""),
                                            ("density", "밀도", "t/mm³  (강 7.85e-9)"), ("yield_", "항복응력", "MPa  (안전율 계산)")], 1):
            ttk.Label(f, text=lab).grid(row=r, column=0, sticky="w", pady=3)
            v = tk.StringVar(); self.mvars[k] = v
            en = ttk.Entry(f, textvariable=v, width=14); en.grid(row=r, column=1, sticky="w")
            en.bind("<KeyRelease>", lambda e: self.mat_name.set("사용자 정의"))
            ttk.Label(f, text=unit, foreground="#666").grid(row=r, column=2, sticky="w", padx=6)
        ttk.Label(f, text="목록의 값은 대표값입니다. 설계에는 규격·시험값을 쓰세요.", foreground="#666").grid(
            row=6, column=0, columnspan=3, sticky="w", pady=(10, 0))
        self._apply_material()

    def _apply_material(self):
        m = MATERIALS.get(self.mat_name.get())
        if m:
            for k, v in m.items(): self.mvars[k].set(f"{v:g}")

    def _tab_support(self):
        f = ttk.Frame(self.nb, padding=10); self.nb.add(f, text="③ 지지조건")
        ttk.Label(f, text="① 목록에서 고정할 면을 고르고, 막을 방향을 정한 뒤 [추가]를 누르세요.",
                  foreground="#555", wraplength=420).pack(anchor="w")
        row = ttk.Frame(f); row.pack(fill="x", pady=6)
        ttk.Label(row, text="고정 방향").pack(side="left")
        self.fix_vars = {a: tk.BooleanVar(value=True) for a in "xyz"}
        for a in "xyz":
            ttk.Checkbutton(row, text=a.upper(), variable=self.fix_vars[a]).pack(side="left", padx=4)
        ttk.Label(row, text="셋 다 = 완전 고정, 일부 = 롤러", foreground="#666").pack(side="left", padx=6)
        ttk.Button(f, text="선택한 면을 지지로 추가", command=self.add_support).pack(fill="x", pady=(0, 6))
        self.sup_tree = self._table(f, ("name", "sel", "fix"), ["이름", "대상", "고정 방향"], [120, 190, 90])
        ttk.Button(f, text="선택한 항목 삭제", command=lambda: self._delete(self.sup_tree, self.supports)).pack(anchor="e", pady=4)

    def _tab_load(self):
        f = ttk.Frame(self.nb, padding=10); self.nb.add(f, text="④ 하중")
        ttk.Label(f, text="① 목록에서 하중을 받을 면을 고르고 값을 넣은 뒤 [추가]를 누르세요. 힘은 고른 면 전체에 고르게 나눠 겁니다.",
                  foreground="#555", wraplength=420).pack(anchor="w")
        g = ttk.Frame(f); g.pack(fill="x", pady=6)
        self.ltype = tk.StringVar(value="force")
        ttk.Radiobutton(g, text="힘 (N)", value="force", variable=self.ltype).grid(row=0, column=0, sticky="w")
        self.fv = [tk.StringVar(value=v) for v in ("0", "0", "-1000")]
        for k, a in enumerate("XYZ"):
            ttk.Label(g, text=f"F{a.lower()}").grid(row=0, column=1 + 2 * k, padx=(8, 2))
            ttk.Entry(g, textvariable=self.fv[k], width=8).grid(row=0, column=2 + 2 * k)
        ttk.Radiobutton(g, text="압력 (MPa)", value="pressure", variable=self.ltype).grid(row=1, column=0, sticky="w", pady=4)
        self.pv = tk.StringVar(value="1.0")
        ttk.Entry(g, textvariable=self.pv, width=8).grid(row=1, column=2)
        ttk.Label(g, text="+ = 면을 누르는 방향", foreground="#666").grid(row=1, column=3, columnspan=4, sticky="w", padx=6)
        ttk.Button(f, text="선택한 면에 하중 추가", command=self.add_load).pack(fill="x", pady=(0, 6))
        self.load_tree = self._table(f, ("name", "sel", "val"), ["이름", "대상", "값"], [110, 150, 140])
        ttk.Button(f, text="선택한 항목 삭제", command=lambda: self._delete(self.load_tree, self.loads)).pack(anchor="e", pady=4)
        gr = ttk.Frame(f); gr.pack(fill="x")
        self.grav = tk.BooleanVar(value=False)
        ttk.Checkbutton(gr, text="자중 포함", variable=self.grav, command=self._changed).pack(side="left")
        self.gdir = tk.StringVar(value="-Z (아래)")
        ttk.Combobox(gr, textvariable=self.gdir, values=list(GDIR), state="readonly", width=10).pack(side="left", padx=6)
        ttk.Label(gr, text="방향 (밀도 사용)", foreground="#666").pack(side="left")

    def _tab_result(self):
        f = ttk.Frame(self.nb, padding=10); self.nb.add(f, text="⑤ 결과")
        self.verdict = tk.Label(f, text="아직 해석하지 않았습니다.", font=("", 13, "bold"), anchor="w", fg="#555")
        self.verdict.pack(fill="x")
        self.res_text = tk.Text(f, height=16, wrap="word", font=("", 10), relief="flat", background="#fafaf8")
        self.res_text.pack(fill="both", expand=True, pady=6); self.res_text.configure(state="disabled")

    # ------------------------------------------------------------------ 작업 스레드
    def _work(self, label, fn, done):
        if self.busy:
            messagebox.showinfo("작업 중", "앞의 작업이 끝날 때까지 기다려 주세요."); return
        self.busy = True; self.prog.start(12); self.status.set(label + " 중…"); self.run_btn.state(["disabled"])
        self._log(f"--- {label} ---")

        def target():
            try:
                with contextlib.redirect_stdout(QueueWriter(self.q)):
                    out = fn()
                self.q.put(("done", done, out))
            except S.FEAError as e:
                self.q.put(("error", str(e)))
            except Exception as e:
                self.q.put(("error", f"{type(e).__name__}: {e}\n\n{traceback.format_exc(limit=4)}"))
        threading.Thread(target=target, daemon=True).start()

    def _poll(self):
        try:
            while True:
                m = self.q.get_nowait()
                if m[0] == "log":
                    self._log(m[1]); continue
                self.busy = False; self.prog.stop(); self.run_btn.state(["!disabled"])
                if m[0] == "done":
                    m[1](m[2])
                else:
                    self.status.set("오류가 났습니다. 아래 기록을 확인하세요.")
                    self._log("[오류] " + m[1]); messagebox.showerror("오류", m[1].split("\n\n")[0])
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def _log(self, s):
        self.log.configure(state="normal"); self.log.insert("end", s + "\n"); self.log.see("end"); self.log.configure(state="disabled")

    # ------------------------------------------------------------------ 모델
    def ask_open(self):
        p = filedialog.askopenfilename(title="STEP 파일 열기", filetypes=[("STEP", "*.step *.stp *.STEP *.STP"), ("모든 파일", "*.*")])
        if p: self.open_step(p)

    def open_example(self):
        p = os.path.join(HERE, "bracket.step")
        if not os.path.exists(p):
            subprocess.run([sys.executable, os.path.join(HERE, "make_example_step.py"), p], check=True, capture_output=True)
        cfgp = os.path.join(HERE, "example_loads.json")
        cfg = json.load(open(cfgp, encoding="utf-8")) if os.path.exists(cfgp) else None
        self.open_step(p, after=(lambda: self.apply_cfg(cfg)) if cfg else None)

    def _size(self):
        t = self.size_var.get().strip()
        return None if t in ("", "자동") else num(t, "요소 크기")

    def open_step(self, path, keep=False, after=None):
        try: size = self._size()
        except ValueError as e: messagebox.showerror("입력 오류", str(e)); return

        def job():
            X, T, fo, sz = S.load_step(path, size)
            bd = S.boundary(X, T, fo)
            faces = []
            for f in np.unique(bd["fid"]):
                m = bd["fid"] == f; A = bd["area"][m]
                c = (bd["cen"][m] * A[:, None]).sum(0) / A.sum(); n = (bd["n"][m] * A[:, None]).sum(0) / A.sum()
                lab = bd["cen"][m][np.argmin(np.linalg.norm(bd["cen"][m] - c, axis=1))]
                faces.append(dict(id=int(f), area=A.sum(), cen=c, n=n, lab=lab))
            return dict(path=path, X=X, T=T, bd=bd, size=sz, faces=faces,
                        tol=1e-4 * np.linalg.norm(X.max(0) - X.min(0)) + 1e-6)

        def done(m):
            if not keep: self.supports.clear(); self.loads.clear()
            self.mesh = m; self.res = None
            self.root.title(f"STEP 3D 구조해석 — {os.path.basename(path)}")
            self.status.set(f"{os.path.basename(path)}: 요소 {len(m['T']):,}개, 면 {len(m['faces'])}개. 면을 골라 지지·하중을 추가하세요.")
            self.mode.set("model"); self._refresh(); self.set_view(25, -55)
            if after: after()
        self._work("STEP 읽기·요소 분할", job, done)

    def remesh(self):
        if self.mesh: self.open_step(self.mesh["path"], keep=True)

    # ------------------------------------------------------------------ 조건
    def selected_faces(self):
        return [int(i) for i in self.tree.selection()]

    def add_support(self):
        fs = self.selected_faces()
        if not fs: messagebox.showinfo("면 선택", "먼저 ① 목록에서 고정할 면을 클릭하세요."); return
        fix = [a for a in "xyz" if self.fix_vars[a].get()]
        if not fix: messagebox.showinfo("방향", "고정할 방향을 하나 이상 고르세요."); return
        self.supports.append({"name": f"지지 {len(self.supports)+1}", "select": {"faces": fs}, "fix": fix})
        self._changed()

    def add_load(self):
        fs = self.selected_faces()
        if not fs: messagebox.showinfo("면 선택", "먼저 ① 목록에서 하중을 받을 면을 클릭하세요."); return
        try:
            if self.ltype.get() == "force":
                v = [num(x.get(), f"F{a}") for x, a in zip(self.fv, "xyz")]
                if not any(v): raise ValueError("힘 성분이 모두 0입니다.")
                L = {"force": v}
            else:
                p = num(self.pv.get(), "압력")
                if p == 0: raise ValueError("압력이 0입니다.")
                L = {"pressure": p}
        except ValueError as e:
            messagebox.showerror("입력 오류", str(e)); return
        self.loads.append({"name": f"하중 {len(self.loads)+1}", "select": {"faces": fs}, **L})
        self._changed()

    def _delete(self, tree, lst):
        idx = sorted((int(i) for i in tree.selection()), reverse=True)
        for i in idx: del lst[i]
        self._changed()

    def _changed(self):
        if self.res is not None: self.stale = True
        self._refresh(); self.redraw()
        if self.stale: self.status.set("조건이 바뀌었습니다. [해석 실행]을 다시 누르세요.")

    def _refresh(self):
        for t in (self.sup_tree, self.load_tree): t.delete(*t.get_children())
        for i, s in enumerate(self.supports):
            self.sup_tree.insert("", "end", iid=str(i), values=(s["name"], sel_text(s["select"]), " ".join(s.get("fix", "xyz")).upper()))
        for i, L in enumerate(self.loads):
            v = (f"F = ({', '.join(f'{x:g}' for x in L['force'])}) N" if "force" in L else f"p = {L['pressure']:g} MPa")
            self.load_tree.insert("", "end", iid=str(i), values=(L["name"], sel_text(L["select"]), v))
        keep = set(self.tree.selection())
        self.tree.delete(*self.tree.get_children())
        if not self.mesh: return
        use = {}
        for s in self.supports:
            for f in self._faces_in(s["select"]): use[f] = "지지"
        for L in self.loads:
            for f in self._faces_in(L["select"]): use[f] = (use[f] + "+하중") if f in use else "하중"
        for f in self.mesh["faces"]:
            c, n = f["cen"], f["n"]
            self.tree.insert("", "end", iid=str(f["id"]), values=(
                f["id"], f"{f['area']:,.1f}", f"{c[0]:.1f}, {c[1]:.1f}, {c[2]:.1f}",
                f"{n[0]:.2f}, {n[1]:.2f}, {n[2]:.2f}" if np.linalg.norm(n) > 0.999 else "곡면", use.get(f["id"], "")))
        self.tree.selection_set([i for i in keep if self.tree.exists(i)])

    def _mask(self, sel):
        m = self.mesh
        try: return S.select(m["bd"], m["X"], sel, m["tol"])
        except Exception: return np.zeros(len(m["bd"]["tri"]), bool)

    def _faces_in(self, sel):
        return sel["faces"] if "faces" in sel else list(np.unique(self.mesh["bd"]["fid"][self._mask(sel)]))

    def cfg(self):
        mv = {k: num(v.get(), k) for k, v in self.mvars.items()}
        if mv["E"] <= 0 or not (0 <= mv["nu"] < 0.5): raise ValueError("E 는 양수, 포아송비는 0 이상 0.5 미만이어야 합니다.")
        c = {"material": {"name": self.mat_name.get(), "E": mv["E"], "nu": mv["nu"], "density": mv["density"], "yield": mv["yield_"]},
             "supports": self.supports, "loads": self.loads}
        sz = self._size()
        if sz: c["mesh"] = {"size": sz}
        if self.grav.get():
            if mv["density"] <= 0: raise ValueError("자중을 넣으려면 밀도가 필요합니다.")
            c["gravity"] = [9810.0 * d for d in GDIR[self.gdir.get()]]
        if self.mesh: c["step"] = self.mesh["path"]
        return c

    def apply_cfg(self, c):
        mat = c.get("material", {})
        for k, key in (("E", "E"), ("nu", "nu"), ("density", "density"), ("yield_", "yield")):
            if key in mat: self.mvars[k].set(f"{mat[key]:g}")
        self.mat_name.set(mat.get("name", "사용자 정의") if mat.get("name") in MATERIALS else "사용자 정의")
        self.supports[:] = c.get("supports", []); self.loads[:] = c.get("loads", [])
        g = c.get("gravity")
        self.grav.set(g is not None)
        if g is not None:
            d = tuple(int(np.sign(x)) if abs(x) == max(map(abs, g)) else 0 for x in g)
            self.gdir.set(next((k for k, v in GDIR.items() if v == d), "-Z (아래)"))
        self._changed()

    def load_cfg(self):
        p = filedialog.askopenfilename(title="조건 파일 열기", filetypes=[("JSON", "*.json")])
        if not p: return
        try: c = json.load(open(p, encoding="utf-8"))
        except Exception as e: messagebox.showerror("읽기 오류", str(e)); return
        if c.get("mesh", {}).get("size"): self.size_var.set(f"{c['mesh']['size']:g}")
        stp = c.get("step")
        if stp and not os.path.isabs(stp): stp = os.path.join(os.path.dirname(p), stp)
        if stp and os.path.exists(stp) and (not self.mesh or os.path.abspath(stp) != os.path.abspath(self.mesh["path"])):
            self.open_step(stp, after=lambda: self.apply_cfg(c))
        elif self.mesh:
            self.apply_cfg(c)
        else:
            messagebox.showinfo("STEP 필요", "먼저 STEP 파일을 여세요. 조건은 지금 적용해 둡니다."); self.apply_cfg(c)

    def save_cfg(self):
        try: c = self.cfg()
        except ValueError as e: messagebox.showerror("입력 오류", str(e)); return
        p = filedialog.asksaveasfilename(title="조건 저장", defaultextension=".json", filetypes=[("JSON", "*.json")])
        if p:
            json.dump(c, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
            self._log(f"조건 저장: {p}")

    # ------------------------------------------------------------------ 해석
    def run_analysis(self):
        if not self.mesh: messagebox.showinfo("STEP 필요", "먼저 STEP 파일을 여세요."); return
        try: c = self.cfg()
        except ValueError as e: messagebox.showerror("입력 오류", str(e)); return
        if not self.supports: messagebox.showinfo("지지조건 필요", "③ 지지조건 탭에서 고정할 면을 하나 이상 추가하세요."); return
        if not self.loads and "gravity" not in c: messagebox.showinfo("하중 필요", "④ 하중 탭에서 하중을 추가하세요."); return
        m = self.mesh
        if c.get("mesh", {}).get("size") and abs(c["mesh"]["size"] - m["size"]) > 1e-9:
            if messagebox.askyesno("요소 크기", "요소 크기가 바뀌었습니다. 먼저 다시 분할할까요?"):
                self.open_step(m["path"], keep=True, after=self.run_analysis); return
        job = lambda: S.analyze(m["X"], m["T"], m["bd"], c, m["size"], os.path.basename(m["path"]))

        def done(r):
            self.res = r; self.stale = False; self.res_cfg = c
            self.mode.set("vm"); self.redraw(); self._show_summary(); self.nb.select(3)
            self.status.set("해석 완료. 마우스로 돌려 보고, [결과 저장]으로 그림·CSV를 저장하세요.")
        self._work("해석", job, done)

    def _show_summary(self):
        s = self.res["summary"]; mat = self.res_cfg["material"]
        sf = s.get("안전율 (항복/최대 von Mises)")
        if sf is None:
            self.verdict.config(text=f"최대 von Mises {s['최대 von Mises (MPa)']:.1f} MPa", fg="#333")
        elif sf >= 1.5:
            self.verdict.config(text=f"안전율 {sf:.2f}  —  여유 있음", fg="#1a7f37")
        elif sf >= 1.0:
            self.verdict.config(text=f"안전율 {sf:.2f}  —  항복 전이지만 여유 작음", fg="#b26b00")
        else:
            self.verdict.config(text=f"안전율 {sf:.2f}  —  항복 초과", fg="#c62828")
        fx = lambda v: ", ".join(f"{x:,.2f}" for x in v)
        lines = [
            f"최대 von Mises 응력   {s['최대 von Mises (MPa)']:,.2f} MPa",
            f"    위치 (mm)          {fx(s['최대 von Mises 위치 (mm)'])}",
            f"최대 변위             {s['최대 변위 (mm)']:.4f} mm",
            f"    위치 (mm)          {fx(s['최대 변위 위치 (mm)'])}",
            f"항복응력              {mat.get('yield', 0):g} MPa  ({mat.get('name','')})",
            "",
            f"하중 합계 (N)         {fx(s['하중 합계 (N)'])}",
            f"반력 합계 (N)         {fx(s['반력 합계 (N)'])}",
            f"평형 검산             {'OK' if s['평형 오차 (N)'] < 1e-3 * max(1, max(map(abs, s['하중 합계 (N)']))) else '확인 필요'}  (오차 {s['평형 오차 (N)']:.2e} N)",
            "",
            f"요소 {s['요소']:,}개 · 절점 {s['절점']:,}개 · 요소 크기 {s['요소 크기 (mm)']:g} mm · 체적 {s['체적 (mm3)']:,.0f} mm³",
            "",
            "주의: 날카로운 안쪽 모서리와 고정면 가장자리는 요소를 줄일수록 응력이 커지는 곳입니다.",
            "요소 크기를 바꿔 다시 해석해 값이 수렴하는지 확인하세요.",
        ]
        self.res_text.configure(state="normal"); self.res_text.delete("1.0", "end")
        self.res_text.insert("end", "\n".join(lines)); self.res_text.configure(state="disabled")

    # ------------------------------------------------------------------ 그림
    def set_view(self, elev, azim):
        self.view = (elev, azim); self.redraw(keep=False)

    def redraw(self, keep=True):
        if keep and self.ax is not None and hasattr(self.ax, "elev"):
            self.view = (self.ax.elev, self.ax.azim)
        mode = self.mode.get()
        if mode != "model" and self.res is None:
            mode = "model"; self.mode.set("model")
        self.ax = self.render(self.fig, mode, self.view, set(self.selected_faces()))
        self.canvas.draw_idle()

    def _scale(self):
        t = self.scale_var.get().strip()
        if t not in ("", "자동"):
            try: return float(t)
            except ValueError: pass
        um = self.res["um"].max(); X = self.mesh["X"]
        return 0.06 * np.linalg.norm(X.max(0) - X.min(0)) / um if um > 0 else 0.0

    def render(self, fig, mode, view, highlight=()):
        fig.clear()
        ax = fig.add_subplot(111, projection="3d")
        m = self.mesh
        if m is None:
            ax.set_axis_off()
            ax.text2D(0.5, 0.5, "STEP 파일을 열거나\n'예제 열기'를 누르세요", ha="center", va="center", fontsize=15, color="#777", transform=ax.transAxes)
            return ax
        X, bd = m["X"], m["bd"]; tri = bd["tri"][:, :3]; diag = np.linalg.norm(X.max(0) - X.min(0))
        if mode == "model":
            col = np.tile(np.array(GREY), (len(tri), 1))
            for s in self.supports: col[self._mask(s["select"])] = BLUE
            for L in self.loads: col[self._mask(L["select"])] = ORANGE
            if highlight: col[np.isin(bd["fid"], list(highlight))] = YELLOW
            ax.add_collection3d(Poly3DCollection(X[tri], facecolors=S.shaded(col, X[tri]), edgecolors="none"))
            for L in self.loads:
                mk = self._mask(L["select"])
                if not mk.any(): continue
                A = bd["area"][mk]; c = (bd["cen"][mk] * A[:, None]).sum(0) / A.sum()
                tot = np.asarray(L["force"], float) if "force" in L else -L["pressure"] * (bd["n"][mk] * A[:, None]).sum(0)
                d = tot / (np.linalg.norm(tot) + 1e-30) * 0.22 * diag
                ax.quiver(*(c - d), *d, color="crimson", linewidth=2.5, arrow_length_ratio=0.25, zorder=99)
                ax.text(*(c - d * 1.15), f"{L['name']}\n{np.linalg.norm(tot):,.0f} N", color="crimson", fontsize=9, ha="center", zorder=100)
            if self.ids_var.get():
                for f in m["faces"]:
                    ax.text(*f["lab"], str(f["id"]), fontsize=8, weight="bold", ha="center", va="center",
                            bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="0.4", lw=0.5, alpha=0.85), zorder=100)
            from matplotlib.patches import Patch
            ax.legend(handles=[Patch(color=BLUE, label="지지면"), Patch(color=ORANGE, label="하중면"), Patch(color=YELLOW, label="선택한 면")],
                      loc="upper left", fontsize=9, framealpha=0.9)
            title = "모델과 경계조건" + ("   (+ 자중)" if self.grav.get() else "")
            P = X
        else:
            r = self.res
            vals = r["vm"] if mode == "vm" else r["um"]
            sc = self._scale(); P = X + sc * r["U"].reshape(-1, 3)
            ghost = np.tile(np.array([0.6, 0.6, 0.6, 0.06]), (len(tri), 1))
            ax.add_collection3d(Poly3DCollection(X[tri], facecolors=ghost, edgecolors="none"))
            cmap = matplotlib.colormaps["jet" if mode == "vm" else "turbo"]
            norm = colors.Normalize(vmin=vals.min() if mode == "vm" else 0, vmax=vals.max())
            rgba = S.shaded(cmap(norm(vals[tri].mean(1))), P[tri])
            ax.add_collection3d(Poly3DCollection(P[tri], facecolors=rgba, edgecolors="none"))
            i = int(np.argmax(vals))
            ax.scatter(*P[i], s=60, c="k", marker="v", depthshade=False, zorder=100)
            ax.text(*P[i], f"  최대 {vals[i]:.3g}", fontsize=10, weight="bold", zorder=100)
            unit = "von Mises 응력 (MPa)" if mode == "vm" else "변위 크기 (mm)"
            fig.colorbar(mcm.ScalarMappable(norm=norm, cmap=cmap), ax=ax, shrink=0.7, pad=0.08, label=unit)
            title = f"{unit}  최대 {vals.max():.4g}   |   변형 배율 ×{sc:,.0f}"
            ys = self.res_cfg["material"].get("yield")
            if mode == "vm" and ys: title += f"   |   안전율 {ys / vals.max():.2f}"
            if self.stale: title += "\n(조건이 바뀐 뒤의 결과가 아닙니다 — 다시 해석하세요)"
        S.frame(ax, P, view[0], view[1], title)
        return ax

    def export(self):
        if self.res is None: messagebox.showinfo("결과 없음", "먼저 [해석 실행]을 누르세요."); return
        d = filedialog.askdirectory(title="결과를 저장할 폴더")
        if not d: return
        X = self.mesh["X"]
        S.save_results(X, self.res, d)
        json.dump(self.res_cfg, open(os.path.join(d, "하중조건.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        saved = ["결과요약.json", "절점결과.csv", "하중조건.json"]
        view = (self.ax.elev, self.ax.azim) if self.ax is not None else self.view
        for mode, name in [("model", "01_모델_경계조건.png"), ("vm", "02_von_Mises_응력.png"), ("u", "03_변위.png")]:
            fig = Figure(figsize=(11, 8.5), dpi=150); FigureCanvasAgg(fig)
            self.render(fig, mode, view)
            fig.savefig(os.path.join(d, name)); saved.append(name)
        self._log(f"결과 저장: {d}  ({', '.join(saved)})")
        messagebox.showinfo("저장 완료", f"{d}\n\n" + "\n".join(saved))


def main():
    root = tk.Tk()
    App(root, sys.argv[1] if len(sys.argv) > 1 else None)
    root.mainloop()


if __name__ == "__main__":
    main()
