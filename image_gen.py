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


def _render_html_worker(html_content: str, output_path: str, width: int, height: int) -> str:
    img_type = "jpeg" if output_path.lower().endswith((".jpg", ".jpeg")) else "png"
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--disable-setuid-sandbox"],
        )
        try:
            page = browser.new_page(viewport={"width": width, "height": height})
            page.set_content(html_content, wait_until="load")
            page.wait_for_timeout(300)
            if img_type == "jpeg":
                page.screenshot(path=output_path, type="jpeg", quality=92, full_page=False)
            else:
                page.screenshot(path=output_path, type="png", full_page=False)
        finally:
            browser.close()
    return output_path


def render_html_to_image(html_content: str, output_path: str, width: int = 1179, height: int = 2556) -> str:
    """Thread-safe HTML->Image рендер через Playwright (безопасно работает даже при вызове из async FastAPI!)."""
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        return ex.submit(_render_html_worker, html_content, output_path, width, height).result(timeout=45)


# --- ПУШИ ---
def generate_push(app_name: str, push_text: str, msg_id: int) -> str:
    bg_b64 = get_base64_image("wallpaper.jpg")
    icon_b64 = get_base64_image(f"{app_name.lower().strip()}.png")
    if not icon_b64:
        icon_b64 = get_base64_image("telegram.png")

    font_bold_b64 = get_base64_font("SF-Pro-Display-Bold.OTF")
    font_reg_b64 = get_base64_font("SF-Pro-Text-Regular.OTF")

    bg_css = (
        f"background-image: url('data:image/jpeg;base64,{bg_b64}'); background-size: cover; background-position: center;"
        if bg_b64
        else "background: linear-gradient(135deg, #1e293b, #0f172a);"
    )

    safe_app = html_lib.escape(app_name.strip() or "Telegram")
    safe_text = html_lib.escape(push_text.strip())

    wifi_svg = (
        '<svg viewBox="0 0 24 24" width="45" height="45" style="fill: white;">'
        '<path d="M12 21L15.6 16.2C14.6 15.4 13.3 15 12 15C10.7 15 9.4 15.4 8.4 16.2L12 21ZM12 3C7.95 3 4.21 4.34 1.2 6.6L3 9C5.5 7.12 8.62 6 12 6C15.38 6 18.5 7.12 21 9L22.8 6.6C19.79 4.34 16.05 3 12 3ZM12 9C9.3 9 6.81 9.89 4.8 11.4L6.6 13.8C8.1 12.67 9.97 12 12 12C14.03 12 15.9 12.67 17.4 13.8L19.2 11.4C17.19 9.89 14.7 9 12 9Z"/></svg>'
    )
    battery_svg = (
        '<svg viewBox="0 0 24 24" width="45" height="45" style="fill: white;">'
        '<path d="M15.67 4H14V2H10V4H8.33C7.6 4 7 4.6 7 5.33V20.67C7 21.4 7.6 22 8.33 22H15.67C16.4 22 17 21.4 17 20.67V5.33C17 4.6 16.4 4 15.67 4ZM16 18H8V6H16V18Z"/></svg>'
    )

    html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
    @font-face {{ font-family: 'SF Pro'; src: url(data:font/otf;base64,{font_reg_b64}) format('opentype'); font-weight: normal; }}
    @font-face {{ font-family: 'SF Pro'; src: url(data:font/otf;base64,{font_bold_b64}) format('opentype'); font-weight: bold; }}
    body {{
        margin: 0; padding: 0; width: 100vw; height: 100vh;
        {bg_css}
        font-family: 'SF Pro', -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
        display: flex; flex-direction: column; align-items: center;
    }}
    .blur-overlay {{
        position: absolute; top: 0; left: 0; width: 100%; height: 100%;
        backdrop-filter: blur(20px); background: rgba(0,0,0,0.35);
        z-index: 1;
    }}
    .status-bar {{
        position: absolute; top: 50px; width: 90%; display: flex; justify-content: space-between; align-items: center;
        color: white; font-size: 45px; font-weight: 600; z-index: 2; letter-spacing: 1px;
    }}
    .icons {{ display: flex; gap: 15px; align-items: center; }}
    .notification {{
        position: absolute; top: 140px; width: 85%;
        background: rgba(50, 50, 50, 0.75);
        backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px);
        border-radius: 40px; padding: 30px;
        display: flex; align-items: flex-start; gap: 25px; z-index: 2;
        box-shadow: 0 10px 30px rgba(0,0,0,0.2);
    }}
    .app-icon {{ width: 110px; height: 110px; border-radius: 25px; background-size: cover; background-color: #2AABEE; flex-shrink: 0; }}
    .content {{ flex: 1; color: white; min-width: 0; }}
    .header {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }}
    .app-name {{ font-size: 45px; font-weight: bold; }}
    .time {{ font-size: 35px; color: #b0b0b0; font-weight: normal; }}
    .message {{ font-size: 42px; line-height: 1.3; font-weight: normal; word-wrap: break-word; }}
    .home-indicator {{
        position: absolute; bottom: 20px; width: 350px; height: 12px;
        background: white; border-radius: 10px; z-index: 2;
    }}
</style>
</head>
<body>
    <div class="blur-overlay"></div>
    <div class="status-bar">
        <div>{datetime.now().strftime("%H:%M")}</div>
        <div class="icons">
            {wifi_svg}
            {battery_svg}
        </div>
    </div>
    <div class="notification">
        <div class="app-icon" style="background-image: url('data:image/png;base64,{icon_b64}');"></div>
        <div class="content">
            <div class="header">
                <div class="app-name">{safe_app}</div>
                <div class="time">сейчас</div>
            </div>
            <div class="message">{safe_text}</div>
        </div>
    </div>
    <div class="home-indicator"></div>
</body>
</html>"""
    out = temp_path(f"push_{msg_id}.jpg")
    return render_html_to_image(html, out, 1179, 2556)


# --- КРИПТО-ЧЕКИ ---
def create_crypto_receipt(text_data: str, message_id: int) -> str:
    parts = [x.strip() for x in text_data.split("|")]
    if len(parts) < 4:
        return "ERROR: Неверный формат. Нужно: Тип (sent/insufficient/aml) | Сумма | Монета | Адрес | TxID (опционально)"

    status_type = parts[0].lower()
    if status_type not in ("sent", "insufficient", "aml"):
        return "ERROR: Неверный тип. Допустимо: sent, insufficient или aml"

    amount = html_lib.escape(parts[1])
    coin = html_lib.escape(parts[2])
    address = html_lib.escape(parts[3])
    tx_id = html_lib.escape(parts[4] if len(parts) > 4 and parts[4] else hashlib.sha256(os.urandom(16)).hexdigest())

    date_str = datetime.now().strftime("%d.%m.%Y %H:%M")

    bg_b64 = get_base64_image("1.jpg")
    font_bold_b64 = get_base64_font("SF-Pro-Display-Bold.OTF")
    font_reg_b64 = get_base64_font("SF-Pro-Text-Regular.OTF")

    html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
    @font-face {{ font-family: 'SF Pro'; src: url(data:font/otf;base64,{font_reg_b64}) format('opentype'); font-weight: normal; }}
    @font-face {{ font-family: 'SF Pro'; src: url(data:font/otf;base64,{font_bold_b64}) format('opentype'); font-weight: bold; }}
    body {{
        margin: 0; padding: 0; width: 100vw; height: 100vh;
        background-image: url('data:image/jpeg;base64,{bg_b64}');
        background-size: cover; background-position: center;
        font-family: 'SF Pro', -apple-system, sans-serif; color: white;
        position: relative;
    }}
    .amount-block {{
        position: absolute; top: 45%; left: 50%; transform: translate(-50%, -50%);
        text-align: center; width: 100%;
    }}
    .status {{ font-size: 35px; color: {'#22C55E' if status_type == 'sent' else '#EF4444'}; font-weight: bold; margin-bottom: 10px; }}
    .amount {{ font-size: 80px; font-weight: bold; text-shadow: 0 4px 10px rgba(0,0,0,0.5); }}
    .details-block {{
        position: absolute; bottom: 15%; left: 50%; transform: translateX(-50%);
        width: 85%; text-align: left; background: rgba(0,0,0,0.4); padding: 30px; border-radius: 20px;
        backdrop-filter: blur(10px);
    }}
    .row {{ display: flex; justify-content: space-between; margin-bottom: 15px; font-size: 28px; }}
    .row:last-child {{ margin-bottom: 0; }}
    .label {{ color: #9CA3AF; }}
    .val {{ font-weight: bold; word-break: break-all; max-width: 60%; text-align: right; }}
</style>
</head>
<body>
    <div class="amount-block">
        <div class="status">{'SENT' if status_type == 'sent' else 'FAILED'}</div>
        <div class="amount">{'-' if status_type == 'sent' else ''}{amount} {coin}</div>
    </div>
    <div class="details-block">
        <div class="row"><span class="label">Date:</span><span class="val">{date_str}</span></div>
        <div class="row"><span class="label">To:</span><span class="val">{address}</span></div>
        <div class="row"><span class="label">TxID:</span><span class="val">{tx_id[:12]}...</span></div>
    </div>
</body>
</html>"""
    out = temp_path(f"crypto_check_{message_id}.jpg")
    return render_html_to_image(html, out, 1080, 1920)


# --- СКРИНЫ КОШЕЛЬКОВ ---
def generate_wallet(screen, date_obj, wallet, battery, amount, msg_id) -> str:
    bg_filename = f"{screen}.jpg"
    bg_b64 = get_base64_image(bg_filename)
    if not bg_b64:
        bg_b64 = get_base64_image("1.jpg")

    font_bold_b64 = get_base64_font("SF-Pro-Display-Bold.OTF")
    font_reg_b64 = get_base64_font("SF-Pro-Text-Regular.OTF")

    if isinstance(date_obj, str):
        date_str = html_lib.escape(date_obj)
    elif hasattr(date_obj, "strftime"):
        date_str = date_obj.strftime("%d.%m.%Y %H:%M")
    else:
        date_str = datetime.now().strftime("%d.%m.%Y %H:%M")

    safe_wallet = html_lib.escape(str(wallet))
    safe_amount = html_lib.escape(str(amount))

    html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
    @font-face {{ font-family: 'SF Pro'; src: url(data:font/otf;base64,{font_reg_b64}) format('opentype'); font-weight: normal; }}
    @font-face {{ font-family: 'SF Pro'; src: url(data:font/otf;base64,{font_bold_b64}) format('opentype'); font-weight: bold; }}
    body {{
        margin: 0; padding: 0; width: 100vw; height: 100vh;
        background-image: url('data:image/jpeg;base64,{bg_b64}');
        background-size: cover; background-position: center;
        font-family: 'SF Pro', sans-serif; color: white;
    }}
    .balance-block {{
        position: absolute; top: 25%; left: 50%; transform: translateX(-50%);
        text-align: center; width: 100%;
    }}
    .amount {{ font-size: 90px; font-weight: bold; text-shadow: 0 5px 15px rgba(0,0,0,0.6); }}
    .usd {{ font-size: 35px; color: #22C55E; font-weight: bold; margin-top: 5px; }}
    .info-block {{
        position: absolute; bottom: 10%; left: 50%; transform: translateX(-50%);
        width: 85%; text-align: center; background: rgba(15, 23, 42, 0.7);
        padding: 20px; border-radius: 25px; backdrop-filter: blur(10px);
        border: 1px solid rgba(255,255,255,0.1);
    }}
    .address {{ font-size: 26px; color: #94a3b8; margin-bottom: 10px; word-break: break-all; font-weight: normal; }}
    .date {{ font-size: 30px; font-weight: bold; color: white; }}
</style>
</head>
<body>
    <div class="balance-block">
        <div class="amount">{safe_amount} USDT</div>
        <div class="usd">≈ ${safe_amount} USD</div>
    </div>
    <div class="info-block">
        <div class="address">Wallet: {safe_wallet}</div>
        <div class="date">{date_str}</div>
    </div>
</body>
</html>"""
    out = temp_path(f"wallet_screen_{screen}_{msg_id}.jpg")
    return render_html_to_image(html, out, 1080, 1920)


# --- ОТЗЫВЫ / ЧАТЫ / ШУМ ---
def generate_review(platform: str, name: str, rating: int, text: str, msg_id: int) -> str:
    platform_clean = platform.lower().strip()
    clamped_rating = max(1, min(5, int(rating)))
    stars_html = "".join(["★" if i < clamped_rating else "☆" for i in range(5)])
    header_color = "#00B67A" if platform_clean == "trustpilot" else "#007AFF"
    platform_name = "Trustpilot" if platform_clean == "trustpilot" else "App Store"

    clean_name = name.strip() or "User"
    avatar_char = html_lib.escape(clean_name[0].upper())
    safe_name = html_lib.escape(clean_name)
    safe_text = html_lib.escape(text.strip())

    html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
    body {{ margin: 0; padding: 0; width: 100vw; height: 100vh; background-color: #f2f2f7; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; display: flex; flex-direction: column; align-items: center; justify-content: center; }}
    .card {{ width: 85%; background-color: white; border-radius: 28px; padding: 48px; box-shadow: 0 12px 36px rgba(0,0,0,0.09); }}
    .header {{ display: flex; align-items: center; margin-bottom: 24px; }}
    .avatar {{ width: 84px; height: 84px; border-radius: 50%; background-color: {header_color}; color: white; display: flex; justify-content: center; align-items: center; font-size: 38px; font-weight: bold; margin-right: 22px; flex-shrink: 0; }}
    .name {{ font-size: 34px; font-weight: bold; color: #1c1c1e; }}
    .stars {{ font-size: 44px; color: #FFB400; margin-bottom: 22px; letter-spacing: 5px; }}
    .text {{ font-size: 30px; color: #3a3a3c; line-height: 1.5; word-wrap: break-word; }}
    .platform {{ margin-top: 34px; font-size: 24px; font-weight: bold; color: {header_color}; text-align: right; }}
</style>
</head>
<body>
    <div class="card">
        <div class="header">
            <div class="avatar">{avatar_char}</div>
            <div class="name">{safe_name}</div>
        </div>
        <div class="stars">{stars_html}</div>
        <div class="text">{safe_text}</div>
        <div class="platform">Powered by {platform_name}</div>
    </div>
</body>
</html>"""
    out = temp_path(f"review_{msg_id}.jpg")
    return render_html_to_image(html, out, 1080, 1350)


def generate_chat(name: str, messages: list[str], msg_id: int) -> str:
    clean_name = name.strip() or "User"
    avatar_char = html_lib.escape(clean_name[0].upper())
    safe_name = html_lib.escape(clean_name)

    messages_html = ""
    for i, msg in enumerate(messages):
        if not msg.strip():
            continue
        is_me = i % 2 != 0
        align = (
            "align-self: flex-end; background-color: #2b5278; color: white; border-bottom-right-radius: 8px;"
            if is_me
            else "align-self: flex-start; background-color: #182533; color: white; border-bottom-left-radius: 8px;"
        )
        safe_msg = html_lib.escape(msg.strip())
        messages_html += f'<div class="bubble" style="{align}">{safe_msg}</div>'

    html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
    body {{ margin: 0; padding: 0; width: 100vw; height: 100vh; background-color: #0e1621; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; display: flex; flex-direction: column; }}
    .header {{ background-color: #17212b; padding: 40px; display: flex; align-items: center; color: white; border-bottom: 1px solid #101921; }}
    .avatar {{ width: 90px; height: 90px; border-radius: 50%; background: linear-gradient(135deg, #5288c1, #3b6fa5); display: flex; justify-content: center; align-items: center; font-size: 40px; font-weight: bold; margin-right: 25px; flex-shrink: 0; }}
    .info .name {{ font-size: 36px; font-weight: bold; }}
    .info .status {{ font-size: 24px; color: #7f91a4; margin-top: 5px; }}
    .chat {{ padding: 40px; display: flex; flex-direction: column; gap: 20px; flex: 1; }}
    .bubble {{ padding: 24px 32px; border-radius: 28px; font-size: 32px; max-width: 75%; line-height: 1.4; box-shadow: 0 2px 6px rgba(0,0,0,0.2); word-wrap: break-word; }}
</style>
</head>
<body>
    <div class="header">
        <div class="avatar">{avatar_char}</div>
        <div class="info">
            <div class="name">{safe_name}</div>
            <div class="status">был(а) недавно</div>
        </div>
    </div>
    <div class="chat">
        {messages_html}
    </div>
</body>
</html>"""
    out = temp_path(f"chat_{msg_id}.jpg")
    return render_html_to_image(html, out, 1080, 1920)


def apply_ai_noise(input_path: str, output_path: str) -> str:
    """Накладывает быстрый векторизованный Anti-AI шум через NumPy (в сотни раз быстрее цикла)."""
    with Image.open(input_path) as src:
        arr = np.array(src.convert("RGB"), dtype=np.int16)
    noise = np.random.randint(-15, 16, arr.shape, dtype=np.int16)
    noisy = np.clip(arr + noise, 0, 255).astype(np.uint8)
    Image.fromarray(noisy, mode="RGB").save(output_path, "JPEG", quality=92)
    return output_path
