import os
import html as html_lib
import base64
import hashlib
from datetime import datetime

import cv2
import numpy as np
from playwright.sync_api import sync_playwright
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance

from config import ASSETS_DIR, temp_path


def compute_file_md5(path: str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def find_asset(filename: str):
    if not ASSETS_DIR.exists():
        return None
    target = filename.lower()
    for f in os.listdir(ASSETS_DIR):
        if f.lower() == target:
            return str(ASSETS_DIR / f)
    return None


def load_font(size: int, is_bold: bool = False):
    """Загружает шрифт SF-Pro из assets/ (с фолбэком на системный или дефолтный)."""
    size = max(12, int(size))
    if ASSETS_DIR.exists():
        files = os.listdir(ASSETS_DIR)
        for f in files:
            f_lower = f.lower()
            if f_lower.endswith((".otf", ".ttf")):
                if is_bold and "bold" in f_lower:
                    try:
                        return ImageFont.truetype(str(ASSETS_DIR / f), size)
                    except Exception:
                        pass
                elif not is_bold and ("regular" in f_lower or "medium" in f_lower):
                    try:
                        return ImageFont.truetype(str(ASSETS_DIR / f), size)
                    except Exception:
                        pass
        for f in files:
            if f.lower().endswith((".otf", ".ttf")):
                try:
                    return ImageFont.truetype(str(ASSETS_DIR / f), size)
                except Exception:
                    pass
    fallbacks = (
        "C:/Windows/Fonts/arialbd.ttf" if is_bold else "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if is_bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if is_bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "DejaVuSans-Bold.ttf" if is_bold else "DejaVuSans.ttf",
        "arial.ttf",
    )
    for fallback in fallbacks:
        try:
            return ImageFont.truetype(fallback, size)
        except Exception:
            pass
    return ImageFont.load_default()


def get_base64_image(filename: str) -> str:
    path = find_asset(filename)
    if path:
        with open(path, "rb") as f:
            return base64.b64encode(f.read()).decode("utf-8")
    return ""


def get_base64_font(filename: str) -> str:
    path = find_asset(filename)
    if path:
        with open(path, "rb") as f:
            return base64.b64encode(f.read()).decode("utf-8")
    return ""


def _wrap_text_to_width(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    """Переносит текст по словам так, чтобы каждая строка помещалась в max_width пикселей."""
    lines = []
    for paragraph in text.splitlines() or [text]:
        words = paragraph.split()
        if not words:
            continue
        current = words[0]
        for word in words[1:]:
            candidate = f"{current} {word}"
            bbox = draw.textbbox((0, 0), candidate, font=font)
            if (bbox[2] - bbox[0]) <= max_width:
                current = candidate
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines or [text]


def draw_wrapped_caption(
    img: Image.Image,
    text: str,
    add_gradient: bool = True,
    font_ratio: float = 0.065,
) -> Image.Image:
    """Накладывает аккуратный, переносимый по строкам текст с обводкой и опциональным градиентом."""
    base = img.convert("RGBA")
    w, h = base.size
    fs = min(max(int(w * font_ratio), 26), 110)
    font = load_font(fs, is_bold=True)

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    max_text_w = int(w * 0.88)
    lines = _wrap_text_to_width(draw, text.strip(), font, max_text_w)
    line_spacing = int(fs * 0.25)
    line_heights = []
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        line_heights.append(max(fs, bbox[3] - bbox[1]))
    total_text_h = sum(line_heights) + line_spacing * max(0, len(lines) - 1)

    if add_gradient:
        grad_h = min(h, max(int(h * 0.35), total_text_h + int(h * 0.12)))
        grad = Image.new("L", (1, h), color=0)
        start_y = h - grad_h
        for y in range(start_y, h):
            alpha_val = int(210 * ((y - start_y) / max(1, grad_h)))
            grad.putpixel((0, y), alpha_val)
        black = Image.new("RGBA", (w, h), (0, 0, 0, 255))
        overlay.paste(black, mask=grad.resize((w, h)))

    draw = ImageDraw.Draw(overlay)
    bottom_margin = max(36, int(h * 0.05))
    y_cursor = max(20, h - total_text_h - bottom_margin)
    stroke_w = max(2, fs // 16)

    for line, lh in zip(lines, line_heights):
        bbox = draw.textbbox((0, 0), line, font=font)
        tw = bbox[2] - bbox[0]
        x = (w - tw) / 2
        draw.text(
            (x, y_cursor),
            line,
            fill="white",
            font=font,
            stroke_width=stroke_w,
            stroke_fill="black",
        )
        y_cursor += lh + line_spacing

    return Image.alpha_composite(base, overlay)


def apply_custom_watermark(img: Image.Image, text: str) -> Image.Image:
    """Накладывает полупрозрачный стильный вотермарк в правом нижнем углу с правильным alpha-blending."""
    base = img.convert("RGBA")
    w, h = base.size
    fs = min(max(int(w * 0.045), 22), 72)
    font = load_font(fs, is_bold=True)

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pad_x = max(18, int(fs * 0.5))
    pad_y = max(12, int(fs * 0.35))
    margin = max(16, int(w * 0.025))

    x2 = w - margin
    y2 = h - margin
    x1 = max(margin, x2 - tw - pad_x * 2)
    y1 = max(margin, y2 - th - pad_y * 2)

    draw.rounded_rectangle([x1, y1, x2, y2], radius=max(10, fs // 3), fill=(0, 0, 0, 140))
    draw.text((x1 + pad_x - bbox[0], y1 + pad_y - bbox[1]), text, fill=(255, 255, 255, 230), font=font)

    return Image.alpha_composite(base, overlay)


def remove_watermark_blur(img: Image.Image) -> Image.Image:
    """Умное удаление вотермарка в правом нижнем углу через OpenCV Telea Inpainting."""
    base = img.convert("RGB")
    w, h = base.size
    box_w = min(w, max(60, int(w * 0.26)))
    box_h = min(h, max(40, int(h * 0.13)))

    bgr = cv2.cvtColor(np.array(base), cv2.COLOR_RGB2BGR)
    mask = np.zeros((h, w), dtype=np.uint8)
    mask[h - box_h : h, w - box_w : w] = 255

    inpainted = cv2.inpaint(bgr, mask, inpaintRadius=7, flags=cv2.INPAINT_TELEA)
    result_rgb = cv2.cvtColor(inpainted, cv2.COLOR_BGR2RGB)
    return Image.fromarray(result_rgb, mode="RGB").convert("RGBA")


def enhance_photo_hd(input_path: str, output_path: str) -> str:
    """HD-улучшение фото через OpenCV: CLAHE-контраст + шумоподавление + Unsharp Mask + сочность."""
    with Image.open(input_path) as src:
        rgb = np.array(src.convert("RGB"))

    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    # 1. Мягкое шумоподавление с сохранением границ
    denoised = cv2.bilateralFilter(bgr, d=5, sigmaColor=35, sigmaSpace=35)
    # 2. Умный локальный контраст (CLAHE по L-каналу в LAB)
    lab = cv2.cvtColor(denoised, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    l_enhanced = clahe.apply(l_ch)
    merged = cv2.cvtColor(cv2.merge((l_enhanced, a_ch, b_ch)), cv2.COLOR_LAB2BGR)
    # 3. Unsharp Mask для чёткости деталей
    gaussian = cv2.GaussianBlur(merged, (0, 0), sigmaX=1.6)
    sharpened = cv2.addWeighted(merged, 1.35, gaussian, -0.35, 0)

    out_img = Image.fromarray(cv2.cvtColor(sharpened, cv2.COLOR_BGR2RGB))
    out_img = ImageEnhance.Color(out_img).enhance(1.12)
    out_img.save(output_path, "JPEG", quality=96, subsampling=0)
    return output_path


import threading
import gc

_PLAYWRIGHT_LOCK = threading.Lock()


def _render_html_worker(
    html_content: str,
    output_path: str,
    width: int,
    height: int,
    device_scale_factor: float = 2.0,
) -> str:
    img_type = "jpeg" if output_path.lower().endswith((".jpg", ".jpeg")) else "png"
    launch_args = [
        "--no-sandbox",
        "--disable-setuid-sandbox",
        "--disable-dev-shm-usage",
        "--disable-gpu",
        "--disable-extensions",
        "--disable-background-networking",
        "--disable-sync",
        "--disable-translate",
        "--mute-audio",
        "--no-first-run",
        "--renderer-process-limit=1",
        "--js-flags=--max-old-space-size=64",
    ]
    if os.name != "nt":
        launch_args.append("--no-zygote")
    with _PLAYWRIGHT_LOCK:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=launch_args)
            try:
                context = browser.new_context(
                    viewport={"width": width, "height": height},
                    device_scale_factor=device_scale_factor,
                )
                page = context.new_page()
                page.set_content(html_content, wait_until="load")
                page.wait_for_timeout(180)
                if img_type == "jpeg":
                    page.screenshot(path=output_path, type="jpeg", quality=93, full_page=False)
                else:
                    page.screenshot(path=output_path, type="png", full_page=False)
                context.close()
            finally:
                browser.close()
        gc.collect()
    return output_path


def render_html_to_image(
    html_content: str,
    output_path: str,
    width: int = 393,
    height: int = 852,
    device_scale_factor: float = 2.0,
) -> str:
    """Thread-safe HTML->Image рендер через Playwright (безопасно работает даже при вызове из async FastAPI!)."""
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        return ex.submit(
            _render_html_worker, html_content, output_path, width, height, device_scale_factor
        ).result(timeout=45)


# ==============================================================================
# iOS 18 / iPhone 16 Pro AUTHENTIC UI KIT (393x852 @3x -> 1179x2556 Retina)
# ==============================================================================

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

_FONT_CSS_CACHE: str | None = None


def ios_font_face_css() -> str:
    """Возвращает @font-face для Apple SF Pro из assets/ (кэшируется в памяти)."""
    global _FONT_CSS_CACHE
    if _FONT_CSS_CACHE is not None:
        return _FONT_CSS_CACHE
    reg = get_base64_font("SF-Pro-Text-Regular.OTF")
    med = get_base64_font("SF-Pro-Text-Medium.OTF")
    bold = get_base64_font("SF-Pro-Display-Bold.OTF")
    rules = []
    if reg:
        rules.append(
            f"@font-face {{ font-family: 'SF Pro'; src: url(data:font/otf;base64,{reg}) format('opentype'); font-weight: 400; font-style: normal; }}"
        )
    if med:
        rules.append(
            f"@font-face {{ font-family: 'SF Pro'; src: url(data:font/otf;base64,{med}) format('opentype'); font-weight: 500; font-style: normal; }}"
        )
        rules.append(
            f"@font-face {{ font-family: 'SF Pro'; src: url(data:font/otf;base64,{med}) format('opentype'); font-weight: 600; font-style: normal; }}"
        )
    if bold:
        rules.append(
            f"@font-face {{ font-family: 'SF Pro'; src: url(data:font/otf;base64,{bold}) format('opentype'); font-weight: 700; font-style: normal; }}"
        )
        rules.append(
            f"@font-face {{ font-family: 'SF Pro'; src: url(data:font/otf;base64,{bold}) format('opentype'); font-weight: 800; font-style: normal; }}"
        )
    _FONT_CSS_CACHE = "\n".join(rules)
    return _FONT_CSS_CACHE


def ios_status_bar_css() -> str:
    """Общие CSS-стили Status Bar, Dynamic Island и Home Indicator для iPhone 16 Pro."""
    return """
    * { box-sizing: border-box; -webkit-font-smoothing: antialiased; }
    html, body {
        margin: 0; padding: 0; width: 393px; height: 852px; overflow: hidden;
        font-family: 'SF Pro', -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif;
        font-feature-settings: "tnum" on;
    }
    .ios-statusbar {
        position: relative; z-index: 30;
        width: 393px; height: 54px;
        padding: 15px 22px 0 28px;
        display: flex; align-items: center; justify-content: space-between;
        flex-shrink: 0;
    }
    .ios-sb-left {
        width: 96px; display: flex; align-items: center; gap: 4px;
        font-size: 16px; font-weight: 600; letter-spacing: -0.35px;
        line-height: 1;
    }
    .ios-sb-carrier {
        font-size: 14.5px; font-weight: 600; letter-spacing: -0.25px;
        opacity: 0.96; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
    }
    .ios-dynamic-island {
        position: absolute; left: 50%; top: 11px; transform: translateX(-50%);
        width: 122px; height: 35px; border-radius: 20px;
        background: #000000;
        box-shadow: inset 0 0 0 0.5px rgba(255,255,255,0.08);
        display: flex; align-items: center; justify-content: flex-end;
        padding-right: 11px;
    }
    .ios-di-lens {
        width: 11px; height: 11px; border-radius: 50%;
        background: radial-gradient(circle at 38% 35%, #2b3f75 0%, #101628 48%, #040508 100%);
        box-shadow: inset 0 0 2px rgba(120,160,255,0.35);
    }
    .ios-sb-right {
        display: flex; align-items: center; gap: 6px;
    }
    .ios-home-indicator {
        position: absolute; bottom: 8px; left: 50%; transform: translateX(-50%);
        width: 138px; height: 5px; border-radius: 99px; z-index: 40;
    }
    """


def ios_status_bar_html(
    theme: str = "dark",
    time_text: str | None = None,
    carrier: str | None = None,
    battery: int | None = None,
    network: str = "5G",
    show_wifi: bool = True,
) -> str:
    """Генерирует фотореалистичный iOS 18 Status Bar + Dynamic Island."""
    import random

    fg = "#FFFFFF" if theme == "dark" else "#000000"
    batt_text_fg = "#000000" if theme == "dark" else "#FFFFFF"
    batt_outline = "rgba(255,255,255,0.42)" if theme == "dark" else "rgba(0,0,0,0.35)"
    batt_pct = int(battery) if battery is not None else random.randint(68, 94)
    batt_pct = max(8, min(100, batt_pct))
    fill_color = "#34C759" if batt_pct >= 80 else ("#FF3B30" if batt_pct <= 20 else fg)
    inner_text_color = "#FFFFFF" if fill_color in ("#34C759", "#FF3B30") else batt_text_fg

    if carrier:
        left_html = f'<span class="ios-sb-carrier" style="color:{fg}">{html_lib.escape(carrier)}</span>'
    else:
        t_str = time_text or datetime.now().strftime("%H:%M")
        left_html = f'<span style="color:{fg}">{html_lib.escape(t_str)}</span>'

    # Apple 4-bar cellular signal SVG
    signal_svg = f"""
    <svg width="18" height="12" viewBox="0 0 18 12" fill="none">
      <rect x="0.5" y="7.5" width="3" height="4.5" rx="1" fill="{fg}"/>
      <rect x="5" y="5.2" width="3" height="6.8" rx="1" fill="{fg}"/>
      <rect x="9.5" y="2.8" width="3" height="9.2" rx="1" fill="{fg}"/>
      <rect x="14" y="0.5" width="3" height="11.5" rx="1" fill="{fg}" fill-opacity="0.95"/>
    </svg>"""

    if show_wifi:
        net_svg = f"""
        <svg width="16" height="12" viewBox="0 0 16 12" fill="none">
          <path d="M8 9.6C8.82 9.6 9.5 10.27 9.5 11.08C9.5 11.45 9.35 11.78 9.1 12H6.9C6.65 11.78 6.5 11.45 6.5 11.08C6.5 10.27 7.18 9.6 8 9.6Z" fill="{fg}"/>
          <path d="M4.6 7.45C5.53 6.58 6.72 6.08 8 6.08C9.28 6.08 10.47 6.58 11.4 7.45" stroke="{fg}" stroke-width="1.65" stroke-linecap="round"/>
          <path d="M2.15 4.95C3.72 3.48 5.77 2.65 8 2.65C10.23 2.65 12.28 3.48 13.85 4.95" stroke="{fg}" stroke-width="1.65" stroke-linecap="round"/>
          <path d="M0.5 2.45C2.58 0.85 5.18 0 8 0C10.82 0 13.42 0.85 15.5 2.45" stroke="{fg}" stroke-width="1.5" stroke-linecap="round" opacity="0.0"/>
        </svg>"""
    else:
        net_svg = f'<span style="color:{fg};font-size:12.5px;font-weight:700;letter-spacing:-0.3px;">{html_lib.escape(network)}</span>'

    # Authentic iOS 18 Battery with percentage inside pill
    fill_w = round(23 * (batt_pct / 100.0), 1)
    battery_svg = f"""
    <svg width="28" height="13" viewBox="0 0 28 13" fill="none">
      <rect x="0.7" y="0.7" width="24" height="11.6" rx="3.4" stroke="{batt_outline}" stroke-width="1.2"/>
      <rect x="1.3" y="1.3" width="{fill_w}" height="10.4" rx="2.6" fill="{fill_color}"/>
      <path d="M26 4.4V8.6C26.9 8.2 27.5 7.4 27.5 6.5C27.5 5.6 26.9 4.8 26 4.4Z" fill="{batt_outline}"/>
      <text x="12.7" y="9.4" text-anchor="middle" fill="{inner_text_color}" font-family="SF Pro, -apple-system, sans-serif" font-size="8.6" font-weight="800" letter-spacing="-0.3">{batt_pct}</text>
    </svg>"""

    return f"""
    <div class="ios-statusbar">
      <div class="ios-sb-left">{left_html}</div>
      <div class="ios-dynamic-island"><div class="ios-di-lens"></div></div>
      <div class="ios-sb-right">
        {signal_svg}
        {net_svg}
        {battery_svg}
      </div>
    </div>"""


def ios_home_indicator_html(theme: str = "dark") -> str:
    bg = "rgba(255,255,255,0.92)" if theme == "dark" else "rgba(0,0,0,0.86)"
    return f'<div class="ios-home-indicator" style="background:{bg};"></div>'


def _render_app_icon_html(app_name: str, size: int = 38) -> str:
    """Возвращает HTML аутентичной iOS-иконки приложения (PNG из assets/ или чёткий SVG squircle)."""
    raw = (app_name or "Telegram").strip()
    low = raw.lower()
    radius = round(size * 0.24, 1)

    # 1. Проверяем PNG в assets/ (+ русские алиасы)
    asset_map = {
        "telegram": "telegram.png", "тг": "telegram.png", "телеграм": "telegram.png", "tg": "telegram.png",
        "sber": "sber.png", "сбер": "sber.png", "сбербанк": "sber.png", "sberbank": "sber.png", "сбербанк онлайн": "sber.png",
        "binance": "binance.png", "бинанс": "binance.png",
    }
    candidate = asset_map.get(low)
    if not candidate:
        for key, fn in asset_map.items():
            if key in low and len(key) >= 3:
                candidate = fn
                break
    if not candidate:
        direct = f"{low}.png"
        if find_asset(direct):
            candidate = direct

    if candidate:
        b64 = get_base64_image(candidate)
        if b64:
            return (
                f'<div style="width:{size}px;height:{size}px;border-radius:{radius}px;'
                f'background-image:url(\'data:image/png;base64,{b64}\');'
                f'background-size:cover;background-position:center;flex-shrink:0;'
                f'box-shadow:0 2px 6px rgba(0,0,0,0.28);"></div>'
            )

    # 2. Векторные аутентичные iOS-иконки популярных банков, крипто и мессенджеров
    def _box(bg: str, inner_svg: str) -> str:
        return (
            f'<div style="width:{size}px;height:{size}px;border-radius:{radius}px;'
            f'background:{bg};display:flex;align-items:center;justify-content:center;'
            f'flex-shrink:0;overflow:hidden;box-shadow:0 2px 6px rgba(0,0,0,0.28);">{inner_svg}</div>'
        )

    if any(k in low for k in ("т-банк", "тбанк", "t-bank", "tbank", "тинькофф", "tinkoff")):
        return _box(
            "#FFDD2D",
            '<svg width="24" height="24" viewBox="0 0 24 24"><path d="M4 3h16v10.5c0 4.2-3.3 6.8-8 8.5-4.7-1.7-8-4.3-8-8.5V3z" fill="#18181B"/><path d="M8 7.5h8v2.2h-2.8V16h-2.4V9.7H8V7.5z" fill="#FFDD2D"/></svg>',
        )
    if any(k in low for k in ("альфа", "alfa")):
        return _box(
            "#EF3124",
            '<svg width="24" height="24" viewBox="0 0 24 24"><text x="12" y="15.5" text-anchor="middle" fill="#FFF" font-family="SF Pro,sans-serif" font-size="14" font-weight="800">А</text><rect x="6" y="18" width="12" height="2.2" rx="1" fill="#FFF"/></svg>',
        )
    if any(k in low for k in ("втб", "vtb")):
        return _box(
            "#0A2896",
            '<svg width="24" height="24" viewBox="0 0 24 24"><path d="M5 7h14l-1.2 2.4H3.8L5 7zm-.9 4h14l-1.2 2.4H2.9L4.1 11zm-.9 4h14l-1.2 2.4H2L3.2 15z" fill="#00AAFF"/></svg>',
        )
    if any(k in low for k in ("kaspi", "каспи")):
        return _box(
            "#F14635",
            '<svg width="24" height="24" viewBox="0 0 24 24"><circle cx="12" cy="12" r="8.5" fill="none" stroke="#FFF" stroke-width="2.2"/><text x="12" y="16" text-anchor="middle" fill="#FFF" font-family="SF Pro,sans-serif" font-size="12" font-weight="800">K</text></svg>',
        )
    if any(k in low for k in ("bybit", "байбит")):
        return _box(
            "#121417",
            '<svg width="30" height="20" viewBox="0 0 30 20"><text x="15" y="14" text-anchor="middle" fill="#FFF" font-family="SF Pro,sans-serif" font-size="8.5" font-weight="800">BYB<tspan fill="#F7A600">I</tspan>T</text></svg>',
        )
    if any(k in low for k in ("tonkeeper", "тонкипер", "ton", "wallet", "кошелек", "кошелёк")):
        return _box(
            "linear-gradient(145deg,#27A6E5,#0077CC)",
            '<svg width="22" height="22" viewBox="0 0 24 24"><path d="M12 3L3.5 8.2 12 21l8.5-12.8L12 3zm0 2.5l5.4 3.3L12 16.9 6.6 8.8 12 5.5z" fill="#FFF"/></svg>',
        )
    if any(k in low for k in ("trust", "траст")):
        return _box(
            "linear-gradient(145deg,#0500FF,#1E6FFF)",
            '<svg width="22" height="22" viewBox="0 0 24 24"><path d="M12 3L5 6v5.8c0 4.6 3 8.5 7 9.7 4-1.2 7-5.1 7-9.7V6l-7-3z" fill="none" stroke="#FFF" stroke-width="2.2" stroke-linejoin="round"/></svg>',
        )
    if any(k in low for k in ("okx", "окс")):
        return _box(
            "#000000",
            '<svg width="22" height="22" viewBox="0 0 24 24"><rect x="4" y="4" width="5" height="5" rx="1" fill="#FFF"/><rect x="15" y="4" width="5" height="5" rx="1" fill="#FFF"/><rect x="9.5" y="9.5" width="5" height="5" rx="1" fill="#FFF"/><rect x="4" y="15" width="5" height="5" rx="1" fill="#FFF"/><rect x="15" y="15" width="5" height="5" rx="1" fill="#FFF"/></svg>',
        )
    if any(k in low for k in ("whatsapp", "ватсап", "вотсап")):
        return _box(
            "linear-gradient(180deg,#5CF277,#25D366)",
            '<svg width="23" height="23" viewBox="0 0 24 24"><path d="M12 3.2A8.7 8.7 0 004.5 16.3L3.5 20.5l4.3-1.1A8.7 8.7 0 1012 3.2z" fill="#FFF"/><path d="M15.4 13.7c-.2-.1-1.2-.6-1.4-.7-.2-.1-.3-.1-.5.1-.1.2-.5.7-.6.8-.1.1-.2.1-.4 0a6.5 6.5 0 01-3.1-2.7c-.2-.3 0-.4.1-.6l.4-.5c.1-.1.1-.2.2-.4 0-.1 0-.3-.1-.4-.1-.1-.5-1.1-.6-1.5-.2-.4-.3-.3-.5-.3h-.4c-.2 0-.4.1-.6.3-.2.2-.8.8-.8 1.9s.8 2.2.9 2.4c.1.2 1.6 2.5 3.9 3.4 1.5.6 2.1.7 2.8.6.5-.1 1.4-.6 1.6-1.1.2-.6.2-1 .1-1.1-.1-.1-.2-.2-.4-.3z" fill="#25D366"/></svg>',
        )
    if any(k in low for k in ("instagram", "инста")):
        return _box(
            "radial-gradient(circle at 30% 107%, #fdf497 0%, #fdf497 5%, #fd5949 45%, #d6249f 60%, #285AEB 90%)",
            '<svg width="22" height="22" viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="16" rx="4.8" fill="none" stroke="#FFF" stroke-width="2"/><circle cx="12" cy="12" r="3.6" fill="none" stroke="#FFF" stroke-width="2"/><circle cx="17" cy="7" r="1.2" fill="#FFF"/></svg>',
        )
    if any(k in low for k in ("stripe", "страйп")):
        return _box(
            "linear-gradient(145deg,#7A73FF,#554CFF)",
            '<svg width="22" height="22" viewBox="0 0 24 24"><text x="12" y="17.5" text-anchor="middle" fill="#FFF" font-family="SF Pro,sans-serif" font-size="17" font-weight="800">S</text></svg>',
        )
    if any(k in low for k in ("paypal", "пейпал")):
        return _box(
            "linear-gradient(145deg,#0070BA,#003087)",
            '<svg width="22" height="22" viewBox="0 0 24 24"><text x="12" y="17.5" text-anchor="middle" fill="#FFF" font-family="SF Pro,sans-serif" font-size="16" font-weight="800" font-style="italic">P</text></svg>',
        )
    if any(k in low for k in ("wise", "вайс")):
        return _box(
            "#9FE870",
            '<svg width="22" height="22" viewBox="0 0 24 24"><text x="12" y="16.5" text-anchor="middle" fill="#163300" font-family="SF Pro,sans-serif" font-size="14" font-weight="800">W</text></svg>',
        )
    if any(k in low for k in ("revolut", "револют")):
        return _box(
            "#191C1F",
            '<svg width="22" height="22" viewBox="0 0 24 24"><text x="12" y="17" text-anchor="middle" fill="#FFF" font-family="SF Pro,sans-serif" font-size="16" font-weight="800">R</text></svg>',
        )
    if any(k in low for k in ("wb", "wildberries", "вайлдберриз")):
        return _box(
            "linear-gradient(135deg,#CB11AB,#481173)",
            '<svg width="26" height="20" viewBox="0 0 26 20"><text x="13" y="14" text-anchor="middle" fill="#FFF" font-family="SF Pro,sans-serif" font-size="11" font-weight="800">WB</text></svg>',
        )
    if any(k in low for k in ("ozon", "озон")):
        return _box(
            "#005BFF",
            '<svg width="28" height="20" viewBox="0 0 28 20"><text x="14" y="13.5" text-anchor="middle" fill="#FFF" font-family="SF Pro,sans-serif" font-size="8.2" font-weight="800">OZON</text></svg>',
        )
    if any(k in low for k in ("sms", "смс", "сообщения", "messages", "imessage")):
        return _box(
            "linear-gradient(180deg,#67F379,#2AC940)",
            '<svg width="22" height="22" viewBox="0 0 24 24"><path d="M12 4.5c-4.7 0-8.5 3.1-8.5 7 0 2 1 3.8 2.6 5.1-.1 1-.6 2.1-1.3 2.9 1.4-.1 2.8-.6 3.9-1.3 1 .3 2.1.5 3.3.5 4.7 0 8.5-3.1 8.5-7s-3.8-7.2-8.5-7.2z" fill="#FFF"/></svg>',
        )
    if any(k in low for k in ("mono", "моно")):
        return _box(
            "#141416",
            '<svg width="24" height="24" viewBox="0 0 24 24"><text x="12" y="16.5" text-anchor="middle" fill="#FFF" font-family="SF Pro,sans-serif" font-size="14" font-weight="800">M</text></svg>',
        )
    if any(k in low for k in ("privat", "приват")):
        return _box(
            "#55B948",
            '<svg width="22" height="22" viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2" fill="#FFF"/><rect x="9" y="9" width="6" height="6" rx="1" fill="#55B948"/></svg>',
        )

    # Универсальная iOS-иконка с детерминированным премиальным градиентом и буквой
    palettes = [
        "linear-gradient(145deg,#38BDF8,#2563EB)",
        "linear-gradient(145deg,#34D399,#059669)",
        "linear-gradient(145deg,#A78BFA,#6D28D9)",
        "linear-gradient(145deg,#FB923C,#EA580C)",
        "linear-gradient(145deg,#F472B6,#DB2777)",
    ]
    idx = sum(ord(c) for c in raw) % len(palettes)
    initial = html_lib.escape(raw[0].upper() if raw else "A")
    return _box(
        palettes[idx],
        f'<span style="color:#FFF;font-size:{round(size*0.48)}px;font-weight:700;line-height:1;">{initial}</span>',
    )


# --- ПУШИ (iOS 18 iPhone 16 Pro Lock Screen) ---
def generate_push(
    app_name: str,
    push_text: str,
    msg_id: int,
    custom_bg_bytes: bytes | None = None,
) -> str:
    if custom_bg_bytes:
        bg_b64 = base64.b64encode(custom_bg_bytes).decode("utf-8")
    else:
        bg_b64 = get_base64_image("wallpaper.jpg")

    bg_css = (
        f"background-image: url('data:image/jpeg;base64,{bg_b64}'); background-size: cover; background-position: center;"
        if bg_b64
        else (
            "background: radial-gradient(circle at 22% 18%, #3b82f6 0%, transparent 48%),"
            " radial-gradient(circle at 82% 30%, #a855f7 0%, transparent 50%),"
            " radial-gradient(circle at 50% 88%, #0ea5e9 0%, transparent 55%),"
            " linear-gradient(165deg, #0b1026 0%, #16183a 52%, #070b18 100%);"
        )
    )

    now = datetime.now()
    ru_date = f"{_RU_WEEKDAYS[now.weekday()]}, {now.day} {_RU_MONTHS_GEN[now.month]}"
    clock_str = now.strftime("%H:%M")

    clean_app = (app_name or "Telegram").strip() or "Telegram"
    raw_body = (push_text or "").strip()

    # Поддержка нескольких пушей через ';;' или перевод строки (до 3 карточек подряд)
    if ";;" in raw_body:
        raw_items = [x.strip() for x in raw_body.split(";;") if x.strip()][:3]
    elif "\n" in raw_body and len([x for x in raw_body.splitlines() if x.strip()]) > 1:
        raw_items = [x.strip() for x in raw_body.splitlines() if x.strip()][:3]
    else:
        raw_items = [raw_body or "Новое уведомление"]

    time_labels = ["сейчас", "2 мин назад", "6 мин назад"]
    cards_html = []
    for idx, item in enumerate(raw_items):
        # Если в элементе указано "ДругоеПриложение: Текст", позволяем переопределить заголовок только при 2+ пушах
        c_app = clean_app
        c_msg = item
        if len(raw_items) > 1 and " | " in item:
            p0, p1 = item.split(" | ", 1)
            if p0.strip() and p1.strip():
                c_app, c_msg = p0.strip(), p1.strip()
        icon_html = _render_app_icon_html(c_app, size=38)
        cards_html.append(
            f"""
            <div class="notif-card">
              {icon_html}
              <div class="notif-body">
                <div class="notif-head">
                  <div class="notif-title">{html_lib.escape(c_app)}</div>
                  <div class="notif-time">{time_labels[min(idx, len(time_labels)-1)]}</div>
                </div>
                <div class="notif-text">{html_lib.escape(c_msg)}</div>
              </div>
            </div>"""
        )

    lock_svg = """
    <svg width="13" height="17" viewBox="0 0 13 17" fill="none" style="margin-bottom:6px;opacity:0.9;">
      <path d="M3.2 7.2V4.8C3.2 3 4.65 1.6 6.5 1.6C8.35 1.6 9.8 3 9.8 4.8V7.2" stroke="white" stroke-width="1.6" stroke-linecap="round"/>
      <rect x="1.4" y="7" width="10.2" height="8.4" rx="2.3" fill="white" fill-opacity="0.92"/>
    </svg>"""

    flashlight_svg = """
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
      <path d="M8 2h8v3.5l-1.8 2.7V21a1 1 0 01-1 1h-2.4a1 1 0 01-1-1V8.2L8 5.5V2z" fill="white" fill-opacity="0.92"/>
      <circle cx="12" cy="12" r="1.1" fill="#1c1c1e"/>
    </svg>"""

    camera_svg = """
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none">
      <path d="M8.5 5.5L9.8 4h4.4l1.3 1.5H19a2.2 2.2 0 012.2 2.2v9.6A2.2 2.2 0 0119 19.5H5a2.2 2.2 0 01-2.2-2.2V7.7A2.2 2.2 0 015 5.5h3.5z" fill="white" fill-opacity="0.92"/>
      <circle cx="12" cy="12.5" r="3.4" fill="#1c1c1e"/>
      <circle cx="12" cy="12.5" r="2.1" fill="white" fill-opacity="0.9"/>
    </svg>"""

    html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
  {ios_font_face_css()}
  {ios_status_bar_css()}
  body {{
    {bg_css}
    display: flex; flex-direction: column; position: relative;
  }}
  .ls-vignette {{
    position: absolute; inset: 0; z-index: 1;
    background: linear-gradient(180deg,
      rgba(0,0,0,0.28) 0%,
      rgba(0,0,0,0.08) 32%,
      rgba(0,0,0,0.16) 65%,
      rgba(0,0,0,0.44) 100%);
  }}
  .ls-clock-wrap {{
    position: relative; z-index: 10;
    margin-top: 26px;
    display: flex; flex-direction: column; align-items: center; text-align: center;
  }}
  .ls-date {{
    font-size: 19px; font-weight: 600; color: rgba(255,255,255,0.92);
    letter-spacing: -0.3px;
    text-shadow: 0 2px 12px rgba(0,0,0,0.28);
  }}
  .ls-time {{
    font-size: 86px; font-weight: 700; line-height: 0.96; margin-top: 4px;
    color: rgba(255,255,255,0.92);
    letter-spacing: -2.8px;
    text-shadow: 0 4px 24px rgba(0,0,0,0.25);
  }}
  .notif-stack {{
    position: relative; z-index: 15;
    width: 100%; padding: 0 14px;
    margin-top: auto; margin-bottom: 138px;
    display: flex; flex-direction: column; gap: 9px;
  }}
  .notif-card {{
    width: 100%;
    background: rgba(34, 34, 40, 0.56);
    backdrop-filter: blur(18px) saturate(180%);
    -webkit-backdrop-filter: blur(18px) saturate(180%);
    border: 0.5px solid rgba(255,255,255,0.22);
    border-radius: 24px;
    padding: 13px 14px 13px 13px;
    display: flex; align-items: center; gap: 11px;
    box-shadow: 0 10px 30px rgba(0,0,0,0.26), inset 0 0.5px 0 rgba(255,255,255,0.18);
  }}
  .notif-body {{ flex: 1; min-width: 0; }}
  .notif-head {{
    display: flex; align-items: baseline; justify-content: space-between; gap: 8px;
    margin-bottom: 2px;
  }}
  .notif-title {{
    color: #FFFFFF; font-size: 15px; font-weight: 600; letter-spacing: -0.25px;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }}
  .notif-time {{
    color: rgba(255,255,255,0.62); font-size: 12.5px; font-weight: 400; flex-shrink: 0;
  }}
  .notif-text {{
    color: rgba(255,255,255,0.94); font-size: 14.5px; font-weight: 400;
    line-height: 1.3; letter-spacing: -0.15px;
    word-wrap: break-word; overflow-wrap: anywhere;
  }}
  .ls-bottom-actions {{
    position: absolute; bottom: 48px; left: 0; right: 0; z-index: 15;
    padding: 0 44px;
    display: flex; justify-content: space-between; align-items: center;
  }}
  .ls-circle-btn {{
    width: 50px; height: 50px; border-radius: 50%;
    background: rgba(25, 25, 30, 0.48);
    backdrop-filter: blur(28px) saturate(170%);
    -webkit-backdrop-filter: blur(28px) saturate(170%);
    border: 0.5px solid rgba(255,255,255,0.18);
    display: flex; align-items: center; justify-content: center;
    box-shadow: 0 4px 14px rgba(0,0,0,0.25);
  }}
</style>
</head>
<body>
  <div class="ls-vignette"></div>
  {ios_status_bar_html(theme="dark", carrier="MegaFon", network="5G", show_wifi=True)}
  <div class="ls-clock-wrap">
    {lock_svg}
    <div class="ls-date">{ru_date}</div>
    <div class="ls-time">{clock_str}</div>
  </div>
  <div class="notif-stack">
    {''.join(cards_html)}
  </div>
  <div class="ls-bottom-actions">
    <div class="ls-circle-btn">{flashlight_svg}</div>
    <div class="ls-circle-btn">{camera_svg}</div>
  </div>
  {ios_home_indicator_html(theme="dark")}
</body>
</html>"""
    out = temp_path(f"push_{msg_id}.jpg")
    return render_html_to_image(html, out, 393, 852, device_scale_factor=2.0)


# --- КРИПТО-ЧЕКИ (iOS 18 iPhone 16 Pro Trust Wallet / Crypto Transfer Details) ---
def _detect_crypto_network(coin: str, address: str) -> tuple[str, str]:
    c = (coin or "USDT").upper().strip()
    a = (address or "").strip()
    if a.startswith("T") and len(a) >= 25:
        return "TRON (TRC20)", "1.35 TRX ($0.24)"
    if a.startswith("0x") and len(a) >= 20:
        if c in ("BNB", "BUSD"):
            return "BNB Smart Chain (BEP20)", "0.00021 BNB ($0.13)"
        return "Ethereum (ERC20)", "0.00084 ETH ($2.65)"
    if a.startswith(("UQ", "EQ")) and len(a) >= 24:
        return "TON Network", "0.0052 TON ($0.03)"
    if a.startswith(("bc1", "1", "3")) and c == "BTC":
        return "Bitcoin", "0.000042 BTC ($3.85)"
    if c == "TON":
        return "TON Network", "0.0052 TON ($0.03)"
    if c == "SOL":
        return "Solana", "0.000005 SOL ($0.01)"
    if c == "BTC":
        return "Bitcoin", "0.000038 BTC ($3.45)"
    if c == "ETH":
        return "Ethereum (ERC20)", "0.00072 ETH ($2.28)"
    return "TRON (TRC20)", "1.35 TRX ($0.24)"


def _format_num_space(val: str) -> str:
    clean = str(val).strip().replace(",", ".")
    try:
        num = float(clean)
        if num == int(num) and "." not in clean:
            return f"{int(num):,}".replace(",", " ")
        return f"{num:,.2f}".replace(",", " ")
    except Exception:
        return str(val).strip()


def create_crypto_receipt(text_data: str, message_id: int) -> str:
    parts = [x.strip() for x in text_data.split("|")]
    if len(parts) < 4:
        return "ERROR: Неверный формат. Нужно: Тип (sent/received/insufficient/aml) | Сумма | Монета | Адрес | TxID (опционально)"

    status_type = parts[0].lower()
    if status_type not in ("sent", "received", "insufficient", "aml"):
        return "ERROR: Неверный тип. Допустимо: sent, received, insufficient или aml"

    raw_amount = parts[1].strip()
    fmt_amount = _format_num_space(raw_amount)
    coin = parts[2].strip().upper()
    raw_address = parts[3].strip()
    tx_id = parts[4].strip() if len(parts) > 4 and parts[4].strip() else hashlib.sha256(os.urandom(16)).hexdigest()

    network_name, network_fee = _detect_crypto_network(coin, raw_address)
    now = datetime.now()
    date_str = f"{now.day} {_RU_MONTHS_SHORT[now.month]} {now.year}, {now.strftime('%H:%M')}"

    # Примерный USD эквивалент
    rates = {"USDT": 1.0, "USDC": 1.0, "DAI": 1.0, "TON": 5.4, "BTC": 94200.0, "ETH": 3180.0, "SOL": 195.0, "TRX": 0.18, "BNB": 620.0}
    try:
        usd_val = float(raw_amount.replace(",", ".").replace(" ", "")) * rates.get(coin, 1.0)
        usd_str = f"≈ ${usd_val:,.2f}"
    except Exception:
        usd_str = f"≈ ${fmt_amount}"

    short_addr = f"{raw_address[:10]}...{raw_address[-8:]}" if len(raw_address) > 22 else raw_address
    short_tx = f"{tx_id[:10]}...{tx_id[-8:]}" if len(tx_id) > 22 else tx_id

    if status_type == "sent":
        nav_title = "Перевод"
        badge_bg = "rgba(48, 209, 88, 0.16)"
        badge_ring = "rgba(48, 209, 88, 0.35)"
        badge_color = "#30D158"
        badge_svg = '<svg width="26" height="26" viewBox="0 0 24 24" fill="none"><path d="M5 13l4.5 4.5L19 7.5" stroke="#30D158" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        sign_prefix = "−"
        amt_color = "#FFFFFF"
        status_label = "Выполнено"
        status_color = "#30D158"
        addr_label = "Получатель"
        alert_html = ""
        btn_label = "Посмотреть в обозревателе"
    elif status_type == "received":
        nav_title = "Получение"
        badge_bg = "rgba(48, 209, 88, 0.16)"
        badge_ring = "rgba(48, 209, 88, 0.35)"
        badge_color = "#30D158"
        badge_svg = '<svg width="26" height="26" viewBox="0 0 24 24" fill="none"><path d="M12 5v14m0 0l-5.5-5.5M12 19l5.5-5.5" stroke="#30D158" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        sign_prefix = "+"
        amt_color = "#30D158"
        status_label = "Зачислено"
        status_color = "#30D158"
        addr_label = "Отправитель"
        alert_html = ""
        btn_label = "Посмотреть в обозревателе"
    elif status_type == "aml":
        nav_title = "Проверка AML"
        badge_bg = "rgba(255, 159, 10, 0.16)"
        badge_ring = "rgba(255, 159, 10, 0.4)"
        badge_color = "#FF9F0A"
        badge_svg = '<svg width="26" height="26" viewBox="0 0 24 24" fill="none"><path d="M12 3L4.5 6.3v5.4c0 4.5 3.1 8.4 7.5 9.6 4.4-1.2 7.5-5.1 7.5-9.6V6.3L12 3z" stroke="#FF9F0A" stroke-width="2.2" stroke-linejoin="round"/><path d="M12 8.5v4.5M12 15.8h.01" stroke="#FF9F0A" stroke-width="2.4" stroke-linecap="round"/></svg>'
        sign_prefix = ""
        amt_color = "#FFFFFF"
        status_label = "Заморожено (AML)"
        status_color = "#FF9F0A"
        addr_label = "Получатель"
        alert_html = """
        <div class="alert-box" style="background:rgba(255,159,10,0.11);border:0.5px solid rgba(255,159,10,0.34);color:#FFD48A;">
          Транзакция приостановлена автоматической проверкой безопасности AML. Требуется подтверждение источника средств.
        </div>"""
        btn_label = "Связаться с поддержкой"
    else:  # insufficient
        nav_title = "Ошибка перевода"
        badge_bg = "rgba(255, 69, 58, 0.16)"
        badge_ring = "rgba(255, 69, 58, 0.38)"
        badge_color = "#FF453A"
        badge_svg = '<svg width="24" height="24" viewBox="0 0 24 24" fill="none"><path d="M7 7l10 10M17 7L7 17" stroke="#FF453A" stroke-width="2.6" stroke-linecap="round"/></svg>'
        sign_prefix = ""
        amt_color = "#FFFFFF"
        status_label = "Недостаточно газа"
        status_color = "#FF453A"
        addr_label = "Получатель"
        alert_html = f"""
        <div class="alert-box" style="background:rgba(255,69,58,0.11);border:0.5px solid rgba(255,69,58,0.34);color:#FFABA6;">
          Недостаточно средств для оплаты комиссии сети {html_lib.escape(network_name)}. Пополните баланс и повторите отправку.
        </div>"""
        btn_label = "Повторить перевод"

    copy_svg = '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" style="flex-shrink:0;opacity:0.55;"><rect x="9" y="9" width="11" height="11" rx="2.2" stroke="white" stroke-width="2"/><path d="M5 15H4.5A1.5 1.5 0 013 13.5v-9A1.5 1.5 0 014.5 3h9A1.5 1.5 0 0115 4.5V5" stroke="white" stroke-width="2" stroke-linecap="round"/></svg>'

    html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
  {ios_font_face_css()}
  {ios_status_bar_css()}
  body {{
    background: #0B0C10;
    color: #FFFFFF;
    display: flex; flex-direction: column; position: relative;
  }}
  .nav-bar {{
    height: 44px; padding: 0 16px;
    display: flex; align-items: center; justify-content: space-between;
  }}
  .nav-back {{
    display: flex; align-items: center; gap: 3px;
    color: #0A84FF; font-size: 16.5px; font-weight: 400; width: 72px;
  }}
  .nav-title {{
    font-size: 17px; font-weight: 600; letter-spacing: -0.35px; color: #FFFFFF;
  }}
  .nav-right {{
    width: 72px; display: flex; justify-content: flex-end; color: #0A84FF;
  }}
  .hero {{
    margin-top: 22px; padding: 0 20px;
    display: flex; flex-direction: column; align-items: center; text-align: center;
  }}
  .status-circle {{
    width: 58px; height: 58px; border-radius: 50%;
    background: {badge_bg};
    border: 1px solid {badge_ring};
    display: flex; align-items: center; justify-content: center;
    margin-bottom: 14px;
  }}
  .amount {{
    font-size: 34px; font-weight: 700; letter-spacing: -0.9px; color: {amt_color};
    line-height: 1.1;
  }}
  .usd-eq {{
    margin-top: 6px; font-size: 15.5px; font-weight: 500; color: #8E8E93;
  }}
  .pill {{
    margin-top: 12px; padding: 4px 11px; border-radius: 99px;
    background: {badge_bg}; color: {badge_color};
    font-size: 12.5px; font-weight: 600; letter-spacing: -0.1px;
  }}
  .card {{
    margin: 22px 16px 0;
    background: #17181E;
    border-radius: 16px;
    border: 0.5px solid rgba(255,255,255,0.07);
    overflow: hidden;
  }}
  .row {{
    padding: 13.5px 15px;
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
    border-bottom: 0.5px solid rgba(255,255,255,0.08);
    font-size: 14.5px;
  }}
  .row:last-child {{ border-bottom: none; }}
  .lbl {{ color: #8E8E93; font-weight: 400; flex-shrink: 0; }}
  .val {{
    color: #FFFFFF; font-weight: 500; text-align: right;
    display: flex; align-items: center; gap: 6px;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }}
  .mono {{ font-family: 'SF Pro', ui-monospace, Menlo, monospace; font-size: 13.5px; letter-spacing: -0.2px; }}
  .alert-box {{
    margin: 14px 16px 0; padding: 12px 14px; border-radius: 14px;
    font-size: 13px; line-height: 1.4;
  }}
  .bottom-cta {{
    margin-top: auto; padding: 0 16px 34px;
  }}
  .cta-btn {{
    width: 100%; height: 50px; border-radius: 14px;
    background: #1E2028; border: 0.5px solid rgba(255,255,255,0.1);
    color: #0A84FF; font-size: 16px; font-weight: 600;
    display: flex; align-items: center; justify-content: center; gap: 8px;
  }}
  .footer-note {{
    text-align: center; margin-top: 10px; font-size: 11.5px; color: #636366;
  }}
</style>
</head>
<body>
  {ios_status_bar_html(theme="dark")}
  <div class="nav-bar">
    <div class="nav-back">
      <svg width="11" height="19" viewBox="0 0 11 19" fill="none"><path d="M9.5 1.5L1.8 9.5l7.7 8" stroke="#0A84FF" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"/></svg>
      <span>Назад</span>
    </div>
    <div class="nav-title">{nav_title}</div>
    <div class="nav-right">
      <svg width="19" height="20" viewBox="0 0 24 24" fill="none"><path d="M12 3v12m0-12L8 7m4-4l4 4M5 13v6a2 2 0 002 2h10a2 2 0 002-2v-6" stroke="#0A84FF" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
    </div>
  </div>

  <div class="hero">
    <div class="status-circle">{badge_svg}</div>
    <div class="amount">{sign_prefix}{html_lib.escape(fmt_amount)} {html_lib.escape(coin)}</div>
    <div class="usd-eq">{html_lib.escape(usd_str)}</div>
    <div class="pill">{status_label}</div>
  </div>

  <div class="card">
    <div class="row"><span class="lbl">Дата</span><span class="val">{date_str}</span></div>
    <div class="row"><span class="lbl">Статус</span><span class="val" style="color:{status_color};font-weight:600;">{status_label}</span></div>
    <div class="row"><span class="lbl">Сеть</span><span class="val">{html_lib.escape(network_name)}</span></div>
    <div class="row"><span class="lbl">{addr_label}</span><span class="val mono">{html_lib.escape(short_addr)} {copy_svg}</span></div>
    <div class="row"><span class="lbl">Комиссия сети</span><span class="val">{html_lib.escape(network_fee)}</span></div>
    <div class="row"><span class="lbl">TxID</span><span class="val mono" style="color:#0A84FF;">{html_lib.escape(short_tx)}</span></div>
  </div>

  {alert_html}

  <div class="bottom-cta">
    <div class="cta-btn">
      <span>{btn_label}</span>
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none"><path d="M7 17L17 7m0 0H9m8 0v8" stroke="#0A84FF" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>
    </div>
    <div class="footer-note">Подтверждено в блокчейне • 24 подтверждения</div>
  </div>
  {ios_home_indicator_html(theme="dark")}
</body>
</html>"""
    out = temp_path(f"crypto_check_{message_id}.jpg")
    return render_html_to_image(html, out, 393, 852, device_scale_factor=2.0)


# --- СКРИНЫ КОШЕЛЬКОВ (iOS 18 iPhone 16 Pro Crypto Wallet Main Screen) ---
def generate_wallet(screen, date_obj, wallet, battery, amount, msg_id) -> str:
    if isinstance(date_obj, str):
        time_str = date_obj[-5:] if ":" in date_obj else datetime.now().strftime("%H:%M")
        date_str = html_lib.escape(date_obj)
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
        batt_int = 84

    raw_amt = str(amount).strip()
    fmt_amt = _format_num_space(raw_amt)
    try:
        amt_float = float(raw_amt.replace(",", ".").replace(" ", ""))
    except Exception:
        amt_float = 1250.0

    # Дополнительные реалистичные токены в портфеле
    trx_amt = round(max(45.0, amt_float * 0.14), 1)
    trx_usd = round(trx_amt * 0.18, 2)
    ton_amt = round(max(12.4, amt_float * 0.025), 2)
    ton_usd = round(ton_amt * 5.42, 2)
    total_usd = amt_float + trx_usd + ton_usd
    delta_usd = round(total_usd * 0.0384, 2)

    safe_wallet = str(wallet).strip()
    short_wallet = f"{safe_wallet[:8]}...{safe_wallet[-6:]}" if len(safe_wallet) > 18 else safe_wallet

    # 3 стиля кошелька (1 = Trust Dark, 2 = Tonkeeper Blue-Dark, 3 = Binance Pro Dark)
    s_idx = str(screen).strip()
    if s_idx == "2":
        accent = "#45AEF5"
        wallet_title = "Tonkeeper • Основной"
        bg_style = "background: radial-gradient(circle at 50% 0%, #132A43 0%, #0E141E 45%, #0A0E14 100%);"
    elif s_idx == "3":
        accent = "#F0B90B"
        wallet_title = "Binance Web3"
        bg_style = "background: linear-gradient(180deg, #161A20 0%, #0B0E11 100%);"
    else:
        accent = "#0A84FF"
        wallet_title = "Основной кошелёк"
        bg_style = "background: linear-gradient(180deg, #10131A 0%, #090B0F 100%);"

    html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
  {ios_font_face_css()}
  {ios_status_bar_css()}
  body {{
    {bg_style}
    color: #FFFFFF;
    display: flex; flex-direction: column; position: relative;
  }}
  .top-bar {{
    height: 46px; padding: 0 18px;
    display: flex; align-items: center; justify-content: space-between;
  }}
  .wallet-pill {{
    display: flex; align-items: center; gap: 6px;
    background: rgba(255,255,255,0.07); border-radius: 99px;
    padding: 6px 13px; font-size: 14px; font-weight: 600;
  }}
  .balance-sec {{
    margin-top: 18px; text-align: center; padding: 0 20px;
  }}
  .total-usd {{
    font-size: 40px; font-weight: 700; letter-spacing: -1.2px; line-height: 1.05;
  }}
  .delta-row {{
    margin-top: 8px; display: inline-flex; align-items: center; gap: 6px;
    font-size: 13.5px; font-weight: 600; color: #30D158;
    background: rgba(48,209,88,0.12); padding: 4px 10px; border-radius: 99px;
  }}
  .addr-chip {{
    margin-top: 10px; font-size: 12px; color: #8E8E93;
    letter-spacing: 0.1px;
  }}
  .actions-grid {{
    margin: 24px 18px 0;
    display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px;
  }}
  .act-item {{ display: flex; flex-direction: column; align-items: center; gap: 7px; }}
  .act-btn {{
    width: 52px; height: 52px; border-radius: 50%;
    background: rgba(255,255,255,0.08);
    display: flex; align-items: center; justify-content: center;
  }}
  .act-btn.primary {{ background: {accent}; }}
  .act-lbl {{ font-size: 12px; font-weight: 500; color: #D1D1D6; }}
  .sec-head {{
    margin: 26px 18px 10px;
    display: flex; align-items: center; justify-content: space-between;
    font-size: 15px; font-weight: 600; color: #FFFFFF;
  }}
  .tokens-card {{
    margin: 0 16px;
    background: rgba(255,255,255,0.05);
    border: 0.5px solid rgba(255,255,255,0.07);
    border-radius: 18px; overflow: hidden;
  }}
  .tok-row {{
    padding: 13px 14px;
    display: flex; align-items: center; gap: 12px;
    border-bottom: 0.5px solid rgba(255,255,255,0.07);
  }}
  .tok-row:last-child {{ border-bottom: none; }}
  .tok-ico {{
    width: 38px; height: 38px; border-radius: 50%;
    display: flex; align-items: center; justify-content: center;
    font-weight: 800; font-size: 15px; color: #FFF; flex-shrink: 0;
  }}
  .tok-mid {{ flex: 1; min-width: 0; }}
  .tok-name {{ font-size: 15.5px; font-weight: 600; display: flex; align-items: center; gap: 6px; }}
  .tok-tag {{ font-size: 10.5px; padding: 2px 5px; border-radius: 5px; background: rgba(255,255,255,0.1); color: #AEAEB2; font-weight: 600; }}
  .tok-sub {{ font-size: 12.5px; color: #8E8E93; margin-top: 2px; }}
  .tok-right {{ text-align: right; }}
  .tok-bal {{ font-size: 15.5px; font-weight: 600; }}
  .tok-usd {{ font-size: 12.5px; color: #8E8E93; margin-top: 2px; }}
  .tab-bar {{
    margin-top: auto; height: 82px; padding: 10px 12px 26px;
    background: rgba(18, 20, 26, 0.92);
    border-top: 0.5px solid rgba(255,255,255,0.09);
    display: grid; grid-template-columns: repeat(4, 1fr);
    text-align: center;
  }}
  .tab-item {{ display: flex; flex-direction: column; align-items: center; gap: 4px; font-size: 10.5px; color: #8E8E93; font-weight: 500; }}
  .tab-item.active {{ color: {accent}; }}
</style>
</head>
<body>
  {ios_status_bar_html(theme="dark", time_text=time_str, battery=batt_int)}
  <div class="top-bar">
    <svg width="21" height="21" viewBox="0 0 24 24" fill="none"><circle cx="12" cy="12" r="3" stroke="#AEAEB2" stroke-width="1.8"/><path d="M19.4 15a1.65 1.65 0 00.33 1.82l.06.06a2 2 0 11-2.83 2.83l-.06-.06a1.65 1.65 0 00-1.82-.33 1.65 1.65 0 00-1 1.51V21a2 2 0 11-4 0v-.09A1.65 1.65 0 009 19.4a1.65 1.65 0 00-1.82.33l-.06.06a2 2 0 11-2.83-2.83l.06-.06a1.65 1.65 0 00.33-1.82 1.65 1.65 0 00-1.51-1H3a2 2 0 110-4h.09A1.65 1.65 0 004.6 9a1.65 1.65 0 00-.33-1.82l-.06-.06a2 2 0 112.83-2.83l.06.06a1.65 1.65 0 001.82.33H9a1.65 1.65 0 001-1.51V3a2 2 0 114 0v.09a1.65 1.65 0 001 1.51 1.65 1.65 0 001.82-.33l.06-.06a2 2 0 112.83 2.83l-.06.06a1.65 1.65 0 00-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 110 4h-.09a1.65 1.65 0 00-1.51 1z" stroke="#AEAEB2" stroke-width="1.6"/></svg>
    <div class="wallet-pill">
      <span>{wallet_title}</span>
      <svg width="11" height="11" viewBox="0 0 12 12" fill="none"><path d="M3 4.5l3 3 3-3" stroke="#AEAEB2" stroke-width="1.6" stroke-linecap="round"/></svg>
    </div>
    <svg width="21" height="21" viewBox="0 0 24 24" fill="none"><path d="M4 7V5a1 1 0 011-1h2m10 0h2a1 1 0 011 1v2m0 10v2a1 1 0 01-1 1h-2M7 20H5a1 1 0 01-1-1v-2" stroke="#AEAEB2" stroke-width="1.8" stroke-linecap="round"/></svg>
  </div>

  <div class="balance-sec">
    <div class="total-usd">${total_usd:,.2f}</div>
    <div class="delta-row">▲ +${delta_usd:,.2f} (+3.84%) сегодня</div>
    <div class="addr-chip">{html_lib.escape(short_wallet)} • {date_str}</div>
  </div>

  <div class="actions-grid">
    <div class="act-item">
      <div class="act-btn primary"><svg width="20" height="20" viewBox="0 0 24 24" fill="none"><path d="M12 19V5m0 0l-6 6m6-6l6 6" stroke="#FFF" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg></div>
      <div class="act-lbl">Отправить</div>
    </div>
    <div class="act-item">
      <div class="act-btn"><svg width="20" height="20" viewBox="0 0 24 24" fill="none"><path d="M12 5v14m0 0l-6-6m6 6l6-6" stroke="#FFF" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg></div>
      <div class="act-lbl">Получить</div>
    </div>
    <div class="act-item">
      <div class="act-btn"><svg width="20" height="20" viewBox="0 0 24 24" fill="none"><path d="M7 10l5-5 5 5M17 14l-5 5-5-5" stroke="#FFF" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg></div>
      <div class="act-lbl">Обмен</div>
    </div>
    <div class="act-item">
      <div class="act-btn"><svg width="20" height="20" viewBox="0 0 24 24" fill="none"><path d="M12 5v14M5 12h14" stroke="#FFF" stroke-width="2.2" stroke-linecap="round"/></svg></div>
      <div class="act-lbl">Купить</div>
    </div>
  </div>

  <div class="sec-head">
    <span>Активы</span>
    <span style="font-size:13px;color:{accent};font-weight:500;">Управление</span>
  </div>

  <div class="tokens-card">
    <div class="tok-row">
      <div class="tok-ico" style="background:#26A17B;">₮</div>
      <div class="tok-mid">
        <div class="tok-name">USDT <span class="tok-tag">TRC20</span></div>
        <div class="tok-sub">$1.00 <span style="color:#30D158;">+0.02%</span></div>
      </div>
      <div class="tok-right">
        <div class="tok-bal">{html_lib.escape(fmt_amt)}</div>
        <div class="tok-usd">${amt_float:,.2f}</div>
      </div>
    </div>
    <div class="tok-row">
      <div class="tok-ico" style="background:#0098EA;">◆</div>
      <div class="tok-mid">
        <div class="tok-name">Toncoin <span class="tok-tag">TON</span></div>
        <div class="tok-sub">$5.42 <span style="color:#30D158;">+4.12%</span></div>
      </div>
      <div class="tok-right">
        <div class="tok-bal">{ton_amt}</div>
        <div class="tok-usd">${ton_usd:,.2f}</div>
      </div>
    </div>
    <div class="tok-row">
      <div class="tok-ico" style="background:#EB0029;">▲</div>
      <div class="tok-mid">
        <div class="tok-name">TRON <span class="tok-tag">TRX</span></div>
        <div class="tok-sub">$0.18 <span style="color:#30D158;">+1.45%</span></div>
      </div>
      <div class="tok-right">
        <div class="tok-bal">{trx_amt}</div>
        <div class="tok-usd">${trx_usd:,.2f}</div>
      </div>
    </div>
  </div>

  <div class="tab-bar">
    <div class="tab-item active">
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none"><rect x="3" y="6" width="18" height="13" rx="3" stroke="currentColor" stroke-width="2"/><circle cx="16.5" cy="12.5" r="1.4" fill="currentColor"/></svg>
      <span>Кошелёк</span>
    </div>
    <div class="tab-item">
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none"><path d="M4 17l5-5 4 3 7-8" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
      <span>Рынки</span>
    </div>
    <div class="tab-item">
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none"><circle cx="12" cy="12" r="8" stroke="currentColor" stroke-width="2"/><path d="M12 8v4l2.5 2.5" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>
      <span>История</span>
    </div>
    <div class="tab-item">
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none"><circle cx="12" cy="12" r="8" stroke="currentColor" stroke-width="2"/><path d="M12 4a12 12 0 010 16M12 4a12 12 0 000 16M4 12h16" stroke="currentColor" stroke-width="1.6"/></svg>
      <span>Браузер</span>
    </div>
  </div>
  {ios_home_indicator_html(theme="dark")}
</body>
</html>"""
    out = temp_path(f"wallet_screen_{screen}_{msg_id}.jpg")
    return render_html_to_image(html, out, 393, 852, device_scale_factor=2.0)


# --- ОТЗЫВЫ (iOS 18 iPhone 16 Pro Trustpilot / App Store / WB / Ozon / Avito) ---
def generate_review(platform: str, name: str, rating: int, text: str, msg_id: int) -> str:
    p_low = (platform or "trustpilot").lower().strip()
    clamped = max(1, min(5, int(rating)))
    clean_name = (name or "Алексей").strip() or "Алексей"
    safe_name = html_lib.escape(clean_name)
    safe_text = html_lib.escape((text or "").strip())
    avatar_char = html_lib.escape(clean_name[0].upper())

    now = datetime.now()
    date_ru = f"{now.day} {_RU_MONTHS_SHORT[now.month]} {now.year}"

    is_appstore = any(k in p_low for k in ("appstore", "app store", "apple", "ios"))
    is_wb = any(k in p_low for k in ("wb", "wildberries", "вайлдберриз"))
    is_ozon = any(k in p_low for k in ("ozon", "озон"))
    is_avito = any(k in p_low for k in ("avito", "авито"))

    if is_appstore:
        stars_html = "".join(
            f'<span style="color:{"#FF9500" if i < clamped else "#D1D1D6"};font-size:15px;">★</span>'
            for i in range(5)
        )
        headline = "Отличное приложение!" if clamped >= 4 else "Мой честный отзыв"
        html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
  {ios_font_face_css()}
  {ios_status_bar_css()}
  body {{
    background: #FFFFFF; color: #000000;
    display: flex; flex-direction: column; position: relative;
  }}
  .nav {{
    height: 44px; padding: 0 16px;
    display: flex; align-items: center; justify-content: space-between;
    border-bottom: 0.5px solid rgba(0,0,0,0.08);
  }}
  .back {{ display: flex; align-items: center; gap: 3px; color: #007AFF; font-size: 16.5px; }}
  .nav-t {{ font-size: 17px; font-weight: 600; letter-spacing: -0.3px; }}
  .summary {{
    padding: 18px 20px 14px;
    display: flex; align-items: center; justify-content: space-between; gap: 18px;
    border-bottom: 0.5px solid rgba(0,0,0,0.08);
  }}
  .score-big {{ font-size: 56px; font-weight: 800; line-height: 0.95; letter-spacing: -2px; color: #1C1C1E; }}
  .score-sub {{ font-size: 13px; font-weight: 600; color: #8E8E93; margin-top: 4px; text-align: center; }}
  .bars {{ flex: 1; display: flex; flex-direction: column; gap: 3px; }}
  .bar-row {{ display: flex; align-items: center; gap: 8px; font-size: 9px; color: #8E8E93; }}
  .bar-track {{ flex: 1; height: 4px; background: #E5E5EA; border-radius: 2px; overflow: hidden; }}
  .bar-fill {{ height: 100%; background: #48484A; border-radius: 2px; }}
  .rev-list {{ padding: 16px 18px; display: flex; flex-direction: column; gap: 12px; }}
  .rev-card {{
    background: #F2F2F7; border-radius: 14px; padding: 15px 16px;
  }}
  .rev-top {{ display: flex; justify-content: space-between; align-items: baseline; gap: 8px; }}
  .rev-title {{ font-size: 15px; font-weight: 700; color: #1C1C1E; }}
  .rev-date {{ font-size: 13px; color: #8E8E93; flex-shrink: 0; }}
  .rev-meta {{ display: flex; justify-content: space-between; align-items: center; margin-top: 3px; margin-bottom: 9px; }}
  .rev-author {{ font-size: 13px; color: #8E8E93; }}
  .rev-text {{ font-size: 14.5px; line-height: 1.42; color: #1C1C1E; word-wrap: break-word; }}
  .rev-foot {{ margin-top: 10px; font-size: 12px; color: #007AFF; font-weight: 500; }}
  .peek {{ opacity: 0.65; }}
  .tabbar {{
    margin-top: auto; height: 80px; padding: 8px 10px 26px;
    background: rgba(249,249,249,0.94); border-top: 0.5px solid rgba(0,0,0,0.12);
    display: grid; grid-template-columns: repeat(5, 1fr); text-align: center;
    font-size: 10px; color: #8E8E93;
  }}
  .tb-a {{ color: #007AFF; font-weight: 600; }}
</style>
</head>
<body>
  {ios_status_bar_html(theme="light")}
  <div class="nav">
    <div class="back"><svg width="10" height="18" viewBox="0 0 11 19" fill="none"><path d="M9.5 1.5L1.8 9.5l7.7 8" stroke="#007AFF" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"/></svg> Назад</div>
    <div class="nav-t">Оценки и отзывы</div>
    <div style="width:64px;text-align:right;color:#007AFF;font-size:14px;">Написать</div>
  </div>
  <div class="summary">
    <div>
      <div class="score-big">4,9</div>
      <div class="score-sub">из 5</div>
    </div>
    <div class="bars">
      <div class="bar-row"><span>★★★★★</span><div class="bar-track"><div class="bar-fill" style="width:92%;"></div></div></div>
      <div class="bar-row"><span>★★★★</span><div class="bar-track"><div class="bar-fill" style="width:6%;"></div></div></div>
      <div class="bar-row"><span>★★★</span><div class="bar-track"><div class="bar-fill" style="width:1.5%;"></div></div></div>
      <div class="bar-row"><span>★★</span><div class="bar-track"><div class="bar-fill" style="width:0.5%;"></div></div></div>
      <div class="bar-row"><span>★</span><div class="bar-track"><div class="bar-fill" style="width:0.5%;"></div></div></div>
      <div style="text-align:right;font-size:12px;color:#8E8E93;margin-top:3px;">Оценок: 14 280</div>
    </div>
  </div>
  <div class="rev-list">
    <div class="rev-card">
      <div class="rev-top">
        <div class="rev-title">{headline}</div>
        <div class="rev-date">2 дн. назад</div>
      </div>
      <div class="rev-meta">
        <div>{stars_html}</div>
        <div class="rev-author">{safe_name}</div>
      </div>
      <div class="rev-text">{safe_text}</div>
      <div class="rev-foot">Полезно • 23</div>
    </div>
    <div class="rev-card peek">
      <div class="rev-top">
        <div class="rev-title">Реально работает 👍</div>
        <div class="rev-date">5 дн. назад</div>
      </div>
      <div class="rev-meta">
        <div style="color:#FF9500;font-size:15px;">★★★★★</div>
        <div class="rev-author">Дмитрий К.</div>
      </div>
      <div class="rev-text">Пользуюсь уже второй месяц, всё быстро и без задержек. Поддержка отвечает за пару минут.</div>
    </div>
  </div>
  <div class="tabbar">
    <div>Сегодня</div><div>Игры</div><div class="tb-a">Приложения</div><div>Arcade</div><div>Поиск</div>
  </div>
  {ios_home_indicator_html(theme="light")}
</body>
</html>"""
    else:
        # Trustpilot / WB / Ozon / Avito (реалистичный iOS Mobile экран с Safari/App chrome)
        if is_wb:
            brand_name, domain, accent, verified_lbl = "Wildberries", "wildberries.ru", "#CB11AB", "Товар выкуплен"
            star_bg, star_fg = "transparent", "#FF9F0A"
        elif is_ozon:
            brand_name, domain, accent, verified_lbl = "OZON", "ozon.ru", "#005BFF", "Товар куплен на Ozon"
            star_bg, star_fg = "transparent", "#FF9F0A"
        elif is_avito:
            brand_name, domain, accent, verified_lbl = "Авито", "avito.ru", "#00AAFF", "Сделка состоялась"
            star_bg, star_fg = "transparent", "#FFB400"
        else:
            brand_name, domain, accent, verified_lbl = "Trustpilot", "trustpilot.com", "#00B67A", "Подтверждённый отзыв"
            star_bg, star_fg = "#00B67A", "#FFFFFF"

        if star_bg != "transparent":
            stars_html = "".join(
                f'<span style="display:inline-flex;align-items:center;justify-content:center;width:22px;height:22px;'
                f'background:{"#00B67A" if i < clamped else "#DCDCE6"};color:#FFF;font-size:14px;border-radius:2px;margin-right:3px;">★</span>'
                for i in range(5)
            )
        else:
            stars_html = "".join(
                f'<span style="color:{star_fg if i < clamped else "#D1D1D6"};font-size:20px;margin-right:2px;">★</span>'
                for i in range(5)
            )

        html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
  {ios_font_face_css()}
  {ios_status_bar_css()}
  body {{
    background: #F4F5F7; color: #191919;
    display: flex; flex-direction: column; position: relative;
  }}
  .top-header {{
    background: #FFFFFF; padding: 10px 18px 12px;
    border-bottom: 0.5px solid rgba(0,0,0,0.09);
    display: flex; align-items: center; justify-content: space-between;
  }}
  .brand {{
    display: flex; align-items: center; gap: 7px;
    font-size: 19px; font-weight: 800; letter-spacing: -0.4px; color: #191919;
  }}
  .brand-dot {{
    width: 24px; height: 24px; border-radius: 6px; background: {accent};
    color: #FFF; display: flex; align-items: center; justify-content: center; font-size: 14px;
  }}
  .summary-strip {{
    background: #FFFFFF; margin: 12px 14px 0; border-radius: 16px;
    padding: 13px 16px; display: flex; align-items: center; justify-content: space-between;
    box-shadow: 0 2px 10px rgba(0,0,0,0.04);
  }}
  .rev-card {{
    background: #FFFFFF; margin: 12px 14px 0; border-radius: 16px;
    padding: 18px 16px; box-shadow: 0 3px 14px rgba(0,0,0,0.05);
  }}
  .author-row {{ display: flex; align-items: center; gap: 11px; margin-bottom: 13px; }}
  .av {{
    width: 42px; height: 42px; border-radius: 50%; background: {accent};
    color: #FFF; font-size: 18px; font-weight: 700;
    display: flex; align-items: center; justify-content: center; flex-shrink: 0;
  }}
  .aname {{ font-size: 15.5px; font-weight: 700; color: #191919; }}
  .asub {{ font-size: 12.5px; color: #6E6E73; margin-top: 2px; display: flex; align-items: center; gap: 5px; }}
  .ver-badge {{
    display: inline-flex; align-items: center; gap: 4px;
    background: rgba(0, 182, 122, 0.12); color: #008A5C;
    font-size: 11.5px; font-weight: 600; padding: 3px 8px; border-radius: 99px;
  }}
  .stars-row {{ display: flex; align-items: center; justify-content: space-between; margin-bottom: 11px; }}
  .rdate {{ font-size: 12.5px; color: #8E8E93; }}
  .rbody {{
    font-size: 15px; line-height: 1.48; color: #1C1C1E;
    word-wrap: break-word; overflow-wrap: anywhere;
  }}
  .ractions {{
    margin-top: 15px; padding-top: 12px; border-top: 0.5px solid #EBEBF0;
    display: flex; align-items: center; gap: 16px; font-size: 13px; color: #6E6E73; font-weight: 500;
  }}
  .peek-card {{
    background: #FFFFFF; margin: 12px 14px 0; border-radius: 16px;
    padding: 15px 16px; opacity: 0.7;
  }}
  .safari-bar {{
    margin-top: auto; background: rgba(248,248,250,0.95);
    border-top: 0.5px solid rgba(0,0,0,0.12);
    padding: 10px 16px 32px;
  }}
  .url-pill {{
    background: #E9E9EE; border-radius: 12px; height: 38px;
    display: flex; align-items: center; justify-content: center; gap: 6px;
    font-size: 14px; font-weight: 500; color: #1C1C1E;
  }}
</style>
</head>
<body>
  {ios_status_bar_html(theme="light")}
  <div class="top-header">
    <div class="brand">
      <div class="brand-dot">★</div>
      <span>{brand_name}</span>
    </div>
    <div class="ver-badge">✓ Проверено</div>
  </div>

  <div class="summary-strip">
    <div>
      <div style="font-size:15px;font-weight:700;">Отлично • 4.9</div>
      <div style="font-size:12px;color:#6E6E73;margin-top:2px;">На основе 2 840 отзывов</div>
    </div>
    <div style="color:{accent};font-weight:800;font-size:18px;">★★★★★</div>
  </div>

  <div class="rev-card">
    <div class="author-row">
      <div class="av">{avatar_char}</div>
      <div style="flex:1;min-width:0;">
        <div class="aname">{safe_name}</div>
        <div class="asub"><span>3 отзыва</span> • <span style="color:#008A5C;font-weight:600;">✓ {verified_lbl}</span></div>
      </div>
    </div>
    <div class="stars-row">
      <div style="display:flex;align-items:center;">{stars_html}</div>
      <div class="rdate">{date_ru}</div>
    </div>
    <div class="rbody">{safe_text}</div>
    <div class="ractions">
      <span>👍 Полезно (18)</span>
      <span>↗ Поделиться</span>
    </div>
  </div>

  <div class="peek-card">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
      <span style="font-weight:700;font-size:14.5px;">Мария В.</span>
      <span style="font-size:12px;color:#8E8E93;">3 дня назад</span>
    </div>
    <div style="font-size:13.5px;color:#3A3A3C;line-height:1.4;">Всё прошло идеально, рекомендую! Быстрая связь и чёткий результат с первого раза.</div>
  </div>

  <div class="safari-bar">
    <div class="url-pill">
      <svg width="11" height="13" viewBox="0 0 12 14" fill="none"><rect x="1.5" y="6" width="9" height="7" rx="1.6" fill="#6E6E73"/><path d="M3.5 6V4.3a2.5 2.5 0 015 0V6" stroke="#6E6E73" stroke-width="1.4"/></svg>
      <span>{domain}</span>
    </div>
  </div>
  {ios_home_indicator_html(theme="light")}
</body>
</html>"""

    out = temp_path(f"review_{msg_id}.jpg")
    return render_html_to_image(html, out, 393, 852, device_scale_factor=2.0)


# --- ПЕРЕПИСКИ (iOS 18 iPhone 16 Pro Telegram / WhatsApp / iMessage) ---
def generate_chat(name: str, messages: list[str], msg_id: int) -> str:
    raw_name = (name or "Менеджер").strip() or "Менеджер"
    style = "telegram"
    if raw_name.lower().startswith("wa:"):
        style = "whatsapp"
        raw_name = raw_name[3:].strip() or "Контакт"
    elif raw_name.lower().startswith("imsg:"):
        style = "imessage"
        raw_name = raw_name[5:].strip() or "Контакт"

    avatar_char = html_lib.escape(raw_name[0].upper())
    safe_name = html_lib.escape(raw_name)

    # Строим список сообщений с поддержкой префиксов "я:"/"me:" и "он:"/"they:"
    parsed_msgs: list[tuple[bool, str]] = []
    for raw_m in messages:
        m = (raw_m or "").strip()
        if not m:
            continue
        low_m = m.lower()
        if low_m.startswith(("я:", "me:")):
            parsed_msgs.append((True, m.split(":", 1)[1].strip()))
        elif low_m.startswith(("он:", "она:", "they:")):
            parsed_msgs.append((False, m.split(":", 1)[1].strip()))
        else:
            is_me = (len(parsed_msgs) % 2) != 0
            parsed_msgs.append((is_me, m))

    if not parsed_msgs:
        parsed_msgs = [(False, "Привет!"), (True, "Привет, всё готово!")]

    now = datetime.now()
    base_min = now.hour * 60 + now.minute - max(2, len(parsed_msgs) + 1)

    if style == "imessage":
        theme = "light"
        bg_css = "background: #FFFFFF;"
        nav_bg = "rgba(249, 249, 251, 0.92)"
        nav_border = "rgba(0,0,0,0.12)"
        in_bg, in_fg = "#E9E9EB", "#000000"
        out_bg, out_fg = "#007AFF", "#FFFFFF"
        meta_in, meta_out = "#8E8E93", "rgba(255,255,255,0.78)"
        input_bg, input_pill, input_fg = "rgba(249,249,251,0.96)", "#FFFFFF", "#000000"
        accent = "#007AFF"
        status_text = "iMessage"
    elif style == "whatsapp":
        theme = "dark"
        bg_css = "background: #0B141A;"
        nav_bg = "rgba(22, 27, 30, 0.94)"
        nav_border = "rgba(255,255,255,0.08)"
        in_bg, in_fg = "#202C33", "#E9EDEF"
        out_bg, out_fg = "#005C4B", "#E9EDEF"
        meta_in, meta_out = "rgba(233,237,239,0.52)", "rgba(233,237,239,0.62)"
        input_bg, input_pill, input_fg = "#161B1E", "#2A3942", "#FFFFFF"
        accent = "#25D366"
        status_text = "в сети"
    else:
        theme = "dark"
        # Аутентичный Telegram iOS Night Wallpaper (глубокий синий/графитовый с мягким свечением)
        bg_css = (
            "background: radial-gradient(circle at 18% 24%, rgba(45,86,140,0.22) 0%, transparent 45%),"
            " radial-gradient(circle at 82% 76%, rgba(64,52,130,0.20) 0%, transparent 48%), #0E1621;"
        )
        nav_bg = "rgba(23, 33, 43, 0.92)"
        nav_border = "rgba(255,255,255,0.07)"
        in_bg, in_fg = "#182533", "#FFFFFF"
        out_bg, out_fg = "linear-gradient(135deg, #2F76C8 0%, #2B5278 100%)", "#FFFFFF"
        meta_in, meta_out = "rgba(170,190,210,0.62)", "rgba(215,235,255,0.78)"
        input_bg, input_pill, input_fg = "rgba(23, 33, 43, 0.95)", "#0E1621", "#FFFFFF"
        accent = "#5EB5F7"
        status_text = "был(а) недавно"

    check_color = "#53BDEB" if style == "whatsapp" else "#9AD0FF"
    double_check_svg = (
        f'<svg width="15" height="10" viewBox="0 0 18 11" fill="none" style="margin-left:2px;vertical-align:-1px;">'
        f'<path d="M1.2 5.7l3.2 3.3L11 2.2M6.2 5.7l3.2 3.3L16 2.2" stroke="{check_color}" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"/>'
        f'</svg>'
    )

    bubbles_html = []
    for idx, (is_me, txt) in enumerate(parsed_msgs):
        m_tot = (base_min + idx) % (24 * 60)
        ts = f"{m_tot // 60:02d}:{m_tot % 60:02d}"
        next_same = (idx + 1 < len(parsed_msgs)) and (parsed_msgs[idx + 1][0] == is_me)
        safe_txt = html_lib.escape(txt).replace("\n", "<br>")

        if is_me:
            tail = (
                '<svg class="tail-r" width="11" height="16" viewBox="0 0 11 16" fill="none">'
                f'<path d="M0 0v14c3.8 0 7.5-1 10.5-2.5C7.2 9.4 5.2 5.4 5 0H0z" fill="{"#007AFF" if style=="imessage" else ("#005C4B" if style=="whatsapp" else "#2B5278")}"/></svg>'
                if not next_same else ""
            )
            chk = "" if style == "imessage" else double_check_svg
            bubbles_html.append(
                f"""
                <div class="row-out">
                  <div class="bubble out">
                    <span>{safe_txt}</span>
                    <span class="meta out-meta">{ts}{chk}</span>
                    {tail}
                  </div>
                </div>"""
            )
        else:
            tail = (
                '<svg class="tail-l" width="11" height="16" viewBox="0 0 11 16" fill="none">'
                f'<path d="M11 0v14c-3.8 0-7.5-1-10.5-2.5C3.8 9.4 5.8 5.4 6 0h5z" fill="{in_bg}"/></svg>'
                if not next_same else ""
            )
            bubbles_html.append(
                f"""
                <div class="row-in">
                  <div class="bubble in">
                    <span>{safe_txt}</span>
                    <span class="meta in-meta">{ts}</span>
                    {tail}
                  </div>
                </div>"""
            )

    av_gradients = [
        "linear-gradient(135deg,#FF6B6B,#EE5253)",
        "linear-gradient(135deg,#54A0FF,#2E86DE)",
        "linear-gradient(135deg,#1DD1A1,#10AC84)",
        "linear-gradient(135deg,#A29BFE,#6C5CE7)",
        "linear-gradient(135deg,#FECA57,#FF9F43)",
    ]
    av_bg = av_gradients[sum(ord(c) for c in raw_name) % len(av_gradients)]

    html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
  {ios_font_face_css()}
  {ios_status_bar_css()}
  body {{
    {bg_css}
    display: flex; flex-direction: column; position: relative;
  }}
  .top-chrome {{
    background: {nav_bg};
    backdrop-filter: blur(26px); -webkit-backdrop-filter: blur(26px);
    border-bottom: 0.5px solid {nav_border};
    z-index: 20;
  }}
  .nav {{
    height: 46px; padding: 0 12px 4px;
    display: flex; align-items: center; justify-content: space-between;
  }}
  .nav-left {{
    width: 78px; display: flex; align-items: center; gap: 4px;
    color: {accent}; font-size: 16px; font-weight: 500;
  }}
  .unread-badge {{
    background: {accent}; color: #FFFFFF; font-size: 12px; font-weight: 600;
    padding: 1px 6px; border-radius: 99px; line-height: 1.35;
  }}
  .nav-center {{
    flex: 1; text-align: center; min-width: 0; padding: 0 6px;
  }}
  .cname {{
    font-size: 16px; font-weight: 600; color: {"#000" if theme=="light" else "#FFF"};
    letter-spacing: -0.3px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }}
  .cstatus {{
    font-size: 12px; color: {"#8E8E93" if status_text != "в сети" else accent}; margin-top: 1px;
  }}
  .nav-right {{
    width: 78px; display: flex; justify-content: flex-end; align-items: center;
  }}
  .avatar {{
    width: 36px; height: 36px; border-radius: 50%; background: {av_bg};
    color: #FFF; font-size: 16px; font-weight: 700;
    display: flex; align-items: center; justify-content: center;
  }}
  .chat-area {{
    flex: 1; padding: 12px 12px 14px;
    display: flex; flex-direction: column; gap: 7px;
    overflow: hidden;
  }}
  .date-pill {{
    align-self: center; margin: 2px 0 8px;
    background: {"rgba(0,0,0,0.06)" if theme=="light" else "rgba(18, 28, 40, 0.72)"};
    color: {"#6E6E73" if theme=="light" else "rgba(255,255,255,0.88)"};
    font-size: 12.5px; font-weight: 600; padding: 4px 12px; border-radius: 99px;
  }}
  .row-in {{ display: flex; justify-content: flex-start; padding-left: 4px; }}
  .row-out {{ display: flex; justify-content: flex-end; padding-right: 4px; }}
  .bubble {{
    position: relative; max-width: 79%;
    padding: 8px 12px 8px 12px;
    border-radius: 18px;
    font-size: 15.5px; line-height: 1.34; letter-spacing: -0.15px;
    word-wrap: break-word; overflow-wrap: anywhere;
    box-shadow: 0 1px 2px rgba(0,0,0,0.16);
  }}
  .bubble.in {{ background: {in_bg}; color: {in_fg}; border-bottom-left-radius: 6px; }}
  .bubble.out {{ background: {out_bg}; color: {out_fg}; border-bottom-right-radius: 6px; }}
  .meta {{
    display: inline-flex; align-items: center;
    float: right; margin: 4px 0 -2px 9px;
    font-size: 11px; line-height: 1; white-space: nowrap;
  }}
  .in-meta {{ color: {meta_in}; }}
  .out-meta {{ color: {meta_out}; }}
  .tail-l {{ position: absolute; bottom: 0; left: -5px; }}
  .tail-r {{ position: absolute; bottom: 0; right: -5px; }}
  .composer {{
    background: {input_bg};
    border-top: 0.5px solid {nav_border};
    padding: 8px 12px 32px;
    display: flex; align-items: center; gap: 10px;
  }}
  .input-pill {{
    flex: 1; height: 36px; border-radius: 18px;
    background: {input_pill};
    border: 0.5px solid {"rgba(0,0,0,0.14)" if theme=="light" else "rgba(255,255,255,0.12)"};
    padding: 0 12px;
    display: flex; align-items: center; justify-content: space-between;
    color: #8E8E93; font-size: 15px;
  }}
</style>
</head>
<body>
  <div class="top-chrome">
    {ios_status_bar_html(theme=theme)}
    <div class="nav">
      <div class="nav-left">
        <svg width="11" height="19" viewBox="0 0 11 19" fill="none"><path d="M9.5 1.5L1.8 9.5l7.7 8" stroke="{accent}" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"/></svg>
        <span class="unread-badge">14</span>
      </div>
      <div class="nav-center">
        <div class="cname">{safe_name}</div>
        <div class="cstatus">{status_text}</div>
      </div>
      <div class="nav-right">
        <div class="avatar">{avatar_char}</div>
      </div>
    </div>
  </div>

  <div class="chat-area">
    <div class="date-pill">Сегодня</div>
    {''.join(bubbles_html)}
  </div>

  <div class="composer">
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none"><path d="M21.44 11.05l-9.19 9.19a6 6 0 01-8.49-8.49l9.19-9.19a4 4 0 015.66 5.66l-9.2 9.19a2 2 0 01-2.83-2.83l8.49-8.48" stroke="#8E8E93" stroke-width="1.9" stroke-linecap="round"/></svg>
    <div class="input-pill">
      <span>Сообщение</span>
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none"><circle cx="12" cy="12" r="9" stroke="#8E8E93" stroke-width="1.7"/><circle cx="9" cy="10" r="1.2" fill="#8E8E93"/><circle cx="15" cy="10" r="1.2" fill="#8E8E93"/><path d="M8.5 14.5c1 1.4 2.2 2 3.5 2s2.5-.6 3.5-2" stroke="#8E8E93" stroke-width="1.6" stroke-linecap="round"/></svg>
    </div>
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none"><rect x="9" y="3" width="6" height="11" rx="3" stroke="#8E8E93" stroke-width="1.9"/><path d="M5.5 11.5a6.5 6.5 0 0013 0M12 18v3" stroke="#8E8E93" stroke-width="1.9" stroke-linecap="round"/></svg>
  </div>
  {ios_home_indicator_html(theme=theme)}
</body>
</html>"""
    out = temp_path(f"chat_{msg_id}.jpg")
    return render_html_to_image(html, out, 393, 852, device_scale_factor=2.0)


def apply_ai_noise(input_path: str, output_path: str) -> str:
    """Накладывает быстрый векторизованный Anti-AI шум через NumPy (в сотни раз быстрее цикла)."""
    with Image.open(input_path) as src:
        arr = np.array(src.convert("RGB"), dtype=np.int16)
    noise = np.random.randint(-15, 16, arr.shape, dtype=np.int16)
    noisy = np.clip(arr + noise, 0, 255).astype(np.uint8)
    Image.fromarray(noisy, mode="RGB").save(output_path, "JPEG", quality=92)
    return output_path
