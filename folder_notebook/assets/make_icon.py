"""FolderNotebook 아이콘 생성기: 인디고 둥근 사각형 + 펼친 노트 + AI 반짝임.  python make_icon.py"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
S = 1024


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(len(a)))


def hexrgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def sparkle(d, cx, cy, r, fill, thin=0.28):
    """네 갈래 반짝임 별."""
    k = r * thin
    pts = [(cx, cy - r), (cx + k, cy - k), (cx + r, cy), (cx + k, cy + k),
           (cx, cy + r), (cx - k, cy + k), (cx - r, cy), (cx - k, cy - k)]
    d.polygon(pts, fill=fill)


def draw(simple=False) -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    # 바탕: 대각선 그라데이션 둥근 사각형
    grad = Image.new("RGBA", (S, S))
    gp = grad.load()
    c1, c2 = hexrgb("#7C7FF7"), hexrgb("#3F33C9")
    for y in range(S):
        for x in range(0, S, 4):
            col = lerp(c1, c2, (x + y) / (2 * S)) + (255,)
            for dx in range(4):
                gp[x + dx, y] = col
    mask = Image.new("L", (S, S), 0)
    m = 0 if simple else 40  # 작은 크기에서는 바탕을 꽉 채워 또렷하게
    ImageDraw.Draw(mask).rounded_rectangle((m, m, S - m, S - m), radius=200 if simple else 230, fill=255)
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)

    # 그림자
    sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((250, 275, 735, 825), radius=60, fill=(20, 10, 80, 110))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(28)))
    d = ImageDraw.Draw(img)

    # 노트: 뒤 페이지 + 앞 페이지(왼쪽 책등)
    d.rounded_rectangle((292, 222, 742, 782), radius=56, fill=(214, 217, 255, 255))
    d.rounded_rectangle((252, 252, 702, 812), radius=56, fill=(255, 255, 255, 255))
    d.rounded_rectangle((252, 252, 352, 812), radius=56, fill=(224, 227, 255, 255))
    d.rectangle((320, 252, 352, 812), fill=(224, 227, 255, 255))
    ink = hexrgb("#4F46E5") + (255,)
    soft = hexrgb("#C7CBF5") + (255,)
    if simple:
        for i, w in enumerate((250, 200)):
            y = 470 + i * 120
            d.rounded_rectangle((400, y, 400 + w, y + 46), radius=23, fill=soft)
    else:
        # 제목 줄 + 본문 줄
        d.rounded_rectangle((400, 330, 600, 372), radius=21, fill=ink)
        for i, w in enumerate((240, 200, 240, 150)):
            y = 440 + i * 82
            d.rounded_rectangle((400, y, 400 + w, y + 30), radius=15, fill=soft)
        # 인용 표시(출처 번호 느낌)
        d.rounded_rectangle((560, 676, 640, 716), radius=12, fill=ink)
    # AI 반짝임
    sparkle(d, 742, 262, 150 if not simple else 175, (255, 196, 61, 255))
    sparkle(d, 742, 262, 70 if not simple else 80, (255, 236, 170, 255))
    if not simple:
        sparkle(d, 860, 420, 52, (255, 255, 255, 235))
    return img


def main():
    big = draw()
    small = draw(simple=True)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    frames = [(small if s <= 32 else big).resize((s, s), Image.LANCZOS) for s in sizes]
    big.resize((256, 256), Image.LANCZOS).save(HERE / "icon.png")
    small.resize((64, 64), Image.LANCZOS).save(HERE / "icon_small.png")
    frames[-1].save(HERE / "icon.ico", sizes=[(s, s) for s in sizes], append_images=frames[:-1])
    # 미리보기
    prev = Image.new("RGBA", (sum(sizes) + 20 * len(sizes) + 20, 300), (243, 244, 248, 255))
    x = 20
    for s, f in zip(sizes, frames):
        prev.alpha_composite(f, (x, 280 - s))
        x += s + 20
    prev.save(HERE / "icon_preview.png")
    print("ok")


if __name__ == "__main__":
    main()
