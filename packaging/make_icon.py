"""產生程式圖示（iphone_converter/assets/icon.png 與 icon.ico）。

需要 Pillow：pip install pillow。一般不用重跑，圖示已經放在專案裡。
"""

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "iphone_converter" / "assets"
SIZE = 1024  # 先畫大圖再縮小，邊緣比較平滑


def draw() -> Image.Image:
    # 藍 → 紫的漸層圓角方塊
    gradient = Image.new("RGBA", (SIZE, SIZE))
    top, bottom = (41, 128, 255), (122, 72, 230)
    px = gradient.load()
    for y in range(SIZE):
        t = y / (SIZE - 1)
        color = tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,)
        for x in range(SIZE):
            px[x, y] = color
    mask = Image.new("L", (SIZE, SIZE), 0)
    margin = int(SIZE * 0.06)
    ImageDraw.Draw(mask).rounded_rectangle(
        (margin, margin, SIZE - margin, SIZE - margin), radius=int(SIZE * 0.22), fill=255)
    icon = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    icon.paste(gradient, (0, 0), mask)

    d = ImageDraw.Draw(icon)
    # 白色播放鍵
    cx, cy, r = SIZE * 0.53, SIZE * 0.5, SIZE * 0.26
    d.polygon([(cx - r * 0.75, cy - r), (cx - r * 0.75, cy + r), (cx + r, cy)], fill=(255, 255, 255, 255))
    # 右下角三個小圓點，表示「轉換中」
    for i, scale in enumerate((0.045, 0.06, 0.075)):
        x = SIZE * (0.62 + i * 0.09)
        y = SIZE * 0.80
        rr = SIZE * scale / 2
        d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=(255, 255, 255, 200 + i * 25))
    return icon


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    icon = draw()
    icon.resize((256, 256), Image.LANCZOS).save(ASSETS / "icon.png", optimize=True)
    icon.save(ASSETS / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("已產生", ASSETS / "icon.png", "與", ASSETS / "icon.ico")


if __name__ == "__main__":
    main()
