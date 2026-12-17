import base64
import concurrent.futures
import csv
import glob
import hashlib
import io
import json
import os
import random
import re
import time
import urllib.parse
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

import cv2
import numpy as np
import requests
import yt_dlp
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

if not hasattr(Image, "ANTIALIAS"):
    Image.ANTIALIAS = Image.Resampling.LANCZOS

from config import (
    AI_PERSONAS,
    ask_pollinations,
    ask_pollinations_vision,
    generate_ai_image_bytes,
    logger,
    safe_remove,
    temp_path,
    whisper_client,
)
import image_gen
import tools_module
import video_gen


# ==============================================================================
# 1. AUTO-PACK РЕСАЙЗЕР (1 КРЕО -> 4 ПЛЕЙСМЕНТА В ZIP + УНИКАЛЬНЫЙ MD5)
# ==============================================================================

PLACEMENT_SPECS = [
    ("1x1_feed", 1080, 1080),
    ("4x5_ig_fb", 1080, 1350),
    ("9x16_reels_tt", 1080, 1920),
    ("16x9_native_yt", 1280, 720),
]


def _fit_on_blur_canvas(src: Image.Image, target_w: int, target_h: int) -> Image.Image:
    rgb = src.convert("RGB")
    sw, sh = rgb.size
    # Размытый фон на весь холст
    bg_scale = max(target_w / sw, target_h / sh)
    bg = rgb.resize((max(1, int(sw * bg_scale)), max(1, int(sh * bg_scale))), Image.Resampling.LANCZOS)
    bx0 = (bg.width - target_w) // 2
    by0 = (bg.height - target_h) // 2
    bg = bg.crop((bx0, by0, bx0 + target_w, by0 + target_h)).filter(ImageFilter.GaussianBlur(radius=28))
    bg = ImageEnhance.Brightness(bg).enhance(0.55)

    # Если аспект близок — заполняем почти целиком; иначе аккуратно вписываем без обрезки
    src_ratio = sw / max(1, sh)
    tgt_ratio = target_w / max(1, target_h)
    if abs(src_ratio - tgt_ratio) < 0.25:
        fg_scale = max(target_w / sw, target_h / sh)
        fg = rgb.resize((max(1, int(sw * fg_scale)), max(1, int(sh * fg_scale))), Image.Resampling.LANCZOS)
        fx0 = (fg.width - target_w) // 2
        fy0 = (fg.height - target_h) // 2
        return fg.crop((fx0, fy0, fx0 + target_w, fy0 + target_h))

    fg_scale = min(target_w / sw, target_h / sh)
    fg = rgb.resize((max(1, int(sw * fg_scale)), max(1, int(sh * fg_scale))), Image.Resampling.LANCZOS)
    ox = (target_w - fg.width) // 2
    oy = (target_h - fg.height) // 2
    bg.paste(fg, (ox, oy))
    return bg


def build_autopack_zip(raw_bytes: bytes, uniq: bool = True) -> tuple[str, list[dict]]:
    """Из 1 изображения собирает ZIP со всеми 4 рекламными плейсментами FB/IG/TT/YT."""
    tag = uuid.uuid4().hex[:8]
    zip_path = temp_path(f"mb_autopack_{tag}.zip")
    items = []
    with Image.open(io.BytesIO(raw_bytes)) as src:
        base = src.convert("RGB")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, w, h in PLACEMENT_SPECS:
                canvas = _fit_on_blur_canvas(base, w, h)
                if uniq:
                    canvas = ImageEnhance.Contrast(canvas).enhance(random.uniform(0.98, 1.03))
                    canvas = ImageEnhance.Color(canvas).enhance(random.uniform(0.98, 1.03))
                buf = io.BytesIO()
                canvas.save(buf, "JPEG", quality=93, optimize=True)
                data = buf.getvalue()
                md5 = hashlib.md5(data).hexdigest()[:10]
                fname = f"{name}_{w}x{h}_{md5}.jpg"
                zf.writestr(fname, data)
                items.append({"name": name, "size": f"{w}x{h}", "md5": md5, "file": fname})
    return zip_path, items


# ==============================================================================
# 2. МАТРИЦА ТЕСТОВ 3x3 (3 УГЛА x 3 ВИЗУАЛА = 9 КРЕАТИВОВ В ZIP + ТЕКСТЫ)
# ==============================================================================

def _fetch_ai_bg(prompt_en: str, width: int = 1024, height: int = 1024, idx: int = 0) -> Image.Image:
    raw_img = generate_ai_image_bytes(prompt_en + ", no text, clean ad background", width=width, height=height, timeout=22)
    if raw_img:
        try:
            return Image.open(io.BytesIO(raw_img)).convert("RGB")
        except Exception as e:
            logger.warning("Matrix bg %d decode fallback (%s)", idx, e)

    # Стильный неоново-градиентный фон, если внешний сервер картинок занят
    palettes = [
        ((28, 22, 78), (110, 28, 140)),
        ((12, 48, 86), (18, 128, 130)),
        ((72, 20, 48), (175, 65, 32)),
        ((20, 32, 60), (45, 95, 180)),
        ((48, 16, 72), (185, 45, 110)),
    ]
    c1, c2 = palettes[idx % len(palettes)]
    y_grid = np.linspace(0, 1, height)[:, None, None]
    a1 = np.array([[c1]], dtype=np.float32)
    a2 = np.array([[c2]], dtype=np.float32)
    arr = (a1 * (1.0 - y_grid) + a2 * y_grid).astype(np.uint8)
    img = Image.fromarray(np.repeat(arr, width, axis=1), "RGB")
    d = ImageDraw.Draw(img, "RGBA")
    d.ellipse([int(width * 0.55), -int(height * 0.1), int(width * 1.25), int(height * 0.55)], fill=(255, 255, 255, 28))
    d.ellipse([-int(width * 0.25), int(height * 0.55), int(width * 0.45), int(height * 1.15)], fill=(0, 220, 255, 24))
    return img


def build_matrix_3x3_zip(offer: str, geo: str = "Россия / RU", ratio: str = "1:1") -> tuple[str, dict]:
    """Генерирует 3 угла x 3 визуала = 9 готовых рекламных креативов + тексты в ZIP."""
    w, h = (1080, 1080) if ratio == "1:1" else ((1080, 1920) if ratio == "9:16" else (1080, 1350))
    prompt = (
        f"You are an elite performance media buyer. Create a 3x3 ad testing matrix for offer: '{offer}', GEO/Language: '{geo}'.\n"
        f"Return STRICT JSON (no markdown):\n"
        f'{{"hooks": ["short 3-6 word pain hook in GEO language", "short 3-6 word benefit hook", "short 3-6 word curiosity hook"], '
        f'"visuals_en": ["vivid ad background prompt 1 no text", "vivid ad background prompt 2 no text", "vivid ad background prompt 3 no text"], '
        f'"primary_texts": ["short ad copy 1 in GEO language", "short ad copy 2", "short ad copy 3"], '
        f'"headlines": ["headline 1", "headline 2", "headline 3"]}}'
    )
    raw = ask_pollinations(prompt, max_tokens=700, temperature=0.75)
    m = re.search(r"\{.*\}", raw, flags=re.DOTALL)
    try:
        plan = json.loads(m.group(0) if m else raw)
    except Exception:
        plan = {}

    hooks = [str(x).strip() for x in (plan.get("hooks") or []) if str(x).strip()][:3]
    while len(hooks) < 3:
        hooks.append(f"{offer[:24]} — вариант #{len(hooks) + 1}")
    visuals = [str(x).strip() for x in (plan.get("visuals_en") or []) if str(x).strip()][:3]
    while len(visuals) < 3:
        visuals.append(f"modern high-contrast commercial visual for {offer}, studio lighting, 8k")
    primary_texts = [str(x).strip() for x in (plan.get("primary_texts") or [])][:3] or [f"Попробуй {offer} уже сегодня!"]
    headlines = [str(x).strip() for x in (plan.get("headlines") or [])][:3] or hooks

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        futs = [ex.submit(_fetch_ai_bg, visuals[i], w, h, i) for i in range(3)]
        bgs = [f.result() for f in futs]

    tag = uuid.uuid4().hex[:8]
    zip_path = temp_path(f"mb_matrix3x3_{tag}.zip")
    previews = []
    csv_buf = io.StringIO()
    cw = csv.writer(csv_buf)
    cw.writerow(["ad_name", "angle_idx", "visual_idx", "hook", "headline", "primary_text", "md5"])

    angle_names = ["PAIN", "BENEFIT", "CURIOSITY"]
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for ai, hook in enumerate(hooks):
            for vi, bg in enumerate(bgs):
                rendered = image_gen.draw_wrapped_caption(bg.copy(), hook, add_gradient=True, font_ratio=0.064)
                rendered = ImageEnhance.Contrast(rendered).enhance(random.uniform(0.98, 1.04))
                buf = io.BytesIO()
                rendered.convert("RGB").save(buf, "JPEG", quality=92)
                data = buf.getvalue()
                md5 = hashlib.md5(data).hexdigest()[:10]
                ad_name = f"A{ai+1}_{angle_names[ai]}_V{vi+1}_{md5}.jpg"
                zf.writestr(f"creatives/{ad_name}", data)
                cw.writerow([
                    ad_name,
                    angle_names[ai],
                    f"V{vi+1}",
                    hook,
                    headlines[ai % len(headlines)],
                    primary_texts[ai % len(primary_texts)],
                    md5,
                ])
                if len(previews) < 3 and ai == vi:
                    thumb = rendered.copy()
                    thumb.thumbnail((420, 420))
                    tb = io.BytesIO()
                    thumb.convert("RGB").save(tb, "JPEG", quality=80)
                    previews.append(f"data:image/jpeg;base64,{base64.b64encode(tb.getvalue()).decode()}")

        txt_report = (
            f"MetaBreaker AI — Матрица тестов 3x3\nОффер: {offer}\nГЕО: {geo}\nФормат: {ratio} ({w}x{h})\n\n"
            + "=== ХУКИ ===\n" + "\n".join(f"{i+1}. {x}" for i, x in enumerate(hooks))
            + "\n\n=== ЗАГОЛОВКИ ===\n" + "\n".join(f"{i+1}. {x}" for i, x in enumerate(headlines))
            + "\n\n=== PRIMARY TEXTS ===\n" + "\n".join(f"{i+1}. {x}" for i, x in enumerate(primary_texts))
        )
        zf.writestr("ad_copy.txt", txt_report.encode("utf-8"))
        zf.writestr("adsets_matrix.csv", csv_buf.getvalue().encode("utf-8-sig"))

    return zip_path, {
        "hooks": hooks,
        "headlines": headlines,
        "primary_texts": primary_texts,
        "previews": previews,
        "count": 9,
    }


# ==============================================================================
# 3. МУЛЬТИ-ГЕО ЛОКАЛИЗАТОР (1 КРЕО -> ДО 5 СТРАН В ZIP + ВАЛЮТА/СЛЕНГ)
# ==============================================================================

GEO_LANG_LABELS = {
    "DE": "German (Germany, EUR €)",
    "ES": "Spanish (Spain, EUR €)",
    "MX": "Spanish (Mexico, MXN $)",
    "PL": "Polish (Poland, PLN zł)",
    "BR": "Brazilian Portuguese (Brazil, BRL R$)",
    "TR": "Turkish (Turkey, TRY ₺)",
    "FR": "French (France, EUR €)",
    "IT": "Italian (Italy, EUR €)",
    "US": "English (USA, USD $)",
    "ID": "Indonesian (Indonesia, IDR Rp)",
    "KZ": "Russian/Kazakh (Kazakhstan, KZT ₸)",
    "RU": "Russian (Russia, RUB ₽)",
}


def build_multigeo_zip(raw_bytes: bytes, geos: list[str]) -> tuple[str, list[dict]]:
    """Локализует 1 креатив сразу на 1..5 ГЕО с адаптацией сленга и валюты."""
    clean_geos = [g.strip().upper() for g in geos if g.strip().upper() in GEO_LANG_LABELS][:5]
    if not clean_geos:
        clean_geos = ["DE", "ES", "PL"]

    bio = io.BytesIO()
    with Image.open(io.BytesIO(raw_bytes)) as im:
        src_rgb = im.convert("RGB")
        thumb = src_rgb.copy()
        thumb.thumbnail((800, 800))
        thumb.save(bio, "JPEG", quality=84)
    b64 = base64.b64encode(bio.getvalue()).decode("utf-8")

    geo_desc = ", ".join(f"{g} ({GEO_LANG_LABELS[g]})" for g in clean_geos)
    prompt = (
        f"Read the ad headline/angle in this creative and adapt it natively (slang, local currency, local mentality) "
        f"for each of these GEOs: {geo_desc}.\n"
        f"Return STRICT JSON object keyed by GEO code (no markdown):\n"
        f'{{"{clean_geos[0]}": {{"hook": "short 3-6 word caption for image", "primary_text": "2 sentence ad copy", "cta": "short CTA"}}}}'
    )
    ans = ask_pollinations_vision(prompt, b64, max_tokens=800, temperature=0.5)
    m = re.search(r"\{.*\}", ans, flags=re.DOTALL)
    try:
        localized = json.loads(m.group(0) if m else ans)
    except Exception:
        localized = {}

    tag = uuid.uuid4().hex[:8]
    zip_path = temp_path(f"mb_multigeo_{tag}.zip")
    results = []

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for geo in clean_geos:
            entry = localized.get(geo) if isinstance(localized.get(geo), dict) else {}
            hook = str(entry.get("hook") or f"Special Offer ({geo})!").strip()
            ptxt = str(entry.get("primary_text") or hook).strip()
            cta = str(entry.get("cta") or "Learn More").strip()

            # Мягко затираем нижнюю зону и накладываем локализованный заголовок
            canvas = image_gen.draw_wrapped_caption(src_rgb.copy(), hook, add_gradient=True, font_ratio=0.064)
            buf = io.BytesIO()
            canvas.convert("RGB").save(buf, "JPEG", quality=93)
            data = buf.getvalue()
            md5 = hashlib.md5(data).hexdigest()[:10]
            zf.writestr(f"{geo}/creative_{geo}_{md5}.jpg", data)
            zf.writestr(
                f"{geo}/ad_copy_{geo}.txt",
                f"GEO: {geo} ({GEO_LANG_LABELS[geo]})\nHOOK: {hook}\nCTA: {cta}\n\nPRIMARY TEXT:\n{ptxt}\n".encode("utf-8"),
            )
            results.append({"geo": geo, "hook": hook, "cta": cta, "primary_text": ptxt, "md5": md5})

    return zip_path, results


# ==============================================================================
# 4. AI-КАРУСЕЛЬ ДЛЯ TIKTOK / INSTAGRAM (5 СЛАЙДОВ 9:16 В ZIP)
# ==============================================================================

def build_carousel_zip(topic: str, lang: str = "ru", slides_count: int = 5) -> tuple[str, list[dict]]:
    """Генерирует фото-карусель 9:16 (5 слайдов: хук -> 3 слайда мяса -> CTA) в ZIP."""
    slides_count = max(3, min(7, slides_count))
    lang_name = "Russian" if lang == "ru" else "English"
    prompt = (
        f"Create a viral {slides_count}-slide TikTok/Instagram photo carousel about: '{topic}'. Language: {lang_name}.\n"
        f"Slide 1: ultra-punchy curiosity cover hook. Slides 2-{slides_count-1}: actionable value points. Last slide: strong CTA.\n"
        f"Return STRICT JSON array of {slides_count} objects (no markdown):\n"
        f'[{{"title": "short bold 3-6 words", "body": "1-2 short sentences max 18 words", "visual_en": "dark aesthetic vertical background prompt no text"}}]'
    )
    raw = ask_pollinations(prompt, max_tokens=900, temperature=0.75)
    m = re.search(r"\[.*\]", raw, flags=re.DOTALL)
    try:
        slides = json.loads(m.group(0) if m else raw)
        if not isinstance(slides, list) or len(slides) < 3:
            raise ValueError
        slides = slides[:slides_count]
    except Exception:
        slides = [
            {"title": f"СЕКРЕТ: {topic[:24]}", "body": "Листай, чтобы не сливать время и деньги →", "visual_en": f"cinematic dark neon vertical art {topic}"},
            {"title": "Ошибка #1", "body": "Большинство начинают без чёткой стратегии и теряют фокус.", "visual_en": f"minimalist luxury dark aesthetic {topic}"},
            {"title": "Рабочий приём", "body": "Тестируй 3 подхода параллельно и масштабируй только лучший.", "visual_en": f"futuristic neon dark abstract {topic}"},
            {"title": "Главный рычаг", "body": "Первые 3 секунды решают 80% результата и охватов.", "visual_en": f"dramatic spotlight modern visual {topic}"},
            {"title": "Сохрани и действуй!", "body": "Подписывайся и применяй прямо сегодня.", "visual_en": f"triumphant golden dark aesthetic {topic}"},
        ][:slides_count]

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        futs = [
            ex.submit(_fetch_ai_bg, str(s.get("visual_en") or f"cinematic dark vertical art {topic}"), 720, 1280, i)
            for i, s in enumerate(slides)
        ]
        bgs = [f.result() for f in futs]

    tag = uuid.uuid4().hex[:8]
    zip_path = temp_path(f"mb_carousel_{tag}.zip")
    out_slides = []

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, sc in enumerate(slides):
            img = bgs[i].convert("RGBA")
            w, h = img.size
            # Тёмная виньетка для идеальной читаемости текста
            overlay = Image.new("RGBA", (w, h), (6, 9, 20, 125))
            img = Image.alpha_composite(img, overlay)
            draw = ImageDraw.Draw(img)

            # Бейдж номера слайда сверху
            badge_font = image_gen.load_font(30)
            badge_txt = f"{i+1} / {len(slides)}"
            draw.rounded_rectangle([w - 150, 56, w - 40, 112], radius=24, fill=(99, 102, 241, 220))
            draw.text((w - 125, 67), badge_txt, font=badge_font, fill=(255, 255, 255, 255))

            title = str(sc.get("title") or "").strip().upper()
            body = str(sc.get("body") or "").strip()

            title_font = image_gen.load_font(62 if i == 0 else 54)
            body_font = image_gen.load_font(38)

            t_lines = image_gen._wrap_text_to_width(draw, title, title_font, int(w * 0.84))
            b_lines = image_gen._wrap_text_to_width(draw, body, body_font, int(w * 0.82))

            cy = int(h * 0.36)
            for ln in t_lines:
                bb = draw.textbbox((0, 0), ln, font=title_font)
                lw = bb[2] - bb[0]
                draw.text(((w - lw) // 2, cy), ln, font=title_font, fill=(255, 232, 85, 255) if i == 0 else (255, 255, 255, 255), stroke_width=3, stroke_fill=(0, 0, 0, 220))
                cy += (bb[3] - bb[1]) + 18

            cy += 28
            # Полупрозрачная плашка под описание
            if b_lines:
                box_h = len(b_lines) * 52 + 44
                draw.rounded_rectangle([48, cy - 20, w - 48, cy + box_h], radius=28, fill=(10, 15, 32, 185), outline=(129, 140, 248, 160), width=2)
                for ln in b_lines:
                    bb = draw.textbbox((0, 0), ln, font=body_font)
                    lw = bb[2] - bb[0]
                    draw.text(((w - lw) // 2, cy + 4), ln, font=body_font, fill=(235, 242, 255, 255))
                    cy += 50

            final_rgb = img.convert("RGB")
            buf = io.BytesIO()
            final_rgb.save(buf, "JPEG", quality=93)
            data = buf.getvalue()
            zf.writestr(f"slide_{i+1:02d}.jpg", data)

            thumb = final_rgb.copy()
            thumb.thumbnail((340, 600))
            tb = io.BytesIO()
            thumb.save(tb, "JPEG", quality=78)
            out_slides.append({
                "index": i + 1,
                "title": title,
                "body": body,
                "preview": f"data:image/jpeg;base64,{base64.b64encode(tb.getvalue()).decode()}",
            })

    return zip_path, out_slides


# ==============================================================================
# 5. ИИ-ДОКТОР КАМПАНИЙ (ДИАГНОСТИКА СЛИВА ПО МЕТРИКАМ ВОРОНКИ)
# ==============================================================================

def diagnose_campaign(
    source: str,
    cpm: float,
    ctr: float,
    clicks: int,
    leads: int,
    approve_pct: float,
    spend: float,
    payout: float,
) -> dict:
    cpc = (spend / clicks) if clicks > 0 else ((cpm / 1000.0) / (ctr / 100.0) if ctr > 0 else 0.0)
    cr = (leads / clicks * 100.0) if clicks > 0 else 0.0
    approved = leads * (approve_pct / 100.0)
    revenue = approved * payout
    profit = revenue - spend
    roi = (profit / spend * 100.0) if spend > 0 else 0.0
    cpa = (spend / approved) if approved > 0 else 0.0

    # Детерминированное определение узкого горлышка
    if ctr < 1.0:
        bottleneck = "Креатив / Хук (низкий CTR)"
    elif cr < 1.2 and clicks >= 30:
        bottleneck = "Преленд / Мисматч связки (низкий CR)"
    elif approve_pct < 35 and leads >= 3:
        bottleneck = "Колл-центр / Качество трафика (низкий Апрув)"
    elif cpm > 22:
        bottleneck = "Перегретый аукцион (высокий CPM)"
    elif roi >= 25:
        bottleneck = "Связка плюсовая — готова к масштабированию!"
    else:
        bottleneck = "Оптимизация ставки и докрутка CR/CTR"

    verdict = "SCALE" if roi >= 25 else ("FIX" if roi >= -25 else "STOP")
    health = int(max(10, min(98, 55 + roi * 0.45 + (ctr - 1.5) * 6 + (cr - 1.5) * 5)))

    prompt = (
        f"Ты сеньор-медиабайер. Проведи диагностику кампании ({source}):\n"
        f"CPM=${cpm:.2f}, CTR={ctr:.2f}%, CPC=${cpc:.2f}, Клики={clicks}, Лиды={leads}, "
        f"CR={cr:.2f}%, Апрув={approve_pct:.1f}%, Спенд=${spend:.2f}, Выплата=${payout:.2f}, "
        f"Профит=${profit:.2f}, ROI={roi:.1f}%, Узкое место: {bottleneck}.\n"
        f"Ответь СТРОГО валидным JSON на русском (без ```json):\n"
        f'{{"summary": "чёткий диагноз в 2 предложения", "actions": ["шаг 1", "шаг 2", "шаг 3", "шаг 4"]}}'
    )
    ans = ask_pollinations(prompt, max_tokens=450, temperature=0.45)
    m = re.search(r"\{.*\}", ans, flags=re.DOTALL)
    try:
        ai_part = json.loads(m.group(0) if m else ans)
    except Exception:
        ai_part = {
            "summary": f"Главное узкое место: {bottleneck}. Текущий ROI: {roi:.1f}%, реальный CPA: ${cpa:.2f}.",
            "actions": [
                "Пересобери первые 3 секунды креатива (3 новых хука через Матрицу 3×3)",
                "Проверь скорость загрузки преленда и соответствие заголовка креативу",
                "Исключи дорогие плейсменты/возраста с высоким CPC",
                "Перезапусти тест на свежем адсете с контролем CPA",
            ],
        }

    return {
        "metrics": {
            "cpc": round(cpc, 3),
            "cr": round(cr, 2),
            "cpa": round(cpa, 2),
            "revenue": round(revenue, 2),
            "profit": round(profit, 2),
            "roi": round(roi, 1),
        },
        "health_score": health,
        "verdict": verdict,
        "bottleneck": bottleneck,
        "summary": ai_part.get("summary", ""),
        "actions": ai_part.get("actions", []),
    }


# ==============================================================================
# 6. POLICY SHIELD PRO (АНТИ-БАН СКАНЕР ТЕКСТОВ И ЛЕНДИНГОВ)
# ==============================================================================

def _assert_public_url(url: str) -> str:
    """Базовая SSRF-защита: разрешает только публичные http/https URL."""
    import ipaddress
    import socket

    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Разрешены только корректные http/https ссылки")
    host = parsed.hostname.lower()
    if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith(".local"):
        raise ValueError("Внутренние адреса запрещены")
    try:
        ip_str = socket.gethostbyname(host)
        ip_obj = ipaddress.ip_address(ip_str)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
            raise ValueError("Запрещён доступ к приватным IP")
    except ValueError:
        raise
    except Exception:
        pass
    return url


def scan_policy_shield(text_or_url: str, platform: str = "Facebook Ads") -> dict:
    raw_in = text_or_url.strip()
    source_text = raw_in
    if raw_in.lower().startswith(("http://", "https://")):
        try:
            _assert_public_url(raw_in)
            r = requests.get(raw_in, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
            soup = BeautifulSoup(r.text, "html.parser")
            for t in soup(["script", "style", "noscript"]):
                t.decompose()
            source_text = re.sub(r"\s+", " ", soup.get_text(" "))[:2200]
        except Exception as e:
            raise ValueError(f"Не удалось прочитать URL: {e}")

    prompt = (
        f"Ты эксперт по рекламной модерации {platform}. Проверь рекламный текст на триггеры отклонения и банов "
        f"(личные атрибуты, гарантированный результат, мед-заявления, 'до/после', агрессивный кликбейт).\n"
        f"Текст:\n{source_text[:1800]}\n\n"
        f"Верни СТРОГО валидный JSON на русском (без ```json):\n"
        f'{{"risk_score": 0-100, "risk_level": "LOW|MEDIUM|HIGH", '
        f'"triggers": [{{"phrase": "опасная фраза", "reason": "почему триггерит модерацию"}}], '
        f'"safe_rewrites": ["безопасный высококонверсионный рерайт 1", "рерайт 2", "рерайт 3"]}}'
    )
    ans = ask_pollinations(prompt, max_tokens=750, temperature=0.4)
    m = re.search(r"\{.*\}", ans, flags=re.DOTALL)
    try:
        parsed = json.loads(m.group(0) if m else ans)
    except Exception:
        parsed = {
            "risk_score": 52,
            "risk_level": "MEDIUM",
            "triggers": [{"phrase": "Прямые обещания результата", "reason": "Модерация часто отклоняет гарантии"}],
            "safe_rewrites": [source_text[:280]],
        }
    return parsed


# ==============================================================================
# 7. ГЕНЕРАТОР ТЗ ДЛЯ UGC-АКТЁРОВ + ЖИВЫЕ КОММЕНТАРИИ ПОД ГЕО
# ==============================================================================

def generate_ugc_brief(offer: str, geo: str = "Россия / RU", duration_sec: int = 20) -> str:
    prompt = (
        f"Напиши профессиональное ТЗ для UGC-актёра на съёмку рекламного ролика ({duration_sec} сек).\n"
        f"Оффер: {offer}\nГЕО/Язык: {geo}\n\n"
        f"Оформи чётко по блокам:\n"
        f"1. 🎣 3 ВАРИАНТА ХУКА (первые 0–3 сек, чтобы снять сразу 3 начала)\n"
        f"2. 🎬 ПОСЕКУНДНАЯ РАСКАДРОВКА (0-3с / 3-8с / 8-14с / 14-{duration_sec}с: что в кадре + реплика + текст на экране)\n"
        f"3. 🎥 ТРЕБОВАНИЯ К СЪЁМКЕ (свет, темп, одежда, эмоции, формат 9:16)\n"
        f"4. 🚫 ЧЕГО ИЗБЕГАТЬ (чтобы не словить отклонение модерации)"
    )
    return ask_pollinations(prompt, max_tokens=850, system_prompt=AI_PERSONAS["arbitrage"][1])


def generate_geo_comments(offer: str, geo: str = "Польша / PL", count: int = 10) -> dict:
    count = max(5, min(15, count))
    prompt = (
        f"Сгенерируй {count} максимально естественных, живых комментариев и мини-ответов под рекламный пост / лендинг.\n"
        f"Оффер: {offer}\nГЕО/Язык: {geo}\n"
        f"Используй реалистичные местные имена, живой разговорный язык (без канцелярита), пару вопросов про доставку/опыт и ответы.\n"
        f"Верни СТРОГО JSON массив (без ```json):\n"
        f'[{{"name": "Местное имя", "time": "2 ч.", "text": "комментарий на языке ГЕО", "likes": 14}}]'
    )
    raw = ask_pollinations(prompt, max_tokens=850, temperature=0.8)
    m = re.search(r"\[.*\]", raw, flags=re.DOTALL)
    try:
        comments = json.loads(m.group(0) if m else raw)[:count]
    except Exception:
        comments = [
            {"name": "Alex", "time": "1 ч.", "text": f"Отличный вариант по {offer}, пользуюсь вторую неделю!", "likes": 19},
            {"name": "Maria", "time": "3 ч.", "text": "Заказала вчера, пришло супер быстро, рекомендую 👍", "likes": 11},
        ]

    html_items = []
    for c in comments:
        nm = str(c.get("name", "User")).replace("<", "")
        tm = str(c.get("time", "1 ч.")).replace("<", "")
        tx = str(c.get("text", "")).replace("<", "")
        lk = int(c.get("likes", random.randint(4, 38)))
        html_items.append(
            f'<div style="background:#f8fafc;border-radius:12px;padding:12px;margin-bottom:10px;font-family:sans-serif">'
            f'<div style="font-weight:700;color:#0f172a;font-size:14px">{nm} <span style="color:#94a3b8;font-weight:400;font-size:12px">• {tm}</span></div>'
            f'<div style="color:#334155;font-size:14px;margin:4px 0">{tx}</div>'
            f'<div style="color:#64748b;font-size:12px">👍 {lk}</div></div>'
        )
    return {"comments": comments, "html_snippet": "\n".join(html_items)}


# ==============================================================================
# 8. SPEED & PIXEL АУДИТОР + SPY-РАЗБОР ЛЕНДА + WEBP-СЖИМАТЕЛЬ ZIP
# ==============================================================================

def audit_landing_speed_and_spy(url: str) -> dict:
    clean_url = url.strip()
    if not clean_url.startswith(("http://", "https://")):
        clean_url = "https://" + clean_url
    _assert_public_url(clean_url)

    t0 = time.perf_counter()
    r = requests.get(clean_url, timeout=12, headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)"}, allow_redirects=True)
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    html_text = r.text
    size_kb = round(len(r.content) / 1024.0, 1)

    soup = BeautifulSoup(html_text, "html.parser")
    title = (soup.title.string or "").strip() if soup.title else "Без заголовка"
    imgs = soup.find_all("img")
    scripts = soup.find_all("script")
    has_viewport = bool(soup.find("meta", attrs={"name": re.compile("viewport", re.I)}))

    pixels = []
    if re.search(r"fbq\(|connect\.facebook\.net", html_text, re.I):
        pixels.append("Facebook Pixel")
    if re.search(r"ttq\.|analytics\.tiktok\.com", html_text, re.I):
        pixels.append("TikTok Pixel")
    if re.search(r"googletagmanager\.com|GTM-", html_text, re.I):
        pixels.append("Google Tag Manager")
    if re.search(r"gtag\(|google-analytics\.com", html_text, re.I):
        pixels.append("Google Analytics")
    if re.search(r"mc\.yandex\.ru|ym\(", html_text, re.I):
        pixels.append("Яндекс.Метрика")

    speed_score = 100
    if elapsed_ms > 2500:
        speed_score -= 35
    elif elapsed_ms > 1200:
        speed_score -= 18
    if size_kb > 350:
        speed_score -= 20
    if len(imgs) > 25:
        speed_score -= 12
    if not has_viewport:
        speed_score -= 20
    speed_score = max(15, min(100, speed_score))

    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    visible_txt = re.sub(r"\s+", " ", soup.get_text(" "))[:1500]

    spy_prompt = (
        f"Разбери этот лендинг/преленд глазами сеньор-медиабайера.\n"
        f"URL: {r.url}\nЗаголовок: {title}\nСкорость: {elapsed_ms}мс, Вес HTML: {size_kb}КБ, Пиксели: {', '.join(pixels) or 'не найдены'}.\n"
        f"Текст страницы:\n{visible_txt}\n\n"
        f"Кратко и по делу на русском (4 блока): 1) Главный угол/оффер, 2) Триггеры доверия, 3) Слабые места (почему теряет CR), 4) 3 идеи как сделать сильнее."
    )
    ai_teardown = ask_pollinations(spy_prompt, max_tokens=650, temperature=0.5)

    return {
        "final_url": r.url,
        "status_code": r.status_code,
        "redirects": len(r.history),
        "ttfb_ms": elapsed_ms,
        "html_kb": size_kb,
        "images_count": len(imgs),
        "scripts_count": len(scripts),
        "mobile_ready": has_viewport,
        "pixels": pixels,
        "speed_score": speed_score,
        "title": title[:120],
        "ai_teardown": ai_teardown,
    }


def compress_landing_zip(raw_zip_bytes: bytes) -> tuple[str, dict]:
    """Сжимает картинки в загруженном ZIP лендинга в WebP + чистит HTML/CSS для ускорения загрузки."""
    tag = uuid.uuid4().hex[:8]
    out_zip = temp_path(f"mb_fastland_{tag}.zip")
    orig_total = len(raw_zip_bytes)
    img_converted = 0
    replacements = {}

    with zipfile.ZipFile(io.BytesIO(raw_zip_bytes), "r") as zin:
        entries = [(info, zin.read(info.filename)) for info in zin.infolist() if not info.is_dir()]

    processed = []
    for info, data in entries:
        fn = info.filename
        low = fn.lower()
        if low.endswith((".png", ".jpg", ".jpeg")) and len(data) > 4096:
            try:
                with Image.open(io.BytesIO(data)) as im:
                    if im.width > 1440:
                        im.thumbnail((1440, 1440), Image.Resampling.LANCZOS)
                    out_buf = io.BytesIO()
                    im.save(out_buf, "WEBP", quality=78, method=4)
                    webp_bytes = out_buf.getvalue()
                    if len(webp_bytes) < len(data):
                        new_fn = re.sub(r"\.(png|jpe?g)$", ".webp", fn, flags=re.I)
                        replacements[os.path.basename(fn)] = os.path.basename(new_fn)
                        processed.append((new_fn, webp_bytes))
                        img_converted += 1
                        continue
            except Exception:
                pass
        processed.append((fn, data))

    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zout:
        for fn, data in processed:
            low = fn.lower()
            if low.endswith((".html", ".htm", ".css")):
                try:
                    txt = data.decode("utf-8", errors="ignore")
                    for old_b, new_b in replacements.items():
                        txt = txt.replace(old_b, new_b)
                    # Мягкая минификация комментариев и лишних пробелов
                    txt = re.sub(r"<!--.*?-->", "", txt, flags=re.DOTALL)
                    txt = re.sub(r"\n\s+\n", "\n", txt)
                    data = txt.encode("utf-8")
                except Exception:
                    pass
            zout.writestr(fn, data)

    new_total = os.path.getsize(out_zip)
    saved_pct = round(max(0.0, (1.0 - new_total / max(1, orig_total)) * 100.0), 1)
    return out_zip, {
        "orig_kb": round(orig_total / 1024.0, 1),
        "new_kb": round(new_total / 1024.0, 1),
        "saved_pct": saved_pct,
        "images_optimized": img_converted,
    }


# ==============================================================================
# 9. БОЕВОЙ КОНСТРУКТОР ПРЕЛЕНДОВ 2.0 (4 ШАБЛОНА В ZIP + UTM-ПРОБРОС + PIXEL)
# ==============================================================================

def _presell_ui_strings(geo: str) -> dict:
    """Локализованные тексты кнопок и интерфейса преленда под выбранное ГЕО."""
    g = (geo or "RU").upper()
    if any(k in g for k in ("RU", "KZ", "BY", "UA", "UZ", "РОССИ", "КАЗАХ", "БЕЛАР")):
        return {
            "lang": "ru", "step": "Шаг", "of": "из",
            "a1": "Максимальный результат", "a2": "Быстрый старт без сложностей",
            "a3": "Уже на этой неделе", "a4": "В течение месяца",
            "a5": "Да, показать персональные условия",
            "ready": "Персональный вариант готов",
            "spin": "Крутить колесо", "won": "Скидка 50% активирована",
            "editorial": "РЕДАКЦИОННЫЙ ОБЗОР • ОБНОВЛЕНО СЕГОДНЯ",
            "comments_title": "Комментарии читателей",
            "c1_name": "Алексей М.", "c1_txt": "Проверил вчера — всё действительно работает, оформил без лишних шагов.",
            "c2_name": "Марина К.", "c2_txt": "Перешла по ссылке, заявка прошла за пару минут, менеджер сразу связался.",
            "timer_lbl": "Предложение действует ещё",
            "verified": "Проверено редакцией • UTM активен",
        }
    if any(k in g for k in ("DE", "AT", "CH", "ГЕРМ", "АВСТР", "ШВЕЙЦ")):
        return {
            "lang": "de", "step": "Schritt", "of": "von",
            "a1": "Maximale Ergebnisse erzielen", "a2": "Schneller Start ohne Aufwand",
            "a3": "Noch diese Woche", "a4": "Innerhalb eines Monats",
            "a5": "Ja, persönliches Angebot anzeigen",
            "ready": "Ihr persönliches Angebot ist bereit",
            "spin": "Glücksrad drehen", "won": "50 % Rabatt aktiviert",
            "editorial": "REDAKTIONELLER BERICHT • HEUTE AKTUALISIERT",
            "comments_title": "Leserkommentare",
            "c1_name": "Lukas W.", "c1_txt": "Gestern getestet — funktioniert einwandfrei und unkompliziert.",
            "c2_name": "Hannah S.", "c2_txt": "In zwei Minuten abgeschlossen, klare Empfehlung.",
            "timer_lbl": "Angebot noch gültig für",
            "verified": "Redaktionell geprüft • Sichere Weiterleitung",
        }
    if any(k in g for k in ("PL", "ПОЛЬШ")):
        return {
            "lang": "pl", "step": "Krok", "of": "z",
            "a1": "Maksymalny rezultat", "a2": "Szybki start bez komplikacji",
            "a3": "Jeszcze w tym tygodniu", "a4": "W ciągu miesiąca",
            "a5": "Tak, pokaż ofertę specjalną",
            "ready": "Twoja spersonalizowana oferta jest gotowa",
            "spin": "Zakręć kołem", "won": "Rabat 50% aktywowany",
            "editorial": "PRZEGLĄD REDAKCYJNY • ZAKTUALIZOWANO DZIŚ",
            "comments_title": "Komentarze czytelników",
            "c1_name": "Marek K.", "c1_txt": "Sprawdziłem wczoraj — działa świetnie, zero problemów.",
            "c2_name": "Anna N.", "c2_txt": "Wszystko załatwiłam w dwie minuty, polecam.",
            "timer_lbl": "Oferta wygasa za",
            "verified": "Zweryfikowano • Bezpieczne przekierowanie",
        }
    if any(k in g for k in ("ES", "MX", "CO", "AR", "CL", "PE", "ИСПА", "МЕКС", "КОЛУМБ", "АРГЕН")):
        return {
            "lang": "es", "step": "Paso", "of": "de",
            "a1": "Máximo resultado", "a2": "Inicio rápido y sencillo",
            "a3": "Esta misma semana", "a4": "En menos de un mes",
            "a5": "Sí, mostrar mi oferta",
            "ready": "Tu opción personalizada está lista",
            "spin": "Girar la ruleta", "won": "Descuento del 50% activado",
            "editorial": "INFORME ESPECIAL • ACTUALIZADO HOY",
            "comments_title": "Comentarios de lectores",
            "c1_name": "Carlos R.", "c1_txt": "Lo probé ayer y funcionó a la primera, muy recomendable.",
            "c2_name": "Lucía M.", "c2_txt": "Proceso rapidísimo en menos de 2 minutos.",
            "timer_lbl": "La oferta expira en",
            "verified": "Verificado • Enlace seguro",
        }
    if any(k in g for k in ("BR", "PT", "БРАЗИЛ", "ПОРТУГ")):
        return {
            "lang": "pt", "step": "Etapa", "of": "de",
            "a1": "Resultado máximo", "a2": "Início rápido e simples",
            "a3": "Ainda esta semana", "a4": "Dentro de um mês",
            "a5": "Sim, ver oferta exclusiva",
            "ready": "Sua oferta personalizada está pronta",
            "spin": "Girar a roleta", "won": "Desconto de 50% ativado",
            "editorial": "MATÉRIA ESPECIAL • ATUALIZADO HOJE",
            "comments_title": "Comentários dos leitores",
            "c1_name": "Rafael S.", "c1_txt": "Testei ontem e funcionou perfeitamente, recomendo.",
            "c2_name": "Camila O.", "c2_txt": "Tudo concluído em 2 minutos, muito prático.",
            "timer_lbl": "Oferta válida por",
            "verified": "Verificado • Redirecionamento seguro",
        }
    return {
        "lang": "en", "step": "Step", "of": "of",
        "a1": "Maximum performance", "a2": "Fast and simple start",
        "a3": "This week", "a4": "Within a month",
        "a5": "Yes, unlock my offer",
        "ready": "Your personalized option is ready",
        "spin": "Spin the wheel", "won": "50% Bonus Unlocked",
        "editorial": "EDITORIAL REVIEW • UPDATED TODAY",
        "comments_title": "Reader comments",
        "c1_name": "Alex M.", "c1_txt": "Tried it yesterday — worked smoothly right away.",
        "c2_name": "Claire D.", "c2_txt": "Took less than two minutes to complete, great experience.",
        "timer_lbl": "Offer expires in",
        "verified": "Editorially verified • Secure link",
    }


def generate_battle_presell_zip(
    template: str,
    offer: str,
    geo: str = "RU",
    offer_url: str = "https://your-offer-link.com",
    pixel_id: str = "",
) -> tuple[str, dict]:
    """Собирает 1 из 4 боевых прелендов (quiz | wheel | news | offer) в ZIP + чистый HTML с пробросом UTM и Pixel."""
    ui = _presell_ui_strings(geo)
    prompt = (
        f"Create high-converting landing page copy strictly in the language of GEO='{geo}' for template='{template}', offer='{offer}'.\n"
        f"Do not use emojis. Write clean, trustworthy editorial copy.\n"
        f"Return STRICT JSON (no markdown):\n"
        f'{{"h1": "clear headline max 8 words", "sub": "2 concise sentences", "cta": "short action button text", '
        f'"q1": "quiz question 1", "q2": "quiz question 2", "q3": "quiz question 3", '
        f'"body_p1": "engaging editorial paragraph 1", "body_p2": "engaging editorial paragraph 2", "badge": "short clean label"}}'
    )
    raw = ask_pollinations(prompt, max_tokens=600, temperature=0.6)
    m = re.search(r"\{.*\}", raw, flags=re.DOTALL)
    try:
        copy = json.loads(m.group(0) if m else raw)
    except Exception:
        copy = {}

    def _clean(val: str, fb: str) -> str:
        s = str(val or fb).replace("<", "").replace(">", "").strip()
        return s or fb

    h1 = _clean(copy.get("h1"), f"{offer} — Специальные условия" if ui["lang"] == "ru" else f"{offer} — Special Access")
    sub = _clean(copy.get("sub"), "Ответьте на 3 коротких вопроса, чтобы подобрать подходящий формат." if ui["lang"] == "ru" else "Answer 3 quick questions to unlock your tailored access.")
    cta = _clean(copy.get("cta"), "Перейти к предложению" if ui["lang"] == "ru" else "Continue to Offer")
    badge = _clean(copy.get("badge"), "ОГРАНИЧЕННЫЙ ДОСТУП" if ui["lang"] == "ru" else "LIMITED ACCESS")
    q1 = _clean(copy.get("q1"), "Какая задача для вас в приоритете?" if ui["lang"] == "ru" else "What is your main priority right now?")
    q2 = _clean(copy.get("q2"), "Когда вы планируете получить первый результат?" if ui["lang"] == "ru" else "How soon do you want to see results?")
    q3 = _clean(copy.get("q3"), "Показать доступный вариант прямо сейчас?" if ui["lang"] == "ru" else "Ready to see your matched option?")
    p1 = _clean(copy.get("body_p1"), sub)
    p2 = _clean(copy.get("body_p2"), "За последние недели всё больше пользователей переходят на обновлённый формат без скрытых условий." if ui["lang"] == "ru" else "Over the past weeks, thousands of readers have switched to this streamlined approach.")

    clean_offer_url = (offer_url.strip() or "https://your-offer-link.com").replace('"', "")
    px = re.sub(r"[^0-9A-Za-z_-]", "", pixel_id.strip())
    pixel_snippet = (
        f"""<script>!function(f,b,e,v,n,t,s){{if(f.fbq)return;n=f.fbq=function(){{n.callMethod?n.callMethod.apply(n,arguments):n.queue.push(arguments)}};if(!f._fbq)f._fbq=n;n.push=n;n.loaded=!0;n.version='2.0';n.queue=[];t=b.createElement(e);t.async=!0;t.src=v;s=b.getElementsByTagName(e)[0];s.parentNode.insertBefore(t,s)}}(window,document,'script','https://connect.facebook.net/en_US/fbevents.js');fbq('init','{px}');fbq('track','PageView');</script>"""
        if px
        else "<!-- Meta/TikTok Pixel placeholder -->"
    )

    utm_js = f"""<script>
    const BASE_OFFER = "{clean_offer_url}";
    function buildOfferUrl() {{
      const qs = window.location.search;
      if (!qs) return BASE_OFFER;
      return BASE_OFFER + (BASE_OFFER.includes('?') ? '&' : '?') + qs.slice(1);
    }}
    document.addEventListener('DOMContentLoaded', () => {{
      document.querySelectorAll('.js-offer-link').forEach(a => a.href = buildOfferUrl());
    }});
    </script>"""

    brand_init = (offer.strip()[0].upper() if offer.strip() else "M")
    top_header = f"""
    <header class="site-nav">
      <div class="nav-in">
        <div class="nav-brand"><span class="nav-mark">{brand_init}</span><span>{_clean(offer, 'Official')[:26]}</span></div>
        <span class="nav-pill">● {ui['verified'].split('•')[0].strip()}</span>
      </div>
    </header>"""

    if template == "quiz":
        body_html = f"""{top_header}
        <main class="shell">
          <div class="card">
            <div class="meta-bar"><span class="badge">{badge}</span><span class="step-ind" id="stepInd">{ui['step']} 1 {ui['of']} 3</span></div>
            <div class="progress"><div class="progress-fill" id="pFill" style="width:33%"></div></div>
            <h1>{h1}</h1><p class="sub">{sub}</p>
            <div id="step1" class="qbox"><h3>01 · {q1}</h3>
              <button onclick="nextQ(2)"><span class="opt-ic">01</span><span class="opt-tx">{ui['a1']}</span><span class="arr">→</span></button>
              <button onclick="nextQ(2)"><span class="opt-ic">02</span><span class="opt-tx">{ui['a2']}</span><span class="arr">→</span></button>
            </div>
            <div id="step2" class="qbox" style="display:none"><h3>02 · {q2}</h3>
              <button onclick="nextQ(3)"><span class="opt-ic">01</span><span class="opt-tx">{ui['a3']}</span><span class="arr">→</span></button>
              <button onclick="nextQ(3)"><span class="opt-ic">02</span><span class="opt-tx">{ui['a4']}</span><span class="arr">→</span></button>
            </div>
            <div id="step3" class="qbox" style="display:none"><h3>03 · {q3}</h3>
              <button onclick="nextQ(4)"><span class="opt-ic">✓</span><span class="opt-tx">{ui['a5']}</span><span class="arr">→</span></button>
            </div>
            <div id="step4" style="display:none;text-align:center;padding:18px 0 6px">
              <div class="done-tag">✓ {ui['ready']}</div>
              <p class="sub" style="margin-bottom:18px">{p2}</p>
              <a class="cta js-offer-link" href="{clean_offer_url}">{cta} →</a>
            </div>
            <div class="trust-row"><span>SSL 256-bit</span><span>•</span><span>{ui['verified']}</span></div>
          </div>
        </main>
        <script>
        function nextQ(n){{
          [1,2,3,4].forEach(i=>document.getElementById('step'+i).style.display=(i===n?'block':'none'));
          document.getElementById('pFill').style.width=(n===4?100:Math.round(n*33.3))+'%';
          document.getElementById('stepInd').textContent=n<4?('{ui['step']} '+n+' {ui['of']} 3'):'100%';
        }}
        </script>"""
    elif template == "wheel":
        body_html = f"""{top_header}
        <main class="shell">
          <div class="card" style="text-align:center">
            <div class="badge" style="margin-bottom:14px">{badge}</div>
            <h1>{h1}</h1><p class="sub">{sub}</p>
            <div class="wheel-stage">
              <div class="wheel-ptr"></div>
              <div id="wheel" class="wheel-ring">
                <span class="wl w1">-50%</span><span class="wl w2">VIP</span><span class="wl w3">-30%</span><span class="wl w4">GIFT</span>
                <div class="wheel-hub">GO</div>
              </div>
            </div>
            <button id="spinBtn" class="cta" onclick="spinIt()">{ui['spin']}</button>
            <div id="winBox" style="display:none;margin-top:18px">
              <div class="done-tag">★ {ui['won']}</div>
              <a class="cta js-offer-link" href="{clean_offer_url}">{cta} →</a>
            </div>
            <div class="trust-row"><span>SSL 256-bit</span><span>•</span><span>{ui['verified']}</span></div>
          </div>
        </main>
        <script>function spinIt(){{document.getElementById('spinBtn').style.display='none';document.getElementById('wheel').style.transform='rotate(1665deg)';setTimeout(()=>document.getElementById('winBox').style.display='block',3350);}}</script>"""
    elif template == "news":
        c1_av = (ui['c1_name'][:1] or 'A').upper()
        c2_av = (ui['c2_name'][:1] or 'M').upper()
        body_html = f"""{top_header}
        <main class="shell">
          <article class="card article-card">
            <div class="ed-meta"><span class="ed-top">{ui['editorial']}</span><span class="ed-read">3 min read</span></div>
            <h1>{h1}</h1>
            <p class="lead">{p1}</p>
            <div class="quote-box"><p>{p2}</p></div>
            <div class="cta-panel">
              <a class="cta js-offer-link" style="text-align:center" href="{clean_offer_url}">{cta} →</a>
            </div>
            <div class="comments">
              <div class="comments-h">{ui['comments_title']}</div>
              <div class="c-row"><div class="c-av">{c1_av}</div><div><b>{ui['c1_name']}</b><span>{ui['c1_txt']}</span></div></div>
              <div class="c-row"><div class="c-av alt">{c2_av}</div><div><b>{ui['c2_name']}</b><span>{ui['c2_txt']}</span></div></div>
            </div>
            <div class="trust-row"><span>{ui['verified']}</span></div>
          </article>
        </main>"""
    else:
        body_html = f"""{top_header}
        <main class="shell">
          <div class="card" style="text-align:center">
            <div class="badge" style="margin-bottom:14px">{badge}</div>
            <h1>{h1}</h1><p class="sub">{sub}</p>
            <div class="offer-box">
              <div class="timer-lbl">{ui['timer_lbl']}</div>
              <div class="timer-val" id="tmr">09:59</div>
              <div class="offer-pts"><span>✓ {p2[:90]}</span></div>
            </div>
            <a class="cta js-offer-link" href="{clean_offer_url}">{cta} →</a>
            <div class="trust-row"><span>SSL 256-bit</span><span>•</span><span>{ui['verified']}</span></div>
          </div>
        </main>
        <script>let s=599;setInterval(()=>{{if(s>0)s--;document.getElementById('tmr').textContent=String(Math.floor(s/60)).padStart(2,'0')+':'+String(s%60).padStart(2,'0');}},1000);</script>"""

    full_html = f"""<!DOCTYPE html>
<!-- MetaBreaker Presell ({template}) | Offer: {offer} | GEO: {geo} | UTM: ON | Pixel: {px or 'not set'} -->
<html lang="{ui['lang']}"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{h1}</title>{pixel_snippet}
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{min-height:100vh;background:linear-gradient(180deg,#F7F6F2 0%,#EEECE5 100%);color:#141413;font-family:'Inter',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;-webkit-font-smoothing:antialiased;display:flex;flex-direction:column}}
.site-nav{{width:100%;background:rgba(255,255,255,.86);backdrop-filter:blur(12px);border-bottom:1px solid #E5E2D9;position:sticky;top:0;z-index:10}}
.nav-in{{max-width:720px;margin:0 auto;padding:12px 18px;display:flex;align-items:center;justify-content:space-between;gap:10px}}
.nav-brand{{display:flex;align-items:center;gap:9px;font-weight:800;font-size:14.5px;letter-spacing:-.02em;color:#141413}}
.nav-mark{{width:28px;height:28px;border-radius:8px;background:#141413;color:#FFF;display:inline-flex;align-items:center;justify-content:center;font-size:13px;font-weight:800}}
.nav-pill{{font-size:11.5px;font-weight:600;color:#15803D;background:#ECFDF3;border:1px solid #BBF7D0;padding:4px 10px;border-radius:999px;white-space:nowrap}}
.shell{{flex:1;display:flex;align-items:center;justify-content:center;padding:28px 16px 40px}}
.card{{max-width:560px;width:100%;background:#FFFFFF;border:1px solid #E3E0D6;border-radius:22px;padding:32px 28px;box-shadow:0 20px 50px rgba(20,20,19,.07),0 1px 2px rgba(20,20,19,.04)}}
.article-card{{max-width:680px;text-align:left;padding:34px 30px}}
.meta-bar,.ed-meta{{display:flex;align-items:center;justify-content:space-between;margin-bottom:14px;gap:10px}}
.badge{{display:inline-block;padding:5px 11px;border-radius:999px;background:#FFF1EB;border:1px solid #FBD5C6;color:#C2410C;font-size:11px;font-weight:700;letter-spacing:.05em;text-transform:uppercase}}
.step-ind,.ed-read{{font-size:12px;font-weight:600;color:#78756C;font-variant-numeric:tabular-nums}}
.progress{{height:5px;background:#EFECE4;border-radius:99px;overflow:hidden;margin-bottom:22px}}
.progress-fill{{height:100%;background:linear-gradient(90deg,#141413,#D94826);transition:width .3s ease;border-radius:99px}}
.ed-top{{font-size:11px;font-weight:800;color:#C2410C;letter-spacing:.07em;text-transform:uppercase}}
h1{{margin:0 0 12px;font-size:28px;font-weight:800;line-height:1.16;letter-spacing:-.035em;color:#141413}}
.sub,.lead{{color:#57554E;font-size:15.5px;line-height:1.6;margin-bottom:24px}}
.qbox h3{{font-size:16px;font-weight:700;margin-bottom:14px;color:#141413;letter-spacing:-.015em}}
.qbox button{{display:flex;align-items:center;gap:12px;width:100%;margin:10px 0;padding:15px 16px;border-radius:14px;border:1.5px solid #E3E0D6;background:#FAF9F5;color:#141413;font-size:15px;font-weight:600;cursor:pointer;text-align:left;transition:all .16s ease}}
.qbox button:hover,.qbox button:active{{border-color:#141413;background:#FFFFFF;transform:translateY(-1px);box-shadow:0 6px 16px rgba(20,20,19,.06)}}
.opt-ic{{width:28px;height:28px;border-radius:8px;background:#FFFFFF;border:1px solid #DDD9CE;display:inline-flex;align-items:center;justify-content:center;font-size:11.5px;font-weight:700;color:#57554E;flex-shrink:0}}
.opt-tx{{flex:1}}
.qbox button .arr{{color:#8A877E;font-weight:600}}
.done-tag{{display:inline-block;padding:8px 16px;border-radius:999px;background:#ECFDF3;border:1px solid #BBF7D0;color:#15803D;font-size:13.5px;font-weight:700;margin-bottom:16px}}
.cta{{display:block;width:100%;padding:17px 22px;border-radius:14px;border:none;background:#141413;color:#FFFFFF;font-size:16px;font-weight:700;text-decoration:none;cursor:pointer;margin-top:8px;letter-spacing:-.01em;box-shadow:0 10px 24px rgba(20,20,19,.18);transition:transform .14s,opacity .14s}}
.cta:hover{{opacity:.94;transform:translateY(-1px)}}
.cta:active{{transform:translateY(0)}}
.quote-box{{background:#FAF9F5;padding:18px 20px;border-left:3.5px solid #141413;border-radius:0 12px 12px 0;margin:20px 0 24px;font-size:15px;line-height:1.65;color:#2B2A27}}
.offer-box{{background:#FAF9F5;border:1px solid #E6E3DA;border-radius:16px;padding:20px;margin-bottom:18px}}
.offer-pts{{font-size:13.5px;color:#3F3E39;margin-top:8px;line-height:1.5}}
.comments{{margin-top:26px;border-top:1px solid #ECEAE3;padding-top:18px}}
.comments-h{{font-size:11.5px;font-weight:700;text-transform:uppercase;letter-spacing:.06em;color:#78756C;margin-bottom:12px}}
.c-row{{display:flex;align-items:flex-start;gap:12px;padding:12px 14px;background:#FAF9F5;border:1px solid #EEECE4;border-radius:12px;margin-bottom:10px;font-size:13.5px;line-height:1.48}}
.c-av{{width:34px;height:34px;border-radius:50%;background:#141413;color:#FFF;display:flex;align-items:center;justify-content:center;font-weight:700;font-size:13px;flex-shrink:0}}
.c-av.alt{{background:#D94826}}
.c-row b{{display:block;margin-bottom:3px;color:#141413;font-size:13.5px}}
.c-row span{{color:#57554E}}
.wheel-stage{{position:relative;width:236px;height:236px;margin:18px auto 24px}}
.wheel-ptr{{position:absolute;top:-11px;left:50%;transform:translateX(-50%);width:0;height:0;border-left:10px solid transparent;border-right:10px solid transparent;border-top:18px solid #D94826;z-index:4;filter:drop-shadow(0 2px 4px rgba(0,0,0,.2))}}
.wheel-ring{{position:relative;width:236px;height:236px;border-radius:50%;border:6px solid #141413;box-shadow:0 14px 34px rgba(20,20,19,.16);background:conic-gradient(#141413 0 45deg,#FAF9F5 45deg 90deg,#D94826 90deg 135deg,#FAF9F5 135deg 180deg,#141413 180deg 225deg,#FAF9F5 225deg 270deg,#15803D 270deg 315deg,#FAF9F5 315deg 360deg);display:flex;align-items:center;justify-content:center;transition:transform 3.3s cubic-bezier(.14,.86,.16,1)}}
.wl{{position:absolute;font-size:12px;font-weight:800;letter-spacing:.02em;color:#141413;background:rgba(255,255,255,.92);padding:3px 7px;border-radius:999px;box-shadow:0 2px 6px rgba(0,0,0,.1)}}
.w1{{top:22px;left:50%;transform:translateX(-50%)}}
.w2{{right:18px;top:50%;transform:translateY(-50%)}}
.w3{{bottom:22px;left:50%;transform:translateX(-50%)}}
.w4{{left:18px;top:50%;transform:translateY(-50%)}}
.wheel-hub{{width:58px;height:58px;border-radius:50%;background:#FFFFFF;border:4px solid #141413;color:#141413;display:flex;align-items:center;justify-content:center;font-weight:900;font-size:15px;z-index:2;box-shadow:0 4px 12px rgba(0,0,0,.16)}}
.timer-lbl{{font-size:11.5px;font-weight:700;color:#78756C;text-transform:uppercase;letter-spacing:.07em;margin-bottom:6px}}
.timer-val{{font-size:40px;font-weight:800;font-variant-numeric:tabular-nums;color:#D94826;letter-spacing:-.03em;line-height:1.1}}
.trust-row{{margin-top:22px;padding-top:15px;border-top:1px solid #EFECE4;font-size:11.5px;color:#8A877E;display:flex;align-items:center;justify-content:center;gap:8px;flex-wrap:wrap}}
@media(max-width:480px){{.card,.article-card{{padding:24px 18px;border-radius:18px}}h1{{font-size:23px}}}}
</style></head><body>{body_html}{utm_js}</body></html>"""

    tag = uuid.uuid4().hex[:8]
    html_path = temp_path(f"mb_presell_{template}_{tag}.html")
    with open(html_path, "w", encoding="utf-8") as hf:
        hf.write(full_html)
    zip_path = temp_path(f"mb_presell_{template}_{tag}.zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("index.html", full_html.encode("utf-8"))
    return zip_path, {"template": template, "headline": h1, "cta": cta, "html_path": html_path}


# ==============================================================================
# 10. LOW-RAM FFMPEG ХЕЛПЕРЫ + УМНЫЙ СКАЧИВАТЕЛЬ + JUMPCUT + AD-SPEC
# ==============================================================================

def _ff_exe() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def _ff_probe(video_path: str) -> tuple[int, int, float, bool]:
    """Быстро узнаёт (width, height, duration_sec, has_audio) через ffmpeg -i без ffprobe и MoviePy."""
    import subprocess
    p = subprocess.run([_ff_exe(), "-i", video_path], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
    err = p.stderr.decode("utf-8", errors="ignore")
    dur = 5.0
    md = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if md:
        dur = int(md.group(1)) * 3600 + int(md.group(2)) * 60 + float(md.group(3))
    w, h = 720, 1280
    mv = re.search(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})", err)
    if mv:
        w, h = int(mv.group(1)), int(mv.group(2))
    has_audio = "Audio:" in err
    return w, h, max(0.5, dur), has_audio


def _extract_youtube_id(url: str) -> str:
    u = (url or "").strip()
    pats = [
        r"(?:youtube\.com/shorts/|youtu\.be/|youtube\.com/embed/|youtube\.com/live/)([A-Za-z0-9_-]{11})",
        r"[?&]v=([A-Za-z0-9_-]{11})",
    ]
    for p in pats:
        m = re.search(p, u)
        if m:
            return m.group(1)
    return ""


def _fetch_youtube_innertube(vid: str) -> dict:
    """Достаёт метаданные, субтитры и прямые потоки YouTube через Innertube ANDROID/IOS без кук и bot-check."""
    import html as _html

    out = {"title": "", "description": "", "transcript": "", "audio_url": "", "video_url": ""}
    if not vid:
        return out

    clients = [
        (
            {"clientName": "ANDROID", "clientVersion": "20.10.38", "hl": "ru", "gl": "RU"},
            "com.google.android.youtube/20.10.38 (Linux; U; Android 14)",
        ),
        (
            {"clientName": "IOS", "clientVersion": "20.10.4", "hl": "ru", "gl": "RU"},
            "com.google.ios.youtube/20.10.4 (iPhone16,2; U; CPU iOS 18_3 like Mac OS X)",
        ),
        (
            {"clientName": "TVHTML5_SIMPLY_EMBEDDED_PLAYER", "clientVersion": "2.0", "hl": "ru", "gl": "RU"},
            "Mozilla/5.0 (SMART-TV; Linux; Tizen 6.5) AppleWebKit/537.36",
        ),
    ]
    for client_ctx, ua in clients:
        try:
            r = requests.post(
                "https://www.youtube.com/youtubei/v1/player?prettyPrint=false",
                json={"context": {"client": client_ctx}, "videoId": vid},
                headers={"User-Agent": ua, "Content-Type": "application/json"},
                timeout=10,
            )
            if r.status_code != 200:
                continue
            j = r.json()
            vd = j.get("videoDetails") or {}
            if vd.get("title") and not out["title"]:
                out["title"] = str(vd.get("title") or "").strip()
            if vd.get("shortDescription") and not out["description"]:
                out["description"] = str(vd.get("shortDescription") or "").strip()[:1200]

            # Субтитры (XML timedtext — мгновенно и без скачивания видео!)
            if not out["transcript"]:
                caps = ((j.get("captions") or {}).get("playerCaptionsTracklistRenderer") or {}).get("captionTracks") or []
                if caps:
                    # Приоритет: русский -> английский -> любой
                    caps_sorted = sorted(
                        caps,
                        key=lambda c: 0 if str(c.get("languageCode", "")).startswith("ru") else (1 if str(c.get("languageCode", "")).startswith("en") else 2),
                    )
                    for track in caps_sorted[:2]:
                        burl = track.get("baseUrl")
                        if not burl:
                            continue
                        try:
                            tr = requests.get(burl, headers={"User-Agent": ua}, timeout=10)
                            if tr.status_code == 200 and len(tr.text) > 40:
                                raw_xml = re.sub(r"<[^>]+>", " ", tr.text)
                                txt = _html.unescape(re.sub(r"\s+", " ", raw_xml)).strip()
                                if len(txt) >= 12:
                                    out["transcript"] = txt[:2500]
                                    break
                        except Exception:
                            pass

            # Прямые URL аудио/видео потоков (для Whisper или скачивания)
            sd = j.get("streamingData") or {}
            fmts = (sd.get("formats") or []) + (sd.get("adaptiveFormats") or [])
            for f in fmts:
                u = f.get("url")
                mt = str(f.get("mimeType") or "").lower()
                if not u:
                    continue
                if "audio/mp4" in mt or "audio/webm" in mt:
                    if not out["audio_url"]:
                        out["audio_url"] = u
                elif "video/mp4" in mt and not out["video_url"]:
                    out["video_url"] = u

            if out["transcript"] or out["audio_url"] or out["video_url"]:
                break
        except Exception as e:
            logger.warning("Innertube (%s) failed: %s", client_ctx.get("clientName"), str(e)[:90])

    # Дополнительно oEmbed, если title ещё пустой
    if not out["title"]:
        try:
            oe = requests.get(
                "https://www.youtube.com/oembed",
                params={"url": f"https://www.youtube.com/watch?v={vid}", "format": "json"},
                timeout=7,
            )
            if oe.status_code == 200:
                out["title"] = str(oe.json().get("title") or "").strip()
        except Exception:
            pass

    return out


def smart_download_video(url: str, base_out: str, audio_only: bool = False) -> str:
    """Надёжно скачивает видео/аудио по ссылке с облачных IP: TikWM для TikTok + Innertube YouTube + yt-dlp."""
    clean_url = (url or "").strip()
    if not clean_url:
        raise ValueError("Укажи ссылку на видео")

    low_u = clean_url.lower()
    # 1. TikTok через быстрый TikWM API (без водяного знака и без блокировок датацентров!)
    if "tiktok.com" in low_u:
        try:
            tr = requests.get("https://www.tikwm.com/api/", params={"url": clean_url}, timeout=15).json()
            play_url = (tr.get("data") or {}).get("play") or (tr.get("data") or {}).get("wmplay")
            if play_url:
                if play_url.startswith("/"):
                    play_url = "https://www.tikwm.com" + play_url
                vr = requests.get(play_url, timeout=30, stream=True, headers={"User-Agent": "Mozilla/5.0"})
                if vr.status_code == 200:
                    out_mp4 = f"{base_out}.mp4"
                    total = 0
                    with open(out_mp4, "wb") as f:
                        for chunk in vr.iter_content(chunk_size=65536):
                            if chunk:
                                total += len(chunk)
                                if total > 48 * 1024 * 1024:
                                    break
                                f.write(chunk)
                    if os.path.exists(out_mp4) and os.path.getsize(out_mp4) > 8192:
                        return out_mp4
        except Exception as e:
            logger.warning("TikWM fallback to yt-dlp: %s", e)

    # 1.5. YouTube / Shorts прямой поток через Innertube ANDROID/IOS (обходит bot-check Render!)
    is_yt = ("youtube.com" in low_u) or ("youtu.be" in low_u)
    if is_yt:
        vid = _extract_youtube_id(clean_url)
        if vid:
            info = _fetch_youtube_innertube(vid)
            stream_u = (info.get("audio_url") or info.get("video_url")) if audio_only else (info.get("video_url") or info.get("audio_url"))
            if stream_u:
                try:
                    ext = "m4a" if (audio_only and info.get("audio_url")) else "mp4"
                    out_f = f"{base_out}.{ext}"
                    vr = requests.get(
                        stream_u,
                        timeout=30,
                        stream=True,
                        headers={"User-Agent": "com.google.android.youtube/20.10.38 (Linux; U; Android 14)"},
                    )
                    if vr.status_code == 200:
                        total = 0
                        with open(out_f, "wb") as f:
                            for chunk in vr.iter_content(chunk_size=65536):
                                if chunk:
                                    total += len(chunk)
                                    if total > 48 * 1024 * 1024:
                                        break
                                    f.write(chunk)
                        if os.path.exists(out_f) and os.path.getsize(out_f) > 8192:
                            return out_f
                except Exception as e:
                    logger.warning("Innertube stream download fallback: %s", str(e)[:100])

    # 2. yt-dlp с обходом bot-check YouTube (tv_embedded / android_vr / ios / mweb)
    fmt = "bestaudio/best[height<=480]/best" if audio_only else "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best[height<=720]/best"
    attempts = (
        [
            {"youtube": {"player_client": ["ios", "android_vr"]}},
            {"youtube": {"player_client": ["tv_embedded", "mweb"]}},
            {},
        ]
        if is_yt
        else [{}]
    )
    last_err = ""
    for ext_args in attempts:
        for old_f in glob.glob(f"{base_out}.*"):
            safe_remove(old_f)
        ydl_opts = {
            "format": fmt,
            "merge_output_format": "mp4",
            "outtmpl": f"{base_out}.%(ext)s",
            "max_filesize": 48 * 1024 * 1024,
            "socket_timeout": 15,
            "quiet": True,
            "no_warnings": True,
            "nocheckcertificate": True,
        }
        if ext_args:
            ydl_opts["extractor_args"] = ext_args
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([clean_url])
            files = [f for f in glob.glob(f"{base_out}.*") if not f.endswith(".part") and os.path.getsize(f) > 2048]
            if files:
                mp4 = next((f for f in files if f.lower().endswith(".mp4")), files[0])
                return mp4
        except Exception as e:
            last_err = str(e)
            logger.warning("yt-dlp attempt (%s) failed: %s", ext_args, last_err[:120])

    if "Sign in" in last_err or "not a bot" in last_err:
        raise ValueError("YouTube временно ограничил этот ролик с серверного IP — попробуй ссылку на TikTok, Shorts или другой публичный ролик")
    raise ValueError(f"Не удалось скачать ролик по ссылке ({last_err[:110] or 'недоступно'})")


def process_video_jumpcut(raw_mp4: bytes, thresh: float = 0.022, min_silence: float = 0.35) -> tuple[str, dict]:
    """Вырезает тишину и длинные паузы из разговорного UGC-видео через быстрый Low-RAM FFmpeg."""
    import gc, subprocess

    tag = uuid.uuid4().hex[:8]
    ip = temp_path(f"mb_jc_in_{tag}.mp4")
    op = temp_path(f"mb_jc_out_{tag}.mp4")
    ff = _ff_exe()
    try:
        with open(ip, "wb") as f:
            f.write(raw_mp4)
        _, _, orig_dur, has_audio = _ff_probe(ip)

        keep_segs: list[tuple[float, float]] = []
        if has_audio:
            p = subprocess.run(
                [ff, "-i", ip, "-af", f"silencedetect=noise=-30dB:d={max(0.25, float(min_silence)):.2f}", "-f", "null", "-"],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=35,
            )
            log = p.stderr.decode("utf-8", errors="ignore")
            sil_starts = [float(x) for x in re.findall(r"silence_start:\s*([0-9.]+)", log)]
            sil_ends = [float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", log)]
            cur = 0.0
            for idx, ss in enumerate(sil_starts):
                se = sil_ends[idx] if idx < len(sil_ends) else orig_dur
                if ss - cur >= 0.18:
                    keep_segs.append((max(0.0, cur - 0.04), min(orig_dur, ss + 0.04)))
                cur = max(cur, se)
            if orig_dur - cur >= 0.18:
                keep_segs.append((max(0.0, cur - 0.04), orig_dur))

        keep_segs = [s for s in keep_segs if s[1] - s[0] >= 0.15][:16]
        total_keep = sum(b - a for a, b in keep_segs)

        if not keep_segs or total_keep >= orig_dur * 0.94 or total_keep < 0.4:
            if has_audio:
                cmd = [
                    ff, "-y", "-i", ip,
                    "-vf", "scale='min(720,iw)':-2,setpts=PTS/1.07",
                    "-af", "atempo=1.07",
                    "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "1800k",
                    "-c:a", "aac", "-b:a", "128k", "-threads", "1", "-movflags", "+faststart", op,
                ]
            else:
                cmd = [
                    ff, "-y", "-i", ip,
                    "-vf", "scale='min(720,iw)':-2,setpts=PTS/1.07",
                    "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "1800k",
                    "-an", "-threads", "1", "-movflags", "+faststart", op,
                ]
            cuts = 0
        else:
            fparts = []
            c_in = []
            for i, (s0, s1) in enumerate(keep_segs):
                fparts.append(f"[0:v]trim=start={s0:.3f}:end={s1:.3f},setpts=PTS-STARTPTS,scale='min(720,iw)':-2[v{i}]")
                fparts.append(f"[0:a]atrim=start={s0:.3f}:end={s1:.3f},asetpts=PTS-STARTPTS[a{i}]")
                c_in.append(f"[v{i}][a{i}]")
            fcomplex = ";".join(fparts) + f";{''.join(c_in)}concat=n={len(keep_segs)}:v=1:a=1[vout][aout]"
            cmd = [
                ff, "-y", "-i", ip,
                "-filter_complex", fcomplex,
                "-map", "[vout]", "-map", "[aout]",
                "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "1800k",
                "-c:a", "aac", "-b:a", "128k", "-threads", "1", "-movflags", "+faststart", op,
            ]
            cuts = max(0, len(keep_segs) - 1)

        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=75)
        if res.returncode != 0 or not os.path.exists(op) or os.path.getsize(op) < 1024:
            raise ValueError("Не удалось обработать видео в JumpCut")
        _, _, new_dur, _ = _ff_probe(op)
        return op, {
            "orig_sec": round(orig_dur, 1),
            "new_sec": round(new_dur, 1),
            "saved_sec": round(max(0.0, orig_dur - new_dur), 1),
            "cuts": cuts,
        }
    finally:
        safe_remove(ip)
        gc.collect()


def process_video_adspec(raw_mp4: bytes, target_sec: float = 15.0, normalize_audio: bool = True) -> tuple[str, dict]:
    """Полирует видео под рекламные кабинеты (Meta / TikTok): нормализация громкости, подгонка под лимит секунд, сжатие через Low-RAM FFmpeg."""
    import gc, subprocess

    tag = uuid.uuid4().hex[:8]
    ip = temp_path(f"mb_ad_in_{tag}.mp4")
    op = temp_path(f"mb_ad_out_{tag}.mp4")
    ff = _ff_exe()
    try:
        with open(ip, "wb") as f:
            f.write(raw_mp4)
        _, _, orig_dur, has_audio = _ff_probe(ip)
        speed_used = 1.0
        trim_to = None

        if target_sec > 3 and orig_dur > target_sec:
            ratio = orig_dur / target_sec
            if ratio <= 1.25:
                speed_used = round(ratio, 3)
            else:
                speed_used = 1.15
                trim_to = float(target_sec)

        vf_parts = ["scale='min(720,iw)':-2"]
        if speed_used > 1.005:
            vf_parts.append(f"setpts=PTS/{speed_used:.3f}")
        af_parts = []
        if has_audio:
            if speed_used > 1.005:
                af_parts.append(f"atempo={min(2.0, speed_used):.3f}")
            if normalize_audio:
                af_parts.append("dynaudnorm=f=150:g=15")

        cmd = [ff, "-y", "-i", ip, "-vf", ",".join(vf_parts)]
        if has_audio:
            if af_parts:
                cmd += ["-af", ",".join(af_parts)]
            cmd += ["-c:a", "aac", "-b:a", "128k"]
        else:
            cmd += ["-an"]
        if trim_to:
            cmd += ["-t", f"{trim_to:.2f}"]
        cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-b:v", "1800k", "-threads", "1", "-movflags", "+faststart", op]

        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=75)
        if res.returncode != 0 or not os.path.exists(op) or os.path.getsize(op) < 1024:
            raise ValueError("Не удалось обработать видео в Ad-Spec")
        _, _, new_dur, _ = _ff_probe(op)
        size_mb = round(os.path.getsize(op) / (1024 * 1024), 2)
        return op, {
            "orig_sec": round(orig_dur, 1),
            "new_sec": round(new_dur, 1),
            "speed": speed_used,
            "size_mb": size_mb,
            "audio_normalized": bool(normalize_audio and has_audio),
        }
    finally:
        safe_remove(ip)
        gc.collect()


# ==============================================================================
# 11. ПЕРЕХВАТЧИК REELS / TIKTOK ПО ССЫЛКЕ (URL -> РАЗБОР + РЕРАЙТ + AI REELS)
# ==============================================================================

def intercept_reels_url(
    url: str,
    offer: str = "",
    target_lang: str = "ru",
    build_video: bool = False,
    sub_style: str = "tiktok",
    gender: str = "male",
    raw_video_bytes: bytes | None = None,
) -> dict:
    import gc, subprocess

    tag = uuid.uuid4().hex[:8]
    base_out = temp_path(f"mb_int_{tag}")
    aud_path = temp_path(f"mb_int_aud_{tag}.mp3")
    vid_file = None
    try:
        orig_text = ""
        clean_url = (url or "").strip()
        yt_meta = {}

        if raw_video_bytes:
            vid_file = f"{base_out}.mp4"
            with open(vid_file, "wb") as f:
                f.write(raw_video_bytes)
        else:
            # Для YouTube / Shorts сначала мгновенно пробуем Innertube субтитры (0 сек, обход IP-банов!)
            vid = _extract_youtube_id(clean_url)
            if vid:
                yt_meta = _fetch_youtube_innertube(vid)
                if yt_meta.get("transcript") and len(yt_meta["transcript"]) >= 18:
                    orig_text = yt_meta["transcript"]

            if not orig_text:
                try:
                    vid_file = smart_download_video(clean_url, base_out, audio_only=True)
                except Exception as dl_err:
                    # Если YouTube заблокировал скачивание видео, но мы достали заголовок + описание — работаем по ним!
                    if yt_meta.get("title") or yt_meta.get("description"):
                        orig_text = f"Заголовок ролика: {yt_meta.get('title', '')}\nОписание: {yt_meta.get('description', '')}".strip()
                    else:
                        raise ValueError(f"{dl_err}. Совет: ты также можешь просто загрузить MP4-файл ролика напрямую ниже!")

        if not orig_text and vid_file:
            target_audio = vid_file
            if not vid_file.lower().endswith((".mp3", ".m4a", ".wav", ".ogg")):
                r = subprocess.run(
                    [_ff_exe(), "-y", "-i", vid_file, "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", "-threads", "1", aud_path],
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=35,
                )
                if r.returncode != 0 or not os.path.exists(aud_path) or os.path.getsize(aud_path) < 512:
                    if yt_meta.get("title") or yt_meta.get("description"):
                        orig_text = f"Заголовок: {yt_meta.get('title', '')}\nОписание: {yt_meta.get('description', '')}".strip()
                    else:
                        raise ValueError("В скачанном ролике нет звуковой дорожки")
                else:
                    target_audio = aud_path

            if not orig_text:
                with open(target_audio, "rb") as af:
                    tr = whisper_client.audio.transcriptions.create(model="whisper-large-v3", file=af, response_format="verbose_json")
                orig_text = (getattr(tr, "text", "") or "").strip()
                if not orig_text:
                    if yt_meta.get("title"):
                        orig_text = f"Заголовок: {yt_meta['title']}\n{yt_meta.get('description', '')}".strip()
                    else:
                        raise ValueError("Не удалось распознать речь в ролике")

        lang_name = "Russian" if target_lang == "ru" else "English"
        prompt = (
            f"Разбери этот вирусный ролик и перепиши его в 100% уникальный сценарий на языке {lang_name}.\n"
            f"Оригинальный текст: {orig_text[:1500]}\n"
            f"Новый оффер/тема: {offer or 'та же тема, но свежее и сильнее'}\n\n"
            f"Верни СТРОГО JSON (без ```json):\n"
            f'{{"hook_analysis": "почему зацепил оригинал", "rewritten_script": "полный новый сценарий с Хук/Боль/Оффер/CTA", "short_topic": "короткая тема 4-7 слов для генерации нового AI Reels"}}'
        )
        ans = ask_pollinations(prompt, max_tokens=700, temperature=0.7)
        m = re.search(r"\{.*\}", ans, flags=re.DOTALL)
        try:
            parsed = json.loads(m.group(0) if m else ans)
        except Exception:
            parsed = {"hook_analysis": "Сильный прямой заход", "rewritten_script": ans, "short_topic": offer or orig_text[:50]}

        out_mp4 = None
        if build_video:
            topic_for_vid = str(parsed.get("short_topic") or offer or orig_text[:60])
            out_mp4, _ = video_gen.generate_faceless_reels(topic_for_vid, lang=target_lang, sub_style=sub_style, gender=gender)

        return {
            "orig_transcript": orig_text,
            "hook_analysis": parsed.get("hook_analysis", ""),
            "rewritten_script": parsed.get("rewritten_script", ""),
            "out_mp4": out_mp4,
        }
    finally:
        safe_remove(aud_path, vid_file)
        gc.collect()


# ==============================================================================
# 12. PRO-КОНВЕРТЕР, ДЕДУПЛИКАТОР И ГЕО-ЧЕКЕР ПРОКСИ
# ==============================================================================

def _parse_proxy_line(line: str) -> dict | None:
    s = line.strip()
    if not s:
        return None
    proto = "http"
    m_proto = re.match(r"^(https?|socks5h?|socks4)://(.+)$", s, re.I)
    if m_proto:
        proto = m_proto.group(1).lower().replace("https", "http")
        s = m_proto.group(2)

    user = pwd = host = port = ""
    if "@" in s:
        auth, hp = s.rsplit("@", 1)
        if ":" in auth:
            user, pwd = auth.split(":", 1)
        if ":" in hp:
            host, port = hp.rsplit(":", 1)
    else:
        parts = s.split(":")
        if len(parts) == 2:
            host, port = parts
        elif len(parts) == 4:
            # Определяем ip:port:user:pass vs user:pass:ip:port
            if parts[1].isdigit():
                host, port, user, pwd = parts
            elif parts[3].isdigit():
                user, pwd, host, port = parts
            else:
                host, port, user, pwd = parts
        else:
            return None

    host = host.strip()
    port = re.sub(r"[^0-9]", "", port.strip())
    if not host or not port:
        return None
    return {"proto": proto, "host": host, "port": port, "user": user.strip(), "pwd": pwd.strip()}


def _format_proxy(p: dict, fmt: str) -> str:
    h, pt, u, pw, pr = p["host"], p["port"], p["user"], p["pwd"], p["proto"]
    if fmt == "ip_port_user_pass":
        return f"{h}:{pt}:{u}:{pw}" if u else f"{h}:{pt}"
    if fmt == "user_pass_at_ip_port":
        return f"{u}:{pw}@{h}:{pt}" if u else f"{h}:{pt}"
    if fmt == "socks5":
        return f"socks5://{u}:{pw}@{h}:{pt}" if u else f"socks5://{h}:{pt}"
    return f"{pr}://{u}:{pw}@{h}:{pt}" if u else f"{pr}://{h}:{pt}"


def process_proxies_pro(raw_text: str, out_format: str = "http", check_live: bool = True) -> dict:
    parsed_list = []
    seen = set()
    raw_lines = [x.strip() for x in raw_text.splitlines() if x.strip()]
    for ln in raw_lines[:150]:
        p = _parse_proxy_line(ln)
        if not p:
            continue
        key = (p["host"], p["port"], p["user"])
        if key in seen:
            continue
        seen.add(key)
        parsed_list.append(p)

    dupes_removed = max(0, len(raw_lines[:150]) - len(parsed_list))
    formatted = [_format_proxy(p, out_format) for p in parsed_list]
    checked = []

    if check_live and parsed_list:
        def _probe(p: dict):
            url_p = _format_proxy(p, "socks5" if p["proto"].startswith("socks") else "http")
            t0 = time.perf_counter()
            try:
                r = requests.get("http://ip-api.com/json/?fields=status,countryCode,city,query", proxies={"http": url_p, "https": url_p}, timeout=4)
                ms = int((time.perf_counter() - t0) * 1000)
                if r.status_code == 200:
                    j = r.json()
                    return {
                        "proxy": _format_proxy(p, out_format),
                        "geo": j.get("countryCode", "??"),
                        "city": j.get("city", ""),
                        "ms": ms,
                    }
            except Exception:
                return None
            return None

        with concurrent.futures.ThreadPoolExecutor(max_workers=25) as ex:
            for res in ex.map(_probe, parsed_list[:40]):
                if res:
                    checked.append(res)

    return {
        "total_input": len(raw_lines),
        "unique_valid_syntax": len(parsed_list),
        "dupes_or_broken_removed": dupes_removed,
        "formatted": formatted,
        "live": checked,
    }


# ==============================================================================
# 13. ГЕО-ПУЛЬТ МЕДИАБАЕРА + НЕЙМИНГ И UTM/SUBID КОНСТРУКТОР
# ==============================================================================

GEO_DATABASE = {
    "BR": {"name": "Бразилия 🇧🇷", "utc": -3, "currency": "BRL (R$)", "cpm": "$2.5–$6", "cpc": "$0.06–$0.18", "prime": "18:00–23:30 (местн.)", "pay": "Pix, Boleto, Nubank, Visa/MC", "messengers": "WhatsApp (98%), Instagram", "taboo": "Не путать с испанским! Только PT-BR, живые эмоции, фокус на Pix."},
    "MX": {"name": "Мексика 🇲🇽", "utc": -6, "currency": "MXN ($)", "cpm": "$2.2–$5.5", "cpc": "$0.05–$0.16", "prime": "19:00–23:30 (местн.)", "pay": "OXXO, SPEI, BBVA, MercadoPago", "messengers": "WhatsApp, Facebook Messenger", "taboo": "Использовать мексиканский испанский, не кастильский. Хорошо заходят отзывы с фото."},
    "DE": {"name": "Германия 🇩🇪", "utc": 1, "currency": "EUR (€)", "cpm": "$9–$19", "cpc": "$0.30–$0.75", "prime": "18:30–22:30 (местн.)", "pay": "PayPal, Klarna, SEPA, Visa/MC", "messengers": "WhatsApp, Telegram", "taboo": "Строгий Impressum/GDPR, ноль крикливого кликбейта — нужны факты, тесты и спокойный тон."},
    "PL": {"name": "Польша 🇵🇱", "utc": 1, "currency": "PLN (zł)", "cpm": "$4.5–$9.5", "cpc": "$0.12–$0.35", "prime": "18:00–22:30 (местн.)", "pay": "BLIK, Przelewy24, COD", "messengers": "Messenger, WhatsApp", "taboo": "Обязательно правильная польская грамматика; оплата при получении (COD) и BLIK дают +30% к CR."},
    "ES": {"name": "Испания 🇪🇸", "utc": 1, "currency": "EUR (€)", "cpm": "$6–$13", "cpc": "$0.18–$0.45", "prime": "19:00–23:30 (местн.)", "pay": "Bizum, Visa/MC, PayPal", "messengers": "WhatsApp, Instagram", "taboo": "Сиеста днём (14–17 слабее), пик конверсий вечером после 20:00."},
    "US": {"name": "США 🇺🇸", "utc": -5, "currency": "USD ($)", "cpm": "$14–$32", "cpc": "$0.55–$1.60", "prime": "18:00–23:00 EST", "pay": "Apple Pay, Visa/MC, PayPal, CashApp", "messengers": "iMessage, Instagram, TikTok", "taboo": "Высокий порог к качеству UGC (нативный американский акцент обязателен), жёсткий FTC-комплаенс."},
    "TR": {"name": "Турция 🇹🇷", "utc": 3, "currency": "TRY (₺)", "cpm": "$1.8–$4.5", "cpc": "$0.04–$0.14", "prime": "19:00–00:30 (местн.)", "pay": "Troy, Papara, Visa/MC", "messengers": "WhatsApp, Instagram", "taboo": "Аудитория очень мобильная и эмоциональная; хорошо работают короткие Reels и скидки."},
    "IT": {"name": "Италия 🇮🇹", "utc": 1, "currency": "EUR (€)", "cpm": "$6–$12", "cpc": "$0.16–$0.42", "prime": "18:30–23:00 (местн.)", "pay": "PostePay, PayPal, COD", "messengers": "WhatsApp, Facebook", "taboo": "Очень важен визуальный стиль и эстетика, отличная конверсия у нативных статей и COD."},
    "FR": {"name": "Франция 🇫🇷", "utc": 1, "currency": "EUR (€)", "cpm": "$7.5–$15", "cpc": "$0.22–$0.55", "prime": "18:30–22:30 (местн.)", "pay": "Carte Bancaire, PayPal, Klarna", "messengers": "WhatsApp, Snapchat, Messenger", "taboo": "Не любят англицизмы на прелендах — 100% чистый французский обязателен."},
    "ID": {"name": "Индонезия 🇮🇩", "utc": 7, "currency": "IDR (Rp)", "cpm": "$1.0–$2.8", "cpc": "$0.02–$0.08", "prime": "19:00–23:00 WIB", "pay": "GoPay, OVO, DANA, BCA, COD", "messengers": "WhatsApp, TikTok", "taboo": "Учитывать халяль-культуру, делать сверхлёгкие ленды (<500 КБ) под мобильный 4G."},
    "KZ": {"name": "Казахстан 🇰🇿", "utc": 5, "currency": "KZT (₸)", "cpm": "$2.0–$5.5", "cpc": "$0.05–$0.18", "prime": "18:30–23:00 (местн.)", "pay": "Kaspi, Halyk, Visa/MC", "messengers": "WhatsApp, Telegram, Instagram", "taboo": "Упоминание Kaspi/рассрочки и цен в ₸ резко поднимает доверие и CR."},
    "RU": {"name": "Россия 🇷🇺", "utc": 3, "currency": "RUB (₽)", "cpm": "150–450 ₽ (TG/VK)", "cpc": "8–35 ₽", "prime": "18:00–23:00 MSK", "pay": "СБП, Мир, Тинькофф/Сбер", "messengers": "Telegram, VK, WhatsApp", "taboo": "В TG Ads и РСЯ строгие требования к маркировке и без капслока/обещаний лёгких денег."},
}


def get_geo_pulse(geo_code: str) -> dict:
    code = geo_code.strip().upper()
    info = GEO_DATABASE.get(code) or GEO_DATABASE["BR"]
    utc_now = datetime.now(timezone.utc)
    local_dt = utc_now + timedelta(hours=info["utc"])
    hr = local_dt.hour
    is_prime = 18 <= hr <= 23
    return {
        "code": code if code in GEO_DATABASE else "BR",
        "local_time": local_dt.strftime("%H:%M (%d.%m)"),
        "utc_offset": f"UTC{'+' if info['utc'] >= 0 else ''}{info['utc']}",
        "is_prime_now": is_prime,
        "status_label": "🟢 СЕЙЧАС ПРАЙМ-ТАЙМ!" if is_prime else ("🟡 Дневной трафик" if 9 <= hr < 18 else "🌙 Ночь (риск слива)"),
        **info,
    }


TRACKER_MACROS = {
    "facebook": {
        "keitaro": "utm_source=fb&utm_campaign={{campaign.name}}&utm_adset={{adset.name}}&utm_ad={{ad.name}}&sub_id_1={{campaign.id}}&sub_id_2={{adset.id}}&sub_id_3={{ad.id}}&sub_id_4={{placement}}",
        "binom": "utm_source=fb&t1={{campaign.name}}&t2={{adset.name}}&t3={{ad.name}}&t4={{placement}}&t5={{site_source_name}}",
        "utm": "utm_source=facebook&utm_medium=cpc&utm_campaign={{campaign.name}}&utm_content={{ad.name}}&utm_term={{placement}}",
    },
    "tiktok": {
        "keitaro": "utm_source=tt&utm_campaign=__CAMPAIGN_NAME__&utm_adset=__AID_NAME__&utm_ad=__CID_NAME__&sub_id_1=__CAMPAIGN_ID__&sub_id_2=__AID__&sub_id_3=__CID__&sub_id_4=__PLACEMENT__",
        "binom": "utm_source=tt&t1=__CAMPAIGN_NAME__&t2=__AID_NAME__&t3=__CID_NAME__&t4=__PLACEMENT__",
        "utm": "utm_source=tiktok&utm_medium=cpc&utm_campaign=__CAMPAIGN_NAME__&utm_content=__CID_NAME__",
    },
    "google": {
        "keitaro": "utm_source=google&utm_campaign={campaignid}&utm_adset={adgroupid}&utm_ad={creative}&sub_id_1={keyword}&sub_id_2={placement}&sub_id_3={device}",
        "binom": "utm_source=google&t1={campaignid}&t2={adgroupid}&t3={keyword}&t4={device}",
        "utm": "utm_source=google&utm_medium=cpc&utm_campaign={campaignid}&utm_term={keyword}&utm_content={creative}",
    },
    "telegram": {
        "keitaro": "utm_source=tgads&utm_campaign={campaign}&sub_id_1={channel}&sub_id_2={creative}",
        "binom": "utm_source=tgads&t1={campaign}&t2={channel}&t3={creative}",
        "utm": "utm_source=telegram&utm_medium=tgads&utm_campaign={campaign}&utm_content={creative}",
    },
}


def build_naming_and_utm(
    base_url: str,
    source: str,
    tracker: str,
    geo: str,
    offer: str,
    angle: str = "HOOK1",
    buyer: str = "MB",
    creative_id: str = "V1",
) -> dict:
    src = source.lower() if source.lower() in TRACKER_MACROS else "facebook"
    trk = tracker.lower() if tracker.lower() in ("keitaro", "binom", "utm") else "keitaro"
    date_s = datetime.now().strftime("%Y%m%d")
    g = re.sub(r"[^A-Za-z0-9]", "", geo.upper()) or "GEO"
    off = re.sub(r"[^A-Za-z0-9_-]", "", offer.replace(" ", "_"))[:18] or "OFFER"
    ang = re.sub(r"[^A-Za-z0-9_-]", "", angle.replace(" ", "_"))[:14] or "HOOK1"
    byr = re.sub(r"[^A-Za-z0-9]", "", buyer.upper())[:8] or "MB"
    cid = re.sub(r"[^A-Za-z0-9_-]", "", creative_id.upper())[:10] or "V1"

    campaign_name = f"{date_s}_{src[:2].upper()}_{g}_{off}_{byr}"
    adset_name = f"{g}_{off}_{ang}_BROAD"
    ad_name = f"{off}_{ang}_{cid}_{date_s[-4:]}"

    url_clean = base_url.strip() or "https://your-tracker-domain.com/click"
    if not url_clean.startswith(("http://", "https://")):
        url_clean = "https://" + url_clean
    macro_qs = TRACKER_MACROS[src][trk].replace("{campaign}", campaign_name).replace("{creative}", ad_name)
    sep = "&" if "?" in url_clean else "?"
    full_url = f"{url_clean}{sep}{macro_qs}"

    return {
        "campaign_name": campaign_name,
        "adset_name": adset_name,
        "ad_name": ad_name,
        "tracking_url": full_url,
        "macros": macro_qs,
    }


# ==============================================================================
# APEX MEDIA BUYER OS v7.0 — 7 НОВЫХ ДВИЖКОВ
# ==============================================================================

# 14. ИИ-ШПИОН УГЛОВ И ОФФЕРОВ (5 БОЕВЫХ МАРКЕТИНГОВЫХ УГЛОВ)
def generate_angle_matrix(offer: str, geo: str = "Россия / RU") -> dict:
    prompt = (
        f"Ты топ-медиабайер. Разложи продукт/оффер '{offer}' под ГЕО '{geo}' на 5 боевых маркетинговых углов: "
        f"1) Боль/Проблема, 2) FOMO/Срочность, 3) Социальное доказательство, 4) Личная история (UGC), 5) Шок-факт/Интрига.\n"
        f"Верни СТРОГО валидный JSON (без ```json):\n"
        f'{{"angles": [{{"type": "Боль", "hook": "хук на языке ГЕО", "visual_idea": "что показать в кадре", '
        f'"audience": "сегмент ЦА", "est_ctr": "2.8%"}}]}}'
    )
    ans = ask_pollinations(prompt, max_tokens=850, temperature=0.7)
    m = re.search(r"\{.*\}", ans, flags=re.DOTALL)
    try:
        parsed = json.loads(m.group(0) if m else ans)
        angles = parsed.get("angles") or []
        if not angles:
            raise ValueError
    except Exception:
        angles = [
            {"type": "Боль", "hook": f"Устал тратить лишнее? Решение через {offer}!", "visual_idea": "Крупный план проблемы → мгновенное решение", "audience": "Широкая 25-45", "est_ctr": "2.6%"},
            {"type": "FOMO", "hook": f"Только 48 часов на {offer} с бонусом -50%!", "visual_idea": "Таймер + яркий бейдж скидки", "audience": "Ретаргет / Горячая ЦА", "est_ctr": "3.1%"},
            {"type": "Соцдоказательство", "hook": f"Почему 14 000+ человек выбрали {offer} в этом месяце", "visual_idea": "Скрины живых отзывов + продукт в руках", "audience": "22-45", "est_ctr": "2.9%"},
            {"type": "UGC-история", "hook": f"Я не верил в {offer}, пока не проверил сам...", "visual_idea": "Селфи-видео 9:16 с естественным светом", "audience": "TikTok / Reels", "est_ctr": "3.4%"},
            {"type": "Интрига", "hook": f"Главная деталь {offer}, о которой молчат магазины", "visual_idea": "Сравнение до/после с фокусом на деталь", "audience": "Холодный трафик", "est_ctr": "2.7%"},
        ]
    return {"offer": offer, "geo": geo, "angles": angles[:5]}


# 15. PRODUCT BANNER STUDIO (КОНСТРУКТОР ПРОДУКТОВЫХ БАННЕРОВ ЗА 0.5 СЕК)
BANNER_STYLES = {
    "neon": {"bg1": (14, 16, 46), "bg2": (68, 22, 118), "accent": (99, 102, 241), "badge": (236, 72, 153), "cta1": (99, 102, 241), "cta2": (6, 182, 212)},
    "fire": {"bg1": (28, 10, 14), "bg2": (124, 24, 28), "accent": (249, 115, 22), "badge": (245, 158, 11), "cta1": (244, 63, 94), "cta2": (249, 115, 22)},
    "emerald": {"bg1": (6, 26, 28), "bg2": (12, 82, 68), "accent": (16, 185, 129), "badge": (250, 204, 21), "cta1": (16, 185, 129), "cta2": (6, 182, 212)},
    "luxury": {"bg1": (14, 14, 18), "bg2": (44, 36, 24), "accent": (217, 173, 74), "badge": (234, 179, 8), "cta1": (217, 173, 74), "cta2": (180, 120, 30)},
}


def build_product_banner(
    raw_img_bytes: bytes,
    headline: str,
    badge_text: str = "-50%",
    cta_text: str = "ЗАБРАТЬ СО СКИДКОЙ →",
    style: str = "neon",
    ratio: str = "1:1",
) -> tuple[bytes, str]:
    """Мгновенно собирает рекламный продуктовый баннер с фото товара, неоновым бейджем и кнопкой CTA."""
    w, h = (1080, 1920) if ratio == "9:16" else (1080, 1080)
    st = BANNER_STYLES.get(style, BANNER_STYLES["neon"])

    y_grid = np.linspace(0, 1, h)[:, None, None]
    a1 = np.array([[st["bg1"]]], dtype=np.float32)
    a2 = np.array([[st["bg2"]]], dtype=np.float32)
    bg_arr = (a1 * (1.0 - y_grid) + a2 * y_grid).astype(np.uint8)
    canvas = Image.fromarray(np.repeat(bg_arr, w, axis=1), "RGB").convert("RGBA")

    # Мягкое световое пятно (halo) позади продукта
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    ac = st["accent"]
    gd.ellipse([int(w * 0.12), int(h * 0.16), int(w * 0.88), int(h * 0.72)], fill=(ac[0], ac[1], ac[2], 95))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=90))
    canvas = Image.alpha_composite(canvas, glow)

    # Вставляем фото товара в скруглённую карточку
    with Image.open(io.BytesIO(raw_img_bytes)) as prod:
        p_rgb = prod.convert("RGB")
        box_w = int(w * 0.72)
        box_h = int(h * (0.44 if ratio == "9:16" else 0.50))
        pscale = min(box_w / p_rgb.width, box_h / p_rgb.height)
        nw, nh = max(1, int(p_rgb.width * pscale)), max(1, int(p_rgb.height * pscale))
        p_res = p_rgb.resize((nw, nh), Image.Resampling.LANCZOS).convert("RGBA")

        # Маска скруглённых углов
        mask = Image.new("L", (nw, nh), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, nw, nh], radius=38, fill=255)
        p_res.putalpha(mask)

        px = (w - nw) // 2
        py = int(h * (0.24 if ratio == "9:16" else 0.20))

        # Тонкая светящаяся рамка вокруг карточки товара
        draw = ImageDraw.Draw(canvas)
        draw.rounded_rectangle([px - 4, py - 4, px + nw + 4, py + nh + 4], radius=42, outline=(255, 255, 255, 110), width=4)
        canvas.alpha_composite(p_res, (px, py))

    draw = ImageDraw.Draw(canvas)

    # Верхний заголовок
    h_font = image_gen.load_font(62 if ratio == "9:16" else 56)
    h_lines = image_gen._wrap_text_to_width(draw, headline.strip().upper() or "ХИТ СЕЗОНА", h_font, int(w * 0.86))[:2]
    ty = int(h * (0.10 if ratio == "9:16" else 0.055))
    for ln in h_lines:
        bb = draw.textbbox((0, 0), ln, font=h_font)
        lw = bb[2] - bb[0]
        draw.text(((w - lw) // 2, ty), ln, font=h_font, fill=(255, 255, 255, 255), stroke_width=3, stroke_fill=(0, 0, 0, 180))
        ty += (bb[3] - bb[1]) + 14

    # Неоновый бейдж скидки (правый верх карточки товара)
    if badge_text.strip():
        b_font = image_gen.load_font(44)
        bt = badge_text.strip()[:12]
        bb = draw.textbbox((0, 0), bt, font=b_font)
        bw, bh = (bb[2] - bb[0]) + 46, (bb[3] - bb[1]) + 28
        bx = min(w - bw - 36, px + nw - bw // 2)
        by = max(ty + 10, py - bh // 3)
        bc = st["badge"]
        draw.rounded_rectangle([bx, by, bx + bw, by + bh], radius=24, fill=(bc[0], bc[1], bc[2], 245), outline=(255, 255, 255, 220), width=3)
        draw.text((bx + 23, by + 11), bt, font=b_font, fill=(255, 255, 255, 255))

    # Нижняя кнопка CTA
    cta_y = int(h * (0.79 if ratio == "9:16" else 0.81))
    cta_w = int(w * 0.78)
    cta_h = 112
    cta_x = (w - cta_w) // 2
    c1 = st["cta1"]
    draw.rounded_rectangle([cta_x, cta_y, cta_x + cta_w, cta_y + cta_h], radius=32, fill=(c1[0], c1[1], c1[2], 255), outline=(255, 255, 255, 190), width=3)
    c_font = image_gen.load_font(42)
    ct = cta_text.strip().upper()[:26] or "ПОДРОБНЕЕ →"
    cbb = draw.textbbox((0, 0), ct, font=c_font)
    cw, ch = cbb[2] - cbb[0], cbb[3] - cbb[1]
    draw.text((cta_x + (cta_w - cw) // 2, cta_y + (cta_h - ch) // 2 - 4), ct, font=c_font, fill=(255, 255, 255, 255))

    buf = io.BytesIO()
    canvas.convert("RGB").save(buf, "JPEG", quality=94)
    data = buf.getvalue()
    return data, hashlib.md5(data).hexdigest()[:10]


# 16. КАЛЬКУЛЯТОР A/B СТАТ-ЗНАЧИМОСТИ (Z-TEST)
def calc_ab_significance(clicks_a: int, leads_a: int, clicks_b: int, leads_b: int) -> dict:
    import math

    ca, la = max(1, int(clicks_a)), max(0, min(int(leads_a), int(clicks_a)))
    cb, lb = max(1, int(clicks_b)), max(0, min(int(leads_b), int(clicks_b)))
    pa, pb = la / ca, lb / cb
    p_pool = (la + lb) / (ca + cb)
    se = math.sqrt(max(1e-12, p_pool * (1.0 - p_pool) * (1.0 / ca + 1.0 / cb)))
    z = (pb - pa) / se if se > 0 else 0.0
    # Двусторонний p-value через math.erfc
    p_val = math.erfc(abs(z) / math.sqrt(2.0))
    conf = (1.0 - p_val) * 100.0
    lift = ((pb - pa) / pa * 100.0) if pa > 0 else (100.0 if pb > 0 else 0.0)
    leader = "B" if pb > pa else ("A" if pa > pb else "TIE")

    # Сколько кликов нужно на каждый вариант при текущем эффекте для 95% уверенности (power 80%)
    diff = abs(pb - pa)
    if diff > 0.001:
        need_per_var = int(math.ceil(((1.96 + 0.84) ** 2) * (pa * (1 - pa) + pb * (1 - pb)) / (diff ** 2)))
        more_needed = max(0, need_per_var - min(ca, cb))
    else:
        more_needed = 500

    if conf >= 95.0:
        verdict = f"🟢 ПОБЕДИТЕЛЬ ПОДТВЕРЖДЁН ({conf:.1f}%): лей трафик на Крео {leader}!"
        status = "confirmed"
    elif conf >= 80.0:
        verdict = f"🟡 Крео {leader} лидирует ({conf:.1f}%), но для 95% уверенности долей ещё ~{more_needed} кликов на вариант."
        status = "leaning"
    else:
        verdict = f"🔴 Рано делать выводы ({conf:.1f}%) — разница статистически случайна. Нужно ещё ~{more_needed} кликов."
        status = "inconclusive"

    return {
        "cr_a": round(pa * 100.0, 2),
        "cr_b": round(pb * 100.0, 2),
        "lift_pct": round(lift, 1),
        "z_score": round(z, 3),
        "p_value": round(p_val, 4),
        "confidence_pct": round(conf, 1),
        "leader": leader,
        "more_clicks_needed": more_needed,
        "status": status,
        "verdict": verdict,
    }


# 17. ПЛАН МАСШТАБИРОВАНИЯ БЮДЖЕТА НА 14 ДНЕЙ
def build_scaling_roadmap(
    start_budget: float = 50.0,
    target_budget: float = 1000.0,
    step_pct: float = 25.0,
    expected_roi: float = 35.0,
    days: int = 14,
) -> dict:
    cur = max(5.0, float(start_budget))
    tgt = max(cur, float(target_budget))
    step = max(5.0, min(100.0, float(step_pct)))
    roi = float(expected_roi)
    days = max(5, min(30, int(days)))

    schedule = []
    tot_spend = 0.0
    tot_profit = 0.0
    for d in range(1, days + 1):
        action = "Стабилизация (не трогаем ставку)"
        if d == 1:
            action = "Старт теста (CBO / 3 адсета)"
        elif d % 2 == 1 and cur < tgt:
            cur = min(tgt, round(cur * (1.0 + step / 100.0), 2))
            action = f"⬆️ Скейл +{step:.0f}% (или дубль лучшего адсета)"
        elif cur >= tgt:
            action = "🔥 Целевой объём достигнут — держим + обновляем крео"

        day_profit = round(cur * (roi / 100.0), 2)
        tot_spend += cur
        tot_profit += day_profit
        schedule.append({
            "day": d,
            "budget": round(cur, 2),
            "est_profit": day_profit,
            "action": action,
        })

    return {
        "schedule": schedule,
        "total_spend": round(tot_spend, 2),
        "total_profit": round(tot_profit, 2),
        "final_daily_budget": round(cur, 2),
        "stop_loss_rule": f"Если CPA растёт выше +20% от целевого или ROI падает ниже 10% за 24ч — откати бюджет на шаг назад и обнови 3 новых хука.",
    }


# 18. ВИДЕО-БРЕНДИРОВАНИЕ (ВЕРХНИЙ ХУК + НИЖНИЙ CTA-БАР + ВОТЕРМАРК)
def stamp_video_cta_bar(
    raw_mp4: bytes,
    top_text: str = "🔥 СМОТРИ ДО КОНЦА",
    bottom_text: str = "👇 СКИДКА -50% ПО ССЫЛКЕ",
    brand_tag: str = "",
) -> tuple[str, dict]:
    """Вшивает продающие верхнюю/нижнюю плашки и бренд-тег прямо в видео через быстрый NumPy-блендинг."""
    from moviepy.editor import VideoFileClip

    tag = uuid.uuid4().hex[:8]
    ip = temp_path(f"mb_bar_in_{tag}.mp4")
    op = temp_path(f"mb_bar_out_{tag}.mp4")
    clip = out_clip = None
    try:
        with open(ip, "wb") as f:
            f.write(raw_mp4)
        clip = VideoFileClip(ip)
        w, h = clip.w, clip.h

        # Рисуем 1 статичный RGBA-слой с плашками на весь кадр
        ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)

        if top_text.strip():
            th = max(56, int(h * 0.085))
            d.rectangle([0, 0, w, th], fill=(12, 16, 36, 215))
            d.rectangle([0, th - 4, w, th], fill=(99, 102, 241, 255))
            f1 = image_gen.load_font(max(20, int(w * 0.048)))
            tt = top_text.strip().upper()[:42]
            bb = d.textbbox((0, 0), tt, font=f1)
            d.text(((w - (bb[2] - bb[0])) // 2, (th - (bb[3] - bb[1])) // 2 - 2), tt, font=f1, fill=(255, 232, 85, 255))

        if bottom_text.strip():
            bh = max(62, int(h * 0.095))
            d.rectangle([0, h - bh, w, h], fill=(225, 29, 72, 230))
            f2 = image_gen.load_font(max(20, int(w * 0.048)))
            bt = bottom_text.strip().upper()[:42]
            bb = d.textbbox((0, 0), bt, font=f2)
            d.text(((w - (bb[2] - bb[0])) // 2, h - bh + (bh - (bb[3] - bb[1])) // 2 - 2), bt, font=f2, fill=(255, 255, 255, 255))

        if brand_tag.strip():
            f3 = image_gen.load_font(max(16, int(w * 0.032)))
            d.text((18, int(h * 0.12)), brand_tag.strip()[:28], font=f3, fill=(255, 255, 255, 130))

        ov_np = np.array(ov, dtype=np.float32)
        alpha = ov_np[:, :, 3:4] / 255.0
        fg_pre = ov_np[:, :, :3] * alpha
        inv_alpha = 1.0 - alpha

        def _blend(frame):
            return np.clip(frame.astype(np.float32) * inv_alpha + fg_pre, 0, 255).astype(np.uint8)

        out_clip = clip.fl_image(_blend)
        out_clip.write_videofile(op, codec="libx264", audio_codec="aac", bitrate="2400k", preset="ultrafast", threads=4, logger=None)
        md5 = image_gen.compute_file_md5(op)[:10]
        return op, {"md5": md5, "duration": round(float(clip.duration), 1), "size_mb": round(os.path.getsize(op) / (1024 * 1024), 2)}
    finally:
        for c in (out_clip, clip):
            if c and c is not clip:
                try: c.close()
                except Exception: pass
        if clip:
            try: clip.close()
            except Exception: pass
        safe_remove(ip)


# 19. BRAND DNA (ЭКСТРАКТОР 5 HEX-ЦВЕТОВ И CSS-ГРАДИЕНТОВ ИЗ КРЕО)
def extract_brand_dna(raw_img_bytes: bytes) -> dict:
    """Вытаскивает 5 доминирующих HEX-цветов и готовые CSS-градиенты для преленда под креатив."""
    with Image.open(io.BytesIO(raw_img_bytes)) as im:
        small = im.convert("RGB").resize((120, 120), Image.Resampling.BILINEAR)
        pixels = np.array(small, dtype=np.float32).reshape(-1, 3)

    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 15, 1.0)
    _, labels, centers = cv2.kmeans(pixels, 5, None, criteria, 3, cv2.KMEANS_PP_CENTERS)
    counts = np.bincount(labels.flatten(), minlength=5)
    order = np.argsort(-counts)
    total = float(np.sum(counts))

    palette = []
    for idx in order:
        r, g, b = [int(max(0, min(255, round(x)))) for x in centers[idx]]
        hx = f"#{r:02X}{g:02X}{b:02X}"
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        palette.append({
            "hex": hx,
            "pct": round(counts[idx] / total * 100.0, 1),
            "tone": "Светлый" if lum > 140 else "Тёмный",
        })

    c1, c2, c3 = palette[0]["hex"], palette[1]["hex"], palette[2]["hex"]
    css_bg = f"background: linear-gradient(135deg, {c1}, {c2});"
    css_btn = f"background: linear-gradient(90deg, {c2}, {c3});"
    return {
        "palette": palette,
        "css_bg": css_bg,
        "css_btn": css_btn,
        "tip": f"Используй {c1} для фона преленда и {c2}/{c3} для кнопки CTA — визуальный стык крео и преленда поднимает CR на +15–25%!",
    }


# 20. PRE-LAUNCH ЧЕК-ЛИСТ ЗАПУСКА КАМПАНИИ
PRELAUNCH_CHECKLISTS = {
    "facebook": [
        "Пиксель FB / CAPI установлен на преленд и проверен (событие Lead/Purchase стреляет)",
        "В трекере (Keitaro/Binom) прописаны макросы {{campaign.id}}, {{adset.id}}, {{ad.id}}, {{placement}}",
        "Все креативы проверены через Safe-Zone (текст не уходит под кнопки Reels/Stories)",
        "Сделана уникализация MD5 + почищены метаданные файлов",
        "Текст объявлений и преленд прогнаны через Policy Shield Pro (без триггеров бана)",
        "Выставлен правильный часовой пояс ГЕО и проверен прайм-тайм залива",
        "Бюджет на адсет ≥ 1.5–2× целевого CPA (чтобы алгоритм не задушился)",
        "Выключены мусорные плейсменты (Audience Network) на этапе первичного теста",
        "Проверена мобильная загрузка преленда (<2 сек, картинки сжаты в WebP)",
        "Настроен стоп-лосс правило (автостоп адсета при спенде 1.5× CPA без лидов)",
    ],
    "tiktok": [
        "TikTok Pixel / Events API прокинут и отстукивает тестовую конверсию",
        "Длительность видео 9–15 сек, формат строго 9:16 (1080×1920), громкий чистый звук",
        "Первые 3 секунды без пауз (прогнано через Авто-JumpCut) + яркий визуальный хук",
        "В макросах ссылки стоят __CAMPAIGN_NAME__, __AID__, __CID__",
        "Текст на видео не попадает в нижнюю зону описания и правую колонку лайков",
        "Отключены авто-комментарии или заготовлены 5+ живых комментов на языке ГЕО",
        "Проверена скорость преленда с 4G (в TikTok 99% трафика мобильный)",
        "Заготовлена Матрица 3×3 (минимум 3 разных хука, т.к. TikTok быстро выгорает)",
        "Бюджет группы не ниже минимального порога TikTok ($20–$50/день)",
        "Проверено соответствие валюты и языка на крео и преленде",
    ],
    "google": [
        "Конверсии Google Ads (gtag / GTM) настроены и проверены в Tag Assistant",
        "Собраны минус-слова и безопасные ключи без запрещённых брендов",
        "Домен чистый (проверен через Чекер домена PRO: SSL, DNS, редиректы)",
        "На лендинге есть Privacy Policy, Terms и контакты (White Page комплаенс)",
        "UTM-разметка с {campaignid}, {adgroupid}, {keyword}, {device} работает корректно",
        "Скорость мобильной страницы (Speed Score) ≥ 80/100",
        "Отключены лишние гео-настройки ('Присутствие', а не 'Интерес')",
        "Подготовлены минимум 5 заголовков и 4 описания для адаптивных объявлений",
        "Задан дневной лимит бюджета и потолок ставки CPC",
        "Проверена работа формы заказа / перехода на оффер со смартфона",
    ],
    "telegram": [
        "Канал/бот оформлен: аватар, описание, закреплённый пост с чётким оффером",
        "Текст объявления ≤ 160 символов, без капслока, спам-эмодзи и запрещённых обещаний",
        "Отдельная invite-ссылка или ?start=utm_... для точного трекинга каждого канала",
        "Каналы-доноры проверены на накрутку (живой ER и просмотры за 24ч)",
        "В воронке бота / канале первый экран сразу ведёт к целевому действию",
        "Стартовая ставка CPM выставлена аккуратно (с шагом повышения +0.1–0.2 TON/€)",
        "Настроена разбивка кампаний по тематикам каналов (1 тема = 1 кампания)",
        "Проверено, что ссылка открывается мгновенно без редирект-цепочек",
        "Подготовлены 3 разных текста-хука для A/B теста CTR",
        "Зафиксирован плановый CPL/подписчик и порог отключения объявления",
    ],
}


def get_prelaunch_checklist(source: str = "facebook") -> dict:
    key = source.strip().lower()
    if key not in PRELAUNCH_CHECKLISTS:
        key = "facebook"
    return {"source": key, "items": PRELAUNCH_CHECKLISTS[key]}


# ==============================================================================
# v8.0 «AUTOPILOT & SCALE» ENGINES
# ==============================================================================


# 21. ХУК-СПЛИТТЕР ВИДЕО 3×1 (1 ВИДЕО + 3 ХУКА -> ZIP ИЗ 3 УНИКАЛЬНЫХ MP4)
def build_hook_splitter_zip(
    raw_mp4: bytes,
    hooks: list[str] | None = None,
    hook_duration: float = 3.2,
) -> tuple[str, dict]:
    """Делает 3 сплит-тест видео из 1 исходника через быстрый Low-RAM FFmpeg overlay + уникальный MD5 каждого MP4 в 1 ZIP."""
    import gc, subprocess

    default_hooks = [
        "СТОП! НЕ ЛИСТАЙ — СМОТРИ ЭТО",
        "97% ЛЮДЕЙ ДОПУСКАЮТ ЭТУ ОШИБКУ",
        "КАК СЭКОНОМИТЬ В 2 РАЗА УЖЕ СЕГОДНЯ",
    ]
    clean_hooks = [_clean_pil_text(h) or h.strip() for h in (hooks or []) if h and h.strip()][:3]
    while len(clean_hooks) < 3:
        clean_hooks.append(default_hooks[len(clean_hooks)])

    palettes = [
        ((220, 38, 38, 240), (255, 255, 255, 255)),
        ((245, 194, 17, 244), (15, 23, 42, 255)),
        ((22, 22, 24, 242), (255, 255, 255, 255)),
    ]

    tag = uuid.uuid4().hex[:8]
    ip = temp_path(f"mb_hsplit_in_{tag}.mp4")
    zp = temp_path(f"mb_hook_splitter_3x1_{tag}.zip")
    temp_files = []
    manifest_rows = []
    ff = _ff_exe()

    try:
        with open(ip, "wb") as f:
            f.write(raw_mp4)
        orig_w, orig_h, dur, _ = _ff_probe(ip)
        scale = min(1.0, 720.0 / max(1, orig_w))
        w = max(2, int(round(orig_w * scale)) // 2 * 2)
        h = max(2, int(round(orig_h * scale)) // 2 * 2)
        h_dur = min(max(1.5, float(hook_duration)), dur)

        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as zf:
            for idx, hook_text in enumerate(clean_hooks, start=1):
                bg_rgba, txt_rgba = palettes[(idx - 1) % len(palettes)]
                ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                d = ImageDraw.Draw(ov)
                font_sz = max(20, int(w * 0.056))
                fnt = image_gen.load_font(font_sz)
                lines = image_gen._wrap_text_to_width(d, hook_text.upper(), fnt, int(w * 0.84))[:3]
                line_h = font_sz + 8
                box_h = len(lines) * line_h + 32
                box_w = int(w * 0.90)
                bx = (w - box_w) // 2
                by = int(h * 0.12)
                d.rounded_rectangle([bx, by, bx + box_w, by + box_h], radius=18, fill=bg_rgba, outline=(255, 255, 255, 220), width=2)
                ty = by + 16
                for ln in lines:
                    bb = d.textbbox((0, 0), ln, font=fnt)
                    lw = bb[2] - bb[0]
                    d.text(((w - lw) // 2, ty), ln, font=fnt, fill=txt_rgba)
                    ty += line_h

                ov_png = temp_path(f"mb_hsplit_ov{idx}_{tag}.png")
                vp = temp_path(f"mb_hsplit_v{idx}_{tag}.mp4")
                temp_files.extend([ov_png, vp])
                ov.save(ov_png, "PNG")

                eq_b = round(idx * 0.004, 4)
                fc = f"[0:v]scale={w}:{h},eq=brightness={eq_b}[base];[base][1:v]overlay=0:0:enable='between(t,0,{h_dur:.2f})',format=yuv420p[v]"
                cmd = [
                    ff, "-y", "-i", ip, "-i", ov_png,
                    "-filter_complex", fc,
                    "-map", "[v]", "-map", "0:a?",
                    "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "1800k",
                    "-c:a", "copy", "-threads", "1", "-movflags", "+faststart", vp,
                ]
                res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60)
                if res.returncode != 0 or not os.path.exists(vp) or os.path.getsize(vp) < 1024:
                    cmd_fb = [x if x != "copy" else "aac" for x in cmd]
                    subprocess.run(cmd_fb, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60, check=True)

                md5 = image_gen.compute_file_md5(vp)[:10]
                arcname = f"hook_{idx}_{md5}.mp4"
                zf.write(vp, arcname=arcname)
                manifest_rows.append({"file": arcname, "hook": hook_text, "md5": md5})

            manifest_txt = "MetaBreaker Studio — Hook Splitter 3x1\n" + "=" * 44 + "\n\n"
            for i, m in enumerate(manifest_rows, 1):
                manifest_txt += f"#{i} {m['file']} (MD5: {m['md5']})\n   Hook (0-{h_dur:.1f}s): {m['hook']}\n\n"
            zf.writestr("hooks_manifest.txt", manifest_txt.encode("utf-8"))

        return zp, {
            "count": len(manifest_rows),
            "duration": round(dur, 1),
            "hook_duration": round(h_dur, 1),
            "files": manifest_rows,
            "size_mb": round(os.path.getsize(zp) / (1024 * 1024), 2),
        }
    finally:
        safe_remove(ip)
        for p in temp_files:
            safe_remove(p)
        gc.collect()


# 22. ГЕНЕРАТОР TELEGRAM ADS (10 ОБЪЯВЛЕНИЙ СТРОГО <=160 СИМВОЛОВ + КАНАЛЫ)
def _trim_tg_ad(text: str, limit: int = 160) -> str:
    t = re.sub(r"\s+", " ", str(text or "")).strip().strip('"«»')
    if len(t) <= limit:
        return t
    cut = t[:limit].rsplit(" ", 1)[0].rstrip(",;:-—")
    if not cut:
        cut = t[: limit - 1]
    return cut


def generate_tg_ads_pack(topic_or_url: str, geo: str = "RU") -> dict:
    """Генерирует 10 объявлений для Telegram Ads (строго <=160 символов) и список тематик/каналов для таргета."""
    prompt = (
        f"Оффер / Канал / Бот: {topic_or_url}\n"
        f"ГЕО / Язык: {geo}\n\n"
        f"Сгенерируй строго в формате JSON (без пояснений и markdown-обёртки) объект:\n"
        f'{{\n'
        f'  "ads": [\n'
        f'    {{"angle": "Краткое название угла", "text": "Текст объявления строго до 155 символов, без капса, без спама, с чётким CTA"}}\n'
        f'  ],\n'
        f'  "channels": ["Тематика / тип каналов-доноров 1", "... ещё 7-9 штук"],\n'
        f'  "cpm_tip": "Короткий совет по ставке CPM и сплит-тесту"\n'
        f'}}\n'
        f"Сделай ровно 10 разных сильных объявлений под модерацию Telegram Ads (строго <= 155 символов каждое, на языке ГЕО {geo})."
    )
    raw = ask_pollinations(prompt, max_tokens=1600, system_prompt=AI_PERSONAS["copywriter"][1])
    data = {}
    try:
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            data = json.loads(m.group(0))
    except Exception:
        data = {}

    ads_out = []
    for item in (data.get("ads") or []):
        if isinstance(item, dict):
            txt = _trim_tg_ad(item.get("text", ""), 160)
            ang = str(item.get("angle") or "Оффер")[:40]
        else:
            txt = _trim_tg_ad(str(item), 160)
            ang = "Вариант"
        if txt:
            ads_out.append({"angle": ang, "text": txt, "chars": len(txt), "valid": len(txt) <= 160})

    if not ads_out:
        # Fallback парсинг построчно, если модель отдала не чистый JSON
        for line in raw.splitlines():
            clean = re.sub(r"^\s*[\d\.\)\-\*•]+\s*", "", line).strip()
            if len(clean) >= 24:
                t = _trim_tg_ad(clean, 160)
                ads_out.append({"angle": "TG Ads", "text": t, "chars": len(t), "valid": True})
            if len(ads_out) >= 10:
                break

    channels = [str(c).strip() for c in (data.get("channels") or []) if str(c).strip()][:10]
    if not channels:
        channels = [
            f"Тематические каналы по нише «{topic_or_url[:30]}»",
            "Авторские блоги и эксперты в смежной нише",
            "Подборки скидок, сервисов и лайфхаков",
            "Каналы конкурентов (прямой перехват аудитории)",
            "Новостные и бизнес-дайджесты по ГЕО",
        ]

    return {
        "topic": topic_or_url,
        "geo": geo,
        "ads": ads_out[:10],
        "channels": channels,
        "cpm_tip": str(data.get("cpm_tip") or "Запускай 3 объявления на 1 тематику с минимальной ставкой CPM и отключай всё с CTR ниже 0.6%."),
    }


def _clean_pil_text(text: str) -> str:
    """Убирает эмодзи и символы, которых нет в TTF-шрифтах (чтобы не было tofu-квадратиков)."""
    if not text:
        return ""
    out = []
    for ch in text:
        cp = ord(ch)
        if cp < 0x2000 or (0x2010 <= cp <= 0x2027) or cp in (0x20AC, 0x20BD, 0x20B4, 0x20B8, 0x2192, 0x2212, 0x00A0, 0x00B7, 0x2022):
            out.append(ch)
    return re.sub(r"\s{2,}", " ", "".join(out)).strip()


# 23. ВИРАЛЬНАЯ PNG-КАРТОЧКА «ПОДЕЛИТЬСЯ РЕЗУЛЬТАТОМ» (1080x1080)
def build_viral_flex_card(
    title: str = "PROFIT REPORT",
    metric_big: str = "+$1,420",
    subtitle: str = "ROI +118% • ГЕО DE • MetaBreaker OS",
    stats_lines: list[str] | None = None,
    theme: str = "neon",
) -> tuple[bytes, str]:
    """Рисует сочную 1080×1080 PNG-карточку результата с корректным alpha_composite и без битых эмодзи."""
    w, h = 1080, 1080
    themes = {
        "neon": ((10, 14, 34), (26, 18, 66), (99, 102, 241), (56, 189, 248)),
        "profit": ((6, 26, 20), (14, 52, 42), (16, 185, 129), (52, 211, 153)),
        "fire": ((34, 10, 16), (68, 16, 28), (244, 63, 94), (251, 146, 60)),
        "gold": ((26, 20, 8), (54, 40, 14), (245, 158, 11), (253, 224, 71)),
    }
    bg1, bg2, acc1, acc2 = themes.get((theme or "neon").lower(), themes["neon"])

    # Плавный градиент фона через NumPy
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    mix = np.clip(yy * 0.72 + xx * 0.28, 0.0, 1.0)[:, :, None]
    c1 = np.array(bg1, dtype=np.float32)[None, None, :]
    c2 = np.array(bg2, dtype=np.float32)[None, None, :]
    arr = np.clip(c1 * (1.0 - mix) + c2 * mix, 0, 255).astype(np.uint8)
    canvas = Image.fromarray(arr, mode="RGB").convert("RGBA")

    # Мягкие акцентные пятна на фоне
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([-120, -100, 560, 540], fill=(acc1[0], acc1[1], acc1[2], 125))
    gd.ellipse([540, 520, 1200, 1180], fill=(acc2[0], acc2[1], acc2[2], 115))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=110))
    canvas = Image.alpha_composite(canvas, glow)

    # Glass-карточка в центре + полупрозрачные плашки и разделитель НА ОТДЕЛЬНОМ RGBA-СЛОЕ (alpha_composite!)
    stats = [_clean_pil_text(s) for s in (stats_lines or []) if _clean_pil_text(s)][:4]
    if not stats:
        stats = ["Оптимизация в 1 клик", "Проверено MetaBreaker Auto-Guard", "Готово к масштабированию"]

    card = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    cd = ImageDraw.Draw(card)
    cd.rounded_rectangle([64, 64, w - 64, h - 64], radius=48, fill=(11, 16, 28, 214), outline=(255, 255, 255, 52), width=3)
    # Акцентная верхняя полоска + векторная точка перед брендом
    cd.rounded_rectangle([120, 112, 390, 124], radius=6, fill=(acc2[0], acc2[1], acc2[2], 255))
    cd.ellipse([120, 156, 138, 174], fill=(acc2[0], acc2[1], acc2[2], 255))

    # Полупрозрачные тёмные плашки метрик (с корректным смешиванием альфы!)
    py = 610
    for _ in stats:
        cd.rounded_rectangle(
            [120, py, w - 120, py + 72],
            radius=18,
            fill=(255, 255, 255, 18),
            outline=(acc2[0], acc2[1], acc2[2], 115),
            width=2,
        )
        # Векторный акцентный маркер вместо битых эмодзи
        cd.ellipse([146, py + 28, 162, py + 44], fill=(acc2[0], acc2[1], acc2[2], 255))
        py += 86

    # Разделительная линия футера
    cd.line([(120, h - 148), (w - 120, h - 148)], fill=(255, 255, 255, 44), width=2)
    canvas = Image.alpha_composite(canvas, card)

    # Текст поверх уже скомпозиченного фона (все цвета непрозрачные RGBA)
    draw = ImageDraw.Draw(canvas)
    f_badge = image_gen.load_font(32)
    f_title = image_gen.load_font(54)
    f_big = image_gen.load_font(148)
    f_sub = image_gen.load_font(38)
    f_stat = image_gen.load_font(33)
    f_foot = image_gen.load_font(30)

    draw.text((152, 146), "METABREAKER STUDIO", font=f_badge, fill=(acc2[0], acc2[1], acc2[2], 255))

    t_clean = (_clean_pil_text(title) or "PROFIT REPORT").upper()[:32]
    draw.text((120, 206), t_clean, font=f_title, fill=(248, 250, 252, 255))

    # Главная цифра
    m_clean = (_clean_pil_text(metric_big) or "+100%")[:16]
    if len(m_clean) > 9:
        f_big = image_gen.load_font(108)
    elif len(m_clean) > 6:
        f_big = image_gen.load_font(128)
    draw.text((120, 308), m_clean, font=f_big, fill=(255, 255, 255, 255), stroke_width=3, stroke_fill=(acc1[0], acc1[1], acc1[2], 255))

    # Подзаголовок
    sub_clean = _clean_pil_text(subtitle)
    sub_lines = image_gen._wrap_text_to_width(draw, sub_clean, f_sub, w - 240)[:2]
    sy = 496
    for ln in sub_lines:
        draw.text((120, sy), ln, font=f_sub, fill=(203, 213, 225, 255))
        sy += 48

    # Текст внутри плашек метрик
    py = 610
    for st in stats:
        draw.text((180, py + 17), st[:46], font=f_stat, fill=(248, 250, 252, 255))
        py += 86

    # Нижний футер
    draw.text((120, h - 126), "@MetaBreakerAI", font=f_foot, fill=(acc2[0], acc2[1], acc2[2], 255))
    date_lbl = datetime.now().strftime("%d.%m.%Y")
    dbb = draw.textbbox((0, 0), date_lbl, font=f_foot)
    draw.text((w - 120 - (dbb[2] - dbb[0]), h - 126), date_lbl, font=f_foot, fill=(148, 163, 184, 255))

    buf = io.BytesIO()
    canvas.convert("RGB").save(buf, "PNG", optimize=True)
    raw = buf.getvalue()
    return raw, hashlib.md5(raw).hexdigest()[:10]
