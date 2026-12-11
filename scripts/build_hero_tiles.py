#!/usr/bin/env python3
"""Cut the LiDAR review sheets into hero tiles with the coordinates removed.

Each sheet row has: wide hillshade, close hillshade, W-E section, S-N section.
The only place coordinates appear is the title above the wide hillshade; tiles
are cropped inside the image frames, so no title text is kept. Section plots
keep their own titles (axis description only).

Run:  python3 scripts/build_hero_tiles.py DIR_WITH_PAGE_JPEGS   (pg-000.jpg ...)
The source PDF is private and is not in the repository.
"""
import sys
from pathlib import Path
from PIL import Image

OUT = Path(__file__).resolve().parent.parent / "portfolio" / "assets" / "hero"
K = 1.2            # page images are 1224 px wide; measurements below are at 1020 px
PITCH = 231.55
SITES = 41         # every row on all seven pages
WITH_SECTIONS = 14


def main(src):
    OUT.mkdir(parents=True, exist_ok=True)
    pages = sorted(Path(src).glob("pg-*.jpg"))
    for n in range(SITES):
        im = Image.open(pages[n // 6]).convert("RGB")
        r = n % 6
        top, bot = (30 + PITCH * r) * K, (220 + PITCH * r) * K
        for tag, x0, x1 in (("a", 26, 216), ("b", 284, 474)):
            t = im.crop((int(x0 * K), int(top), int(x1 * K), int(bot))).convert("L").resize((220, 220), Image.LANCZOS)
            # keep the red cross: paste colour back where the source is strongly red
            c = im.crop((int(x0 * K), int(top), int(x1 * K), int(bot))).resize((220, 220), Image.LANCZOS)
            out = Image.merge("RGB", (t, t, t))
            px, cp = out.load(), c.load()
            for y in range(220):
                for x in range(220):
                    R, G, B = cp[x, y]
                    if R > 150 and G < 90 and B < 90:
                        px[x, y] = (255, 70, 60)
            out.save(OUT / f"s{n + 1:02d}-{tag}.jpg", quality=80)
        if n < WITH_SECTIONS:
            s = im.crop((int(497 * K), int((11 + PITCH * r) * K), int(1012 * K), int((239 + PITCH * r) * K)))
            s.save(OUT / f"s{n + 1:02d}-x.jpg", quality=86)
    print("wrote", len(list(OUT.glob("*.jpg"))), "files to", OUT)


if __name__ == "__main__":
    main(sys.argv[1])
