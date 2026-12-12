import os
import base64
import hashlib

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageEnhance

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
    denoised = cv2.bilateralFilter(bgr, d=5, sigmaColor=35, sigmaSpace=35)
    lab = cv2.cvtColor(denoised, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    l_enhanced = clahe.apply(l_ch)
    merged = cv2.cvtColor(cv2.merge((l_enhanced, a_ch, b_ch)), cv2.COLOR_LAB2BGR)
    gaussian = cv2.GaussianBlur(merged, (0, 0), sigmaX=1.6)
    sharpened = cv2.addWeighted(merged, 1.35, gaussian, -0.35, 0)

    out_img = Image.fromarray(cv2.cvtColor(sharpened, cv2.COLOR_BGR2RGB))
    out_img = ImageEnhance.Color(out_img).enhance(1.12)
    out_img.save(output_path, "JPEG", quality=96, subsampling=0)
    return output_path


# --- iPhone 16 Pro / iOS 18 МАКЕТЫ (Pure Pillow — 0.18с, < 15 МБ RAM, без Chromium/OOM!) ---

def generate_push(app_name: str, push_text: str, msg_id: int, custom_bg_bytes: bytes | None = None) -> str:
    import ios_mockups
    return ios_mockups.render_push_pillow(app_name, push_text, msg_id, custom_bg_bytes=custom_bg_bytes)


def create_crypto_receipt(text_data: str, message_id: int) -> str:
    import ios_mockups
    return ios_mockups.render_crypto_receipt_pillow(text_data, message_id)


def generate_wallet(screen, date_obj, wallet, battery, amount, msg_id) -> str:
    import ios_mockups
    return ios_mockups.render_wallet_pillow(screen, date_obj, wallet, battery, amount, msg_id)


def generate_review(platform: str, name: str, rating: int, text: str, msg_id: int) -> str:
    import ios_mockups
    return ios_mockups.render_review_pillow(platform, name, rating, text, msg_id)


def generate_chat(name: str, messages: list[str], msg_id: int) -> str:
    import ios_mockups
    return ios_mockups.render_chat_pillow(name, messages, msg_id)


def apply_ai_noise(input_path: str, output_path: str) -> str:
    """Накладывает быстрый векторизованный Anti-AI шум через NumPy."""
    with Image.open(input_path) as src:
        arr = np.array(src.convert("RGB"), dtype=np.int16)
    noise = np.random.randint(-15, 16, arr.shape, dtype=np.int16)
    noisy = np.clip(arr + noise, 0, 255).astype(np.uint8)
    Image.fromarray(noisy, mode="RGB").save(output_path, "JPEG", quality=92)
    return output_path
