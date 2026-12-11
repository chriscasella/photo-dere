"""Draw the app icon (a stack of two photo prints) and save .ico + favicon.

Run: backend/.venv/Scripts/python packaging/make_icon.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
S = 1024  # draw large, downscale for crisp small sizes


def draw() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    def print_card(box, angle, fill_photo):
        card = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        cd = ImageDraw.Draw(card)
        x0, y0, x1, y1 = box
        cd.rounded_rectangle((x0 + 18, y0 + 24, x1 + 18, y1 + 24), 40, fill=(0, 0, 0, 70))  # shadow
        cd.rounded_rectangle(box, 40, fill=(250, 247, 240, 255), outline=(60, 50, 40, 255), width=10)
        m = 70
        inner = (x0 + m, y0 + m, x1 - m, y1 - m * 2.4)
        cd.rectangle(inner, fill=fill_photo)
        # A simple landscape: sun and hills, in sepia.
        ix0, iy0, ix1, iy1 = inner
        w, h = ix1 - ix0, iy1 - iy0
        cd.ellipse((ix0 + w * 0.62, iy0 + h * 0.12, ix0 + w * 0.82, iy0 + h * 0.12 + w * 0.2), fill=(245, 214, 150, 255))
        cd.polygon([(ix0, iy1), (ix0 + w * 0.35, iy0 + h * 0.45), (ix0 + w * 0.7, iy1)], fill=(112, 84, 56, 255))
        cd.polygon([(ix0 + w * 0.4, iy1), (ix0 + w * 0.72, iy0 + h * 0.58), (ix1, iy1)], fill=(140, 108, 74, 255))
        return card.rotate(angle, resample=Image.Resampling.BICUBIC, center=(S / 2, S / 2))

    img.alpha_composite(print_card((170, 150, 830, 820), 12, (196, 170, 130, 255)))
    img.alpha_composite(print_card((190, 200, 850, 870), -6, (31, 95, 139, 255)))
    return img


def main() -> None:
    img = draw()
    assets = ROOT / "packaging" / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    img.save(assets / "app.ico", sizes=sizes)
    img.resize((512, 512), Image.Resampling.LANCZOS).save(assets / "app.png")
    public = ROOT / "frontend" / "public"
    public.mkdir(exist_ok=True)
    img.save(public / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])


if __name__ == "__main__":
    main()
