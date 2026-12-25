#!/usr/bin/env python3
"""고래 레이더 PWA 아이콘 생성기 (Pillow 사용, 한 번만 실행하면 됨).

  python scripts/generate_icons.py
  → public/icons/icon-192.png, icon-512.png, icon-maskable-512.png, apple-touch-icon.png, icon.svg
"""
from __future__ import annotations

from pathlib import Path
import math

from PIL import Image, ImageDraw, ImageFilter

PUBLIC_ICONS = Path(__file__).resolve().parent.parent / "public" / "icons"


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def draw_icon(size: int, maskable: bool = False) -> Image.Image:
    scale = 4  # 슈퍼샘플링
    S = size * scale
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # 배경: 위→아래 남색 그라데이션 (둥근 사각형, maskable 이면 꽉 채움)
    top, bottom = (16, 24, 46), (10, 69, 122)
    grad = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad)
    for y in range(S):
        gd.line([(0, y), (S, y)], fill=lerp(top, bottom, y / max(1, S - 1)) + (255,))
    radius = int(S * (0.0 if maskable else 0.22))
    mask = Image.new("L", (S, S), 0)
    md = ImageDraw.Draw(mask)
    if radius > 0:
        md.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius, fill=255)
    else:
        md.rectangle([0, 0, S - 1, S - 1], fill=255)
    img.paste(grad, (0, 0), mask)
    draw = ImageDraw.Draw(img)

    # 레이더 동심원 (오른쪽 위 중심에서 퍼지는 호)
    ring_cx, ring_cy = int(S * (0.74 if not maskable else 0.74)), int(S * (0.26 if not maskable else 0.26))
    for i, frac in enumerate((0.20, 0.34, 0.48)):
        r = int(S * frac)
        col = (94, 234, 212, 150 - i * 30)
        draw.ellipse([ring_cx - r, ring_cy - r, ring_cx + r, ring_cy + r], outline=col, width=max(2, int(S * 0.012)))

    # 고래 몸통 (안전 영역 고려해 가운데보다 약간 아래)
    cx, cy = S * 0.50, S * (0.56 if not maskable else 0.56)
    body_w, body_h = S * (0.56 if not maskable else 0.50), S * (0.30 if not maskable else 0.27)
    white = (244, 248, 255, 255)
    pale = (186, 214, 255, 255)
    # 몸통: 타원
    draw.ellipse([cx - body_w / 2, cy - body_h / 2, cx + body_w / 2, cy + body_h / 2], fill=white)
    # 꼬리 (오른쪽 위로 솟은 꼬리지느러미)
    tail_base_x = cx + body_w * 0.40
    tail_base_y = cy - body_h * 0.05
    draw.polygon([
        (tail_base_x, tail_base_y),
        (cx + body_w * 0.62, cy - body_h * 0.62),
        (cx + body_w * 0.70, cy - body_h * 0.10),
        (cx + body_w * 0.56, cy - body_h * 0.02),
    ], fill=white)
    draw.polygon([
        (tail_base_x, tail_base_y + body_h * 0.10),
        (cx + body_w * 0.66, cy + body_h * 0.32),
        (cx + body_w * 0.54, cy + body_h * 0.20),
    ], fill=white)
    # 배 부분 음영
    belly = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    bd = ImageDraw.Draw(belly)
    bd.ellipse([cx - body_w * 0.42, cy + body_h * 0.02, cx + body_w * 0.36, cy + body_h * 0.46], fill=(10, 60, 110, 90))
    img.alpha_composite(belly.filter(ImageFilter.GaussianBlur(S * 0.012)))
    draw = ImageDraw.Draw(img)
    # 눈
    eye_r = S * 0.016
    ex, ey = cx - body_w * 0.30, cy - body_h * 0.08
    draw.ellipse([ex - eye_r, ey - eye_r, ex + eye_r, ey + eye_r], fill=(12, 30, 60, 255))
    # 분수 (물줄기)
    sp_x, sp_y = cx - body_w * 0.10, cy - body_h * 0.50
    for dx, dy, rr in ((0, 0, 0.018), (-0.035, -0.03, 0.014), (0.035, -0.03, 0.014)):
        r = S * rr
        draw.ellipse([sp_x + S * dx - r, sp_y + S * dy - r, sp_x + S * dx + r, sp_y + S * dy + r], fill=pale)
    # 배경 물결 두 줄 (부드러운 사인 곡선)
    for i, yy in enumerate((0.755, 0.805)):
        y = S * yy
        pts = []
        step = max(1, S // 120)
        for k in range(0, S + 1, step):
            pts.append((k, y + S * 0.016 * math.sin(k / S * math.pi * 8 + i * 1.2)))
        draw.line(pts, fill=(94, 234, 212, 130 - i * 45), width=max(2, int(S * 0.009)))

    return img.resize((size, size), Image.LANCZOS)


SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" role="img" aria-label="고래 레이더">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#10182e"/><stop offset="1" stop-color="#0a457a"/>
    </linearGradient>
  </defs>
  <rect width="512" height="512" rx="112" fill="url(#bg)"/>
  <circle cx="379" cy="133" r="102" fill="none" stroke="#5eead4" stroke-opacity=".55" stroke-width="6"/>
  <circle cx="379" cy="133" r="71" fill="none" stroke="#5eead4" stroke-opacity=".40" stroke-width="5"/>
  <circle cx="379" cy="133" r="38" fill="none" stroke="#5eead4" stroke-opacity=".28" stroke-width="5"/>
  <ellipse cx="256" cy="287" rx="143" ry="77" fill="#f4f8ff"/>
  <polygon points="313,283 334,238 358,278 343,290" fill="#f4f8ff"/>
  <polygon points="313,296 345,317 332,306" fill="#f4f8ff"/>
  <ellipse cx="243" cy="299" rx="52" ry="30" fill="#0a3c6e" fill-opacity=".35"/>
  <circle cx="213" cy="281" r="8" fill="#0c1e3c"/>
  <circle cx="242" cy="249" r="9" fill="#bad6ff"/>
  <circle cx="224" cy="234" r="7" fill="#bad6ff"/>
  <circle cx="260" cy="234" r="7" fill="#bad6ff"/>
  <path d="M56 380 q32 -16 64 0 t64 0 t64 0 t64 0 t64 0 t64 0" fill="none" stroke="#5eead4" stroke-opacity=".5" stroke-width="7"/>
</svg>
"""


def main() -> None:
    PUBLIC_ICONS.mkdir(parents=True, exist_ok=True)
    outputs = {
        "icon-192.png": draw_icon(192),
        "icon-512.png": draw_icon(512),
        "icon-maskable-512.png": draw_icon(512, maskable=True),
        "apple-touch-icon.png": draw_icon(180, maskable=True),
    }
    for name, im in outputs.items():
        im.save(PUBLIC_ICONS / name, "PNG", optimize=True)
    (PUBLIC_ICONS / "icon.svg").write_text(SVG, encoding="utf-8")
    print("generated:", ", ".join(list(outputs.keys()) + ["icon.svg"]))


if __name__ == "__main__":
    main()
