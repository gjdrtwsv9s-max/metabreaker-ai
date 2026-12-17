"""
Pure-Pillow iPhone 16 Pro / iOS 18 Retina Mockup Engine (786x1704).
Никакого Chromium / Playwright: рендер за ~0.18 сек, < 15 МБ RAM, 0% риска OOM на Render Free.
Поддерживает: Пуши (Lock Screen), Крипто-чеки, Кошельки, Переписки (TG/WA/iMessage), Отзывы (App Store/Trustpilot/WB/Ozon/Avito), Платёжные чеки (Сбер/Т-Банк/Kaspi/Stripe/PayPal).
"""

from __future__ import annotations

import hashlib
import io
import os
import random
import re
from datetime import datetime

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from config import temp_path
from image_gen import find_asset

MW, MH = 786, 1704  # iPhone 16 Pro @2x Retina (393x852 * 2)

_RU_WEEKDAYS = [
    "Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"
]
_RU_MONTHS_GEN = [
    "", "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
]
_RU_MONTHS_SHORT = [
    "", "янв.", "фев.", "мар.", "апр.", "мая", "июн.",
    "июл.", "авг.", "сен.", "окт.", "ноя.", "дек.",
]

_FONT_CACHE: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}
_MASK_CACHE: dict[tuple[int, int, int], Image.Image] = {}


def sf_font(size: int, weight: str = "regular") -> ImageFont.FreeTypeFont:
    key = (weight, max(10, int(size)))
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    order = {
        "bold": ("SF-Pro-Display-Bold.OTF", "SF-Pro-Text-Medium.OTF", "SF-Pro-Text-Regular.OTF"),
        "medium": ("SF-Pro-Text-Medium.OTF", "SF-Pro-Display-Bold.OTF", "SF-Pro-Text-Regular.OTF"),
    }.get(weight, ("SF-Pro-Text-Regular.OTF", "SF-Pro-Text-Medium.OTF", "SF-Pro-Display-Bold.OTF"))
    for fn in order:
        p = find_asset(fn)
        if p:
            try:
                f = ImageFont.truetype(p, key[1])
                _FONT_CACHE[key] = f
                return f
            except Exception:
                pass
    for p in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if weight == "bold" else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "C:/Windows/Fonts/arialbd.ttf" if weight == "bold" else "C:/Windows/Fonts/arial.ttf",
    ):
        if os.path.exists(p):
            try:
                f = ImageFont.truetype(p, key[1])
                _FONT_CACHE[key] = f
                return f
            except Exception:
                pass
    f = ImageFont.load_default()
    _FONT_CACHE[key] = f
    return f


import math


def draw_star(draw: ImageDraw.ImageDraw, cx: float, cy: float, r_outer: float, fill: tuple[int, int, int]) -> None:
    """Рисует идеальную векторную 5-конечную звезду (не зависит от глифов шрифта!)."""
    r_inner = r_outer * 0.42
    pts = []
    for i in range(10):
        ang = math.radians(-90 + i * 36)
        rad = r_outer if i % 2 == 0 else r_inner
        pts.append((cx + rad * math.cos(ang), cy + rad * math.sin(ang)))
    draw.polygon(pts, fill=fill)


def draw_stars_row(
    draw: ImageDraw.ImageDraw,
    x0: float,
    cy: float,
    count: int,
    filled: int,
    r: float,
    gap: float,
    fill_on: tuple[int, int, int],
    fill_off: tuple[int, int, int] = (205, 205, 212),
) -> None:
    for i in range(count):
        draw_star(draw, x0 + r + i * (r * 2 + gap), cy, r, fill_on if i < filled else fill_off)


def blend_rgb(bg: tuple[int, int, int], fg: tuple[int, int, int], alpha: float) -> tuple[int, int, int]:
    a = max(0.0, min(1.0, float(alpha)))
    return (
        int(bg[0] * (1.0 - a) + fg[0] * a),
        int(bg[1] * (1.0 - a) + fg[1] * a),
        int(bg[2] * (1.0 - a) + fg[2] * a),
    )


def text_w(draw: ImageDraw.ImageDraw, txt: str, font) -> int:
    bb = draw.textbbox((0, 0), txt, font=font)
    return bb[2] - bb[0]


def wrap_lines(draw: ImageDraw.ImageDraw, text: str, font, max_w: int, max_lines: int = 8) -> list[str]:
    out: list[str] = []
    for para in (text or "").splitlines() or [""]:
        words = para.split()
        if not words:
            continue
        cur = words[0]
        for w in words[1:]:
            cand = f"{cur} {w}"
            if text_w(draw, cand, font) <= max_w:
                cur = cand
            else:
                out.append(cur)
                cur = w
        out.append(cur)
    if not out:
        out = [text or ""]
    if len(out) > max_lines:
        out = out[:max_lines]
        if len(out[-1]) > 3:
            out[-1] = out[-1][:-2].rstrip() + "…"
    return out


def rounded_mask(w: int, h: int, r: int) -> Image.Image:
    key = (w, h, r)
    if key in _MASK_CACHE:
        return _MASK_CACHE[key]
    m2 = Image.new("L", (w * 2, h * 2), 0)
    ImageDraw.Draw(m2).rounded_rectangle([0, 0, w * 2 - 1, h * 2 - 1], radius=r * 2, fill=255)
    res = m2.resize((w, h), Image.Resampling.LANCZOS)
    if len(_MASK_CACHE) < 80:
        _MASK_CACHE[key] = res
    return res


def make_app_icon(app_name: str, size: int = 76) -> Image.Image:
    raw = (app_name or "Telegram").strip()
    low = raw.lower()
    radius = max(12, int(size * 0.24))

    asset_map = {
        "telegram": "telegram.png", "тг": "telegram.png", "телеграм": "telegram.png", "tg": "telegram.png",
        "sber": "sber.png", "сбер": "sber.png", "сбербанк": "sber.png", "sberbank": "sber.png",
        "binance": "binance.png", "бинанс": "binance.png",
    }
    cand = asset_map.get(low)
    if not cand:
        for k, v in asset_map.items():
            if len(k) >= 3 and k in low:
                cand = v
                break
    if cand:
        p = find_asset(cand)
        if p:
            try:
                im = Image.open(p).convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
                out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
                out.paste(im, (0, 0), rounded_mask(size, size, radius))
                return out
            except Exception:
                pass

    S = size * 2
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    if any(k in low for k in ("т-банк", "тбанк", "t-bank", "tbank", "тиньк", "tinkoff")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(255, 221, 45, 255))
        d.rounded_rectangle([S * 0.22, S * 0.18, S * 0.78, S * 0.74], radius=int(S * 0.14), fill=(22, 22, 26, 255))
        d.polygon([(S * 0.25, S * 0.64), (S * 0.75, S * 0.64), (S * 0.5, S * 0.86)], fill=(22, 22, 26, 255))
        d.text((S // 2, int(S * 0.48)), "Т", fill=(255, 221, 45, 255), font=sf_font(int(S * 0.44), "bold"), anchor="mm")
    elif any(k in low for k in ("альфа", "alfa")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(239, 49, 36, 255))
        d.text((S // 2, int(S * 0.43)), "А", fill=(255, 255, 255, 255), font=sf_font(int(S * 0.52), "bold"), anchor="mm")
        d.rounded_rectangle([S * 0.26, S * 0.72, S * 0.74, S * 0.80], radius=6, fill=(255, 255, 255, 255))
    elif any(k in low for k in ("втб", "vtb")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(10, 40, 150, 255))
        for ry in (0.30, 0.47, 0.64):
            d.rounded_rectangle([S * 0.22, S * ry, S * 0.78, S * (ry + 0.09)], radius=5, fill=(0, 175, 255, 255))
    elif any(k in low for k in ("kaspi", "каспи")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(241, 70, 53, 255))
        d.text((S // 2, int(S * 0.50)), "K", fill=(255, 255, 255, 255), font=sf_font(int(S * 0.54), "bold"), anchor="mm")
    elif any(k in low for k in ("bybit", "байбит")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(18, 20, 24, 255))
        d.text((S // 2, int(S * 0.51)), "BYBIT", fill=(247, 166, 0, 255), font=sf_font(int(S * 0.27), "bold"), anchor="mm")
    elif any(k in low for k in ("ton", "wallet", "кошел")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(0, 152, 234, 255))
        d.polygon([(S * 0.5, S * 0.18), (S * 0.82, S * 0.42), (S * 0.5, S * 0.84), (S * 0.18, S * 0.42)], outline=(255, 255, 255, 255), width=max(6, S // 16))
    elif any(k in low for k in ("trust", "траст")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(5, 76, 255, 255))
        d.polygon([(S * 0.5, S * 0.17), (S * 0.80, S * 0.30), (S * 0.74, S * 0.68), (S * 0.5, S * 0.84), (S * 0.26, S * 0.68), (S * 0.20, S * 0.30)], outline=(255, 255, 255, 255), width=max(6, S // 16))
    elif any(k in low for k in ("stripe", "страйп")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(99, 91, 255, 255))
        d.text((S // 2, int(S * 0.50)), "S", fill=(255, 255, 255, 255), font=sf_font(int(S * 0.56), "bold"), anchor="mm")
    elif any(k in low for k in ("paypal", "пейпал")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(0, 82, 168, 255))
        d.text((S // 2, int(S * 0.50)), "P", fill=(255, 255, 255, 255), font=sf_font(int(S * 0.56), "bold"), anchor="mm")
    elif any(k in low for k in ("whatsapp", "ватсап")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(37, 211, 102, 255))
        d.ellipse([S * 0.20, S * 0.20, S * 0.80, S * 0.80], fill=(255, 255, 255, 255))
        d.text((S // 2, int(S * 0.50)), "W", fill=(37, 211, 102, 255), font=sf_font(int(S * 0.36), "bold"), anchor="mm")
    elif any(k in low for k in ("wb", "wildberries")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(166, 20, 152, 255))
        d.text((S // 2, int(S * 0.51)), "WB", fill=(255, 255, 255, 255), font=sf_font(int(S * 0.40), "bold"), anchor="mm")
    elif any(k in low for k in ("ozon", "озон")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(0, 91, 255, 255))
        d.text((S // 2, int(S * 0.51)), "OZON", fill=(255, 255, 255, 255), font=sf_font(int(S * 0.28), "bold"), anchor="mm")
    else:
        colors = [(37, 99, 235), (16, 185, 129), (124, 58, 237), (234, 88, 12), (219, 39, 119)]
        col = colors[sum(ord(c) for c in raw) % len(colors)]
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(*col, 255))
        d.text((S // 2, int(S * 0.50)), raw[0].upper() if raw else "A", fill=(255, 255, 255, 255), font=sf_font(int(S * 0.50), "bold"), anchor="mm")

    return img.resize((size, size), Image.Resampling.LANCZOS)


def draw_ios_chrome(
    canvas: Image.Image,
    theme: str = "dark",
    left_text: str | None = None,
    battery: int | None = None,
) -> None:
    """Рисует 100% аутентичный iOS 18 Status Bar + Home Indicator (как на реальном скриншоте iPhone 16 Pro)."""
    d = ImageDraw.Draw(canvas)
    batt = max(18, min(99, int(battery))) if battery is not None else random.randint(62, 91)
    fg = (255, 255, 255) if theme == "dark" else (12, 12, 16)
    inv = (14, 14, 18) if theme == "dark" else (255, 255, 255)
    out_c = (165, 168, 176) if theme == "dark" else (142, 145, 154)

    # Левый текст (время в стиле SF Pro Semibold)
    lt = left_text or datetime.now().strftime("%H:%M")
    d.text((66, 36), lt, fill=fg, font=sf_font(31, "bold"))

    # 4 полоски сотовой связи (оригинальная геометрия iOS 18)
    bx0 = 588
    for idx, bh in enumerate((9, 14, 19, 24)):
        x = bx0 + idx * 10
        d.rounded_rectangle([x, 60 - bh, x + 6, 60], radius=2, fill=fg)

    # Wi-Fi (3 дуги + точка, iOS 18)
    wx, wy = 648, 58
    d.ellipse([wx - 3, wy - 5, wx + 3, wy + 1], fill=fg)
    for rad in (9, 15, 21):
        d.arc([wx - rad, wy - rad - 1, wx + rad, wy + rad - 1], 222, 318, fill=fg, width=3)

    # Горизонтальная батарея iOS 18 с процентом внутри (белая на тёмной теме, чёрная на светлой — без фейковой зелёной)
    px, py, pw, ph = 682, 36, 54, 26
    d.rounded_rectangle([px, py, px + pw, py + ph], radius=8, outline=out_c, width=2)
    d.rounded_rectangle([px + pw + 2, py + 8, px + pw + 5, py + ph - 8], radius=2, fill=out_c)
    fill_w = max(12, int((pw - 4) * (batt / 100.0)))
    d.rounded_rectangle([px + 2, py + 2, px + 2 + fill_w, py + ph - 2], radius=6, fill=fg)
    d.text((px + pw // 2, py + ph // 2), str(batt), fill=inv, font=sf_font(17, "bold"), anchor="mm")

    # Home Indicator (точная пропорция iPhone 16 Pro)
    hi_col = (242, 244, 248) if theme == "dark" else (18, 18, 22)
    d.rounded_rectangle([(MW - 278) // 2, MH - 24, (MW + 278) // 2, MH - 14], radius=5, fill=hi_col)


def _format_num_space(val: str) -> str:
    clean = str(val).strip().replace(",", ".")
    try:
        num = float(clean)
        if num == int(num) and "." not in clean:
            return f"{int(num):,}".replace(",", " ")
        return f"{num:,.2f}".replace(",", " ")
    except Exception:
        return str(val).strip()


# ==============================================================================
# 1. ПУШ-УВЕДОМЛЕНИЯ (iOS 18 Lock Screen)
# ==============================================================================

def render_push_pillow(app_name: str, push_text: str, msg_id: int, custom_bg_bytes: bytes | None = None) -> str:
    if custom_bg_bytes:
        src = Image.open(io.BytesIO(custom_bg_bytes)).convert("RGB")
    else:
        wp = find_asset("wallpaper.jpg")
        src = Image.open(wp).convert("RGB") if wp else None

    if src is not None:
        sw, sh = src.size
        sc = max(MW / sw, MH / sh)
        src = src.resize((int(sw * sc), int(sh * sc)), Image.Resampling.LANCZOS)
        x0, y0 = (src.width - MW) // 2, (src.height - MH) // 2
        bg = src.crop((x0, y0, x0 + MW, y0 + MH))
    else:
        yy, xx = np.mgrid[0:MH, 0:MW].astype(np.float32)
        r = np.clip(14 + 78 * np.exp(-((xx - 580) ** 2 + (yy - 520) ** 2) / 180000), 0, 255)
        g = np.clip(18 + 56 * np.exp(-((xx - 200) ** 2 + (yy - 360) ** 2) / 190000), 0, 255)
        b = np.clip(40 + 145 * np.exp(-((xx - 380) ** 2 + (yy - 820) ** 2) / 260000), 0, 255)
        bg = Image.fromarray(np.stack([r, g, b], axis=-1).astype(np.uint8), "RGB")

    # Мягкая кинематографичная виньетка
    bg_rgba = bg.convert("RGBA")
    ov = Image.new("RGBA", (MW, MH), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    for y in range(0, MH, 6):
        fr = y / MH
        a = int(72 * (1 - fr) ** 2 + 115 * (fr ** 2.3))
        od.rectangle([0, y, MW, y + 6], fill=(0, 0, 0, min(145, a)))
    canvas = Image.alpha_composite(bg_rgba, ov)
    bg_blur = canvas.convert("RGB").filter(ImageFilter.GaussianBlur(radius=24))
    d = ImageDraw.Draw(canvas, "RGBA")

    now = datetime.now()
    ru_date = f"{_RU_WEEKDAYS[now.weekday()]}, {now.day} {_RU_MONTHS_GEN[now.month]}"
    clock_str = now.strftime("%H:%M")

    # Замочек Face ID
    lx, ly = MW // 2, 166
    d.arc([lx - 13, ly - 24, lx + 13, ly + 2], 180, 360, fill=(255, 255, 255, 230), width=4)
    d.rounded_rectangle([lx - 16, ly - 10, lx + 16, ly + 15], radius=6, fill=(255, 255, 255, 235))
    # Дата + большие часы iOS 18
    d.text((MW // 2, 224), ru_date, fill=(255, 255, 255, 235), font=sf_font(38, "medium"), anchor="mm")
    d.text((MW // 2, 344), clock_str, fill=(255, 255, 255, 238), font=sf_font(172, "bold"), anchor="mm")

    # Разбираем 1..3 уведомлений (через ';;' или перенос строки)
    clean_app = (app_name or "Telegram").strip() or "Telegram"
    raw_body = (push_text or "").strip()
    if ";;" in raw_body:
        raw_items = [x.strip() for x in raw_body.split(";;") if x.strip()][:3]
    elif "\n" in raw_body and len([x for x in raw_body.splitlines() if x.strip()]) > 1:
        raw_items = [x.strip() for x in raw_body.splitlines() if x.strip()][:3]
    else:
        raw_items = [raw_body or "Новое уведомление"]

    time_labels = ["сейчас", "2 мин назад", "6 мин назад"]
    cw = MW - 56
    f_title, f_time, f_body = sf_font(30, "medium"), sf_font(24, "regular"), sf_font(28, "regular")
    prepared = []
    total_cards_h = 0
    for idx, item in enumerate(raw_items):
        c_app, c_msg = clean_app, item
        if len(raw_items) > 1 and "|" in item:
            p0, p1 = item.split("|", 1)
            if p0.strip() and p1.strip():
                c_app, c_msg = p0.strip(), p1.strip()
        lines = wrap_lines(d, c_msg, f_body, cw - 144, max_lines=4)
        ch = max(132, 68 + len(lines) * 37 + 22)
        prepared.append((c_app, lines, time_labels[min(idx, 2)], ch))
        total_cards_h += ch + 18

    # Позиционируем уведомления как в настоящем iOS 18 (в нижней трети экрана, над фонариком/камерой)
    y_cur = MH - 270 - total_cards_h
    y_cur = max(500, y_cur)

    for c_app, lines, t_lbl, ch in prepared:
        x0 = 28
        card = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        blur_slice = bg_blur.crop((x0, y_cur, x0 + cw, y_cur + ch)).convert("RGBA")
        glass = Image.alpha_composite(blur_slice, Image.new("RGBA", (cw, ch), (28, 30, 38, 168)))
        card.paste(glass, (0, 0), rounded_mask(cw, ch, 44))
        cd = ImageDraw.Draw(card, "RGBA")
        cd.rounded_rectangle([1, 1, cw - 2, ch - 2], radius=44, outline=(255, 255, 255, 58), width=2)
        ico = make_app_icon(c_app, 76)
        card.alpha_composite(ico, (26, (ch - 76) // 2))
        tx = 26 + 76 + 22
        cd.text((tx, 26), c_app[:28], fill=(255, 255, 255, 255), font=f_title)
        tw = text_w(cd, t_lbl, f_time)
        cd.text((cw - 28 - tw, 30), t_lbl, fill=(216, 222, 232, 180), font=f_time)
        by = 68
        for ln in lines:
            cd.text((tx, by), ln, fill=(242, 245, 250, 245), font=f_body)
            by += 37
        canvas.alpha_composite(card, (x0, y_cur))
        y_cur += ch + 18

    # Нижние кнопки Фонарик и Камера (матовые стеклянные круги iOS 18 без грубой обводки)
    for bx, is_cam in ((128, False), (MW - 128, True)):
        by = MH - 142
        d.ellipse([bx - 50, by - 50, bx + 50, by + 50], fill=(32, 34, 42, 165))
        if not is_cam:
            d.rounded_rectangle([bx - 7, by - 12, bx + 7, by + 20], radius=3, fill=(255, 255, 255, 238))
            d.polygon([(bx - 12, by - 22), (bx + 12, by - 22), (bx + 7, by - 11), (bx - 7, by - 11)], fill=(255, 255, 255, 238))
            d.ellipse([bx - 2, by - 2, bx + 2, by + 4], fill=(32, 34, 42, 235))
        else:
            d.rounded_rectangle([bx - 21, by - 13, bx + 21, by + 16], radius=7, fill=(255, 255, 255, 238))
            d.polygon([(bx - 10, by - 13), (bx - 6, by - 20), (bx + 6, by - 20), (bx + 10, by - 13)], fill=(255, 255, 255, 238))
            d.ellipse([bx - 8, by - 5, bx + 8, by + 11], fill=(32, 34, 42, 245))
            d.ellipse([bx - 4, by - 1, bx + 4, by + 7], fill=(255, 255, 255, 220))

    rgb = canvas.convert("RGB")
    draw_ios_chrome(rgb, theme="dark", left_text=random.choice(["MTS", "Megafon", "Tele2", "Beeline"]))
    out = temp_path(f"push_{msg_id}.jpg")
    rgb.save(out, "JPEG", quality=93, subsampling=0)
    return out


# ==============================================================================
# 2. КРИПТО-ЧЕК (iOS 18 Crypto Wallet Transfer Details)
# ==============================================================================

def _detect_crypto_network(coin: str, address: str) -> tuple[str, str]:
    c = (coin or "USDT").upper().strip()
    a = (address or "").strip()
    if a.startswith("T") and len(a) >= 25:
        return "TRON (TRC20)", "1.35 TRX ($0.24)"
    if a.startswith("0x") and len(a) >= 20:
        return ("BNB Smart Chain (BEP20)", "0.00021 BNB ($0.13)") if c in ("BNB", "BUSD") else ("Ethereum (ERC20)", "0.00084 ETH ($2.65)")
    if a.startswith(("UQ", "EQ")) or c == "TON":
        return "TON Network", "0.0052 TON ($0.03)"
    if c == "BTC":
        return "Bitcoin", "0.000038 BTC ($3.45)"
    if c == "SOL":
        return "Solana", "0.000005 SOL ($0.01)"
    return "TRON (TRC20)", "1.35 TRX ($0.24)"


def render_crypto_receipt_pillow(text_data: str, message_id: int) -> str:
    parts = [x.strip() for x in text_data.split("|")]
    if len(parts) < 4:
        return "ERROR: Неверный формат. Нужно: Тип (sent/received/insufficient/aml) | Сумма | Монета | Адрес | TxID (опционально)"
    st = parts[0].lower()
    if st not in ("sent", "received", "insufficient", "aml"):
        return "ERROR: Неверный тип. Допустимо: sent, received, insufficient или aml"

    raw_amt, coin, raw_addr = parts[1].strip(), parts[2].strip().upper(), parts[3].strip()
    fmt_amt = _format_num_space(raw_amt)
    tx_id = parts[4].strip() if len(parts) > 4 and parts[4].strip() else hashlib.sha256(os.urandom(16)).hexdigest()
    net_name, net_fee = _detect_crypto_network(coin, raw_addr)
    now = datetime.now()
    date_str = f"{now.day} {_RU_MONTHS_SHORT[now.month]} {now.year}, {now.strftime('%H:%M')}"

    rates = {"USDT": 1.0, "USDC": 1.0, "DAI": 1.0, "TON": 5.4, "BTC": 94200.0, "ETH": 3180.0, "SOL": 195.0, "TRX": 0.18, "BNB": 620.0}
    try:
        usd_val = float(raw_amt.replace(",", ".").replace(" ", "")) * rates.get(coin, 1.0)
        usd_str = f"≈ ${usd_val:,.2f}"
    except Exception:
        usd_str = f"≈ ${fmt_amt}"

    short_addr = f"{raw_addr[:10]}...{raw_addr[-8:]}" if len(raw_addr) > 22 else raw_addr
    short_tx = f"{tx_id[:10]}...{tx_id[-8:]}" if len(tx_id) > 22 else tx_id

    bg = (11, 12, 16)
    card_bg = (23, 24, 30)
    sep = (42, 44, 54)
    blue = (10, 132, 255)
    if st == "sent":
        nav_t, accent, sign, status_lbl, addr_lbl, btn_lbl = "Перевод", (48, 209, 88), "−", "Выполнено", "Получатель", "Посмотреть в обозревателе"
    elif st == "received":
        nav_t, accent, sign, status_lbl, addr_lbl, btn_lbl = "Получение", (48, 209, 88), "+", "Зачислено", "Отправитель", "Посмотреть в обозревателе"
    elif st == "aml":
        nav_t, accent, sign, status_lbl, addr_lbl, btn_lbl = "Проверка AML", (255, 159, 10), "", "Заморожено (AML)", "Получатель", "Связаться с поддержкой"
    else:
        nav_t, accent, sign, status_lbl, addr_lbl, btn_lbl = "Ошибка перевода", (255, 69, 58), "", "Недостаточно газа", "Получатель", "Повторить перевод"

    img = Image.new("RGB", (MW, MH), bg)
    d = ImageDraw.Draw(img)

    # Навигация
    d.line([(50, 136), (34, 152), (50, 168)], fill=blue, width=4)
    d.text((62, 152), "Назад", fill=blue, font=sf_font(31, "regular"), anchor="lm")
    d.text((MW // 2, 152), nav_t, fill=(255, 255, 255), font=sf_font(33, "medium"), anchor="mm")
    # Иконка Поделиться справа
    sx, sy = MW - 54, 152
    d.rounded_rectangle([sx - 14, sy - 6, sx + 14, sy + 16], radius=4, outline=blue, width=3)
    d.line([(sx, sy - 20), (sx, sy + 4)], fill=blue, width=3)
    d.line([(sx - 9, sy - 11), (sx, sy - 20), (sx + 9, sy - 11)], fill=blue, width=3)

    # Hero-кружок статуса
    cx, cy = MW // 2, 300
    d.ellipse([cx - 58, cy - 58, cx + 58, cy + 58], fill=blend_rgb(bg, accent, 0.16), outline=blend_rgb(bg, accent, 0.42), width=2)
    if st in ("sent", "received"):
        d.line([(cx - 22, cy + 2), (cx - 5, cy + 19), (cx + 25, cy - 16)], fill=accent, width=7)
    elif st == "aml":
        d.text((cx, cy), "!", fill=accent, font=sf_font(56, "bold"), anchor="mm")
    else:
        d.line([(cx - 18, cy - 18), (cx + 18, cy + 18)], fill=accent, width=6)
        d.line([(cx + 18, cy - 18), (cx - 18, cy + 18)], fill=accent, width=6)

    amt_col = accent if st == "received" else (255, 255, 255)
    d.text((MW // 2, 424), f"{sign}{fmt_amt} {coin}", fill=amt_col, font=sf_font(66, "bold"), anchor="mm")
    d.text((MW // 2, 488), usd_str, fill=(142, 142, 147), font=sf_font(30, "medium"), anchor="mm")

    # Статус-пилюля
    pw = text_w(d, status_lbl, sf_font(24, "medium")) + 44
    d.rounded_rectangle([(MW - pw) // 2, 526, (MW + pw) // 2, 574], radius=24, fill=blend_rgb(bg, accent, 0.17))
    d.text((MW // 2, 550), status_lbl, fill=accent, font=sf_font(24, "medium"), anchor="mm")

    # Карточка деталей iOS
    rows = [
        ("Дата", date_str, (255, 255, 255)),
        ("Статус", status_lbl, accent),
        ("Сеть", net_name, (255, 255, 255)),
        (addr_lbl, short_addr, (255, 255, 255)),
        ("Комиссия сети", net_fee, (255, 255, 255)),
        ("TxID", short_tx, blue),
    ]
    cx0, cy0, cw, rh = 32, 636, MW - 64, 96
    ch = rh * len(rows)
    d.rounded_rectangle([cx0, cy0, cx0 + cw, cy0 + ch], radius=32, fill=card_bg, outline=sep, width=1)
    for idx, (lbl, val, vcol) in enumerate(rows):
        ry = cy0 + idx * rh
        if idx > 0:
            d.line([(cx0 + 28, ry), (cx0 + cw - 28, ry)], fill=sep, width=1)
        d.text((cx0 + 30, ry + rh // 2), lbl, fill=(142, 142, 147), font=sf_font(28, "regular"), anchor="lm")
        vw = text_w(d, val, sf_font(27, "medium"))
        d.text((cx0 + cw - 30 - vw, ry + rh // 2), val, fill=vcol, font=sf_font(27, "medium"), anchor="lm")

    # Алерт для AML / insufficient
    if st in ("aml", "insufficient"):
        ay = cy0 + ch + 28
        msg = (
            "Транзакция приостановлена проверкой безопасности AML. Требуется подтверждение источника средств."
            if st == "aml"
            else f"Недостаточно средств для оплаты комиссии сети {net_name}. Пополните баланс и повторите перевод."
        )
        alines = wrap_lines(d, msg, sf_font(24, "regular"), cw - 52, 3)
        ah = len(alines) * 34 + 42
        d.rounded_rectangle([cx0, ay, cx0 + cw, ay + ah], radius=26, fill=blend_rgb(bg, accent, 0.13), outline=blend_rgb(bg, accent, 0.36), width=2)
        ty = ay + 22
        for ln in alines:
            d.text((cx0 + 26, ty), ln, fill=blend_rgb((255, 255, 255), accent, 0.35), font=sf_font(24, "regular"))
            ty += 34

    # Нижняя кнопка
    by = MH - 186
    d.rounded_rectangle([32, by, MW - 32, by + 98], radius=28, fill=(30, 32, 42), outline=(54, 58, 72), width=1)
    d.text((MW // 2, by + 49), btn_lbl, fill=blue, font=sf_font(31, "medium"), anchor="mm")
    d.text((MW // 2, by + 126), "Подтверждено в блокчейне • 24 подтверждения", fill=(99, 99, 102), font=sf_font(22, "regular"), anchor="mm")

    draw_ios_chrome(img, theme="dark")
    out = temp_path(f"crypto_check_{message_id}.jpg")
    img.save(out, "JPEG", quality=93, subsampling=0)
    return out


# ==============================================================================
# 3. СКРИН КРИПТО-КОШЕЛЬКА (iOS 18 Wallet Main Screen)
# ==============================================================================

def render_wallet_pillow(screen, date_obj, wallet, battery, amount, msg_id) -> str:
    if isinstance(date_obj, str):
        time_str = date_obj[-5:] if ":" in date_obj else datetime.now().strftime("%H:%M")
        date_str = date_obj
    elif hasattr(date_obj, "strftime"):
        time_str = date_obj.strftime("%H:%M")
        date_str = date_obj.strftime("%d.%m.%Y %H:%M")
    else:
        now = datetime.now()
        time_str = now.strftime("%H:%M")
        date_str = now.strftime("%d.%m.%Y %H:%M")

    try:
        batt_int = int(str(battery).replace("%", "").strip())
    except Exception:
        batt_int = 86

    raw_amt = str(amount).strip()
    fmt_amt = _format_num_space(raw_amt)
    try:
        amt_f = float(raw_amt.replace(",", ".").replace(" ", ""))
    except Exception:
        amt_f = 1250.0

    trx_amt = round(max(45.0, amt_f * 0.14), 1)
    trx_usd = round(trx_amt * 0.18, 2)
    ton_amt = round(max(12.4, amt_f * 0.025), 2)
    ton_usd = round(ton_amt * 5.42, 2)
    total_usd = amt_f + trx_usd + ton_usd
    delta_usd = round(total_usd * 0.0384, 2)

    sw = str(wallet).strip()
    short_w = f"{sw[:8]}...{sw[-6:]}" if len(sw) > 18 else sw

    s_idx = str(screen).strip()
    if s_idx == "2":
        bg, accent, w_title = (11, 17, 26), (69, 174, 245), "Tonkeeper • Основной"
    elif s_idx == "3":
        bg, accent, w_title = (14, 17, 21), (240, 185, 11), "Binance Web3"
    else:
        bg, accent, w_title = (11, 13, 18), (10, 132, 255), "Основной кошелёк"

    card_bg, sep, green = (22, 25, 34), (40, 44, 56), (48, 209, 88)
    img = Image.new("RGB", (MW, MH), bg)
    d = ImageDraw.Draw(img)

    # Верхняя пилюля кошелька
    pw = text_w(d, w_title, sf_font(27, "medium")) + 58
    d.rounded_rectangle([(MW - pw) // 2, 128, (MW + pw) // 2, 182], radius=27, fill=card_bg, outline=sep, width=1)
    d.text((MW // 2, 155), w_title, fill=(255, 255, 255), font=sf_font(27, "medium"), anchor="mm")

    # Главный баланс
    d.text((MW // 2, 290), f"${total_usd:,.2f}", fill=(255, 255, 255), font=sf_font(78, "bold"), anchor="mm")
    dt_txt = f"+${delta_usd:,.2f} (+3.84%) сегодня"
    dw = text_w(d, dt_txt, sf_font(25, "medium")) + 44
    d.rounded_rectangle([(MW - dw) // 2, 352, (MW + dw) // 2, 400], radius=24, fill=blend_rgb(bg, green, 0.16))
    d.text((MW // 2, 376), dt_txt, fill=green, font=sf_font(25, "medium"), anchor="mm")
    d.text((MW // 2, 434), f"{short_w} • {date_str}", fill=(138, 142, 152), font=sf_font(23, "regular"), anchor="mm")

    # 4 кнопки действий
    for idx, lbl in enumerate(("Отправить", "Получить", "Обмен", "Купить")):
        ax, ay = 118 + idx * 183, 548
        d.ellipse([ax - 48, ay - 48, ax + 48, ay + 48], fill=accent if idx == 0 else card_bg)
        ic = (16, 16, 20) if (idx == 0 and s_idx == "3") else (255, 255, 255)
        if idx == 0:
            d.line([(ax, ay + 16), (ax, ay - 16)], fill=ic, width=4)
            d.line([(ax - 11, ay - 5), (ax, ay - 16), (ax + 11, ay - 5)], fill=ic, width=4)
        elif idx == 1:
            d.line([(ax, ay - 16), (ax, ay + 16)], fill=ic, width=4)
            d.line([(ax - 11, ay + 5), (ax, ay + 16), (ax + 11, ay + 5)], fill=ic, width=4)
        elif idx == 2:
            d.line([(ax - 14, ay - 7), (ax + 14, ay - 7)], fill=ic, width=3)
            d.line([(ax + 7, ay - 13), (ax + 14, ay - 7), (ax + 7, ay - 1)], fill=ic, width=3)
            d.line([(ax - 14, ay + 7), (ax + 14, ay + 7)], fill=ic, width=3)
            d.line([(ax - 7, ay + 1), (ax - 14, ay + 7), (ax - 7, ay + 13)], fill=ic, width=3)
        else:
            d.line([(ax - 15, ay), (ax + 15, ay)], fill=ic, width=4)
            d.line([(ax, ay - 15), (ax, ay + 15)], fill=ic, width=4)
        d.text((ax, ay + 74), lbl, fill=(205, 210, 220), font=sf_font(23, "medium"), anchor="mm")

    # Заголовок Активы
    d.text((38, 692), "Активы", fill=(255, 255, 255), font=sf_font(31, "bold"))
    d.text((MW - 38, 696), "Управление", fill=accent, font=sf_font(25, "medium"), anchor="ra")

    tokens = [
        ("USDT", "TRC20", "$1.00  +0.02%", fmt_amt, f"${amt_f:,.2f}", (38, 161, 123), "T"),
        ("Toncoin", "TON", "$5.42  +4.12%", f"{ton_amt}", f"${ton_usd:,.2f}", (0, 152, 234), "◆"),
        ("TRON", "TRX", "$0.18  +1.45%", f"{trx_amt}", f"${trx_usd:,.2f}", (235, 0, 41), "▲"),
    ]
    tx0, ty0, tw, rh = 32, 748, MW - 64, 134
    d.rounded_rectangle([tx0, ty0, tx0 + tw, ty0 + rh * len(tokens)], radius=34, fill=card_bg, outline=sep, width=1)
    for idx, (tname, ttag, tsub, tbal, tusd, tcol, tsym) in enumerate(tokens):
        ry = ty0 + idx * rh
        if idx > 0:
            d.line([(tx0 + 28, ry), (tx0 + tw - 28, ry)], fill=sep, width=1)
        d.ellipse([tx0 + 26, ry + 31, tx0 + 98, ry + 103], fill=tcol)
        d.text((tx0 + 62, ry + 67), tsym, fill=(255, 255, 255), font=sf_font(32, "bold"), anchor="mm")
        d.text((tx0 + 118, ry + 42), f"{tname}  ({ttag})", fill=(255, 255, 255), font=sf_font(29, "medium"))
        d.text((tx0 + 118, ry + 80), tsub, fill=(142, 146, 158), font=sf_font(23, "regular"))
        bw = text_w(d, tbal, sf_font(30, "medium"))
        uw = text_w(d, tusd, sf_font(23, "regular"))
        d.text((tx0 + tw - 28 - bw, ry + 42), tbal, fill=(255, 255, 255), font=sf_font(30, "medium"))
        d.text((tx0 + tw - 28 - uw, ry + 80), tusd, fill=(142, 146, 158), font=sf_font(23, "regular"))

    # Нижний Tab Bar
    tb_y = MH - 156
    d.rectangle([0, tb_y, MW, MH], fill=(17, 19, 26))
    d.line([(0, tb_y), (MW, tb_y)], fill=sep, width=1)
    for idx, lbl in enumerate(("Кошелёк", "Рынки", "История", "Браузер")):
        tx = int((idx + 0.5) * (MW / 4))
        col = accent if idx == 0 else (142, 142, 147)
        d.ellipse([tx - 16, tb_y + 24, tx + 16, tb_y + 56], outline=col, width=3)
        d.text((tx, tb_y + 82), lbl, fill=col, font=sf_font(21, "medium"), anchor="mm")

    draw_ios_chrome(img, theme="dark", left_text=time_str, battery=batt_int)
    out = temp_path(f"wallet_screen_{screen}_{msg_id}.jpg")
    img.save(out, "JPEG", quality=93, subsampling=0)
    return out


# ==============================================================================
# 4. ПЕРЕПИСКА (iOS 18 Telegram / WhatsApp / iMessage)
# ==============================================================================

def render_chat_pillow(name: str, messages: list[str], msg_id: int) -> str:
    raw_name = (name or "Менеджер").strip() or "Менеджер"
    style = "telegram"
    if raw_name.lower().startswith("wa:"):
        style, raw_name = "whatsapp", raw_name[3:].strip() or "Контакт"
    elif raw_name.lower().startswith("imsg:"):
        style, raw_name = "imessage", raw_name[5:].strip() or "Контакт"

    parsed: list[tuple[bool, str]] = []
    for m in messages:
        s = (m or "").strip()
        if not s:
            continue
        low = s.lower()
        if low.startswith(("я:", "me:")):
            parsed.append((True, s.split(":", 1)[1].strip()))
        elif low.startswith(("он:", "она:", "they:")):
            parsed.append((False, s.split(":", 1)[1].strip()))
        else:
            parsed.append(((len(parsed) % 2) != 0, s))
    if not parsed:
        parsed = [(False, "Привет!"), (True, "Привет, всё готово!")]

    if style == "imessage":
        theme, bg, nav_bg, sep = "light", (255, 255, 255), (248, 248, 250), (225, 225, 230)
        in_bg, in_fg, out_bg, out_fg = (233, 233, 235), (0, 0, 0), (0, 122, 255), (255, 255, 255)
        accent, status_txt = (0, 122, 255), "iMessage"
        in_ts, out_ts, chk_c = (135, 135, 142), (220, 238, 255), (220, 238, 255)
    elif style == "whatsapp":
        theme, bg, nav_bg, sep = "dark", (11, 20, 26), (22, 27, 30), (38, 46, 52)
        in_bg, in_fg, out_bg, out_fg = (32, 44, 51), (233, 237, 239), (0, 92, 75), (233, 237, 239)
        accent, status_txt = (37, 211, 102), "в сети"
        in_ts, out_ts, chk_c = (150, 165, 175), (170, 205, 198), (83, 189, 235)
    else:
        theme, bg, nav_bg, sep = "dark", (14, 22, 33), (23, 33, 43), (34, 46, 60)
        in_bg, in_fg, out_bg, out_fg = (24, 37, 51), (255, 255, 255), (47, 118, 200), (255, 255, 255)
        accent, status_txt = (94, 181, 247), "был(а) недавно"
        in_ts, out_ts, chk_c = (145, 168, 190), (210, 232, 255), (154, 212, 255)

    img = Image.new("RGB", (MW, MH), bg)
    d = ImageDraw.Draw(img)

    # Навбар
    nav_h = 204
    d.rectangle([0, 0, MW, nav_h], fill=nav_bg)
    d.line([(0, nav_h), (MW, nav_h)], fill=sep, width=1)
    d.line([(42, 134), (24, 152), (42, 170)], fill=accent, width=4)
    d.rounded_rectangle([54, 136, 102, 168], radius=16, fill=accent)
    d.text((78, 152), "14", fill=(255, 255, 255), font=sf_font(21, "bold"), anchor="mm")
    d.text((MW // 2, 138), raw_name[:22], fill=(0, 0, 0) if theme == "light" else (255, 255, 255), font=sf_font(31, "bold"), anchor="mm")
    d.text((MW // 2, 173), status_txt, fill=(142, 142, 147) if status_txt != "в сети" else accent, font=sf_font(23, "regular"), anchor="mm")

    av_cols = [(238, 82, 83), (46, 134, 222), (16, 172, 132), (108, 92, 231), (255, 159, 67)]
    av_col = av_cols[sum(ord(c) for c in raw_name) % len(av_cols)]
    d.ellipse([MW - 92, 120, MW - 26, 186], fill=av_col)
    d.text((MW - 59, 153), raw_name[0].upper(), fill=(255, 255, 255), font=sf_font(30, "bold"), anchor="mm")

    # Плашка "Сегодня"
    y = nav_h + 26
    d.rounded_rectangle([(MW - 144) // 2, y, (MW + 144) // 2, y + 42], radius=21, fill=(235, 235, 240) if theme == "light" else (24, 36, 52))
    d.text((MW // 2, y + 21), "Сегодня", fill=(100, 100, 108) if theme == "light" else (225, 235, 245), font=sf_font(23, "medium"), anchor="mm")
    y += 66

    now = datetime.now()
    base_min = now.hour * 60 + now.minute - max(2, len(parsed) + 1)
    f_msg, f_ts = sf_font(30, "regular"), sf_font(20, "regular")
    max_bw = int(MW * 0.76)

    for idx, (is_me, txt) in enumerate(parsed):
        if y > MH - 230:
            break
        m_tot = (base_min + idx) % (24 * 60)
        ts = f"{m_tot // 60:02d}:{m_tot % 60:02d}"
        lines = wrap_lines(d, txt, f_msg, max_bw - 48, max_lines=7)
        lw = max(text_w(d, ln, f_msg) for ln in lines)
        ts_w = text_w(d, ts, f_ts) + (28 if (is_me and style != "imessage") else 8)
        last_w = text_w(d, lines[-1], f_msg)
        if last_w + ts_w + 20 <= max_bw - 48:
            bw = max(lw, last_w + ts_w + 20) + 46
            bh = len(lines) * 38 + 30
        else:
            bw = max(lw, ts_w) + 46
            bh = len(lines) * 38 + 54
        bw = min(max_bw, max(140, bw))

        if is_me:
            bx = MW - 28 - bw
            d.rounded_rectangle([bx, y, bx + bw, y + bh], radius=30, fill=out_bg)
            d.polygon([(bx + bw - 16, y + bh - 2), (bx + bw + 9, y + bh), (bx + bw - 5, y + bh - 20)], fill=out_bg)
        else:
            bx = 28
            d.rounded_rectangle([bx, y, bx + bw, y + bh], radius=30, fill=in_bg)
            d.polygon([(bx + 16, y + bh - 2), (bx - 9, y + bh), (bx + 5, y + bh - 20)], fill=in_bg)

        ty = y + 14
        for ln in lines:
            d.text((bx + 22, ty), ln, fill=out_fg if is_me else in_fg, font=f_msg)
            ty += 38

        tx_pos = bx + bw - 22 - text_w(d, ts, f_ts) - (26 if (is_me and style != "imessage") else 0)
        d.text((tx_pos, y + bh - 28), ts, fill=out_ts if is_me else in_ts, font=f_ts)
        if is_me and style != "imessage":
            cx, cy = bx + bw - 40, y + bh - 18
            d.line([(cx, cy), (cx + 4, cy + 5), (cx + 12, cy - 6)], fill=chk_c, width=2)
            d.line([(cx + 7, cy), (cx + 11, cy + 5), (cx + 19, cy - 6)], fill=chk_c, width=2)
        y += bh + 16

    # Нижняя панель ввода (точная копия Telegram / iMessage iOS 18)
    cb_y = MH - 146
    d.rectangle([0, cb_y, MW, MH], fill=nav_bg)
    d.line([(0, cb_y), (MW, cb_y)], fill=sep, width=1)
    ic_col = (142, 146, 156)
    # Иконка скрепки слева (вместо пустого круга)
    d.arc([34, cb_y + 30, 60, cb_y + 58], 180, 360, fill=ic_col, width=3)
    d.line([(34, cb_y + 44), (34, cb_y + 66)], fill=ic_col, width=3)
    d.arc([34, cb_y + 52, 54, cb_y + 74], 0, 180, fill=ic_col, width=3)
    d.line([(54, cb_y + 63), (54, cb_y + 42)], fill=ic_col, width=3)
    d.line([(60, cb_y + 44), (60, cb_y + 68)], fill=ic_col, width=3)
    # Поле ввода сообщения + иконка стикера/смайла справа внутри поля
    d.rounded_rectangle([88, cb_y + 20, MW - 88, cb_y + 84], radius=32, fill=(255, 255, 255) if theme == "light" else bg, outline=sep, width=2)
    d.text((118, cb_y + 52), "Сообщение", fill=ic_col, font=sf_font(28, "regular"), anchor="lm")
    sx, sy = MW - 122, cb_y + 52
    d.ellipse([sx - 16, sy - 16, sx + 16, sy + 16], outline=ic_col, width=2)
    d.ellipse([sx - 7, sy - 6, sx - 3, sy - 2], fill=ic_col)
    d.ellipse([sx + 3, sy - 6, sx + 7, sy - 2], fill=ic_col)
    d.arc([sx - 8, sy - 4, sx + 8, sy + 9], 20, 160, fill=ic_col, width=2)
    # Реалистичный микрофон iOS справа
    mx, my = MW - 46, cb_y + 46
    d.rounded_rectangle([mx - 9, my - 18, mx + 9, my + 8], radius=9, outline=ic_col, width=3)
    d.arc([mx - 16, my - 8, mx + 16, my + 16], 0, 180, fill=ic_col, width=3)
    d.line([(mx, my + 16), (mx, my + 26)], fill=ic_col, width=3)
    d.line([(mx - 9, my + 26), (mx + 9, my + 26)], fill=ic_col, width=3)

    draw_ios_chrome(img, theme=theme)
    out = temp_path(f"chat_{msg_id}.jpg")
    img.save(out, "JPEG", quality=93, subsampling=0)
    return out


# ==============================================================================
# 5. ОТЗЫВЫ (iOS 18 App Store / Trustpilot / WB / Ozon / Avito)
# ==============================================================================

def render_review_pillow(platform: str, name: str, rating: int, text: str, msg_id: int) -> str:
    p_low = (platform or "trustpilot").lower().strip()
    clamped = max(1, min(5, int(rating)))
    clean_name = (name or "Алексей").strip() or "Алексей"
    clean_text = (text or "Отличный сервис!").strip()
    now = datetime.now()
    date_ru = f"{now.day} {_RU_MONTHS_SHORT[now.month]} {now.year}"

    is_appstore = any(k in p_low for k in ("appstore", "app store", "apple", "ios"))
    is_wb = any(k in p_low for k in ("wb", "wildberries", "вайлдберриз"))
    is_ozon = any(k in p_low for k in ("ozon", "озон"))
    is_avito = any(k in p_low for k in ("avito", "авито"))

    if is_appstore:
        img = Image.new("RGB", (MW, MH), (255, 255, 255))
        d = ImageDraw.Draw(img)
        blue = (0, 122, 255)
        d.line([(46, 134), (28, 152), (46, 170)], fill=blue, width=4)
        d.text((58, 152), "Назад", fill=blue, font=sf_font(31, "regular"), anchor="lm")
        d.text((MW // 2, 152), "Оценки и отзывы", fill=(0, 0, 0), font=sf_font(33, "medium"), anchor="mm")
        d.text((MW - 36, 152), "Написать", fill=blue, font=sf_font(27, "regular"), anchor="rm")
        d.line([(0, 198), (MW, 198)], fill=(230, 230, 236), width=1)

        # Рейтинг 4,9 + бары
        d.text((132, 286), "4,9", fill=(28, 28, 30), font=sf_font(104, "bold"), anchor="mm")
        d.text((132, 356), "из 5", fill=(142, 142, 147), font=sf_font(26, "medium"), anchor="mm")
        bar_widths = (0.92, 0.06, 0.015, 0.005, 0.005)
        for idx, frac in enumerate(bar_widths):
            by = 236 + idx * 24
            n_st = 5 - idx
            draw_stars_row(d, 310 - n_st * 16, by + 4, n_st, n_st, 6.2, 3.6, (142, 142, 147))
            d.rounded_rectangle([326, by, MW - 40, by + 9], radius=4, fill=(229, 229, 234))
            d.rounded_rectangle([326, by, 326 + max(8, int((MW - 366) * frac)), by + 9], radius=4, fill=(72, 72, 74))
        d.text((MW - 40, 368), "Оценок: 14 280", fill=(142, 142, 147), font=sf_font(24, "regular"), anchor="rm")
        d.line([(0, 404), (MW, 404)], fill=(230, 230, 236), width=1)

        # Основная карточка отзыва
        cx0, cy0, cw = 36, 438, MW - 72
        rlines = wrap_lines(d, clean_text, sf_font(29, "regular"), cw - 64, 9)
        ch = 152 + len(rlines) * 40 + 54
        d.rounded_rectangle([cx0, cy0, cx0 + cw, cy0 + ch], radius=28, fill=(242, 242, 247))
        d.text((cx0 + 32, cy0 + 34), "Отличное приложение!" if clamped >= 4 else "Мой отзыв", fill=(28, 28, 30), font=sf_font(30, "bold"))
        d.text((cx0 + cw - 32, cy0 + 36), "2 дн. назад", fill=(142, 142, 147), font=sf_font(25, "regular"), anchor="ra")
        draw_stars_row(d, cx0 + 32, cy0 + 96, 5, clamped, 13.0, 6.0, (255, 149, 0), (205, 205, 212))
        d.text((cx0 + cw - 32, cy0 + 86), clean_name[:22], fill=(142, 142, 147), font=sf_font(25, "regular"), anchor="ra")
        ty = cy0 + 136
        for ln in rlines:
            d.text((cx0 + 32, ty), ln, fill=(28, 28, 30), font=sf_font(29, "regular"))
            ty += 40
        d.text((cx0 + 32, ty + 14), "Полезно • 23", fill=blue, font=sf_font(24, "medium"))

        # Вторая карточка (peek)
        p2y = cy0 + ch + 26
        if p2y < MH - 260:
            d.rounded_rectangle([cx0, p2y, cx0 + cw, p2y + 240], radius=28, fill=(246, 246, 250))
            d.text((cx0 + 32, p2y + 30), "Реально работает", fill=(72, 72, 78), font=sf_font(29, "bold"))
            d.text((cx0 + cw - 32, p2y + 32), "5 дн. назад", fill=(160, 160, 168), font=sf_font(24, "regular"), anchor="ra")
            draw_stars_row(d, cx0 + 32, p2y + 90, 5, 5, 12.0, 5.0, (255, 178, 66))
            d.text((cx0 + cw - 32, p2y + 80), "Дмитрий К.", fill=(160, 160, 168), font=sf_font(24, "regular"), anchor="ra")
            d.text((cx0 + 32, p2y + 126), "Пользуюсь уже второй месяц, всё быстро", fill=(100, 100, 108), font=sf_font(27, "regular"))
            d.text((cx0 + 32, p2y + 164), "и без задержек. Поддержка отвечает сразу.", fill=(100, 100, 108), font=sf_font(27, "regular"))

        # Нижний Tab Bar App Store
        tb = MH - 150
        d.rectangle([0, tb, MW, MH], fill=(249, 249, 251))
        d.line([(0, tb), (MW, tb)], fill=(220, 220, 226), width=1)
        for idx, lbl in enumerate(("Сегодня", "Игры", "Приложения", "Arcade", "Поиск")):
            tx = int((idx + 0.5) * (MW / 5))
            d.text((tx, tb + 54), lbl, fill=blue if idx == 2 else (142, 142, 147), font=sf_font(20, "medium"), anchor="mm")
    else:
        if is_wb:
            brand, domain, accent, ver = "Wildberries", "wildberries.ru", (203, 17, 171), "Товар выкуплен"
            tp_boxes = False
        elif is_ozon:
            brand, domain, accent, ver = "OZON", "ozon.ru", (0, 91, 255), "Куплено на Ozon"
            tp_boxes = False
        elif is_avito:
            brand, domain, accent, ver = "Авито", "avito.ru", (0, 170, 255), "Сделка состоялась"
            tp_boxes = False
        else:
            brand, domain, accent, ver = "Trustpilot", "trustpilot.com", (0, 182, 122), "Подтверждённый отзыв"
            tp_boxes = True

        bg = (244, 245, 248)
        img = Image.new("RGB", (MW, MH), bg)
        d = ImageDraw.Draw(img)

        # Верхняя шапка сайта
        d.rectangle([0, 0, MW, 206], fill=(255, 255, 255))
        d.line([(0, 206), (MW, 206)], fill=(228, 230, 236), width=1)
        d.rounded_rectangle([36, 128, 84, 176], radius=12, fill=accent)
        draw_star(d, 60, 152, 15, (255, 255, 255))
        d.text((100, 152), brand, fill=(24, 24, 28), font=sf_font(38, "bold"), anchor="lm")
        d.rounded_rectangle([MW - 216, 130, MW - 36, 174], radius=22, fill=blend_rgb((255, 255, 255), (0, 182, 122), 0.14))
        d.text((MW - 126, 152), "Проверено", fill=(0, 138, 92), font=sf_font(23, "medium"), anchor="mm")

        # Сводка
        d.rounded_rectangle([28, 232, MW - 28, 356], radius=30, fill=(255, 255, 255))
        d.text((60, 264), "Отлично • 4.9", fill=(24, 24, 28), font=sf_font(31, "bold"))
        d.text((60, 306), "На основе 2 840 отзывов", fill=(110, 110, 118), font=sf_font(23, "regular"))
        draw_stars_row(d, MW - 236, 294, 5, 5, 14.0, 7.0, accent)

        # Основная карточка отзыва
        cx0, cy0, cw = 28, 382, MW - 56
        rlines = wrap_lines(d, clean_text, sf_font(30, "regular"), cw - 64, 10)
        ch = 250 + len(rlines) * 42 + 78
        d.rounded_rectangle([cx0, cy0, cx0 + cw, cy0 + ch], radius=32, fill=(255, 255, 255))
        # Аватар + имя
        d.ellipse([cx0 + 32, cy0 + 34, cx0 + 116, cy0 + 118], fill=accent)
        d.text((cx0 + 74, cy0 + 76), clean_name[0].upper(), fill=(255, 255, 255), font=sf_font(36, "bold"), anchor="mm")
        d.text((cx0 + 136, cy0 + 44), clean_name[:24], fill=(24, 24, 28), font=sf_font(31, "bold"))
        d.text((cx0 + 136, cy0 + 84), f"3 отзыва • {ver}", fill=(0, 138, 92), font=sf_font(23, "medium"))

        # Звёзды + дата
        sy = cy0 + 148
        if tp_boxes:
            for si in range(5):
                bx = cx0 + 32 + si * 50
                d.rounded_rectangle([bx, sy, bx + 42, sy + 42], radius=5, fill=(0, 182, 122) if si < clamped else (218, 218, 226))
                draw_star(d, bx + 21, sy + 21, 13.5, (255, 255, 255))
        else:
            draw_stars_row(d, cx0 + 32, sy + 21, 5, clamped, 16.0, 7.0, (255, 165, 0), (210, 210, 218))
        d.text((cx0 + cw - 32, sy + 22), date_ru, fill=(142, 142, 147), font=sf_font(24, "regular"), anchor="rm")

        ty = cy0 + 220
        for ln in rlines:
            d.text((cx0 + 32, ty), ln, fill=(28, 28, 30), font=sf_font(30, "regular"))
            ty += 42

        d.line([(cx0 + 32, ty + 18), (cx0 + cw - 32, ty + 18)], fill=(234, 234, 240), width=1)
        d.text((cx0 + 32, ty + 42), "Полезно (18)      Поделиться", fill=(110, 110, 118), font=sf_font(25, "medium"))

        # Нижняя панель Safari
        sb_y = MH - 166
        d.rectangle([0, sb_y, MW, MH], fill=(248, 248, 250))
        d.line([(0, sb_y), (MW, sb_y)], fill=(222, 222, 228), width=1)
        d.rounded_rectangle([36, sb_y + 22, MW - 36, sb_y + 98], radius=24, fill=(232, 232, 238))
        d.text((MW // 2, sb_y + 60), domain, fill=(28, 28, 30), font=sf_font(28, "medium"), anchor="mm")

    draw_ios_chrome(img, theme="light")
    out = temp_path(f"review_{msg_id}.jpg")
    img.save(out, "JPEG", quality=93, subsampling=0)
    return out


# ==============================================================================
# 6. ПЛАТЁЖНЫЕ И БАНКОВСКИЕ ЧЕКИ (Сбер / Т-Банк / Kaspi / PayPal / Stripe)
# ==============================================================================

def _format_money(raw_amount: str, sym: str = "$", after: bool = False) -> str:
    s = (raw_amount or "0").strip()
    if any(ch in s for ch in ("$", "€", "£", "₽", "₸", "₴")):
        return s
    clean = re.sub(r"[^0-9.,]", "", s).replace(",", ".")
    try:
        val = float(clean)
        if after:
            num_s = f"{int(val):,}".replace(",", " ") if val == int(val) else f"{val:,.2f}".replace(",", " ")
            return f"{num_s} {sym}"
        return f"{sym}{val:,.2f}"
    except Exception:
        return f"{s} {sym}" if after else f"{sym}{s}"


def render_payment_receipt_pillow(platform: str, amount: str, sender_name: str, message_id: int) -> str:
    p_raw = (platform or "stripe").strip()
    p = p_raw.lower()
    sender = (sender_name or "Client").strip() or "Client"
    now = datetime.now()
    date_en = now.strftime("%b %d, %Y, %H:%M")
    date_ru = f"{now.day} {_RU_MONTHS_SHORT[now.month]} {now.year}, {now.strftime('%H:%M')}"
    last4 = str(random.randint(1000, 9999))
    tx_num = random.randint(10000000, 99999999)

    is_sber = any(k in p for k in ("sber", "сбер"))
    is_tbank = any(k in p for k in ("tbank", "t-bank", "tinkoff", "тиньк", "тбанк", "т-банк"))
    is_kaspi = any(k in p for k in ("kaspi", "каспи"))
    is_paypal = "paypal" in p or "пейпал" in p

    if is_sber:
        theme, bg, card, fg, muted, sep = "dark", (13, 20, 16), (26, 28, 32), (255, 255, 255), (142, 142, 147), (44, 46, 52)
        accent, green = (33, 160, 56), (48, 209, 88)
        brand, sub, amt_s = "СБЕРБАНК", "Перевод доставлен", _format_money(amount, "₽", True)
        btn_bg, btn_fg, btn_lbl = accent, (255, 255, 255), "Сохранить чек"
        rows = [("Получатель", sender, fg), ("Счёт списания", f"Мир •••• {last4}", fg), ("Комиссия", "0 ₽", fg), ("Дата и время", date_ru, fg), ("Номер документа", f"SB-{tx_num}", fg), ("Статус", "Исполнено", green)]
        foot = "ПАО Сбербанк • Генеральная лицензия ЦБ РФ №1481"
    elif is_tbank:
        theme, bg, card, fg, muted, sep = "dark", (18, 18, 20), (28, 28, 32), (255, 255, 255), (142, 142, 147), (44, 44, 52)
        accent, green = (255, 221, 45), (48, 209, 88)
        brand, sub, amt_s = "Т-Банк", "Выполнено", _format_money(amount, "₽", True)
        btn_bg, btn_fg, btn_lbl = accent, (18, 18, 20), "Квитанция PDF"
        rows = [("Получатель", sender, fg), ("Карта списания", f"Black •••• {last4}", fg), ("Комиссия", "0 ₽", fg), ("Дата операции", date_ru, fg), ("Номер квитанции", f"1-{tx_num}", fg), ("Статус", "Выполнено", green)]
        foot = "АО «ТБанк» • Перевод по СБП"
    elif is_kaspi:
        theme, bg, card, fg, muted, sep = "light", (245, 245, 247), (255, 255, 255), (28, 28, 30), (132, 132, 140), (232, 232, 238)
        accent, green = (241, 70, 53), (34, 169, 71)
        brand, sub, amt_s = "Kaspi.kz", "Перевод совершён", _format_money(amount, "₸", True)
        btn_bg, btn_fg, btn_lbl = (0, 137, 208), (255, 255, 255), "Поделиться квитанцией"
        rows = [("Получатель", sender, fg), ("Счёт списания", f"Kaspi Gold *{last4}", fg), ("Комиссия", "0 ₸", fg), ("Дата и время", date_ru, fg), ("№ квитанции", f"QR{tx_num}", fg), ("Статус", "Успешно", green)]
        foot = "АО «Kaspi Bank» • Чек сформирован автоматически"
    elif is_paypal:
        theme, bg, card, fg, muted, sep = "light", (245, 247, 250), (255, 255, 255), (12, 20, 39), (104, 113, 130), (228, 232, 240)
        accent, green = (0, 112, 186), (22, 163, 74)
        amt_s = _format_money(amount, "$", False)
        brand, sub = "PayPal", f"You sent {amt_s}"
        btn_bg, btn_fg, btn_lbl = (0, 48, 135), (255, 255, 255), "Done"
        rows = [("Sent to", sender, fg), ("Payment method", f"Visa •••• {last4}", fg), ("Fee", "$0.00", fg), ("Date", date_en, fg), ("Transaction ID", f"7PY{tx_num}W", fg), ("Status", "Completed", green)]
        foot = "PayPal Buyer Protection applies • Instant Transfer"
    else:
        theme, bg, card, fg, muted, sep = "light", (247, 248, 250), (255, 255, 255), (10, 37, 64), (105, 115, 134), (228, 232, 240)
        accent, green = (99, 91, 255), (22, 163, 74)
        brand = "stripe" if ("stripe" in p or "страйп" in p) else p_raw.title()
        sub, amt_s = "Payment successful", _format_money(amount, "$", False)
        btn_bg, btn_fg, btn_lbl = (10, 37, 64), (255, 255, 255), "Download receipt"
        rows = [("Paid by", sender, fg), ("Payment method", f"Apple Pay •••• {last4}", fg), ("Date", date_en, fg), ("Receipt number", f"#{random.randint(1000,9999)}-{random.randint(1000,9999)}", fg), ("Status", "Succeeded", green)]
        foot = "Secured by Stripe • Verified iOS Receipt"

    img = Image.new("RGB", (MW, MH), bg)
    d = ImageDraw.Draw(img)

    # Навбар
    d.ellipse([36, 124, 96, 184], fill=(40, 42, 48) if theme == "dark" else (232, 234, 240))
    d.line([(56, 144), (76, 164)], fill=muted, width=4)
    d.line([(76, 144), (56, 164)], fill=muted, width=4)
    d.text((MW // 2, 154), brand, fill=accent if not is_tbank else (255, 255, 255), font=sf_font(38, "bold"), anchor="mm")

    # Кружок галочки
    cx, cy = MW // 2, 310
    d.ellipse([cx - 66, cy - 66, cx + 66, cy + 66], fill=blend_rgb(bg, green, 0.16))
    d.line([(cx - 24, cy + 2), (cx - 5, cy + 21), (cx + 27, cy - 17)], fill=green, width=7)

    d.text((MW // 2, 424), sub, fill=muted, font=sf_font(32, "medium"), anchor="mm")
    d.text((MW // 2, 502), amt_s, fill=fg, font=sf_font(76, "bold"), anchor="mm")

    # Карточка деталей
    cx0, cy0, cw, rh = 32, 594, MW - 64, 98
    ch = rh * len(rows)
    d.rounded_rectangle([cx0, cy0, cx0 + cw, cy0 + ch], radius=34, fill=card, outline=sep, width=1)
    for idx, (lbl, val, vcol) in enumerate(rows):
        ry = cy0 + idx * rh
        if idx > 0:
            d.line([(cx0 + 28, ry), (cx0 + cw - 28, ry)], fill=sep, width=1)
        d.text((cx0 + 30, ry + rh // 2), lbl, fill=muted, font=sf_font(28, "regular"), anchor="lm")
        vw = text_w(d, val, sf_font(28, "medium"))
        d.text((cx0 + cw - 30 - vw, ry + rh // 2), val, fill=vcol, font=sf_font(28, "medium"), anchor="lm")

    # Кнопка внизу
    by = MH - 188
    d.rounded_rectangle([32, by, MW - 32, by + 100], radius=28, fill=btn_bg)
    d.text((MW // 2, by + 50), btn_lbl, fill=btn_fg, font=sf_font(31, "medium"), anchor="mm")
    d.text((MW // 2, by + 128), foot, fill=muted, font=sf_font(22, "regular"), anchor="mm")

    draw_ios_chrome(img, theme=theme)
    safe_p = re.sub(r"[^a-z0-9_]", "", p) or "pay"
    out = temp_path(f"payment_{safe_p}_{message_id}.jpg")
    img.save(out, "JPEG", quality=93, subsampling=0)
    return out
