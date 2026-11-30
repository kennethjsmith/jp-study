"""Draw the app icon: 語 with ご furigana over a half-filled karaoke bar, on a night-indigo squircle.

usage: uv run --with pillow python app/make_icon.py app/AppIcon.png
"""
import sys

from PIL import Image, ImageDraw, ImageFilter, ImageFont

S = 1024
W6 = "/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc"
W8 = "/System/Library/Fonts/ヒラギノ角ゴシック W8.ttc"


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

# macOS icon grid: 824px body centred, with a soft drop shadow
box = (100, 100, 924, 924)
radius = 185
shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
ImageDraw.Draw(shadow).rounded_rectangle((100, 118, 924, 942), radius, fill=(0, 0, 0, 120))
img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(18)))

grad = Image.new("RGBA", (S, S))
gd = ImageDraw.Draw(grad)
top, bottom = (58, 52, 128), (16, 18, 44)
for y in range(S):
    gd.line([(0, y), (S, y)], fill=lerp(top, bottom, y / S) + (255,))
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle(box, radius, fill=255)
img.paste(grad, (0, 0), mask)

# faint inner highlight along the top edge
hl = Image.new("RGBA", (S, S), (0, 0, 0, 0))
ImageDraw.Draw(hl).rounded_rectangle((104, 104, 920, 920), radius - 4, outline=(255, 255, 255, 38), width=4)
img.alpha_composite(hl)

d = ImageDraw.Draw(img)
kanji = ImageFont.truetype(W8, 430)
ruby = ImageFont.truetype(W6, 120)
cx = S // 2

# 語 (main character)
bb = d.textbbox((0, 0), "語", font=kanji)
kw, kh = bb[2] - bb[0], bb[3] - bb[1]
ky = 360
d.text((cx - kw / 2 - bb[0], ky - bb[1]), "語", font=kanji, fill=(255, 255, 255, 255))

# ご furigana above, in gold
rb = d.textbbox((0, 0), "ご", font=ruby)
rw = rb[2] - rb[0]
d.text((cx - rw / 2 - rb[0], 205 - rb[1]), "ご", font=ruby, fill=(255, 209, 102, 255))

# karaoke bar under the character: coral fill partway, the rest dim
bar_y, bar_h = ky + kh + 52, 34
x0, x1 = cx - kw / 2, cx + kw / 2
bar = Image.new("RGBA", (S, S), (0, 0, 0, 0))  # separate layer so the translucent track blends instead of punching a hole
bd = ImageDraw.Draw(bar)
bd.rounded_rectangle((x0, bar_y, x1, bar_y + bar_h), bar_h // 2, fill=(255, 255, 255, 55))
img.alpha_composite(bar)
d.rounded_rectangle((x0, bar_y, x0 + (x1 - x0) * 0.62, bar_y + bar_h), bar_h // 2, fill=(255, 107, 107, 255))

img.save(sys.argv[1] if len(sys.argv) > 1 else "AppIcon.png")
