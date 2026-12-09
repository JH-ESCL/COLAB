"""모던 플랫 테마 (표준 tkinter/ttk만 사용, 추가 설치 없음).

밝은 회색 바탕 위에 흰색 카드, 인디고 강조색, 납작한 버튼과 넉넉한 입력창.
apply(root)를 한 번 부르고, tk.Text/Listbox 같은 클래식 위젯은 style_text()로 맞춘다.
"""
from __future__ import annotations

import os
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

# ---- 색상
BG = "#F3F4F8"          # 창 바탕
SURFACE = "#FFFFFF"     # 카드
SUBTLE = "#F8F9FC"      # 카드 안 옅은 면(뷰어 등)
BORDER = "#E2E5EE"
BORDER_STRONG = "#CDD2DE"
TEXT = "#1E2433"
MUTED = "#6B7385"
FAINT = "#A3A9B8"
ACCENT = "#4F46E5"
ACCENT_HOVER = "#4338CA"
ACCENT_PRESSED = "#3730A3"
ACCENT_SOFT = "#EEF0FF"
ACCENT_SOFT_HOVER = "#E0E3FF"
HOVER = "#F1F3F8"
DANGER = "#DC2626"
WARN = "#B45309"
DRM = "#8A6D3B"

FONTS: dict[str, tuple] = {}


def _family(root) -> str:
    if os.name == "nt":
        return "Malgun Gothic"
    have = set(tkfont.families(root))
    for f in ("Pretendard", "Noto Sans CJK KR", "Noto Sans KR", "NanumGothic", "Apple SD Gothic Neo"):
        if f in have:
            return f
    return "TkDefaultFont"


def apply(root: tk.Misc) -> dict[str, tuple]:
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
          background=[("disabled", SURFACE), ("pressed", BORDER), ("active", HOVER)],
          foreground=[("disabled", FAINT)],
          bordercolor=[("focus", ACCENT), ("disabled", BORDER)],
          lightcolor=[("pressed", BORDER), ("active", HOVER)], darkcolor=[("pressed", BORDER), ("active", HOVER)])
    s.configure("Accent.TButton", background=ACCENT, foreground="#FFFFFF", font=FONTS["body_b"],
                padding=(18, 8), bordercolor=ACCENT, lightcolor=ACCENT, darkcolor=ACCENT)
    s.map("Accent.TButton",
          background=[("disabled", "#C7CBF5"), ("pressed", ACCENT_PRESSED), ("active", ACCENT_HOVER)],
          foreground=[("disabled", "#FFFFFF")],
          bordercolor=[("disabled", "#C7CBF5"), ("pressed", ACCENT_PRESSED), ("active", ACCENT_HOVER)],
          lightcolor=[("disabled", "#C7CBF5"), ("pressed", ACCENT_PRESSED), ("active", ACCENT_HOVER)],
          darkcolor=[("disabled", "#C7CBF5"), ("pressed", ACCENT_PRESSED), ("active", ACCENT_HOVER)])
    s.configure("Soft.TButton", background=ACCENT_SOFT, foreground=ACCENT, font=FONTS["body_b"],
                padding=(10, 6), bordercolor=ACCENT_SOFT, lightcolor=ACCENT_SOFT, darkcolor=ACCENT_SOFT)
    s.map("Soft.TButton",
          background=[("disabled", HOVER), ("pressed", "#D2D6FF"), ("active", ACCENT_SOFT_HOVER)],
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
        s.configure(f"{orient}.TScrollbar", troughcolor=SURFACE, background="#D5D9E3", bordercolor=SURFACE,
                    lightcolor="#D5D9E3", darkcolor="#D5D9E3", gripcount=0, arrowsize=10, relief="flat")
        s.map(f"{orient}.TScrollbar", background=[("active", "#B9BFCD")],
              lightcolor=[("active", "#B9BFCD")], darkcolor=[("active", "#B9BFCD")])

    s.configure("TProgressbar", troughcolor="#E6E8F0", background=ACCENT, bordercolor="#E6E8F0",
                lightcolor=ACCENT, darkcolor=ACCENT, thickness=6)
    s.configure("TSeparator", background=BORDER, lightcolor=BORDER, darkcolor=BORDER, bordercolor=BORDER)
    s.configure("TPanedwindow", background=BG)
    s.configure("Sash", sashthickness=10, gripcount=0, background=BG, lightcolor=BG, bordercolor=BG)
    s.configure("TLabelframe", background=SURFACE, bordercolor=BORDER, relief="solid", padding=12)
    s.configure("TLabelframe.Label", background=SURFACE, foreground=MUTED, font=FONTS["small_b"])
    return FONTS


def style_text(w: tk.Misc, *, subtle: bool = False, font: tuple | None = None, pad: tuple = (12, 10)):
    """tk.Text / ScrolledText / Listbox를 카드 느낌으로 맞춘다."""
    bg = SUBTLE if subtle else SURFACE
    opts = dict(background=bg, foreground=TEXT, relief="flat", borderwidth=0, highlightthickness=1,
                highlightbackground=BORDER, highlightcolor=ACCENT, selectbackground=ACCENT_SOFT,
                selectforeground=TEXT, font=font or FONTS.get("text", ("TkDefaultFont", 11)))
    if isinstance(w, tk.Text):
        opts.update(insertbackground=TEXT, padx=pad[0], pady=pad[1], insertwidth=2, spacing1=2, spacing3=2)
    if isinstance(w, tk.Listbox):
        opts.update(activestyle="none")
    w.configure(**opts)
    frame = getattr(w, "frame", None)  # ScrolledText 바깥 틀
    if frame is not None:
        frame.configure(background=bg, highlightthickness=0, borderwidth=0)
        old = getattr(w, "vbar", None)
        if old is not None and not isinstance(old, ttk.Scrollbar):
            style = f"Slim{'Subtle' if subtle else ''}.Vertical.TScrollbar"
            ttk.Style(w).configure(style, troughcolor=bg, bordercolor=bg)
            sb = ttk.Scrollbar(frame, orient="vertical", command=w.yview, style=style)
            old.destroy()
            tk.Pack.pack_forget(w)
            sb.pack(side="right", fill="y")
            tk.Pack.pack_configure(w, side="left", fill="both", expand=True)
            w.configure(yscrollcommand=sb.set)
            w.vbar = sb
    return w


def card(parent, padding=14, **kw) -> ttk.Frame:
    return ttk.Frame(parent, style="Card.TFrame", padding=padding, **kw)
