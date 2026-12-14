"""모던 플랫 테마 (표준 tkinter/ttk만 사용, 추가 설치 없음).

밝은 회색 바탕 위에 흰색 카드, 인디고 강조색, 납작한 버튼과 넉넉한 입력창. 라이트/다크 모드 지원.
apply(root, mode)를 한 번 부르고, tk.Text/Listbox 같은 클래식 위젯은 style_text()로 맞춘다.
모드 전환은 set_mode(root, "dark"|"light"). 위젯 태그 색처럼 직접 칠한 색은 on_change(fn)로 등록한다.
"""
from __future__ import annotations

import os
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

# ---- 색상 (라이트 / 다크). 모듈 변수(theme.ACCENT 등)는 현재 모드 값을 가리킨다.
PALETTES = {
    "light": dict(
        BG="#F3F4F8", SURFACE="#FFFFFF", SUBTLE="#F8F9FC", BORDER="#E2E5EE", BORDER_STRONG="#CDD2DE",
        TEXT="#1E2433", MUTED="#6B7385", FAINT="#A3A9B8",
        ACCENT="#4F46E5", ACCENT_BTN="#4F46E5", ACCENT_HOVER="#4338CA", ACCENT_PRESSED="#3730A3",
        ACCENT_DISABLED="#C7CBF5", ACCENT_SOFT="#EEF0FF", ACCENT_SOFT_HOVER="#E0E3FF", ACCENT_SOFT_PRESSED="#D2D6FF",
        HOVER="#F1F3F8", PRESSED="#E2E5EE", THUMB="#D5D9E3", THUMB_HOVER="#B9BFCD", TROUGH="#E6E8F0",
        DANGER="#DC2626", WARN="#B45309", DRM="#8A6D3B"),
    "dark": dict(
        BG="#121419", SURFACE="#1B1E26", SUBTLE="#161920", BORDER="#2A2E3A", BORDER_STRONG="#3B4050",
        TEXT="#E7E9EF", MUTED="#9CA3B4", FAINT="#626979",
        ACCENT="#8D94FF", ACCENT_BTN="#5B5FEF", ACCENT_HOVER="#6E72F5", ACCENT_PRESSED="#4B4FD6",
        ACCENT_DISABLED="#33365A", ACCENT_SOFT="#262A47", ACCENT_SOFT_HOVER="#2F345A", ACCENT_SOFT_PRESSED="#383E6A",
        HOVER="#242833", PRESSED="#2E3340", THUMB="#3A3F4D", THUMB_HOVER="#4D5364", TROUGH="#2A2E3A",
        DANGER="#F87171", WARN="#FBBF24", DRM="#D6B680"),
}
MODE = "light"
globals().update(PALETTES["light"])

FONTS: dict[str, tuple] = {}


def _family(root) -> str:
    if os.name == "nt":
        return "Malgun Gothic"
    have = set(tkfont.families(root))
    for f in ("Pretendard", "Noto Sans CJK KR", "Noto Sans KR", "NanumGothic", "Apple SD Gothic Neo"):
        if f in have:
            return f
    return "TkDefaultFont"


def system_prefers_dark() -> bool:
    """Windows의 '앱 모드: 어둡게' 설정을 읽는다. 다른 OS나 실패 시 False."""
    if os.name != "nt":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


def _title_bar(win: tk.Misc):
    """Windows 10/11 창 제목 표시줄도 모드에 맞춘다(실패해도 무시)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        val = ctypes.c_int(1 if MODE == "dark" else 0)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (신/구 번호)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)) == 0:
                break
    except Exception:  # noqa: BLE001
        pass


def apply(root: tk.Misc, mode: str = "light") -> dict[str, tuple]:
    global MODE
    MODE = mode if mode in PALETTES else "light"
    globals().update(PALETTES[MODE])
    fam = _family(root)
    FONTS.update(
        body=(fam, 10), body_b=(fam, 10, "bold"), small=(fam, 9), small_b=(fam, 9, "bold"),
        h2=(fam, 12, "bold"), h1=(fam, 18, "bold"), brand=(fam, 13, "bold"), text=(fam, 11),
        text_b=(fam, 11, "bold"),
    )
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        try:
            tkfont.nametofont(name).configure(family=fam, size=10)
        except tk.TclError:
            pass
    root.configure(background=BG)
    root.option_add("*Toplevel.background", BG)
    root.option_add("*TCombobox*Listbox.background", SURFACE)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT_SOFT)
    root.option_add("*TCombobox*Listbox.selectForeground", TEXT)
    root.option_add("*TCombobox*Listbox.font", FONTS["body"])
    root.option_add("*TCombobox*Listbox.borderWidth", 0)
    root.option_add("*Menu.background", SURFACE)
    root.option_add("*Menu.foreground", TEXT)
    root.option_add("*Menu.activeBackground", ACCENT_SOFT)
    root.option_add("*Menu.activeForeground", TEXT)
    root.option_add("*Menu.relief", "flat")
    root.option_add("*Menu.font", FONTS["body"])

    s = ttk.Style(root)
    if s.theme_use() != "clam":
        s.theme_use("clam")
    flat = dict(bordercolor=BORDER_STRONG, lightcolor=SURFACE, darkcolor=SURFACE)

    s.configure(".", background=BG, foreground=TEXT, font=FONTS["body"], bordercolor=BORDER,
                lightcolor=BG, darkcolor=BG, troughcolor=BG, focuscolor=ACCENT,
                selectbackground=ACCENT_SOFT, selectforeground=TEXT, insertcolor=TEXT)

    # 프레임·라벨 (바탕 / 카드)
    s.configure("TFrame", background=BG)
    s.configure("Card.TFrame", background=SURFACE, bordercolor=BORDER, relief="solid", borderwidth=1)
    s.configure("Plain.TFrame", background=SURFACE)
    s.configure("Bar.TFrame", background=SURFACE)
    for prefix, bg in (("", BG), ("Card.", SURFACE)):
        s.configure(f"{prefix}TLabel", background=bg, foreground=TEXT)
        s.configure(f"{prefix}Muted.TLabel", background=bg, foreground=MUTED, font=FONTS["small"])
        s.configure(f"{prefix}Head.TLabel", background=bg, foreground=TEXT, font=FONTS["h2"])
        s.configure(f"{prefix}Title.TLabel", background=bg, foreground=TEXT, font=FONTS["h1"])
        s.configure(f"{prefix}Field.TLabel", background=bg, foreground=TEXT, font=FONTS["body_b"])
    s.configure("Brand.TLabel", background=SURFACE, foreground=TEXT, font=FONTS["brand"])
    s.configure("Badge.TLabel", background=ACCENT_SOFT, foreground=ACCENT, font=FONTS["small_b"], padding=(8, 2))
    s.configure("Status.TLabel", background=BG, foreground=MUTED, font=FONTS["small"])

    # 버튼: 기본(흰색 테두리) / 강조(인디고) / 부드러움(연한 인디고) / 글자만
    s.configure("TButton", background=SURFACE, foreground=TEXT, padding=(12, 6), relief="solid",
                borderwidth=1, focusthickness=0, font=FONTS["body"], **flat)
    s.map("TButton",
          background=[("disabled", SURFACE), ("pressed", PRESSED), ("active", HOVER)],
          foreground=[("disabled", FAINT)],
          bordercolor=[("focus", ACCENT), ("disabled", BORDER)],
          lightcolor=[("pressed", PRESSED), ("active", HOVER)], darkcolor=[("pressed", PRESSED), ("active", HOVER)])
    s.configure("Accent.TButton", background=ACCENT_BTN, foreground="#FFFFFF", font=FONTS["body_b"],
                padding=(18, 8), bordercolor=ACCENT_BTN, lightcolor=ACCENT_BTN, darkcolor=ACCENT_BTN)
    s.map("Accent.TButton",
          background=[("disabled", ACCENT_DISABLED), ("pressed", ACCENT_PRESSED), ("active", ACCENT_HOVER)],
          foreground=[("disabled", "#FFFFFF")],
          bordercolor=[("disabled", ACCENT_DISABLED), ("pressed", ACCENT_PRESSED), ("active", ACCENT_HOVER)],
          lightcolor=[("disabled", ACCENT_DISABLED), ("pressed", ACCENT_PRESSED), ("active", ACCENT_HOVER)],
          darkcolor=[("disabled", ACCENT_DISABLED), ("pressed", ACCENT_PRESSED), ("active", ACCENT_HOVER)])
    s.configure("Soft.TButton", background=ACCENT_SOFT, foreground=ACCENT, font=FONTS["body_b"],
                padding=(10, 6), bordercolor=ACCENT_SOFT, lightcolor=ACCENT_SOFT, darkcolor=ACCENT_SOFT)
    s.map("Soft.TButton",
          background=[("disabled", HOVER), ("pressed", ACCENT_SOFT_PRESSED), ("active", ACCENT_SOFT_HOVER)],
          foreground=[("disabled", FAINT)],
          bordercolor=[("disabled", HOVER), ("active", ACCENT_SOFT_HOVER)],
          lightcolor=[("disabled", HOVER), ("active", ACCENT_SOFT_HOVER)],
          darkcolor=[("disabled", HOVER), ("active", ACCENT_SOFT_HOVER)])
    s.configure("Ghost.TButton", background=SURFACE, foreground=MUTED, padding=(8, 4),
                bordercolor=SURFACE, lightcolor=SURFACE, darkcolor=SURFACE)
    s.map("Ghost.TButton", background=[("active", HOVER)], foreground=[("active", TEXT), ("disabled", FAINT)],
          bordercolor=[("active", HOVER)], lightcolor=[("active", HOVER)], darkcolor=[("active", HOVER)])

    # 입력창
    field = dict(fieldbackground=SURFACE, foreground=TEXT, bordercolor=BORDER_STRONG,
                 lightcolor=SURFACE, darkcolor=SURFACE, padding=(8, 6), insertcolor=TEXT)
    s.configure("TEntry", **field)
    s.map("TEntry", bordercolor=[("focus", ACCENT)], lightcolor=[("focus", ACCENT)],
          fieldbackground=[("disabled", HOVER)])
    s.configure("TCombobox", **field, background=SURFACE, arrowcolor=MUTED, arrowsize=13)
    s.map("TCombobox", bordercolor=[("focus", ACCENT)], lightcolor=[("focus", ACCENT)],
          fieldbackground=[("readonly", SURFACE), ("disabled", HOVER)],
          background=[("active", HOVER), ("readonly", SURFACE)], arrowcolor=[("active", ACCENT)],
          selectbackground=[("readonly", SURFACE)], selectforeground=[("readonly", TEXT)])

    s.configure("TSpinbox", **field, background=SURFACE, arrowcolor=MUTED)
    s.map("TSpinbox", bordercolor=[("focus", ACCENT)], lightcolor=[("focus", ACCENT)])

    # 체크박스
    for prefix, bg in (("", BG), ("Card.", SURFACE)):
        s.configure(f"{prefix}TCheckbutton", background=bg, foreground=TEXT, indicatorbackground=SURFACE,
                    indicatorforeground=ACCENT, indicatormargin=(0, 0, 6, 0), focusthickness=0,
                    upperbordercolor=BORDER_STRONG, lowerbordercolor=BORDER_STRONG)
        s.map(f"{prefix}TCheckbutton", background=[("active", bg)],
              indicatorbackground=[("selected", ACCENT_SOFT), ("active", HOVER)])

    # 목록(트리)
    s.configure("Treeview", background=SURFACE, fieldbackground=SURFACE, foreground=TEXT, rowheight=28,
                bordercolor=SURFACE, lightcolor=SURFACE, darkcolor=SURFACE, borderwidth=0, font=FONTS["body"])
    s.map("Treeview", background=[("selected", ACCENT_SOFT)], foreground=[("selected", TEXT)])
    s.configure("Treeview.Heading", background=SURFACE, foreground=MUTED, font=FONTS["small_b"], relief="flat",
                padding=(6, 6), bordercolor=BORDER, lightcolor=SURFACE, darkcolor=BORDER)
    s.map("Treeview.Heading", background=[("active", HOVER)])
    s.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])

    # 스크롤바: 화살표 없는 얇은 막대
    for orient in ("Vertical", "Horizontal"):
        s.layout(f"{orient}.TScrollbar", [(f"{orient}.Scrollbar.trough", {"sticky": "nswe", "children": [
            (f"{orient}.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
        s.configure(f"{orient}.TScrollbar", troughcolor=SURFACE, background=THUMB, bordercolor=SURFACE,
                    lightcolor=THUMB, darkcolor=THUMB, gripcount=0, arrowsize=10, relief="flat")
        s.map(f"{orient}.TScrollbar", background=[("active", THUMB_HOVER)],
              lightcolor=[("active", THUMB_HOVER)], darkcolor=[("active", THUMB_HOVER)])

    s.configure("TProgressbar", troughcolor=TROUGH, background=ACCENT_BTN, bordercolor=TROUGH,
                lightcolor=ACCENT_BTN, darkcolor=ACCENT_BTN, thickness=6)
    s.configure("TSeparator", background=BORDER, lightcolor=BORDER, darkcolor=BORDER, bordercolor=BORDER)
    s.configure("TPanedwindow", background=BG)
    s.configure("Sash", sashthickness=10, gripcount=0, background=BG, lightcolor=BG, bordercolor=BG)
    s.configure("TLabelframe", background=SURFACE, bordercolor=BORDER, relief="solid", padding=12)
    s.configure("TLabelframe.Label", background=SURFACE, foreground=MUTED, font=FONTS["small_b"])
    for sub in (False, True):
        bg = SUBTLE if sub else SURFACE
        s.configure(f"Slim{'Subtle' if sub else ''}.Vertical.TScrollbar", troughcolor=bg, bordercolor=bg)
    _refresh(root)
    return FONTS


_styled: list = []            # style_text()로 꾸민 위젯과 옵션
_hooks: list = []             # 모드가 바뀌면 다시 불러야 하는 색 설정(태그 등)


def on_change(fn):
    """모드가 바뀔 때마다 fn()을 다시 부른다(지금도 한 번 부름)."""
    _hooks.append(fn)
    fn()
    return fn


def _refresh(root):
    """이미 만들어진 클래식 위젯(Text, Listbox, Menu, 콤보 목록, 창 바탕)을 현재 모드로 다시 칠한다."""
    for w, kw in list(_styled):
        try:
            if w.winfo_exists():
                _paint(w, **kw)
                continue
        except tk.TclError:
            pass
        _styled.remove((w, kw))
    for fn in list(_hooks):
        try:
            fn()
        except tk.TclError:
            _hooks.remove(fn)

    def walk(w):
        try:
            if isinstance(w, (tk.Tk, tk.Toplevel)):
                w.configure(background=BG)
                _title_bar(w)
            elif isinstance(w, tk.Menu):
                w.configure(background=SURFACE, foreground=TEXT, activebackground=ACCENT_SOFT,
                            activeforeground=TEXT, relief="flat")
            elif isinstance(w, ttk.Combobox):
                pop = w.tk.call("ttk::combobox::PopdownWindow", w)
                w.tk.call(f"{pop}.f.l", "configure", "-background", SURFACE, "-foreground", TEXT,
                          "-selectbackground", ACCENT_SOFT, "-selectforeground", TEXT)
        except tk.TclError:
            pass
        for c in w.winfo_children():
            walk(c)
    walk(root)


def set_mode(root: tk.Misc, mode: str):
    apply(root, mode)


def style_text(w: tk.Misc, *, subtle: bool = False, font: tuple | None = None, pad: tuple = (12, 10)):
    """tk.Text / ScrolledText / Listbox를 카드 느낌으로 맞춘다(모드가 바뀌면 자동으로 다시 칠함)."""
    kw = dict(subtle=subtle, font=font, pad=pad)
    _paint(w, **kw)
    _styled.append((w, kw))
    frame = getattr(w, "frame", None)  # ScrolledText 바깥 틀
    old = getattr(w, "vbar", None)
    if frame is not None and old is not None and not isinstance(old, ttk.Scrollbar):
        sb = ttk.Scrollbar(frame, orient="vertical", command=w.yview,
                           style=f"Slim{'Subtle' if subtle else ''}.Vertical.TScrollbar")
        old.destroy()
        tk.Pack.pack_forget(w)
        sb.pack(side="right", fill="y")
        tk.Pack.pack_configure(w, side="left", fill="both", expand=True)
        w.configure(yscrollcommand=sb.set)
        w.vbar = sb
    return w


def _paint(w, subtle: bool, font, pad):
    bg = SUBTLE if subtle else SURFACE
    opts = dict(background=bg, foreground=TEXT, relief="flat", borderwidth=0, highlightthickness=1,
                highlightbackground=BORDER, highlightcolor=ACCENT, selectbackground=ACCENT_SOFT,
                selectforeground=TEXT, font=font or FONTS.get("text", ("TkDefaultFont", 11)))
    if isinstance(w, tk.Text):
        opts.update(insertbackground=TEXT, padx=pad[0], pady=pad[1], insertwidth=2, spacing1=2, spacing3=2)
    if isinstance(w, tk.Listbox):
        opts.update(activestyle="none")
    w.configure(**opts)
    frame = getattr(w, "frame", None)
    if frame is not None:
        frame.configure(background=bg, highlightthickness=0, borderwidth=0)


def card(parent, padding=14, **kw) -> ttk.Frame:
    return ttk.Frame(parent, style="Card.TFrame", padding=padding, **kw)
