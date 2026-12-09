"""ADDi+ 아이콘: 보라→하늘 그라데이션 둥근 사각형 + 흰 A + 플러스 반짝임.  python make_icon.py"""
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
S = 1024


def draw() -> Image.Image:
    grad = Image.new("RGBA", (S, S))
    a, b = (109, 94, 252), (47, 180, 255)
    px = grad.load()
    for y in range(S):
        for x in range(S):
            t = (x + y) / (2 * S - 2)
            px[x, y] = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3)) + (255,)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((32, 32, S - 32, S - 32), radius=230, fill=255)
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    # 글자 A (외곽 사다리꼴에서 가운데 삼각형을 뺀 모양)
    sc = S / 32
    outer = [(9, 23.5), (14.5, 8.5), (17.5, 8.5), (23, 23.5), (19.6, 23.5), (18.4, 20.2), (13.6, 20.2), (12.4, 23.5)]
    d.polygon([(x * sc, y * sc) for x, y in outer], fill="white")
    inner = [(14.5, 17.4), (17.5, 17.4), (16, 12.9)]
    d.polygon([(x * sc, y * sc) for x, y in inner], fill=None)
    hole = Image.new("L", (S, S), 0)
    ImageDraw.Draw(hole).polygon([(x * sc, y * sc) for x, y in inner], fill=255)
    img.paste(grad, (0, 0), hole)
    # 플러스
    cx, cy, r, w = 24.6 * sc, 7.6 * sc, 2.6 * sc, 1.25 * sc
    d.rounded_rectangle((cx - w / 2, cy - r, cx + w / 2, cy + r), radius=w / 2, fill="white")
    d.rounded_rectangle((cx - r, cy - w / 2, cx + r, cy + w / 2), radius=w / 2, fill="white")
    return img


if __name__ == "__main__":
    im = draw()
    im.resize((256, 256), Image.LANCZOS).save(HERE / "icon.png")
    im.save(HERE / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("ok")
