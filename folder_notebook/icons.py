"""외부 이미지 파일 없이 16x16 아이콘을 그린다(폐쇄망 exe에 그대로 포함)."""
import tkinter as tk

COLORS = {
    "doc": "#2b579a", "pdf": "#d93025", "sheet": "#217346", "slide": "#d24726",
    "hwp": "#1a8fd6", "text": "#6b7280", "other": "#6b7280",
}


def _img(root):
    im = tk.PhotoImage(master=root, width=16, height=16)
    return im


def _rect(im, color, x1, y1, x2, y2):
    im.put(color, to=(x1, y1, x2, y2))


def page(root, color):
    im = _img(root)
    _rect(im, "#9ca3af", 2, 0, 14, 16)       # 테두리
    _rect(im, "#ffffff", 3, 1, 13, 15)       # 종이
    _rect(im, color, 3, 1, 13, 5)            # 색 띠
    for y in (7, 9, 11, 13):
        _rect(im, "#c7cbd1", 5, y, 11, y + 1)  # 글줄
    return im


def folder(root):
    im = _img(root)
    _rect(im, "#d9a400", 1, 3, 7, 5)
    _rect(im, "#f5c542", 1, 5, 15, 14)
    _rect(im, "#e0ae1e", 1, 13, 15, 14)
    return im


def image(root):
    im = _img(root)
    _rect(im, "#4b8b3b", 1, 2, 15, 14)
    _rect(im, "#bfe3ff", 2, 3, 14, 13)
    _rect(im, "#ffd23f", 10, 4, 13, 7)
    for i in range(6):
        _rect(im, "#3f9b4a", 2 + i, 12 - i, 9 - i // 2, 13)
        _rect(im, "#2f7d3a", 7 + i, 13 - i // 2 - 2, 14, 13)
    return im


def video(root):
    im = _img(root)
    _rect(im, "#5b3fa0", 1, 2, 15, 14)
    for i in range(4):
        _rect(im, "#ffffff", 6 + i, 4 + i, 7 + i, 12 - i)  # 재생(▶) 삼각형
    return im


def lock(root):
    """DRM 파일용 자물쇠."""
    im = _img(root)
    _rect(im, "#6b7280", 4, 1, 12, 3)        # 고리 윗부분
    _rect(im, "#6b7280", 4, 1, 6, 8)
    _rect(im, "#6b7280", 10, 1, 12, 8)
    _rect(im, "#e8a317", 2, 7, 14, 15)       # 몸통
    _rect(im, "#b77c06", 2, 14, 14, 15)
    _rect(im, "#4b3500", 7, 9, 9, 13)        # 열쇠 구멍
    return im


def make_all(root) -> dict:
    icons = {k: page(root, c) for k, c in COLORS.items()}
    icons.update(folder=folder(root), image=image(root), video=video(root), drm=lock(root))
    return icons
