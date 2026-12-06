import asyncio
import concurrent.futures
import hashlib
import io
import ipaddress
import json
import os
import re
import socket
import ssl
import time
import urllib.parse
import uuid
import zipfile
from datetime import datetime, timezone

import numpy as np
import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from config import (
    AI_PERSONAS,
    ask_pollinations,
    generate_ai_image_bytes,
    logger,
    safe_remove,
    temp_path,
)
import image_gen


def _assert_public_url(url: str) -> str:
    u = url.strip()
    if not u:
        raise ValueError("URL пустой")
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    p = urllib.parse.urlparse(u)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("Некорректный URL")
    host = p.hostname.lower()
    if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith(".local"):
        raise ValueError("Локальные адреса запрещены")
    try:
        ip_str = socket.gethostbyname(host)
        ip_obj = ipaddress.ip_address(ip_str)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
            raise ValueError("Приватные IP запрещены")
    except ValueError:
        raise
    except Exception:
        pass
    return u


def _make_gradient_bg(w: int, h: int, c1: tuple[int, int, int], c2: tuple[int, int, int]) -> Image.Image:
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    mix = np.clip(yy * 0.7 + xx * 0.3, 0.0, 1.0)[:, :, None]
    a1 = np.array(c1, dtype=np.float32)[None, None, :]
    a2 = np.array(c2, dtype=np.float32)[None, None, :]
    arr = np.clip(a1 * (1.0 - mix) + a2 * mix, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, mode="RGB")


def _fit_cover(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    rgb = img.convert("RGB")
    scale = max(target_w / rgb.width, target_h / rgb.height)
    nw, nh = max(1, int(rgb.width * scale)), max(1, int(rgb.height * scale))
    res = rgb.resize((nw, nh), Image.Resampling.LANCZOS)
    left = (nw - target_w) // 2
    top = (nh - target_h) // 2
    return res.crop((left, top, left + target_w, top + target_h))


# ==============================================================================
# 1. ГЕНЕРАТОР НАТИВНЫХ UGC-КРЕО «АНТИ-БАННЕРНАЯ СЛЕПОТА» (4 ФОРМАТА)
# ==============================================================================

def build_native_ugc_creative(
    kind: str = "notes",
    title: str = "Мой чек-лист на 2026:",
    body: str = "Перестать сливать бюджет\nПодключить MetaBreaker OS\nВыйти на ROI +120% за неделю\nЗабрать бонус по ссылке ниже",
    img1_bytes: bytes | None = None,
    img2_bytes: bytes | None = None,
) -> tuple[bytes, str]:
    """
    4 ультра-нативных формата 2026 года:
      - notes: Реалистичная заметка iPhone Notes с чекбоксами
      - before_after: Коллаж «До / После» с ползунком-разделителем
      - poll: Сторис-опросник 9:16 со стикером ДА / НЕТ
      - ios18: Экран блокировки iOS 18 со стеклянным пуш-уведомлением
    """
    k = (kind or "notes").strip().lower()

    if k == "notes":
        w, h = 1080, 1350
        canvas = Image.new("RGB", (w, h), (252, 250, 245))
        d = ImageDraw.Draw(canvas)
        # Верхняя статус-панель iOS + кнопка "< Заметки"
        f_top = image_gen.load_font(34)
        f_date = image_gen.load_font(28)
        f_h1 = image_gen.load_font(56)
        f_item = image_gen.load_font(42)
        d.text((54, 48), "12:41", font=f_top, fill=(28, 28, 30))
        d.text((w - 190, 48), "5G  100%", font=f_top, fill=(28, 28, 30))
        d.text((48, 122), "< Заметки", font=image_gen.load_font(38), fill=(217, 152, 20))
        d.text((w - 190, 124), "Готово", font=image_gen.load_font(38), fill=(217, 152, 20))
        date_str = datetime.now().strftime("%d.%m.%Y в %H:%M")
        dbb = d.textbbox((0, 0), date_str, font=f_date)
        d.text(((w - (dbb[2] - dbb[0])) // 2, 198), date_str, font=f_date, fill=(142, 142, 147))

        # Заголовок заметки
        h_lines = image_gen._wrap_text_to_width(d, (title or "Важная заметка").strip(), f_h1, w - 120)[:2]
        y = 265
        for ln in h_lines:
            d.text((64, y), ln, font=f_h1, fill=(20, 20, 22))
            y += 72
        y += 28

        # Пункты-чекбоксы в стиле Apple Notes
        items = [ln.strip().lstrip("-•*✅ ") for ln in (body or "").splitlines() if ln.strip()][:8]
        if not items:
            items = ["Проверить связку сегодня", "Отключить убыточные адсеты", "Запустить свежие хуки"]
        for idx, item in enumerate(items):
            checked = idx < max(1, len(items) - 1)
            cx, cy = 84, y + 26
            if checked:
                d.ellipse([cx - 22, cy - 22, cx + 22, cy + 22], fill=(235, 168, 28))
                d.line([(cx - 10, cy + 1), (cx - 2, cy + 10), (cx + 12, cy - 9)], fill=(255, 255, 255), width=5)
            else:
                d.ellipse([cx - 22, cy - 22, cx + 22, cy + 22], outline=(185, 185, 190), width=4)
            wrapped = image_gen._wrap_text_to_width(d, item, f_item, w - 200)[:2]
            for wl in wrapped:
                d.text((132, y), wl, font=f_item, fill=(44, 44, 46))
                y += 56
            y += 24
            d.line([(132, y - 12), (w - 64, y - 12)], fill=(235, 232, 224), width=2)

        # Нижняя панель Apple Notes
        d.rectangle([0, h - 106, w, h], fill=(246, 243, 236))
        d.line([(0, h - 106), (w, h - 106)], fill=(228, 224, 214), width=2)
        d.text((64, h - 72), "👇 Подробнее по ссылке под постом", font=image_gen.load_font(32), fill=(217, 152, 20))

    elif k == "before_after":
        w, h = 1080, 1080
        if img1_bytes:
            im1 = _fit_cover(Image.open(io.BytesIO(img1_bytes)), w, h)
        else:
            im1 = _make_gradient_bg(w, h, (55, 58, 66), (32, 34, 40))

        if img2_bytes:
            im2 = _fit_cover(Image.open(io.BytesIO(img2_bytes)), w, h)
        elif img1_bytes:
            # 1 фото -> слева тусклое «ДО», справа сочное контрастное «ПОСЛЕ»!
            im_left_src = ImageEnhance.Color(im1).enhance(0.28)
            im_left_src = ImageEnhance.Brightness(im_left_src).enhance(0.82)
            im_right_src = ImageEnhance.Color(im1).enhance(1.38)
            im_right_src = ImageEnhance.Contrast(im_right_src).enhance(1.18)
            im1, im2 = im_left_src, im_right_src
        else:
            im2 = _make_gradient_bg(w, h, (16, 185, 129), (34, 211, 238))

        canvas = Image.new("RGB", (w, h))
        canvas.paste(im1.crop((0, 0, w // 2, h)), (0, 0))
        canvas.paste(im2.crop((w // 2, 0, w, h)), (w // 2, 0))
        canvas = canvas.convert("RGBA")
        d = ImageDraw.Draw(canvas)

        # Вертикальная белая линия + ползунок в центре
        d.rectangle([w // 2 - 4, 0, w // 2 + 4, h], fill=(255, 255, 255, 245))
        d.ellipse([w // 2 - 48, h // 2 - 48, w // 2 + 48, h // 2 + 48], fill=(255, 255, 255, 245), outline=(15, 23, 42, 200), width=5)
        d.text((w // 2 - 28, h // 2 - 22), "◀ ▶", font=image_gen.load_font(32), fill=(15, 23, 42, 255))

        # Бейджи ДО / ПОСЛЕ
        f_b = image_gen.load_font(42)
        d.rounded_rectangle([42, 42, 210, 114], radius=22, fill=(225, 29, 72, 235))
        d.text((84, 54), "ДО", font=f_b, fill=(255, 255, 255, 255))
        d.rounded_rectangle([w - 260, 42, w - 42, 114], radius=22, fill=(16, 185, 129, 235))
        d.text((w - 232, 54), "ПОСЛЕ", font=f_b, fill=(255, 255, 255, 255))

        # Нижняя плашка заголовка
        d.rounded_rectangle([48, h - 160, w - 48, h - 42], radius=28, fill=(10, 14, 28, 225), outline=(255, 255, 255, 110), width=3)
        f_t = image_gen.load_font(46)
        tt = (title or "РЕЗУЛЬТАТ ЗА 7 ДНЕЙ").strip().upper()[:30]
        bb = d.textbbox((0, 0), tt, font=f_t)
        d.text(((w - (bb[2] - bb[0])) // 2, h - 126), tt, font=f_t, fill=(255, 255, 255, 255))
        canvas = canvas.convert("RGB")

    elif k == "poll":
        w, h = 1080, 1920
        if img1_bytes:
            base = _fit_cover(Image.open(io.BytesIO(img1_bytes)), w, h)
        else:
            base = _make_gradient_bg(w, h, (24, 18, 66), (8, 52, 74))
        canvas = base.convert("RGBA")
        # Мягкое затемнение для читаемости стикера
        shade = Image.new("RGBA", (w, h), (5, 8, 20, 75))
        canvas = Image.alpha_composite(canvas, shade)
        d = ImageDraw.Draw(canvas)

        # Стикер-опрос Instagram / TikTok по центру
        bx1, by1, bx2, by2 = 110, 690, w - 110, 1190
        d.rounded_rectangle([bx1, by1, bx2, by2], radius=44, fill=(255, 255, 255, 245))
        # Тёмная шапка вопроса
        d.rounded_rectangle([bx1, by1, bx2, by1 + 190], radius=44, fill=(18, 22, 38, 255))
        d.rectangle([bx1, by1 + 130, bx2, by1 + 190], fill=(18, 22, 38, 255))

        f_q = image_gen.load_font(46)
        q_lines = image_gen._wrap_text_to_width(d, (title or "Уже пробовал этот способ?").strip(), f_q, (bx2 - bx1) - 70)[:2]
        qy = by1 + 38
        for ln in q_lines:
            bb = d.textbbox((0, 0), ln, font=f_q)
            d.text(((w - (bb[2] - bb[0])) // 2, qy), ln, font=f_q, fill=(255, 255, 255, 255))
            qy += 58

        opts = [x.strip() for x in (body or "").splitlines() if x.strip()][:2]
        opt1 = opts[0] if len(opts) > 0 else "🔥 ДА, ПРОБОВАЛ!"
        opt2 = opts[1] if len(opts) > 1 else "👀 ЕЩЁ НЕТ — ХОЧУ"

        f_o = image_gen.load_font(40)
        # Кнопка 1 (с зелёной полоской прогресса 84%)
        d.rounded_rectangle([bx1 + 40, by1 + 230, bx2 - 40, by1 + 336], radius=24, fill=(236, 253, 245, 255), outline=(16, 185, 129, 255), width=4)
        d.rounded_rectangle([bx1 + 40, by1 + 230, bx1 + 40 + int((bx2 - bx1 - 80) * 0.84), by1 + 336], radius=24, fill=(16, 185, 129, 65))
        d.text((bx1 + 74, by1 + 260), opt1[:24], font=f_o, fill=(6, 78, 59, 255))
        d.text((bx2 - 140, by1 + 260), "84%", font=f_o, fill=(5, 150, 105, 255))

        # Кнопка 2 (16%)
        d.rounded_rectangle([bx1 + 40, by1 + 362, bx2 - 40, by1 + 468], radius=24, fill=(241, 245, 249, 255), outline=(203, 213, 225, 255), width=3)
        d.text((bx1 + 74, by1 + 392), opt2[:24], font=f_o, fill=(51, 65, 85, 255))
        d.text((bx2 - 140, by1 + 392), "16%", font=f_o, fill=(100, 116, 139, 255))

        canvas = canvas.convert("RGB")

    else:
        # ios18 Lockscreen Push
        w, h = 1080, 1920
        if img1_bytes:
            bg = _fit_cover(Image.open(io.BytesIO(img1_bytes)), w, h).filter(ImageFilter.GaussianBlur(radius=18))
        else:
            bg = _make_gradient_bg(w, h, (16, 24, 62), (76, 29, 149))
        canvas = bg.convert("RGBA")
        d = ImageDraw.Draw(canvas)

        # Дата и крупные часы iOS 18
        f_dt = image_gen.load_font(44)
        f_clk = image_gen.load_font(196)
        dt_s = datetime.now().strftime("%A, %d %B")
        dbb = d.textbbox((0, 0), dt_s, font=f_dt)
        d.text(((w - (dbb[2] - dbb[0])) // 2, 220), dt_s, font=f_dt, fill=(255, 255, 255, 225))
        clk = datetime.now().strftime("%H:%M")
        cbb = d.textbbox((0, 0), clk, font=f_clk)
        d.text(((w - (cbb[2] - cbb[0])) // 2, 275), clk, font=f_clk, fill=(255, 255, 255, 245))

        # Стеклянная карточка уведомления iOS 18
        px1, py1, px2, py2 = 58, 760, w - 58, 1040
        d.rounded_rectangle([px1, py1, px2, py2], radius=46, fill=(22, 26, 42, 210), outline=(255, 255, 255, 80), width=3)
        # Иконка приложения слева
        d.rounded_rectangle([px1 + 34, py1 + 52, px1 + 148, py1 + 166], radius=30, fill=(16, 185, 129, 255))
        d.text((px1 + 64, py1 + 78), "⚡", font=image_gen.load_font(56), fill=(255, 255, 255, 255))

        app_name = (title or "Уведомление").strip()[:28]
        d.text((px1 + 178, py1 + 46), app_name, font=image_gen.load_font(38), fill=(255, 255, 255, 255))
        d.text((px2 - 190, py1 + 50), "сейчас", font=image_gen.load_font(30), fill=(180, 190, 210, 220))

        msg_lines = image_gen._wrap_text_to_width(d, (body or "Вам доступен закрытый бонус -50%!").replace("\n", " "), image_gen.load_font(34), (px2 - px1) - 220)[:3]
        my = py1 + 106
        for ln in msg_lines:
            d.text((px1 + 178, my), ln, font=image_gen.load_font(34), fill=(226, 232, 240, 245))
            my += 44

        canvas = canvas.convert("RGB")

    buf = io.BytesIO()
    canvas.save(buf, "JPEG", quality=94)
    raw = buf.getvalue()
    return raw, hashlib.md5(raw).hexdigest()[:10]


# ==============================================================================
# 2. МУЛЬТИ-ГЕО ОЗВУЧКА + SRT СУБТИТРЫ (1 СКРИПТ -> ДО 5 СТРАН В 1 ZIP)
# ==============================================================================

GEO_VOICE_MAP = {
    "RU": ("Русский (Россия)", "ru-RU-SvetlanaNeural", "ru-RU-DmitryNeural"),
    "EN": ("English (USA)", "en-US-JennyNeural", "en-US-GuyNeural"),
    "DE": ("Deutsch (Deutschland)", "de-DE-KatjaNeural", "de-DE-ConradNeural"),
    "ES": ("Español (España/LATAM)", "es-ES-ElviraNeural", "es-ES-AlvaroNeural"),
    "PL": ("Polski (Polska)", "pl-PL-ZofiaNeural", "pl-PL-MarekNeural"),
    "FR": ("Français (France)", "fr-FR-DeniseNeural", "fr-FR-HenriNeural"),
    "IT": ("Italiano (Italia)", "it-IT-ElsaNeural", "it-IT-DiegoNeural"),
    "PT": ("Português (Brasil)", "pt-BR-FranciscaNeural", "pt-BR-AntonioNeural"),
    "TR": ("Türkçe (Türkiye)", "tr-TR-EmelNeural", "tr-TR-AhmetNeural"),
}


def _synth_edge_tts_sync(text: str, voice: str, out_mp3: str) -> None:
    import edge_tts

    async def _run():
        comm = edge_tts.Communicate(text, voice)
        await comm.save(out_mp3)

    loop = asyncio.new_event_loop()
    try:
        asyncio.set_event_loop(loop)
        loop.run_until_complete(_run())
    finally:
        try:
            loop.close()
        except Exception:
            pass


def _build_simple_srt(text: str, total_sec: float = 12.0) -> str:
    words = text.split()
    chunks = [" ".join(words[i:i + 5]) for i in range(0, len(words), 5)] or [text]
    dur = max(1.2, total_sec / len(chunks))

    def _fmt(sec: float) -> str:
        ms = int(round((sec - int(sec)) * 1000))
        s = int(sec)
        h, r = divmod(s, 3600)
        m, s = divmod(r, 60)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    lines = []
    t = 0.0
    for idx, ch in enumerate(chunks, 1):
        lines.append(f"{idx}\n{_fmt(t)} --> {_fmt(t + dur)}\n{ch}\n")
        t += dur
    return "\n".join(lines)


def build_multigeo_voiceover_zip(script_text: str, geos: list[str], gender: str = "female") -> tuple[str, dict]:
    """Переводит рекламный скрипт на до 5 ГЕО, озвучивает Edge-TTS в MP3 + делает SRT субтитры в 1 ZIP!"""
    clean_geos = []
    for g in (geos or ["DE", "ES", "PL"]):
        code = g.strip().upper()[:2]
        if code in GEO_VOICE_MAP and code not in clean_geos:
            clean_geos.append(code)
    if not clean_geos:
        clean_geos = ["EN", "DE", "ES"]
    clean_geos = clean_geos[:5]

    tag = uuid.uuid4().hex[:8]
    zp = temp_path(f"mb_multigeo_voice_{tag}.zip")
    tmp_files = []
    items = []

    def _process_one(geo_code: str) -> dict:
        lang_name, v_fem, v_male = GEO_VOICE_MAP[geo_code]
        voice = v_male if gender == "male" else v_fem
        if geo_code == "RU" and re.search(r"[А-Яа-яЁё]", script_text):
            tr = script_text.strip()
        else:
            tr = ask_pollinations(
                f"Переведи и нативно адаптируй этот рекламный скрипт для видео-креатива на язык {lang_name}. "
                f"Выведи ТОЛЬКО чистый текст озвучки (без кавычек и пояснений):\n\n{script_text}",
                max_tokens=450,
                temperature=0.65,
            )
            if not tr or tr.startswith("ERROR"):
                tr = script_text.strip()
            tr = tr.strip().strip('"«»')

        mp3_path = temp_path(f"mv_{geo_code}_{tag}.mp3")
        _synth_edge_tts_sync(tr, voice, mp3_path)
        est_sec = max(3.5, len(tr.split()) / 2.3)
        srt_text = _build_simple_srt(tr, est_sec)
        return {"geo": geo_code, "lang": lang_name, "voice": voice, "text": tr, "mp3": mp3_path, "srt": srt_text}

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(5, len(clean_geos))) as ex:
            results = list(ex.map(_process_one, clean_geos))

        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as zf:
            summary_txt = "MetaBreaker AI v9.0 — Multi-GEO Voiceover + SRT Pack\n" + "=" * 52 + "\n\n"
            for r in results:
                tmp_files.append(r["mp3"])
                zf.write(r["mp3"], arcname=f"{r['geo']}_voiceover.mp3")
                zf.writestr(f"{r['geo']}_subtitles.srt", r["srt"].encode("utf-8"))
                summary_txt += f"[{r['geo']} • {r['lang']} • {r['voice']}]\n{r['text']}\n\n"
                items.append({"geo": r["geo"], "lang": r["lang"], "voice": r["voice"], "text": r["text"][:140]})
            zf.writestr("scripts_all_geos.txt", summary_txt.encode("utf-8"))

        return zp, {"count": len(items), "items": items, "size_kb": round(os.path.getsize(zp) / 1024, 1)}
    finally:
        for f in tmp_files:
            safe_remove(f)


# ==============================================================================
# 3. WHITE PAGE 2.0 (ПОЛНОЦЕННЫЙ 4-СТРАНИЧНЫЙ САЙТ В ZIP ПОД МОДЕРАЦИЮ FB/GOOGLE)
# ==============================================================================

def build_whitepage_v2_zip(niche: str, geo: str = "US", brand_name: str = "") -> tuple[str, dict]:
    """Генерирует 4-страничный White Page (index, blog, privacy, contact) + Cookie Banner + статьи на языке ГЕО в ZIP."""
    brand = (brand_name or f"{niche.strip().title()[:18]} Studio").strip()
    prompt = (
        f"Niche: {niche}\nBrand: {brand}\nTarget GEO/Language: {geo}\n\n"
        f"Create clean, 100% policy-compliant informational website copy in the local language of {geo} (no medical claims, no finance promises). "
        f"Output STRICT JSON (no markdown):\n"
        f'{{"lang_code":"en","hero_title":"...","hero_sub":"...","about":"2-3 clean sentences",'
        f'"articles":[{{"title":"...","body":"3-4 helpful sentences"}},{{"title":"...","body":"3-4 helpful sentences"}},{{"title":"...","body":"3-4 helpful sentences"}}],'
        f'"nav_home":"Home","nav_blog":"Articles","nav_privacy":"Privacy","nav_contact":"Contact","cookie_txt":"We use cookies to improve your experience.","cookie_btn":"Accept"}}'
    )
    raw = ask_pollinations(prompt, max_tokens=1200, temperature=0.7)
    data = {}
    try:
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            data = json.loads(m.group(0))
    except Exception:
        data = {}

    lang = str(data.get("lang_code") or "en")[:5]
    h1 = str(data.get("hero_title") or f"Modern Guide to {niche.title()}")
    hsub = str(data.get("hero_sub") or "Independent editorial articles, tips and practical guides.")
    about = str(data.get("about") or f"{brand} publishes independent guides and daily tips about {niche}.")
    articles = data.get("articles") or [
        {"title": f"Getting Started with {niche.title()}", "body": "Understanding the basics helps you make smarter everyday choices without unnecessary stress."},
        {"title": "5 Practical Habits That Save Time", "body": "Small daily routines compound over weeks and keep your workflow clear and organized."},
        {"title": "Checklist Before You Begin", "body": "Prepare your essentials, compare options calmly, and track progress step by step."},
    ]
    n_home = str(data.get("nav_home") or "Home")
    n_blog = str(data.get("nav_blog") or "Blog")
    n_priv = str(data.get("nav_privacy") or "Privacy")
    n_cont = str(data.get("nav_contact") or "Contact")
    ck_txt = str(data.get("cookie_txt") or "This website uses cookies to ensure you get the best experience.")
    ck_btn = str(data.get("cookie_btn") or "Accept")

    css = (
        "body{margin:0;font-family:system-ui,-apple-system,Segoe UI,sans-serif;background:#f8fafc;color:#0f172a;line-height:1.65}"
        "header{background:#fff;border-bottom:1px solid #e2e8f0;padding:16px 24px;display:flex;justify-content:space-between;align-items:center;position:sticky;top:0}"
        "header a{color:#334155;text-decoration:none;margin-left:18px;font-weight:600;font-size:14px}"
        "header a:hover{color:#2563eb}.brand{font-weight:800;font-size:18px;color:#0f172a;margin:0}"
        ".wrap{max-width:920px;margin:0 auto;padding:36px 20px}.hero{background:linear-gradient(135deg,#1e3a8a,#2563eb);color:#fff;padding:54px 32px;border-radius:18px;margin-bottom:28px}"
        ".hero h1{margin:0 0 12px;font-size:34px;line-height:1.2}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:18px}"
        ".card{background:#fff;border:1px solid #e2e8f0;border-radius:14px;padding:22px;box-shadow:0 4px 16px rgba(15,23,42,.04)}"
        ".card h3{margin:0 0 8px;color:#0f172a}footer{text-align:center;color:#64748b;font-size:13px;padding:32px 20px;border-top:1px solid #e2e8f0;margin-top:40px}"
        ".ck{position:fixed;bottom:16px;left:16px;right:16px;max-width:680px;margin:0 auto;background:#0f172a;color:#fff;padding:14px 18px;border-radius:12px;display:flex;justify-content:space-between;align-items:center;gap:12px;font-size:13px}"
        ".ck button{background:#3b82f6;color:#fff;border:none;padding:8px 16px;border-radius:8px;font-weight:700;cursor:pointer}"
        "input,textarea{width:100%;padding:10px 12px;border:1px solid #cbd5e1;border-radius:8px;margin-bottom:12px;box-sizing:border-box}"
        ".btn{background:#2563eb;color:#fff;border:none;padding:11px 22px;border-radius:10px;font-weight:700;cursor:pointer}"
    )

    def _shell(page_title: str, inner_html: str) -> str:
        return (
            f'<!DOCTYPE html><html lang="{lang}"><head><meta charset="UTF-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{page_title} — {brand}</title><link rel="stylesheet" href="style.css"></head><body>'
            f'<header><a class="brand" href="index.html">{brand}</a>'
            f'<nav><a href="index.html">{n_home}</a><a href="blog.html">{n_blog}</a>'
            f'<a href="privacy.html">{n_priv}</a><a href="contact.html">{n_cont}</a></nav></header>'
            f'<main class="wrap">{inner_html}</main>'
            f'<footer>© {datetime.now().year} {brand}. All rights reserved. • <a href="privacy.html">{n_priv}</a> • <a href="contact.html">{n_cont}</a></footer>'
            f'<div id="ck" class="ck"><span>{ck_txt}</span><button onclick="document.getElementById(\'ck\').remove()">{ck_btn}</button></div>'
            f'</body></html>'
        )

    art_cards = "".join(f'<article class="card"><h3>{a.get("title","Guide")}</h3><p>{a.get("body","")}</p></article>' for a in articles[:3])
    idx_html = _shell(n_home, f'<section class="hero"><h1>{h1}</h1><p>{hsub}</p></section><section class="card" style="margin-bottom:22px"><h2>About {brand}</h2><p>{about}</p></section><div class="grid">{art_cards}</div>')
    blog_html = _shell(n_blog, f'<h1>{n_blog}</h1><div class="grid">{art_cards}</div>')
    priv_html = _shell(
        n_priv,
        f'<div class="card"><h1>{n_priv} Policy</h1>'
        f'<p>{brand} respects visitor privacy. We collect only basic technical logs and voluntary messages submitted via our contact form.</p>'
        f'<p>Cookies are used strictly for site navigation preferences. You may disable cookies in your browser settings at any time.</p>'
        f'<p>Contact email: support@{re.sub(r"[^a-z0-9]", "", brand.lower()) or "editorial"}.com</p></div>',
    )
    cont_html = _shell(
        n_cont,
        f'<div class="card"><h1>{n_cont}</h1><p>{about}</p>'
        f'<form onsubmit="event.preventDefault();alert(\'Thank you! Message received.\');">'
        f'<input placeholder="Your Name" required><input type="email" placeholder="Email" required>'
        f'<textarea rows="4" placeholder="Message..." required></textarea>'
        f'<button class="btn" type="submit">Send</button></form></div>',
    )

    tag = uuid.uuid4().hex[:8]
    zp = temp_path(f"mb_whitepage_v2_{tag}.zip")
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("style.css", css.encode("utf-8"))
        zf.writestr("index.html", idx_html.encode("utf-8"))
        zf.writestr("blog.html", blog_html.encode("utf-8"))
        zf.writestr("privacy.html", priv_html.encode("utf-8"))
        zf.writestr("contact.html", cont_html.encode("utf-8"))

    return zp, {"brand": brand, "geo": geo, "pages": ["index.html", "blog.html", "privacy.html", "contact.html", "style.css"], "hero": h1}


# ==============================================================================
# 4. SPY-НАВИГАТОР (META AD LIBRARY + TIKTOK + GOOGLE + КОНТР-СТРАТЕГИЯ ИИ)
# ==============================================================================

def build_spy_navigator(offer: str, geo: str = "DE") -> dict:
    q = urllib.parse.quote(offer.strip())
    cc = (geo.strip().upper()[:2] or "ALL")
    links = [
        {
            "name": "📘 Meta Ad Library (FB / IG)",
            "url": f"https://www.facebook.com/ads/library/?active_status=active&ad_type=all&country={cc}&q={q}&search_type=keyword_unordered",
        },
        {
            "name": "🎵 TikTok Creative Center (Top Ads)",
            "url": f"https://ads.tiktok.com/business/creativecenter/inspiration/topads/pc/en?keyword={q}",
        },
        {
            "name": "🔍 Google Ads Transparency Center",
            "url": f"https://adstransparency.google.com/?region={cc}&search={q}",
        },
        {
            "name": "▶️ YouTube Shorts Конкуренты",
            "url": f"https://www.youtube.com/results?search_query={q}+review+shorts",
        },
    ]

    prompt = (
        f"Оффер / ниша: {offer}\nГЕО: {geo}\n\n"
        f"Ты топ-арбитражник. Разбери, КАК сейчас эту нишу заливают конкуренты, где их главные слабости, "
        f"и дай 3 мощных КОНТР-ХУКА + формат креатива, чтобы перебить их CTR в аукционе. "
        f"Структурировано, коротко, жёстко, по делу."
    )
    strategy = ask_pollinations(prompt, max_tokens=900, system_prompt=AI_PERSONAS["arbitrage"][1])
    return {"offer": offer, "geo": cc, "links": links, "strategy": strategy}


# ==============================================================================
# 5. ГЕНЕРАТОР FAN PAGE (FP) ПАКА ПОД ЗАПУСК FB (ZIP: АВА + ОБЛОЖКА + 5 ПОСТОВ)
# ==============================================================================

def build_fanpage_pack_zip(niche: str, geo: str = "RU") -> tuple[str, dict]:
    prompt = (
        f"Ниша/оффер: {niche}\nГЕО/Язык: {geo}\n\n"
        f"Создай готовый комплект для оформления и прогрева новой Facebook Fan Page на языке ГЕО {geo}. "
        f"Выведи строго JSON (без markdown):\n"
        f'{{"fp_name":"Нативное название страницы","category":"Категория","bio":"Короткое описание до 150 символов",'
        f'"avatar_prompt_en":"clean minimal brand logo icon for {niche}, studio quality, no text",'
        f'"cover_prompt_en":"wide modern aesthetic lifestyle banner for {niche}, bright clean photography, no text",'
        f'"posts":["Пост 1 для прогрева (2-3 предложения)","Пост 2","Пост 3","Пост 4","Пост 5"]}}'
    )
    raw = ask_pollinations(prompt, max_tokens=1100, temperature=0.8)
    data = {}
    try:
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            data = json.loads(m.group(0))
    except Exception:
        data = {}

    fp_name = str(data.get("fp_name") or f"{niche.strip().title()} Daily")
    cat = str(data.get("category") or "Health/Beauty & Lifestyle")
    bio = str(data.get("bio") or f"Полезные обзоры, советы и тренды по теме «{niche}».")
    posts = [str(p).strip() for p in (data.get("posts") or []) if str(p).strip()][:5]
    if not posts:
        posts = [f"Добро пожаловать на страницу {fp_name}! Делимся свежими идеями каждый день.", f"Топ-3 лайфхака по теме {niche}, о которых редко говорят."]

    ava_prompt = str(data.get("avatar_prompt_en") or f"minimal aesthetic modern icon representing {niche}, clean studio lighting, no text")
    cov_prompt = str(data.get("cover_prompt_en") or f"wide clean aesthetic lifestyle banner representing {niche}, soft daylight, no text")

    # Генерируем аватар и обложку параллельно через бесплатный FLUX (с надёжным градиентным фоллбэком)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        f_ava = ex.submit(generate_ai_image_bytes, ava_prompt, 512, 512)
        f_cov = ex.submit(generate_ai_image_bytes, cov_prompt, 1024, 576)
        ava_raw = f_ava.result()
        cov_raw = f_cov.result()

    if ava_raw:
        ava_im = _fit_cover(Image.open(io.BytesIO(ava_raw)), 512, 512)
    else:
        ava_im = _make_gradient_bg(512, 512, (79, 70, 229), (6, 182, 212))
        d = ImageDraw.Draw(ava_im)
        d.text((196, 170), fp_name[:2].upper(), font=image_gen.load_font(120), fill=(255, 255, 255))

    if cov_raw:
        cov_im = _fit_cover(Image.open(io.BytesIO(cov_raw)), 1200, 628)
    else:
        cov_im = _make_gradient_bg(1200, 628, (15, 23, 42), (79, 70, 229))
        d = ImageDraw.Draw(cov_im)
        d.text((80, 260), fp_name[:28], font=image_gen.load_font(74), fill=(255, 255, 255))

    ava_buf, cov_buf = io.BytesIO(), io.BytesIO()
    ava_im.save(ava_buf, "JPEG", quality=93)
    cov_im.save(cov_buf, "JPEG", quality=93)

    txt = (
        f"MetaBreaker AI v9.0 — Facebook Fan Page Pack\n"
        f"{'=' * 48}\n"
        f"Название ФП: {fp_name}\n"
        f"Категория:   {cat}\n"
        f"Описание:    {bio}\n\n"
        f"5 ПОСТОВ ДЛЯ ПРОГРЕВА ФП:\n"
        + "\n\n".join(f"--- Пост #{i} ---\n{p}" for i, p in enumerate(posts, 1))
    )

    tag = uuid.uuid4().hex[:8]
    zp = temp_path(f"mb_fp_pack_{tag}.zip")
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("avatar_512x512.jpg", ava_buf.getvalue())
        zf.writestr("cover_1200x628.jpg", cov_buf.getvalue())
        zf.writestr("fanpage_posts_and_bio.txt", txt.encode("utf-8"))

    return zp, {"fp_name": fp_name, "category": cat, "bio": bio, "posts": posts, "used_flux": bool(ava_raw or cov_raw)}


# ==============================================================================
# 6. МОНИТОР ДОМЕНОВ И ЛЕНДИНГОВ 24/7 (HTTP + TTFB + SSL СРОК ДЕЙСТВИЯ)
# ==============================================================================

def check_single_domain_health(url: str) -> dict:
    clean_url = _assert_public_url(url)
    host = urllib.parse.urlparse(clean_url).hostname or ""
    t0 = time.time()
    code = 0
    ok = False
    err = ""
    redirects = 0
    final_url = clean_url
    try:
        r = requests.get(clean_url, timeout=8, allow_redirects=True, headers={"User-Agent": "MetaBreaker-DomainGuard/9.0"})
        code = r.status_code
        redirects = len(r.history)
        final_url = r.url
        ok = 200 <= code < 400
        if not ok:
            err = f"HTTP {code}"
    except requests.exceptions.SSLError:
        err = "Ошибка SSL-сертификата"
    except requests.exceptions.Timeout:
        err = "Таймаут (>8с)"
    except Exception as e:
        err = str(e)[:80]
    ttfb_ms = int((time.time() - t0) * 1000)

    # Проверяем точный срок окончания SSL-сертификата
    ssl_days = -1
    if host:
        try:
            ctx = ssl.create_default_context()
            with socket.create_connection((host, 443), timeout=5) as sock:
                with ctx.wrap_socket(sock, server_hostname=host) as ssock:
                    cert = ssock.getpeercert()
                    na = cert.get("notAfter")
                    if na:
                        exp = datetime.strptime(na, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                        ssl_days = (exp - datetime.now(timezone.utc)).days
        except Exception:
            ssl_days = -1

    status = "ok"
    if not ok:
        status = "down"
    elif 0 <= ssl_days <= 7:
        status = "ssl_expiring"

    return {
        "url": clean_url,
        "ok": ok,
        "status": status,
        "code": code,
        "ttfb_ms": ttfb_ms,
        "redirects": redirects,
        "final_url": final_url,
        "ssl_days": ssl_days,
        "error": err,
    }


# ==============================================================================
# 7. ТЕПЛОВАЯ МАТРИЦА БЕЗУБЫТОЧНОСТИ (АПРУВ% × CPC$)
# ==============================================================================

def calc_breakeven_matrix(
    payout: float = 35.0,
    cr_pct: float = 3.0,
    cpc_center: float = 0.25,
    approve_center: float = 50.0,
) -> dict:
    pay = max(1.0, float(payout))
    cr = max(0.1, min(50.0, float(cr_pct))) / 100.0
    cpc_c = max(0.02, float(cpc_center))
    app_c = max(10.0, min(95.0, float(approve_center)))

    cpc_cols = [round(max(0.02, cpc_c * m), 3) for m in (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)]
    app_rows = sorted({int(max(10, min(95, round(app_c + d)))) for d in (-25, -15, -5, 0, 10, 20)})

    grid = []
    for app in app_rows:
        cells = []
        for cpc in cpc_cols:
            # На 1000 кликов: spend = 1000 * cpc, revenue = 1000 * cr * (app/100) * pay
            epc = cr * (app / 100.0) * pay
            roi = ((epc - cpc) / cpc) * 100.0 if cpc > 0 else 0.0
            zone = "green" if roi >= 20 else ("yellow" if roi >= 0 else "red")
            cells.append({"cpc": cpc, "roi": round(roi, 1), "epc": round(epc, 3), "zone": zone})
        grid.append({"approve_pct": app, "cells": cells})

    max_cpc_be = round(cr * (app_c / 100.0) * pay, 3)
    min_app_be = round((cpc_c / (cr * pay)) * 100.0, 1) if (cr * pay) > 0 else 100.0

    return {
        "payout": pay,
        "cr_pct": round(cr * 100.0, 2),
        "cpc_cols": cpc_cols,
        "grid": grid,
        "max_cpc_breakeven": max_cpc_be,
        "min_approve_breakeven": min_app_be,
        "verdict": (
            f"🟢 При CR {cr*100:.1f}% и выплате ${pay:.0f}: максимальный безубыточный CPC = ${max_cpc_be:.3f} (при апруве {app_c:.0f}%), "
            f"минимальный апрув для выхода в 0 при CPC ${cpc_c:.2f} = {min_app_be:.1f}%."
        ),
    }


# ==============================================================================
# 8. БОНУС #1: ГЕНЕРАТОР ВИРАЛЬНЫХ КВИЗ-ВОРОНОК (5 ВОПРОСОВ + ГОТОВЫЙ HTML)
# ==============================================================================

def generate_quiz_funnel(offer: str, geo: str = "RU") -> dict:
    prompt = (
        f"Оффер: {offer}\nГЕО / Язык: {geo}\n\n"
        f"Собери продающую 5-вопросную квиз-воронку с высокой конверсией на языке ГЕО {geo}. "
        f"Выведи строго JSON (без markdown):\n"
        f'{{"title":"Заголовок квиза","subtitle":"Подзаголовок с бонусом","cta":"Забрать скидку -50%","bonus":"Персональный расчёт + скидка -50%",'
        f'"questions":[{{"q":"Вопрос 1","options":["Вариант A","Вариант B","Вариант C"]}}]}}'
    )
    raw = ask_pollinations(prompt, max_tokens=1300, temperature=0.75)
    data = {}
    try:
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            data = json.loads(m.group(0))
    except Exception:
        data = {}

    q_title = str(data.get("title") or f"Пройди тест за 30 сек и получи бонус на {offer}")
    q_sub = str(data.get("subtitle") or "Ответь на 5 коротких вопросов для персонального предложения")
    q_cta = str(data.get("cta") or "Забрать предложение →")
    q_bonus = str(data.get("bonus") or "Скидка -50% и подарок")
    questions = data.get("questions") or [
        {"q": "Какая ваша главная цель сейчас?", "options": ["Быстрый результат", "Максимальная экономия", "Проверить качество"]},
        {"q": "Как давно вы ищете решение?", "options": ["Только начал(а)", "Больше месяца", "Уже пробовал(а) аналоги"]},
        {"q": "Когда планируете получить результат?", "options": ["Уже на этой неделе", "В этом месяце", "Просто изучаю"]},
    ]

    q_json = json.dumps(questions[:5], ensure_ascii=False)
    html_code = f"""<!DOCTYPE html><html lang="ru"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{q_title}</title>
<style>body{{margin:0;min-height:100vh;display:grid;place-items:center;background:linear-gradient(135deg,#0f172a,#1e1b4b);color:#fff;font-family:system-ui,sans-serif;padding:16px}}
.box{{max-width:520px;width:100%;background:rgba(15,23,42,.88);border:1px solid rgba(255,255,255,.12);border-radius:22px;padding:28px;box-shadow:0 20px 50px rgba(0,0,0,.5)}}
.bar{{height:6px;background:rgba(255,255,255,.1);border-radius:99px;overflow:hidden;margin-bottom:18px}}.bar i{{display:block;height:100%;background:linear-gradient(90deg,#8b5cf6,#22d3ee);transition:.3s}}
.opt{{width:100%;text-align:left;padding:13px 16px;margin-bottom:10px;border-radius:12px;border:1px solid rgba(255,255,255,.12);background:rgba(255,255,255,.05);color:#fff;font-size:15px;font-weight:600;cursor:pointer}}
.opt:hover{{background:rgba(139,92,246,.3);border-color:#a78bfa}}.cta{{display:block;text-align:center;padding:15px;border-radius:14px;background:linear-gradient(90deg,#10b981,#06b6d4);color:#fff;text-decoration:none;font-weight:800;font-size:16px}}</style></head>
<body><div class="box"><div class="bar"><i id="p" style="width:15%"></i></div><h2 id="h">{q_title}</h2><p id="s" style="color:#94a3b8;font-size:14px">{q_sub}</p><div id="opts"></div></div>
<script>const Q={q_json};let i=0;function r(){{const p=document.getElementById('p');if(i>=Q.length){{p.style.width='100%';document.getElementById('h').textContent='🎉 Готово! Ваш бонус: {q_bonus}';document.getElementById('s').textContent='Нажмите кнопку ниже, чтобы забрать персональное предложение с пробросом UTM:';document.getElementById('opts').innerHTML='<a class="cta" href="https://your-offer-link.com'+location.search+'">{q_cta}</a>';return;}}p.style.width=Math.round((i+1)/Q.length*100)+'%';document.getElementById('h').textContent=(i+1)+'. '+Q[i].q;document.getElementById('opts').innerHTML=(Q[i].options||[]).map(o=>'<button class="opt" onclick="i++;r()">'+o+'</button>').join('');}}r();</script></body></html>"""

    hp = temp_path(f"mb_quiz_{uuid.uuid4().hex[:8]}.html")
    with open(hp, "w", encoding="utf-8") as f:
        f.write(html_code)

    return {"title": q_title, "subtitle": q_sub, "bonus": q_bonus, "questions": questions[:5], "html_path": hp}


# ==============================================================================
# 9. БОНУС #2: ДЕТЕКТОР УСТАЛОСТИ КРЕАТИВА (AD FATIGUE & REFRESH PLANNER)
# ==============================================================================

def analyze_ad_fatigue(
    frequency: float = 2.4,
    ctr_start: float = 2.6,
    ctr_now: float = 1.5,
    cpm_start: float = 9.0,
    cpm_now: float = 14.5,
    days_running: int = 7,
) -> dict:
    freq = max(1.0, float(frequency))
    cs = max(0.05, float(ctr_start))
    cn = max(0.0, float(ctr_now))
    ms = max(0.5, float(cpm_start))
    mn = max(0.5, float(cpm_now))
    days = max(1, int(days_running))

    ctr_drop_pct = ((cs - cn) / cs) * 100.0
    cpm_rise_pct = ((mn - ms) / ms) * 100.0

    # Индекс усталости 0..100
    score = 0.0
    score += min(40.0, max(0.0, (freq - 1.3) * 18.0))
    score += min(40.0, max(0.0, ctr_drop_pct * 0.85))
    score += min(20.0, max(0.0, cpm_rise_pct * 0.35))
    score = round(max(0.0, min(100.0, score)), 1)

    if score >= 70:
        level, color = "🔴 КРИТИЧЕСКОЕ ВЫГОРАНИЕ", "red"
        days_left = 1
        actions = [
            "Немедленно обнови первые 3 секунды видео через ⚡ Хук-Сплиттер 3×1 (оставь тело ролика, замени хук!).",
            "Перезалей креатив с новым MD5 + смени цветовую схему/фон баннера (анти-баннерная слепота).",
            "Расширь аудиторию (Broad / новый Lookalike) или перезапусти адсет с новым Campaign ID.",
        ]
    elif score >= 40:
        level, color = "🟡 НАЧАЛО УСТАЛОСТИ", "yellow"
        days_left = max(2, int(round((100 - score) / 14)))
        actions = [
            "Подготовь 3 новых варианта хуков (Матрица 3×3 или Нативные UGC-крео iPhone Notes / До-После).",
            "Добавь свежий креатив в текущий адсет без резкого повышения бюджета.",
            "Следи за Frequency — при пробое 2.8–3.0 отключай старый крео.",
        ]
    else:
        level, color = "🟢 КРЕАТИВ СВЕЖИЙ — МОЖНО СКЕЙЛИТЬ!", "green"
        days_left = max(5, int(round((100 - score) / 9)))
        actions = [
            "Аудитория не выгорела — смело повышай бюджет на +20–25% каждые 48 часов.",
            "Сделай дубль лучшего адсета на соседнее ГЕО через 🌍 Мульти-ГЕО ×5.",
        ]

    return {
        "fatigue_score": score,
        "level": level,
        "color": color,
        "ctr_drop_pct": round(ctr_drop_pct, 1),
        "cpm_rise_pct": round(cpm_rise_pct, 1),
        "days_left_est": days_left,
        "days_running": days,
        "actions": actions,
    }


# ==============================================================================
# v10.0 «TITANIUM NEURAL GLASS» — 5 НОВЫХ ДВИЖКОВ
# ==============================================================================

# 10. ONE-CLICK ПОЛНЫЙ ПРОДАЮЩИЙ ЛЕНДИНГ (HTML + ТАЙМЕР + ОТЗЫВЫ + ФОРМА + UTM)
def build_full_landing_html(
    product: str,
    price_new: str = "$29",
    price_old: str = "$59",
    geo: str = "RU",
    offer_url: str = "https://your-offer-link.com",
) -> dict:
    prompt = (
        f"Продукт: {product}\nНовая цена: {price_new}, Старая цена: {price_old}\nГЕО/Язык: {geo}\n\n"
        f"Сгенерируй продающий контент лендинга на языке ГЕО {geo}. Строго JSON (без markdown):\n"
        f'{{"h1":"Сильный заголовок до 8 слов","sub":"Подзаголовок 1-2 предложения","badge":"ХИТ СЕЗОНА -50%",'
        f'"benefits":["Выгода 1","Выгода 2","Выгода 3","Выгода 4"],'
        f'"reviews":[{{"name":"Имя 1","text":"Живой короткий отзыв"}},{{"name":"Имя 2","text":"Отзыв 2"}},{{"name":"Имя 3","text":"Отзыв 3"}}],'
        f'"cta":"ЗАКАЗАТЬ СО СКИДКОЙ","timer_lbl":"До конца акции осталось:"}}'
    )
    raw = ask_pollinations(prompt, max_tokens=1100, temperature=0.78)
    data = {}
    try:
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            data = json.loads(m.group(0))
    except Exception:
        data = {}

    h1 = str(data.get("h1") or f"{product} — хит со скидкой!")
    sub = str(data.get("sub") or "Успей забрать по специальной цене с быстрой доставкой и гарантией.")
    badge = str(data.get("badge") or "🔥 АКЦИЯ -50%")
    benefits = [str(b) for b in (data.get("benefits") or ["Мгновенный результат", "Гарантия качества 100%", "Быстрая доставка", "Оплата при получении"])][:4]
    reviews = data.get("reviews") or [
        {"name": "Алексей М.", "text": "Заказал на пробу — качество реально удивило, пользуюсь каждый день!"},
        {"name": "Мария К.", "text": "Доставили за 2 дня, всё соответствует описанию на 100%."},
        {"name": "Дмитрий С.", "text": "Лучшее соотношение цены и результата, рекомендую."},
    ]
    cta = str(data.get("cta") or "ЗАКАЗАТЬ СО СКИДКОЙ →")
    timer_lbl = str(data.get("timer_lbl") or "⏳ До конца акции:")

    ben_html = "".join(f'<div class="ben">✅ {b}</div>' for b in benefits)
    rev_html = "".join(f'<div class="rev"><div class="stars">★★★★★</div><b>{r.get("name","Клиент")}</b><p>{r.get("text","")}</p></div>' for r in reviews[:3])
    safe_url = offer_url.strip() or "https://your-offer-link.com"

    html_code = f"""<!DOCTYPE html><html lang="ru"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{h1}</title>
<style>
*{{box-sizing:border-box;margin:0;padding:0}}body{{font-family:system-ui,-apple-system,Segoe UI,sans-serif;background:#070b16;color:#f8fafc;line-height:1.55}}
.wrap{{max-width:560px;margin:0 auto;padding:22px 16px 48px}}
.hero{{background:linear-gradient(145deg,#1e1b4b,#0f172a);border:1px solid rgba(139,92,246,.4);border-radius:24px;padding:26px 20px;text-align:center;box-shadow:0 20px 50px rgba(79,70,229,.25)}}
.badge{{display:inline-block;background:linear-gradient(90deg,#f43f5e,#f59e0b);padding:5px 14px;border-radius:99px;font-size:12px;font-weight:800;margin-bottom:12px}}
h1{{font-size:28px;font-weight:900;line-height:1.2;margin-bottom:10px}}.sub{{color:#cbd5e1;font-size:15px;margin-bottom:18px}}
.prices{{display:flex;justify-content:center;align-items:baseline;gap:14px;margin-bottom:16px}}
.p-old{{text-decoration:line-through;color:#94a3b8;font-size:20px}}.p-new{{color:#34d399;font-size:38px;font-weight:900}}
.timer{{background:rgba(244,63,94,.16);border:1px solid rgba(244,63,94,.4);border-radius:14px;padding:10px;margin-bottom:18px;font-weight:800;color:#fda4af}}
.btn{{display:block;width:100%;padding:16px;border-radius:16px;border:none;background:linear-gradient(90deg,#10b981,#06b6d4);color:#fff;font-size:17px;font-weight:900;text-decoration:none;cursor:pointer;text-align:center;box-shadow:0 10px 28px rgba(16,185,129,.35)}}
.sec{{margin-top:20px;display:grid;gap:10px}}.ben{{background:rgba(15,23,42,.85);border:1px solid rgba(255,255,255,.08);padding:13px 16px;border-radius:14px;font-weight:700}}
.rev{{background:rgba(15,23,42,.85);border:1px solid rgba(255,255,255,.08);padding:14px;border-radius:14px}}.stars{{color:#fbbf24;margin-bottom:4px}}.rev p{{color:#cbd5e1;font-size:13.5px;margin-top:4px}}
.form-card{{margin-top:22px;background:rgba(15,23,42,.92);border:1px solid rgba(34,211,238,.35);border-radius:20px;padding:20px}}
input{{width:100%;padding:13px;border-radius:12px;border:1px solid rgba(255,255,255,.14);background:#050811;color:#fff;margin-bottom:10px;font-size:15px}}
</style></head><body><div class="wrap">
<div class="hero"><div class="badge">{badge}</div><h1>{h1}</h1><p class="sub">{sub}</p>
<div class="prices"><span class="p-old">{price_old}</span><span class="p-new">{price_new}</span></div>
<div class="timer">{timer_lbl} <span id="t">14:59</span></div>
<a class="btn" href="#order">{cta}</a></div>
<div class="sec">{ben_html}</div>
<div class="sec">{rev_html}</div>
<div id="order" class="form-card"><h2 style="margin-bottom:12px;text-align:center">Оформить заказ со скидкой</h2>
<form onsubmit="event.preventDefault();location.href='{safe_url}'+(location.search||'');">
<input placeholder="Ваше имя" required><input placeholder="Телефон / Telegram" required>
<button class="btn" type="submit">{cta}</button></form></div></div>
<script>let s=899;setInterval(()=>{{if(s>0)s--;const m=String(Math.floor(s/60)).padStart(2,'0'),sc=String(s%60).padStart(2,'0');document.getElementById('t').textContent=m+':'+sc;}},1000);</script>
</body></html>"""

    hp = temp_path(f"mb_landing_{uuid.uuid4().hex[:8]}.html")
    with open(hp, "w", encoding="utf-8") as f:
        f.write(html_code)
    return {"html_path": hp, "h1": h1, "badge": badge, "benefits": benefits}


# 11. ИИ-УСИЛИТЕЛЬ ЗАГОЛОВКОВ (1 ЗАГОЛОВОК -> 10 ПРОБИВНЫХ ВАРИАНТОВ С CTR-СКОРОМ)
def boost_headline_10x(headline: str, geo: str = "RU") -> dict:
    prompt = (
        f"Исходный заголовок: {headline}\nГЕО/Язык: {geo}\n\n"
        f"Перепиши этот заголовок в 10 ультра-кликабельных рекламных заголовков по разным формулам "
        f"(Шок, Боль, Любопытство, Цифра, Дефицит, Провокация, Секрет, Сравнение, Соцдоказательство, Выгода) на языке ГЕО {geo}. "
        f"Выведи строго JSON (без markdown):\n"
        f'{{"variants":[{{"formula":"Шок","text":"...","ctr_score":94}}]}}'
    )
    raw = ask_pollinations(prompt, max_tokens=1300, temperature=0.85, system_prompt=AI_PERSONAS["copywriter"][1])
    data = {}
    try:
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            data = json.loads(m.group(0))
    except Exception:
        data = {}

    variants = []
    for v in (data.get("variants") or []):
        if isinstance(v, dict) and v.get("text"):
            try:
                sc = max(60, min(99, int(v.get("ctr_score", 85))))
            except Exception:
                sc = 85
            variants.append({"formula": str(v.get("formula") or "Хук")[:22], "text": str(v["text"]).strip(), "ctr_score": sc})

    if not variants:
        for ln in raw.splitlines():
            c = re.sub(r"^\s*[\d\.\)\-\*•]+\s*", "", ln).strip()
            if len(c) > 10:
                variants.append({"formula": "Вариант", "text": c, "ctr_score": 86})
            if len(variants) >= 10:
                break

    return {"source": headline, "geo": geo, "variants": variants[:10]}


# 12. ГЕНЕРАТОР ПРОЗРАЧНЫХ PNG ХУК-ПЛАШЕК ДЛЯ CAPCUT / TIKTOK / REELS (5 ШТ. В ZIP)
def build_capcut_hook_overlays_zip(hook_text: str) -> tuple[str, dict]:
    """Рисует 5 прозрачных RGBA PNG-плашек (1080×360) разных стилей для мгновенного наложения в CapCut/Premiere."""
    txt = (hook_text or "🔥 СМОТРИ ДО КОНЦА").strip().upper()[:54]
    styles = [
        ("tiktok_red", (239, 68, 68, 245), (255, 255, 255, 255), (255, 255, 255, 240)),
        ("neon_cyan", (10, 16, 36, 235), (34, 211, 238, 255), (34, 211, 238, 255)),
        ("warning_yellow", (250, 204, 21, 248), (15, 23, 42, 255), (15, 23, 42, 255)),
        ("luxury_gold", (18, 16, 12, 242), (253, 224, 71, 255), (245, 158, 11, 255)),
        ("acid_green", (16, 185, 129, 245), (255, 255, 255, 255), (167, 243, 208, 255)),
    ]

    tag = uuid.uuid4().hex[:8]
    zp = temp_path(f"mb_capcut_overlays_{tag}.zip")
    previews = []
    w, h = 1080, 360

    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, bg_c, fg_c, brd_c in styles:
            im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            fnt = image_gen.load_font(58)
            lines = image_gen._wrap_text_to_width(d, txt, fnt, w - 160)[:2]
            lh = 72
            box_h = len(lines) * lh + 64
            by = (h - box_h) // 2
            # Мягкая тень
            d.rounded_rectangle([54, by + 10, w - 54, by + box_h + 10], radius=34, fill=(0, 0, 0, 110))
            # Основная плашка
            d.rounded_rectangle([46, by, w - 46, by + box_h], radius=34, fill=bg_c, outline=brd_c, width=5)
            ty = by + 30
            for ln in lines:
                bb = d.textbbox((0, 0), ln, font=fnt)
                d.text(((w - (bb[2] - bb[0])) // 2, ty), ln, font=fnt, fill=fg_c)
                ty += lh
            buf = io.BytesIO()
            im.save(buf, "PNG")
            fname = f"overlay_{name}.png"
            zf.writestr(fname, buf.getvalue())
            previews.append(fname)

    return zp, {"count": len(previews), "files": previews, "text": txt}


# 13. МУЛЬТИ-ВАЛЮТНЫЙ КОНВЕРТЕР & КАЛЬКУЛЯТОР ВЫПЛАТ АРБИТРАЖНИКА
_FX_CACHE: dict = {"ts": 0.0, "rates": None}
_FALLBACK_RATES = {"USD": 1.0, "EUR": 0.92, "RUB": 92.5, "UAH": 41.2, "PLN": 3.98, "BRL": 5.75, "MXN": 19.8, "GBP": 0.79, "TRY": 34.5, "KZT": 495.0}


def convert_arbitrage_currency(amount: float = 1000.0, from_cur: str = "USD", fee_pct: float = 3.0) -> dict:
    now = time.time()
    rates = _FX_CACHE["rates"]
    source = "cache"
    if not rates or now - _FX_CACHE["ts"] > 1800:
        try:
            r = requests.get("https://open.er-api.com/v6/latest/USD", timeout=5)
            if r.status_code == 200 and isinstance(r.json().get("rates"), dict):
                rates = r.json()["rates"]
                _FX_CACHE["rates"] = rates
                _FX_CACHE["ts"] = now
                source = "live"
        except Exception:
            pass
    if not rates:
        rates = _FALLBACK_RATES
        source = "fallback"

    src_c = (from_cur or "USD").strip().upper()
    rate_from = float(rates.get(src_c, _FALLBACK_RATES.get(src_c, 1.0)))
    amt = max(0.0, float(amount))
    fee = max(0.0, min(50.0, float(fee_pct)))
    net_amt = amt * (1.0 - fee / 100.0)
    usd_val = net_amt / rate_from if rate_from > 0 else net_amt

    targets = ["USD", "EUR", "RUB", "UAH", "PLN", "BRL", "MXN", "TRY", "GBP", "KZT"]
    converted = {}
    for tc in targets:
        rt = float(rates.get(tc, _FALLBACK_RATES.get(tc, 1.0)))
        converted[tc] = round(usd_val * rt, 2)

    return {
        "gross": round(amt, 2),
        "from_cur": src_c,
        "fee_pct": fee,
        "net": round(net_amt, 2),
        "source": source,
        "converted": converted,
    }


# 14. SEO & ХЭШТЕГ-БУСТЕР ДЛЯ REELS / TIKTOK / SHORTS
def generate_reels_seo_pack(topic: str, geo: str = "RU") -> dict:
    prompt = (
        f"Тема видео (Reels / TikTok / Shorts): {topic}\nГЕО/Язык: {geo}\n\n"
        f"Собери SEO-пак для максимальных органических охватов на языке ГЕО {geo}. Строго JSON (без markdown):\n"
        f'{{"caption":"Цепляющее SEO-описание (2-3 коротких предложения с CTA)","hashtags":["#тег1","#тег2"],'
        f'"first_comments":["Триггерный первый коммент 1 (чтобы люди спорили/отвечали)","Коммент 2","Коммент 3"],'
        f'"best_time":"Лучшее время публикации по ГЕО"}}'
    )
    raw = ask_pollinations(prompt, max_tokens=950, temperature=0.8, system_prompt=AI_PERSONAS["copywriter"][1])
    data = {}
    try:
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            data = json.loads(m.group(0))
    except Exception:
        data = {}

    caption = str(data.get("caption") or f"Сохраняй, чтобы не потерять! Главный секрет по теме «{topic}» — ссылка в шапке профиля 👇")
    tags = [str(t).strip() for t in (data.get("hashtags") or ["#reels", "#tiktok", "#тренд", "#лайфхак", "#2026"]) if str(t).strip()][:15]
    comments = [str(c).strip() for c in (data.get("first_comments") or ["А вы уже пробовали этот способ? Пишите в комментах 👇", "Сохранил себе — реально работает!"]) if str(c).strip()][:3]
    best_time = str(data.get("best_time") or "18:00–21:30 по локальному времени ГЕО")
    return {"topic": topic, "geo": geo, "caption": caption, "hashtags": tags, "first_comments": comments, "best_time": best_time}
