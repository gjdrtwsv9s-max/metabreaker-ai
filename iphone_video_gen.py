"""
iPhone Live Video MP4 Engine (iOS 18 / iPhone 16 Pro Animated Screen Recording).
Генерирует ультра-реалистичные 9:16 HD MP4 видеозаписи экрана iPhone с настоящими
шрифтами SF Pro, анимированным Dynamic Island, эффектом Liquid Glass, живым «печатает...»,
накруткой баланса и синтезированными звуками уведомлений iOS — без Chromium (< 45 МБ RAM).
"""

from __future__ import annotations

import hashlib
import math
import os
import random
import re
import shutil
import struct
import subprocess
import time
import wave
from datetime import datetime

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from config import ASSETS_DIR, safe_remove, temp_path
from image_gen import find_asset

W, H = 720, 1280
FPS = 24

_RU_WEEKDAYS = [
    "Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"
]
_RU_MONTHS_GEN = [
    "", "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
]


def _get_ffmpeg_exe() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


# ==============================================================================
# ШРИФТЫ SF PRO (КЭШИРОВАННЫЕ)
# ==============================================================================

_FONT_CACHE: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def _sf_font(size: int, weight: str = "regular") -> ImageFont.FreeTypeFont:
    key = (weight, max(10, int(size)))
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]

    candidates = []
    if weight == "bold":
        candidates += ["SF-Pro-Display-Bold.OTF", "SF-Pro-Text-Medium.OTF", "SF-Pro-Text-Regular.OTF"]
    elif weight == "medium":
        candidates += ["SF-Pro-Text-Medium.OTF", "SF-Pro-Display-Bold.OTF", "SF-Pro-Text-Regular.OTF"]
    else:
        candidates += ["SF-Pro-Text-Regular.OTF", "SF-Pro-Text-Medium.OTF", "SF-Pro-Display-Bold.OTF"]

    for fn in candidates:
        p = find_asset(fn)
        if p:
            try:
                f = ImageFont.truetype(p, key[1])
                _FONT_CACHE[key] = f
                return f
            except Exception:
                pass

    sys_fallbacks = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if weight == "bold" else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "C:/Windows/Fonts/arialbd.ttf" if weight == "bold" else "C:/Windows/Fonts/arial.ttf",
    ]
    for p in sys_fallbacks:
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


def _text_w(draw: ImageDraw.ImageDraw, txt: str, font) -> int:
    bb = draw.textbbox((0, 0), txt, font=font)
    return bb[2] - bb[0]


def _wrap_lines(draw: ImageDraw.ImageDraw, text: str, font, max_w: int, max_lines: int = 4) -> list[str]:
    out: list[str] = []
    for para in (text or "").splitlines() or [""]:
        words = para.split()
        if not words:
            continue
        cur = words[0]
        for w in words[1:]:
            cand = f"{cur} {w}"
            if _text_w(draw, cand, font) <= max_w:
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


# ==============================================================================
# EASING-ФУНКЦИИ (ФИЗИКА iOS SPRING)
# ==============================================================================

def _clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def _ease_out_cubic(t: float) -> float:
    t = _clamp01(t)
    return 1.0 - (1.0 - t) ** 3


def _ease_out_back(t: float, s: float = 1.25) -> float:
    t = _clamp01(t)
    t1 = t - 1.0
    return 1.0 + (s + 1.0) * (t1 ** 3) + s * (t1 ** 2)


def _ease_in_out_cubic(t: float) -> float:
    t = _clamp01(t)
    return 4 * t * t * t if t < 0.5 else 1 - ((-2 * t + 2) ** 3) / 2


# ==============================================================================
# СИНТЕЗАТОР АУТЕНТИЧНЫХ ЗВУКОВ iOS (PURE PYTHON WAV -> AAC)
# ==============================================================================

def _synth_sound_track(duration_sec: float, events: list[tuple[float, str]], out_wav: str) -> str:
    """
    Генерирует чистый 44.1 kHz стерео-WAV трек со звуками iOS:
      - 'push': хрустальный iOS glass tri-tone chime
      - 'msg_in': мягкий входящий pop Telegram
      - 'msg_out': короткий исходящий tick Telegram
      - 'pay': двойной звонкий Apple Pay / Wallet confirmation ding
    """
    sr = 44100
    n_samples = max(sr, int(duration_sec * sr) + sr // 2)
    buf = np.zeros(n_samples, dtype=np.float32)

    def _add_bell(start_s: float, freq: float, dur: float, amp: float = 0.28):
        i0 = int(start_s * sr)
        ln = int(dur * sr)
        if i0 >= n_samples or ln <= 0:
            return
        i1 = min(n_samples, i0 + ln)
        t = np.arange(i1 - i0, dtype=np.float32) / sr
        attack = np.minimum(1.0, t / 0.008)
        decay = np.exp(-t * (6.2 / max(0.08, dur)))
        sig = (
            np.sin(2 * math.pi * freq * t) * 0.72
            + np.sin(2 * math.pi * freq * 2.0 * t) * 0.22 * np.exp(-t * 14.0)
            + np.sin(2 * math.pi * freq * 3.0 * t) * 0.06 * np.exp(-t * 24.0)
        )
        buf[i0:i1] += (sig * attack * decay * amp).astype(np.float32)

    def _add_pop(start_s: float, f0: float, f1: float, dur: float, amp: float = 0.25):
        i0 = int(start_s * sr)
        ln = int(dur * sr)
        if i0 >= n_samples or ln <= 0:
            return
        i1 = min(n_samples, i0 + ln)
        t = np.arange(i1 - i0, dtype=np.float32) / sr
        freqs = f0 + (f1 - f0) * (t / max(0.01, dur))
        phase = 2 * math.pi * np.cumsum(freqs) / sr
        env = np.minimum(1.0, t / 0.004) * np.exp(-t * (10.0 / max(0.03, dur)))
        buf[i0:i1] += (np.sin(phase) * env * amp).astype(np.float32)

    for ev_t, kind in events:
        if ev_t < 0:
            continue
        if kind == "push":
            # Иконичный iOS стеклянный двухнотный перелив (G5 -> C6)
            _add_bell(ev_t, 783.99, 0.28, 0.26)
            _add_bell(ev_t + 0.085, 1046.50, 0.42, 0.30)
        elif kind == "pay":
            # Звонкий кристальный Apple Pay / Wallet confirmation chime (E6 -> B6)
            _add_bell(ev_t, 1318.51, 0.32, 0.26)
            _add_bell(ev_t + 0.095, 1975.53, 0.55, 0.30)
        elif kind == "msg_in":
            # Мягкий pop входящего сообщения Telegram
            _add_pop(ev_t, 520.0, 960.0, 0.075, 0.24)
            _add_bell(ev_t + 0.02, 880.0, 0.14, 0.10)
        elif kind == "msg_out":
            # Лёгкий исходящий tick отправки
            _add_pop(ev_t, 740.0, 480.0, 0.055, 0.18)

    # Мягкий лимитер + стерео PCM16
    buf = np.tanh(buf * 1.15) * 0.92
    pcm = (buf * 32767.0).astype(np.int16)
    stereo = np.repeat(pcm[:, None], 2, axis=1).reshape(-1)
    with wave.open(out_wav, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(stereo.tobytes())
    return out_wav


# ==============================================================================
# АУТЕНТИЧНЫЕ СЛОИ iPHONE 16 PRO / iOS 18 (2× SUPERSAMPLING -> LANCZOS)
# ==============================================================================

_MASK_CACHE: dict[tuple[int, int, int], Image.Image] = {}


def _draw_rounded_mask(w: int, h: int, r: int) -> Image.Image:
    key = (w, h, r)
    if key in _MASK_CACHE:
        return _MASK_CACHE[key]
    m2 = Image.new("L", (w * 2, h * 2), 0)
    d2 = ImageDraw.Draw(m2)
    d2.rounded_rectangle([0, 0, w * 2 - 1, h * 2 - 1], radius=r * 2, fill=255)
    res = m2.resize((w, h), Image.Resampling.LANCZOS)
    if len(_MASK_CACHE) < 64:
        _MASK_CACHE[key] = res
    return res


def _make_app_icon_rgba(app_name: str, size: int = 70) -> Image.Image:
    raw = (app_name or "Telegram").strip()
    low = raw.lower()
    radius = max(10, int(size * 0.24))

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
                out.paste(im, (0, 0), _draw_rounded_mask(size, size, radius))
                return out
            except Exception:
                pass

    # 2× суперсэмплинг для идеально гладких векторных иконок банков и крипто
    S = size * 2
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    if any(k in low for k in ("т-банк", "тбанк", "t-bank", "tbank", "тиньк", "tinkoff")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(255, 221, 45, 255))
        # Чёрный щит Т-Банка
        d.rounded_rectangle([S * 0.22, S * 0.18, S * 0.78, S * 0.74], radius=int(S * 0.14), fill=(22, 22, 26, 255))
        d.polygon([(S * 0.25, S * 0.64), (S * 0.75, S * 0.64), (S * 0.5, S * 0.86)], fill=(22, 22, 26, 255))
        f = _sf_font(int(S * 0.44), "bold")
        d.text((S // 2, int(S * 0.48)), "Т", fill=(255, 221, 45, 255), font=f, anchor="mm")
    elif any(k in low for k in ("альфа", "alfa")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(239, 49, 36, 255))
        f = _sf_font(int(S * 0.52), "bold")
        d.text((S // 2, int(S * 0.43)), "А", fill=(255, 255, 255, 255), font=f, anchor="mm")
        d.rounded_rectangle([S * 0.26, S * 0.72, S * 0.74, S * 0.80], radius=6, fill=(255, 255, 255, 255))
    elif any(k in low for k in ("kaspi", "каспи")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(241, 70, 53, 255))
        f = _sf_font(int(S * 0.52), "bold")
        d.text((S // 2, int(S * 0.50)), "K", fill=(255, 255, 255, 255), font=f, anchor="mm")
    elif any(k in low for k in ("bybit", "байбит")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(18, 20, 24, 255))
        f = _sf_font(int(S * 0.27), "bold")
        d.text((S // 2, int(S * 0.51)), "BYBIT", fill=(247, 166, 0, 255), font=f, anchor="mm")
    elif any(k in low for k in ("ton", "wallet", "кошел")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(0, 152, 234, 255))
        d.polygon([(S * 0.5, S * 0.18), (S * 0.82, S * 0.42), (S * 0.5, S * 0.84), (S * 0.18, S * 0.42)], outline=(255, 255, 255, 255), width=max(5, S // 16))
    elif any(k in low for k in ("stripe", "страйп")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(99, 91, 255, 255))
        f = _sf_font(int(S * 0.56), "bold")
        d.text((S // 2, int(S * 0.50)), "S", fill=(255, 255, 255, 255), font=f, anchor="mm")
    elif any(k in low for k in ("paypal", "пейпал")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(0, 82, 168, 255))
        f = _sf_font(int(S * 0.56), "bold")
        d.text((S // 2, int(S * 0.50)), "P", fill=(255, 255, 255, 255), font=f, anchor="mm")
    elif any(k in low for k in ("whatsapp", "ватсап")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(37, 211, 102, 255))
        d.ellipse([S * 0.22, S * 0.22, S * 0.78, S * 0.78], fill=(255, 255, 255, 255))
        f = _sf_font(int(S * 0.36), "bold")
        d.text((S // 2, int(S * 0.50)), "W", fill=(37, 211, 102, 255), font=f, anchor="mm")
    elif any(k in low for k in ("wb", "wildberries")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(166, 20, 152, 255))
        f = _sf_font(int(S * 0.40), "bold")
        d.text((S // 2, int(S * 0.51)), "WB", fill=(255, 255, 255, 255), font=f, anchor="mm")
    elif any(k in low for k in ("ozon", "озон")):
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(0, 91, 255, 255))
        f = _sf_font(int(S * 0.28), "bold")
        d.text((S // 2, int(S * 0.51)), "OZON", fill=(255, 255, 255, 255), font=f, anchor="mm")
    else:
        colors = [(37, 99, 235), (16, 185, 129), (124, 58, 237), (234, 88, 12), (219, 39, 119)]
        col = colors[sum(ord(c) for c in raw) % len(colors)]
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=radius * 2, fill=(*col, 255))
        f = _sf_font(int(S * 0.50), "bold")
        ch = (raw[0].upper() if raw else "A")
        d.text((S // 2, int(S * 0.50)), ch, fill=(255, 255, 255, 255), font=f, anchor="mm")

    return img.resize((size, size), Image.Resampling.LANCZOS)


def _blend_rgb(bg: tuple[int, int, int], fg: tuple[int, int, int], alpha: float) -> tuple[int, int, int, int]:
    a = _clamp01(alpha)
    return (
        int(bg[0] * (1.0 - a) + fg[0] * a),
        int(bg[1] * (1.0 - a) + fg[1] * a),
        int(bg[2] * (1.0 - a) + fg[2] * a),
        255,
    )


def _draw_ios_chrome(
    canvas: Image.Image,
    theme: str = "dark",
    left_text: str | None = None,
    battery: int = 87,
    island_expand: float = 0.0,
    island_text: str = "",
    island_accent: tuple[int, int, int] = (48, 209, 88),
) -> None:
    """Рисует Status Bar + анимируемый Dynamic Island + Home Indicator поверх кадра 720×1280."""
    d = ImageDraw.Draw(canvas, "RGBA")
    fg = (255, 255, 255, 245) if theme == "dark" else (12, 12, 16, 245)
    fg_soft = (255, 255, 255, 110) if theme == "dark" else (0, 0, 0, 95)

    # Левый текст (время или оператор) — прячем если Dynamic Island сильно расширен
    if island_expand < 0.35:
        lt = left_text or datetime.now().strftime("%H:%M")
        alpha = int(245 * (1.0 - island_expand / 0.35))
        f_sb = _sf_font(27, "medium")
        d.text((46, 28), lt, fill=(fg[0], fg[1], fg[2], alpha), font=f_sb)

    # Правая часть Status Bar (4 полоски связи + Wi-Fi + iOS 18 батарея с цифрой)
    if island_expand < 0.35:
        alpha = int(245 * (1.0 - island_expand / 0.35))
        c_fg = (fg[0], fg[1], fg[2], alpha)
        c_out = (fg_soft[0], fg_soft[1], fg_soft[2], int(alpha * 0.48))

        # 4 полоски сигнала
        bx0 = 548
        for idx, bh in enumerate((8, 12, 16, 20)):
            x = bx0 + idx * 8
            d.rounded_rectangle([x, 51 - bh, x + 5, 51], radius=2, fill=c_fg)

        # Wi-Fi дуги
        wx, wy = 600, 49
        d.ellipse([wx - 3, wy - 4, wx + 3, wy + 2], fill=c_fg)
        for rad in (9, 15):
            d.arc([wx - rad, wy - rad - 1, wx + rad, wy + rad - 1], 220, 320, fill=c_fg, width=3)

        # Горизонтальная батарея iOS 18 с процентом внутри
        px, py, pw, ph = 626, 30, 48, 22
        d.rounded_rectangle([px, py, px + pw, py + ph], radius=6, outline=c_out, width=2)
        d.rounded_rectangle([px + pw + 2, py + 7, px + pw + 5, py + ph - 7], radius=2, fill=c_out)
        fill_w = max(8, int((pw - 4) * (battery / 100.0)))
        batt_col = (48, 209, 88, alpha) if battery >= 75 else c_fg
        d.rounded_rectangle([px + 2, py + 2, px + 2 + fill_w, py + ph - 2], radius=4, fill=batt_col)
        f_bat = _sf_font(15, "bold")
        txt_col = (255, 255, 255, alpha) if battery >= 75 else ((0, 0, 0, alpha) if theme == "dark" else (255, 255, 255, alpha))
        d.text((px + pw // 2, py + ph // 2), str(battery), fill=txt_col, font=f_bat, anchor="mm")

    # Dynamic Island (может плавно расширяться в Live Activity!)
    di_w = int(206 + 380 * island_expand)
    di_h = int(58 + 30 * island_expand)
    di_x = (W - di_w) // 2
    di_y = 18
    di_r = di_h // 2
    d.rounded_rectangle([di_x, di_y, di_x + di_w, di_y + di_h], radius=di_r, fill=(0, 0, 0, 255), outline=(255, 255, 255, 28), width=1)

    if island_expand < 0.25:
        # Фронтальная камера справа внутри островка
        lx, ly = di_x + di_w - 30, di_y + di_h // 2
        d.ellipse([lx - 10, ly - 10, lx + 10, ly + 10], fill=(18, 28, 56, 255))
        d.ellipse([lx - 5, ly - 5, lx + 4, ly + 4], fill=(48, 76, 148, 170))
    elif island_text:
        # Live Activity содержимое при расширении островка
        t_alpha = int(255 * _clamp01((island_expand - 0.3) / 0.5))
        # Зелёный кружок с галочкой слева
        cx, cy = di_x + 42, di_y + di_h // 2
        d.ellipse([cx - 20, cy - 20, cx + 20, cy + 20], fill=(*island_accent, int(t_alpha * 0.25)))
        d.ellipse([cx - 14, cy - 14, cx + 14, cy + 14], fill=(*island_accent, t_alpha))
        d.line([(cx - 6, cy + 1), (cx - 1, cy + 6), (cx + 7, cy - 5)], fill=(255, 255, 255, t_alpha), width=3)
        f_di = _sf_font(23, "bold")
        d.text((di_x + 76, cy), island_text[:34], fill=(255, 255, 255, t_alpha), font=f_di, anchor="lm")

    # Home Indicator внизу экрана
    hi_col = (255, 255, 255, 225) if theme == "dark" else (0, 0, 0, 215)
    d.rounded_rectangle([(W - 246) // 2, H - 22, (W + 246) // 2, H - 13], radius=5, fill=hi_col)


def _load_lockscreen_bg() -> tuple[Image.Image, Image.Image]:
    """Возвращает (основной фон 720×1280, размытый фон для Liquid Glass карточек)."""
    wp_path = find_asset("wallpaper.jpg")
    if wp_path:
        src = Image.open(wp_path).convert("RGB")
        sw, sh = src.size
        scale = max(W / sw, H / sh)
        nw, nh = int(sw * scale), int(sh * scale)
        src = src.resize((nw, nh), Image.Resampling.LANCZOS)
        x0, y0 = (nw - W) // 2, (nh - H) // 2
        bg = src.crop((x0, y0, x0 + W, y0 + H))
    else:
        # Премиальный iOS 18 mesh градиент
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        r = np.clip(18 + 65 * np.exp(-((xx - 540) ** 2 + (yy - 360) ** 2) / 140000), 0, 255)
        g = np.clip(22 + 52 * np.exp(-((xx - 190) ** 2 + (yy - 280) ** 2) / 150000), 0, 255)
        b = np.clip(46 + 135 * np.exp(-((xx - 340) ** 2 + (yy - 560) ** 2) / 220000), 0, 255)
        bg = Image.fromarray(np.stack([r, g, b], axis=-1).astype(np.uint8), "RGB")

    # Лёгкая кинематографичная виньетка
    bg_rgba = bg.convert("RGBA")
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    for y in range(0, H, 4):
        frac = y / H
        a = int(68 * (1 - frac) ** 2 + 105 * (frac ** 2.4))
        od.rectangle([0, y, W, y + 4], fill=(0, 0, 0, min(140, a)))
    bg_final = Image.alpha_composite(bg_rgba, ov).convert("RGB")
    bg_blur = bg_final.filter(ImageFilter.GaussianBlur(radius=22))
    return bg_final, bg_blur


def _draw_glass_notif(
    frame: Image.Image,
    bg_blur: Image.Image,
    x: int,
    y: int,
    cw: int,
    app_name: str,
    msg_text: str,
    time_label: str,
    icon_img: Image.Image,
    opacity: float = 1.0,
) -> int:
    """Рисует стеклянную карточку уведомления iOS 18 с настоящим backdrop blur и возвращает её высоту."""
    f_title = _sf_font(26, "medium")
    f_time = _sf_font(21, "regular")
    f_body = _sf_font(24, "regular")
    tmp_d = ImageDraw.Draw(frame)
    lines = _wrap_lines(tmp_d, msg_text, f_body, cw - 126, max_lines=3)
    ch = max(112, 58 + len(lines) * 31 + 18)

    if opacity <= 0.02 or y + ch < 0 or y >= H:
        return ch

    card = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    # Срезаем настоящий размытый фон строго под карточкой!
    cy0 = max(0, min(H - ch, int(y)))
    cx0 = max(0, min(W - cw, int(x)))
    blur_slice = bg_blur.crop((cx0, cy0, cx0 + cw, cy0 + ch)).convert("RGBA")
    tint = Image.new("RGBA", (cw, ch), (28, 30, 38, 165))
    glass = Image.alpha_composite(blur_slice, tint)

    mask = _draw_rounded_mask(cw, ch, 34)
    card.paste(glass, (0, 0), mask)

    cd = ImageDraw.Draw(card, "RGBA")
    cd.rounded_rectangle([1, 1, cw - 2, ch - 2], radius=34, outline=(255, 255, 255, 56), width=2)

    # Иконка приложения
    ix, iy = 22, (ch - icon_img.height) // 2
    card.alpha_composite(icon_img, (ix, iy))

    # Заголовок, время и текст
    tx = 22 + icon_img.width + 18
    cd.text((tx, 21), app_name[:28], fill=(255, 255, 255, 255), font=f_title)
    tw = _text_w(cd, time_label, f_time)
    cd.text((cw - 24 - tw, 24), time_label, fill=(220, 224, 234, 175), font=f_time)

    by = 56
    for ln in lines:
        cd.text((tx, by), ln, fill=(242, 244, 248, 242), font=f_body)
        by += 31

    if opacity < 0.99:
        r, g, b, a = card.split()
        a = a.point(lambda p: int(p * opacity))
        card = Image.merge("RGBA", (r, g, b, a))

    frame.alpha_composite(card, (int(x), int(y)))
    return ch


def _encode_frames_to_mp4(
    frames_iter,
    audio_wav: str,
    out_mp4: str,
) -> str:
    """Кодирует поток RGB-кадров 720×1280 + WAV в H.264/AAC MP4 с уникальным MD5 (без deadlock stderr)."""
    ffmpeg = _get_ffmpeg_exe()
    rand_tag = hashlib.sha256(os.urandom(16)).hexdigest()[:16]
    err_log = out_mp4 + ".ff.log"
    cmd = [
        ffmpeg, "-y",
        "-loglevel", "error",
        "-f", "rawvideo",
        "-vcodec", "rawvideo",
        "-pix_fmt", "rgb24",
        "-s", f"{W}x{H}",
        "-r", str(FPS),
        "-i", "-",
        "-i", audio_wav,
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "22",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "128k",
        "-shortest",
        "-movflags", "+faststart",
        "-metadata", f"comment=mb_ios_{rand_tag}",
        out_mp4,
    ]
    with open(err_log, "wb") as err_f:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=err_f,
        )
        assert proc.stdin is not None
        try:
            for fr in frames_iter:
                proc.stdin.write(fr.convert("RGB").tobytes())
            proc.stdin.close()
        except Exception:
            proc.kill()
            raise
        rc = proc.wait(timeout=120)
    stderr = ""
    try:
        with open(err_log, "r", encoding="utf-8", errors="ignore") as ef:
            stderr = ef.read()
    except Exception:
        pass
    finally:
        safe_remove(err_log)
    if rc != 0 or not os.path.exists(out_mp4):
        raise RuntimeError(f"FFmpeg encode failed (rc={rc}): {stderr[-300:]}")
    return out_mp4


# ==============================================================================
# РЕЖИМ 1: 💸 ПОТОК ЖИВЫХ ПУШЕЙ НА ЭКРАНЕ БЛОКИРОВКИ iPHONE (LOCK SCREEN)
# ==============================================================================

def generate_push_rain_video(raw_items: list[tuple[str, str]], msg_id: int) -> dict:
    """
    raw_items: список пар (app_name, text), 1..6 уведомлений.
    Возвращает {'path', 'duration', 'md5', 'size_mb'}.
    """
    items = [(a.strip() or "Т-Банк", t.strip() or "Новое уведомление") for a, t in raw_items if t.strip()][:6]
    if not items:
        items = [
            ("Т-Банк", "Пополнение +45 000 ₽ от Иван К. Баланс: 184 920 ₽"),
            ("СберБанк", "Зачисление +28 500 ₽ • СБП без комиссии"),
            ("Binance", "Deposit Confirmed: +1 250.00 USDT (TRC20)"),
            ("Telegram", "Артём: Выплата прилетела за 2 минуты, льём дальше 🔥"),
        ]

    bg_rgb, bg_blur = _load_lockscreen_bg()
    now = datetime.now()
    ru_date = f"{_RU_WEEKDAYS[now.weekday()]}, {now.day} {_RU_MONTHS_GEN[now.month]}"
    clock_str = now.strftime("%H:%M")

    # Предрендерим статическую подложку экрана блокировки (замок + дата + часы + фонарик + камера)
    base_ls = bg_rgb.convert("RGBA")
    bd = ImageDraw.Draw(base_ls, "RGBA")
    # Замочек Face ID
    lx, ly = W // 2, 118
    bd.arc([lx - 11, ly - 20, lx + 11, ly + 2], 180, 360, fill=(255, 255, 255, 225), width=3)
    bd.rounded_rectangle([lx - 13, ly - 8, lx + 13, ly + 12], radius=5, fill=(255, 255, 255, 230))
    # Дата + большие часы iOS 18
    bd.text((W // 2, 162), ru_date, fill=(255, 255, 255, 235), font=_sf_font(33, "medium"), anchor="mm")
    bd.text((W // 2, 266), clock_str, fill=(255, 255, 255, 238), font=_sf_font(148, "bold"), anchor="mm")

    # Нижние кнопки Фонарик и Камера
    for bx, is_cam in ((112, False), (W - 112, True)):
        by = H - 118
        bd.ellipse([bx - 42, by - 42, bx + 42, by + 42], fill=(24, 26, 32, 145), outline=(255, 255, 255, 52), width=2)
        if not is_cam:
            bd.rounded_rectangle([bx - 8, by - 16, bx + 8, by + 18], radius=4, fill=(255, 255, 255, 235))
            bd.rectangle([bx - 11, by - 20, bx + 11, by - 11], fill=(255, 255, 255, 235))
        else:
            bd.rounded_rectangle([bx - 18, by - 12, bx + 18, by + 14], radius=6, fill=(255, 255, 255, 235))
            bd.rectangle([bx - 8, by - 17, bx + 8, by - 11], fill=(255, 255, 255, 235))
            bd.ellipse([bx - 7, by - 5, bx + 7, by + 9], fill=(24, 26, 32, 240))

    icons = [_make_app_icon_rgba(a, 68) for a, _ in items]

    # Расписание прилёта каждого пуша
    start_delay = 0.65
    step_sec = 1.25
    arrive_times = [start_delay + i * step_sec for i in range(len(items))]
    duration = arrive_times[-1] + 2.3
    total_frames = int(duration * FPS)
    battery = random.randint(78, 94)

    wav_path = temp_path(f"ios_push_snd_{msg_id}.wav")
    out_mp4 = temp_path(f"ios_push_rain_{msg_id}.mp4")
    _synth_sound_track(duration, [(t, "push") for t in arrive_times], wav_path)

    # Оценим высоты всех карточек заранее
    tmp_d = ImageDraw.Draw(base_ls)
    f_body = _sf_font(24, "regular")
    cw = W - 44
    card_heights = [max(112, 58 + len(_wrap_lines(tmp_d, txt, f_body, cw - 126, 3)) * 31 + 18) for _, txt in items]

    def _frames():
        gap = 14
        top_anchor = 396
        for fi in range(total_frames):
            t = fi / FPS
            frame = base_ls.copy()

            # Собираем появившиеся уведомления (новые — сверху, старые сдвигаются вниз!)
            active = [i for i, at in enumerate(arrive_times) if t >= at]
            # Лёгкая пульсация Dynamic Island при прилёте нового пуша
            pulse = 0.0
            for at in arrive_times:
                dt = t - at
                if 0.0 <= dt < 0.45:
                    pulse = max(pulse, math.sin(dt / 0.45 * math.pi) * 0.09)

            # Рисуем сверху вниз: самый свежий наверху (reverse order)
            cur_y = float(top_anchor)
            for pos_idx, idx in enumerate(reversed(active)):
                at = arrive_times[idx]
                prog = _clamp01((t - at) / 0.42)
                eased = _ease_out_back(prog, 1.1)
                ch = card_heights[idx]
                if pos_idx == 0:
                    # Свежий пуш выезжает сверху и мягко проявляется
                    draw_y = cur_y - (1.0 - eased) * 110.0
                    alpha = _clamp01(prog * 1.8)
                    # Плавное раздвигание места под новый пуш
                    cur_y += (ch + gap) * _ease_out_cubic(prog)
                else:
                    draw_y = cur_y
                    alpha = 1.0 if draw_y + ch < H - 175 else max(0.0, 1.0 - (draw_y + ch - (H - 175)) / 120.0)
                    cur_y += ch + gap

                age = t - at
                t_lbl = "сейчас" if age < 3.5 else "1 мин назад"
                _draw_glass_notif(
                    frame, bg_blur, 22, draw_y, cw,
                    items[idx][0], items[idx][1], t_lbl, icons[idx], opacity=alpha
                )

            _draw_ios_chrome(frame, theme="dark", left_text="MegaFon", battery=battery, island_expand=pulse)
            yield frame

    try:
        _encode_frames_to_mp4(_frames(), wav_path, out_mp4)
    finally:
        safe_remove(wav_path)

    with open(out_mp4, "rb") as f:
        md5 = hashlib.md5(f.read()).hexdigest()[:12]
    return {
        "path": out_mp4,
        "duration": round(duration, 1),
        "md5": md5,
        "size_mb": round(os.path.getsize(out_mp4) / (1024 * 1024), 2),
    }


# ==============================================================================
# РЕЖИМ 2: 💬 ЖИВАЯ ПЕРЕПИСКА TELEGRAM НА iPHONE (С ЭФФЕКТОМ «печатает...»)
# ==============================================================================

def generate_live_chat_video(contact_name: str, raw_messages: list[str], msg_id: int) -> dict:
    clean_name = (contact_name or "Артём | Lead").strip() or "Артём | Lead"
    parsed: list[tuple[bool, str]] = []
    for m in raw_messages:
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
        parsed = [
            (False, "Привет! Выплата по офферу уже ушла?"),
            (True, "Да, только что отправил 1 250 USDT на TRC20 🔥"),
            (False, "Огонь, уже пришло на кошелёк! Масштабируемся завтра?"),
            (True, "Конечно, заливаем ×3 с самого утра 🚀"),
        ]
    parsed = parsed[:8]

    # График появления каждого сообщения + периоды "печатает..." перед входящими
    t_cursor = 0.5
    schedule: list[dict] = []
    sound_events: list[tuple[float, str]] = []
    now = datetime.now()
    base_min = now.hour * 60 + now.minute - len(parsed)

    for idx, (is_me, txt) in enumerate(parsed):
        typing_start = None
        if not is_me:
            typing_start = t_cursor
            t_cursor += 0.95  # показываем "печатает..." 0.95 сек
        else:
            t_cursor += 0.55
        appear_t = t_cursor
        m_tot = (base_min + idx) % (24 * 60)
        ts = f"{m_tot // 60:02d}:{m_tot % 60:02d}"
        schedule.append({
            "is_me": is_me,
            "text": txt,
            "ts": ts,
            "typing_start": typing_start,
            "appear_t": appear_t,
        })
        sound_events.append((appear_t, "msg_out" if is_me else "msg_in"))
        t_cursor += 0.95 + min(0.9, len(txt) * 0.012)

    duration = t_cursor + 1.4
    total_frames = int(duration * FPS)
    battery = random.randint(76, 94)

    # Фон Telegram Dark Night с мягким градиентом
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    r = np.clip(13 + 18 * np.exp(-((xx - 130) ** 2 + (yy - 340) ** 2) / 140000), 0, 255)
    g = np.clip(21 + 26 * np.exp(-((xx - 130) ** 2 + (yy - 340) ** 2) / 140000), 0, 255)
    b = np.clip(33 + 42 * np.exp(-((xx - 580) ** 2 + (yy - 860) ** 2) / 180000), 0, 255)
    bg_chat = Image.fromarray(np.stack([r, g, b], axis=-1).astype(np.uint8), "RGB").convert("RGBA")

    # Предварительно посчитаем размеры пузырей
    f_msg = _sf_font(27, "regular")
    f_ts = _sf_font(18, "regular")
    tmp_d = ImageDraw.Draw(bg_chat)
    max_bw = int(W * 0.74)
    for item in schedule:
        lines = _wrap_lines(tmp_d, item["text"], f_msg, max_bw - 44, max_lines=6)
        item["lines"] = lines
        lw = max(_text_w(tmp_d, ln, f_msg) for ln in lines)
        ts_w = _text_w(tmp_d, item["ts"], f_ts) + (26 if item["is_me"] else 6)
        # Если последняя строка короткая, ставим время в ту же строку
        last_w = _text_w(tmp_d, lines[-1], f_msg)
        if last_w + ts_w + 18 <= max_bw - 44:
            bw = max(lw, last_w + ts_w + 18) + 42
            bh = len(lines) * 34 + 28
            item["inline_ts"] = True
        else:
            bw = max(lw, ts_w) + 42
            bh = len(lines) * 34 + 50
            item["inline_ts"] = False
        item["bw"] = min(max_bw, max(126, bw))
        item["bh"] = bh

    # Аватар контакта
    av_cols = [(238, 82, 83), (46, 134, 222), (16, 172, 132), (108, 92, 231), (255, 159, 67)]
    av_col = av_cols[sum(ord(c) for c in clean_name) % len(av_cols)]

    wav_path = temp_path(f"ios_chat_snd_{msg_id}.wav")
    out_mp4 = temp_path(f"ios_live_chat_{msg_id}.mp4")
    _synth_sound_track(duration, sound_events, wav_path)

    chat_top = 186
    chat_bottom = H - 122

    def _frames():
        for fi in range(total_frames):
            t = fi / FPS
            frame = bg_chat.copy()
            d = ImageDraw.Draw(frame, "RGBA")

            # Определяем, печатает ли сейчас собеседник
            is_typing = any(
                (it["typing_start"] is not None) and (it["typing_start"] <= t < it["appear_t"])
                for it in schedule
            )

            # Собираем видимые сообщения + плашку "печатает..."
            visible = [it for it in schedule if t >= it["appear_t"]]
            total_h = 58  # плашка "Сегодня"
            for it in visible:
                total_h += it["bh"] + 14
            if is_typing:
                total_h += 70

            avail_h = chat_bottom - chat_top
            scroll_y = max(0, total_h - avail_h + 18)

            # Рисуем область сообщений
            y = chat_top + 16 - scroll_y
            # Плашка "Сегодня"
            pill_w = 128
            if y + 36 > chat_top - 20:
                d.rounded_rectangle([(W - pill_w) // 2, y, (W + pill_w) // 2, y + 36], radius=18, fill=(20, 32, 46, 210))
                d.text((W // 2, y + 18), "Сегодня", fill=(225, 234, 245, 230), font=_sf_font(20, "medium"), anchor="mm")
            y += 54

            for it in visible:
                prog = _clamp01((t - it["appear_t"]) / 0.28)
                ease = _ease_out_back(prog, 0.9)
                bw, bh = it["bw"], it["bh"]
                alpha = int(255 * _clamp01(prog * 2.2))
                dy = int((1.0 - ease) * 26)
                by = y + dy

                if by + bh > chat_top - 30 and by < chat_bottom + 20:
                    if it["is_me"]:
                        bx = W - 26 - bw
                        fill_c = (47, 118, 200, alpha)
                        d.rounded_rectangle([bx, by, bx + bw, by + bh], radius=26, fill=fill_c)
                        # Хвостик справа
                        d.polygon([(bx + bw - 14, by + bh - 2), (bx + bw + 8, by + bh), (bx + bw - 4, by + bh - 18)], fill=fill_c)
                    else:
                        bx = 26
                        fill_c = (26, 40, 56, alpha)
                        d.rounded_rectangle([bx, by, bx + bw, by + bh], radius=26, fill=fill_c)
                        # Хвостик слева
                        d.polygon([(bx + 14, by + bh - 2), (bx - 8, by + bh), (bx + 4, by + bh - 18)], fill=fill_c)

                    ty = by + 13
                    for ln in it["lines"]:
                        d.text((bx + 20, ty), ln, fill=(255, 255, 255, alpha), font=f_msg)
                        ty += 34

                    # Время + двойные галочки ✓✓
                    ts_c = (210, 232, 255, int(alpha * 0.82)) if it["is_me"] else (155, 175, 198, int(alpha * 0.78))
                    ts_w = _text_w(d, it["ts"], f_ts)
                    tx_pos = bx + bw - 20 - ts_w - (24 if it["is_me"] else 0)
                    ty_pos = by + bh - 26
                    d.text((tx_pos, ty_pos), it["ts"], fill=ts_c, font=f_ts)
                    if it["is_me"]:
                        cx = bx + bw - 36
                        cy = by + bh - 17
                        chk_c = (154, 212, 255, alpha)
                        d.line([(cx, cy), (cx + 4, cy + 4), (cx + 11, cy - 5)], fill=chk_c, width=2)
                        d.line([(cx + 6, cy), (cx + 10, cy + 4), (cx + 17, cy - 5)], fill=chk_c, width=2)

                y += bh + 14

            # Анимированный пузырь "печатает..." (3 прыгающие точки!)
            if is_typing and y < chat_bottom + 10:
                bx, by, bw, bh = 26, y, 108, 56
                d.rounded_rectangle([bx, by, bx + bw, by + bh], radius=26, fill=(26, 40, 56, 240))
                for di in range(3):
                    bounce = math.sin(t * 9.0 - di * 0.9) * 5.0
                    dx = bx + 30 + di * 24
                    dy = by + 28 + bounce
                    dot_a = int(175 + 75 * (0.5 + 0.5 * math.sin(t * 9.0 - di * 0.9)))
                    d.ellipse([dx - 6, dy - 6, dx + 6, dy + 6], fill=(160, 185, 210, dot_a))

            # Верхняя навигационная панель Telegram iOS 18 (поверх прокрутки!)
            d.rectangle([0, 0, W, chat_top], fill=(22, 32, 43, 248))
            d.line([(0, chat_top), (W, chat_top)], fill=(255, 255, 255, 20), width=1)

            # Кнопка < 14 слева
            d.line([(38, 120), (22, 136), (38, 152)], fill=(94, 181, 247, 255), width=4)
            d.rounded_rectangle([48, 122, 92, 150], radius=14, fill=(94, 181, 247, 255))
            d.text((70, 136), "14", fill=(255, 255, 255, 255), font=_sf_font(19, "bold"), anchor="mm")

            # Имя и динамический статус ("печатает..." / "в сети")
            d.text((W // 2, 122), clean_name[:22], fill=(255, 255, 255, 255), font=_sf_font(28, "bold"), anchor="mm")
            if is_typing:
                dots = "." * (1 + (int(t * 3.5) % 3))
                d.text((W // 2, 154), f"печатает{dots}", fill=(94, 181, 247, 255), font=_sf_font(21, "medium"), anchor="mm")
            else:
                d.text((W // 2, 154), "в сети", fill=(94, 181, 247, 235), font=_sf_font(21, "regular"), anchor="mm")

            # Аватар справа
            ax, ay = W - 54, 136
            d.ellipse([ax - 30, ay - 30, ax + 30, ay + 30], fill=(*av_col, 255))
            d.text((ax, ay), clean_name[0].upper(), fill=(255, 255, 255, 255), font=_sf_font(28, "bold"), anchor="mm")

            # Нижняя панель ввода Telegram iOS
            d.rectangle([0, chat_bottom, W, H], fill=(22, 32, 43, 252))
            d.line([(0, chat_bottom), (W, chat_bottom)], fill=(255, 255, 255, 20), width=1)
            # Поле ввода
            d.rounded_rectangle([84, chat_bottom + 18, W - 84, chat_bottom + 76], radius=29, fill=(14, 22, 33, 255), outline=(255, 255, 255, 28), width=1)
            d.text((112, chat_bottom + 47), "Сообщение", fill=(125, 145, 165, 210), font=_sf_font(25, "regular"), anchor="lm")
            # Скрепка слева и микрофон справа
            d.ellipse([28, chat_bottom + 30, 62, chat_bottom + 64], outline=(140, 158, 175, 220), width=3)
            d.rounded_rectangle([W - 54, chat_bottom + 26, W - 34, chat_bottom + 56], radius=10, outline=(140, 158, 175, 220), width=3)
            d.line([(W - 44, chat_bottom + 56), (W - 44, chat_bottom + 67)], fill=(140, 158, 175, 220), width=3)

            _draw_ios_chrome(frame, theme="dark", battery=battery)
            yield frame

    try:
        _encode_frames_to_mp4(_frames(), wav_path, out_mp4)
    finally:
        safe_remove(wav_path)

    with open(out_mp4, "rb") as f:
        md5 = hashlib.md5(f.read()).hexdigest()[:12]
    return {
        "path": out_mp4,
        "duration": round(duration, 1),
        "md5": md5,
        "size_mb": round(os.path.getsize(out_mp4) / (1024 * 1024), 2),
    }


# ==============================================================================
# РЕЖИМ 3: 📈 ЖИВОЙ РОСТ БАЛАНСА + DYNAMIC ISLAND LIVE ACTIVITY
# ==============================================================================

def _fmt_currency(val: float, style: str) -> str:
    if style in ("sber", "tbank"):
        return f"{int(round(val)):,} ₽".replace(",", " ")
    if style == "kaspi":
        return f"{int(round(val)):,} ₸".replace(",", " ")
    return f"${val:,.2f}"


def generate_balance_surge_video(
    style: str,
    start_balance: float,
    added_amount: float,
    sender_label: str,
    msg_id: int,
) -> dict:
    st = (style or "crypto").lower().strip()
    if any(k in st for k in ("sber", "сбер")):
        st = "sber"
    elif any(k in st for k in ("tbank", "t-bank", "тиньк", "тбанк")):
        st = "tbank"
    elif any(k in st for k in ("stripe", "страйп")):
        st = "stripe"
    elif any(k in st for k in ("kaspi", "каспи")):
        st = "kaspi"
    else:
        st = "crypto"

    start_val = max(0.0, float(start_balance))
    add_val = max(1.0, float(added_amount))
    end_val = start_val + add_val
    sender = (sender_label or ("Выплата CPA-партнёрки" if st != "stripe" else "Stripe Payout")).strip()[:30]

    theme = "light" if st in ("stripe", "kaspi") else "dark"
    if st == "sber":
        bg_col, card_col, fg_col, muted_col = (13, 18, 15), (24, 30, 26), (255, 255, 255), (142, 148, 146)
        accent, title_app, icon_key = (33, 160, 56), "СберБанк Онлайн", "sber"
        old_txs = [("Перевод СБП • Максим В.", "+18 400 ₽", "Вчера, 19:42"), ("Кэшбэк Спасибо", "+2 150 ₽", "Вчера, 11:15")]
    elif st == "tbank":
        bg_col, card_col, fg_col, muted_col = (16, 16, 19), (28, 28, 33), (255, 255, 255), (145, 145, 154)
        accent, title_app, icon_key = (255, 221, 45), "Т-Банк • Black", "tbank"
        old_txs = [("Перевод • Артём С.", "+32 000 ₽", "Вчера, 21:10"), ("Процент на остаток", "+4 820 ₽", "Вчера, 09:00")]
    elif st == "stripe":
        bg_col, card_col, fg_col, muted_col = (246, 248, 252), (255, 255, 255), (10, 37, 64), (105, 115, 134)
        accent, title_app, icon_key = (99, 91, 255), "stripe • Balance", "stripe"
        old_txs = [("Checkout • Alex M.", "+$349.00", "Yesterday, 18:14"), ("Subscription Renewal", "+$199.00", "Yesterday, 12:05")]
    elif st == "kaspi":
        bg_col, card_col, fg_col, muted_col = (245, 245, 247), (255, 255, 255), (24, 24, 28), (132, 132, 140)
        accent, title_app, icon_key = (241, 70, 53), "Kaspi Gold", "kaspi"
        old_txs = [("Перевод • Ерлан К.", "+145 000 ₸", "Вчера, 20:15"), ("Kaspi Бонус", "+8 500 ₸", "Вчера, 14:20")]
    else:
        bg_col, card_col, fg_col, muted_col = (11, 13, 18), (22, 25, 34), (255, 255, 255), (140, 146, 160)
        accent, title_app, icon_key = (10, 132, 255), "USDT Wallet • TRC20", "binance"
        old_txs = [("Получено USDT (TRC20)", "+$840.00", "Вчера, 22:08"), ("Стейкинг TON", "+$112.40", "Вчера, 10:30")]

    add_str = "+" + _fmt_currency(add_val, st)
    banner_icon = _make_app_icon_rgba(icon_key, 62)

    duration = 6.2
    total_frames = int(duration * FPS)
    battery = random.randint(80, 95)

    t_trigger = 1.05
    t_count_start = 1.35
    t_count_end = 3.25
    t_island_close = 4.65

    wav_path = temp_path(f"ios_bal_snd_{msg_id}.wav")
    out_mp4 = temp_path(f"ios_balance_{msg_id}.mp4")
    _synth_sound_track(duration, [(t_trigger, "pay")], wav_path)

    # Подложка + размытая версия для баннера
    base_bg = Image.new("RGB", (W, H), bg_col)
    if theme == "dark":
        # Мягкое верхнее акцентное свечение
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        glow = np.exp(-((xx - W / 2) ** 2 + (yy - 160) ** 2) / 140000.0) * 0.16
        arr = np.array(base_bg, dtype=np.float32)
        for ci in range(3):
            arr[:, :, ci] = np.clip(arr[:, :, ci] + accent[ci] * glow, 0, 255)
        base_bg = Image.fromarray(arr.astype(np.uint8), "RGB")
    bg_blur = base_bg.filter(ImageFilter.GaussianBlur(radius=18))

    def _frames():
        green = (48, 209, 88) if theme == "dark" else (22, 163, 74)
        for fi in range(total_frames):
            t = fi / FPS
            frame = base_bg.convert("RGBA")
            d = ImageDraw.Draw(frame, "RGBA")

            # Анимация расширения Dynamic Island
            if t < t_trigger:
                di_exp = 0.0
            elif t < t_trigger + 0.45:
                di_exp = _ease_out_back((t - t_trigger) / 0.45, 0.9)
                di_exp = min(1.05, max(0.0, di_exp))
            elif t < t_island_close:
                di_exp = 1.0
            elif t < t_island_close + 0.45:
                di_exp = 1.0 - _ease_in_out_cubic((t - t_island_close) / 0.45)
            else:
                di_exp = 0.0

            # Плавная накрутка баланса
            if t < t_count_start:
                cur_bal = start_val
                count_prog = 0.0
            elif t < t_count_end:
                count_prog = _ease_out_cubic((t - t_count_start) / (t_count_end - t_count_start))
                cur_bal = start_val + add_val * count_prog
            else:
                count_prog = 1.0
                cur_bal = end_val

            # Шапка приложения
            d.text((W // 2, 134), title_app, fill=(*fg_col, 235), font=_sf_font(27, "medium"), anchor="mm")

            # Большой живой баланс
            d.text((W // 2, 210), "Общий баланс", fill=(*muted_col, 220), font=_sf_font(23, "regular"), anchor="mm")
            bal_text = _fmt_currency(cur_bal, st)
            d.text((W // 2, 286), bal_text, fill=(*fg_col, 255), font=_sf_font(74, "bold"), anchor="mm")

            # Зелёная плашка прироста (+45 000 ₽)
            if count_prog > 0.01:
                p_alpha = _clamp01(count_prog * 2.5)
                p_txt = f"+{_fmt_currency(add_val, st)} только что"
                pw = _text_w(d, p_txt, _sf_font(22, "bold")) + 40
                pill_fill = _blend_rgb(bg_col, green, 0.20 * p_alpha)
                pill_txt = _blend_rgb(bg_col, green, p_alpha)
                d.rounded_rectangle([(W - pw) // 2, 344, (W + pw) // 2, 388], radius=22, fill=pill_fill)
                d.text((W // 2, 366), p_txt, fill=pill_txt, font=_sf_font(22, "bold"), anchor="mm")

            # 4 круглые кнопки действий (Отправить / Пополнить / Обмен / Ещё)
            act_labels = ["Отправить", "Пополнить", "Обмен", "Ещё"]
            for idx, lbl in enumerate(act_labels):
                ax = 114 + idx * 164
                ay = 468
                fill_btn = (*accent, 255) if idx == 0 else (*card_col, 255)
                d.ellipse([ax - 40, ay - 40, ax + 40, ay + 40], fill=fill_btn)
                ico_col = (18, 18, 22, 255) if (idx == 0 and st == "tbank") else ((255, 255, 255, 255) if idx == 0 else (*fg_col, 235))
                if idx == 0:
                    # Стрелка вверх
                    d.line([(ax, ay + 14), (ax, ay - 14)], fill=ico_col, width=4)
                    d.line([(ax - 10, ay - 4), (ax, ay - 14), (ax + 10, ay - 4)], fill=ico_col, width=4)
                elif idx == 1:
                    # Стрелка вниз
                    d.line([(ax, ay - 14), (ax, ay + 14)], fill=ico_col, width=4)
                    d.line([(ax - 10, ay + 4), (ax, ay + 14), (ax + 10, ay + 4)], fill=ico_col, width=4)
                elif idx == 2:
                    # Две стрелки обмена влево/вправо
                    d.line([(ax - 13, ay - 6), (ax + 13, ay - 6)], fill=ico_col, width=3)
                    d.line([(ax + 6, ay - 12), (ax + 13, ay - 6), (ax + 6, ay)], fill=ico_col, width=3)
                    d.line([(ax - 13, ay + 7), (ax + 13, ay + 7)], fill=ico_col, width=3)
                    d.line([(ax - 6, ay + 1), (ax - 13, ay + 7), (ax - 6, ay + 13)], fill=ico_col, width=3)
                else:
                    # Три точки
                    for dx in (-12, 0, 12):
                        d.ellipse([ax + dx - 4, ay - 4, ax + dx + 4, ay + 4], fill=ico_col)
                d.text((ax, ay + 62), lbl, fill=(*muted_col, 235), font=_sf_font(20, "medium"), anchor="mm")

            # Заголовок истории операций
            d.text((38, 594), "Последние операции", fill=(*fg_col, 240), font=_sf_font(27, "bold"))

            # Карточка истории операций (новая зелёная транзакция плавно влетает сверху!)
            list_x, list_y, list_w = 28, 646, W - 56
            slide_p = _ease_out_cubic(_clamp01((t - t_count_start) / 0.55)) if t >= t_count_start else 0.0
            row_h = 114

            # Новая транзакция
            if slide_p > 0.01:
                ry = int(list_y - (1.0 - slide_p) * 32)
                c_card = _blend_rgb(bg_col, card_col, slide_p)
                c_out = _blend_rgb(bg_col, green, 0.55 * slide_p)
                c_circ = _blend_rgb(card_col, green, 0.22 * slide_p)
                c_grn = _blend_rgb(bg_col, green, slide_p)
                c_fg = _blend_rgb(bg_col, fg_col, slide_p)
                d.rounded_rectangle([list_x, ry, list_x + list_w, ry + row_h - 10], radius=24, fill=c_card, outline=c_out, width=2)
                d.ellipse([list_x + 22, ry + 26, list_x + 74, ry + 78], fill=c_circ)
                d.text((list_x + 48, ry + 52), "+", fill=c_grn, font=_sf_font(34, "bold"), anchor="mm")
                d.text((list_x + 92, ry + 26), sender, fill=c_fg, font=_sf_font(24, "medium"))
                d.text((list_x + 92, ry + 60), "Только что • Зачислено", fill=c_grn, font=_sf_font(19, "regular"))
                aw = _text_w(d, add_str, _sf_font(25, "bold"))
                d.text((list_x + list_w - 22 - aw, ry + 36), add_str, fill=c_grn, font=_sf_font(25, "bold"))

            # Старые транзакции плавно сдвигаются вниз
            shift = int(row_h * slide_p)
            old_circ = _blend_rgb(card_col, accent, 0.20)
            for idx, (tx_name, tx_amt, tx_tm) in enumerate(old_txs):
                ry = list_y + shift + idx * row_h
                d.rounded_rectangle([list_x, ry, list_x + list_w, ry + row_h - 10], radius=24, fill=(*card_col, 255))
                d.ellipse([list_x + 22, ry + 26, list_x + 74, ry + 78], fill=old_circ)
                d.line([(list_x + 48, ry + 41), (list_x + 48, ry + 63)], fill=(*accent, 255), width=3)
                d.line([(list_x + 40, ry + 55), (list_x + 48, ry + 63), (list_x + 56, ry + 55)], fill=(*accent, 255), width=3)
                d.text((list_x + 92, ry + 26), tx_name, fill=(*fg_col, 255), font=_sf_font(24, "medium"))
                d.text((list_x + 92, ry + 60), tx_tm, fill=(*muted_col, 255), font=_sf_font(19, "regular"))
                aw = _text_w(d, tx_amt, _sf_font(24, "bold"))
                d.text((list_x + list_w - 22 - aw, ry + 36), tx_amt, fill=(*green, 255), font=_sf_font(24, "bold"))

            # Всплывающий iOS-баннер зачисления сверху (t_trigger .. t_island_close)
            if t_trigger <= t <= t_island_close + 0.4:
                if t < t_trigger + 0.35:
                    bp = _ease_out_back((t - t_trigger) / 0.35, 1.0)
                    by = 114 - (1.0 - bp) * 140
                    ba = _clamp01((t - t_trigger) / 0.2)
                elif t > t_island_close:
                    bp = _ease_in_out_cubic((t - t_island_close) / 0.38)
                    by = 114 - bp * 150
                    ba = 1.0 - bp
                else:
                    by = 114
                    ba = 1.0
                _draw_glass_notif(
                    frame, bg_blur, 22, by, W - 44,
                    title_app.split("•")[0].strip(),
                    f"Зачисление {add_str} • {sender}",
                    "сейчас",
                    banner_icon,
                    opacity=ba,
                )

            _draw_ios_chrome(
                frame,
                theme=theme,
                battery=battery,
                island_expand=min(1.0, di_exp),
                island_text=f"{add_str} зачислено",
                island_accent=green,
            )
            yield frame

    try:
        _encode_frames_to_mp4(_frames(), wav_path, out_mp4)
    finally:
        safe_remove(wav_path)

    with open(out_mp4, "rb") as f:
        md5 = hashlib.md5(f.read()).hexdigest()[:12]
    return {
        "path": out_mp4,
        "duration": round(duration, 1),
        "md5": md5,
        "size_mb": round(os.path.getsize(out_mp4) / (1024 * 1024), 2),
    }


def generate_iphone_live_video(mode: str, data: str, msg_id: int) -> dict:
    """Единая точка входа для Mini App и Telegram-бота."""
    m = (mode or "push_rain").lower().strip()
    raw = (data or "").strip()

    if m == "live_chat":
        # Формат: Имя | Сообщение 1 | Сообщение 2 | ...
        parts = [x.strip() for x in re.split(r"\||\n", raw) if x.strip()]
        if len(parts) >= 2:
            return generate_live_chat_video(parts[0], parts[1:], msg_id)
        return generate_live_chat_video(parts[0] if parts else "Артём | Lead", [], msg_id)

    if m == "balance_surge":
        # Формат: стиль (crypto/sber/tbank/stripe/kaspi) | было | пришло | отправитель
        parts = [x.strip() for x in raw.split("|")]
        st = parts[0] if len(parts) >= 1 and parts[0] else "sber"
        def _num(s: str, default: float) -> float:
            c = re.sub(r"[^0-9.]", "", (s or "").replace(",", "."))
            try:
                return float(c) if c else default
            except Exception:
                return default
        start_b = _num(parts[1], 14500.0) if len(parts) >= 2 else 14500.0
        add_b = _num(parts[2], 45000.0) if len(parts) >= 3 else 45000.0
        sender = parts[3] if len(parts) >= 4 and parts[3] else "Выплата CPA-партнёрки"
        return generate_balance_surge_video(st, start_b, add_b, sender, msg_id)

    # Default: push_rain
    # Каждая строка или ';;' -> "Приложение | Текст"
    lines = [x.strip() for x in re.split(r";;|\n", raw) if x.strip()]
    parsed_items: list[tuple[str, str]] = []
    for ln in lines:
        if "|" in ln:
            a, t = [x.strip() for x in ln.split("|", 1)]
            parsed_items.append((a or "Т-Банк", t))
        else:
            parsed_items.append(("Т-Банк", ln))
    return generate_push_rain_video(parsed_items, msg_id)
