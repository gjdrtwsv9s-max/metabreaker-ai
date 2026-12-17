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
import threading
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
        import ios_mockups as _im
        w, h = 786, 1704
        canvas = Image.new("RGB", (w, h), (255, 255, 255))
        d = ImageDraw.Draw(canvas)
        yellow = (224, 162, 18)
        f_nav = _im.sf_font(30, "regular")
        f_nav_b = _im.sf_font(30, "medium")
        f_date = _im.sf_font(22, "regular")
        f_h1 = _im.sf_font(48, "bold")
        f_item = _im.sf_font(31, "regular")

        # Шапка Apple Notes iOS 18: шеврон < Заметки, иконки Поделиться и (•••)
        d.line([(46, 134), (28, 152), (46, 170)], fill=yellow, width=4)
        d.text((56, 152), "Заметки", font=f_nav, fill=yellow, anchor="lm")
        # Кнопка (•••) в кружке
        d.ellipse([w - 178, 130, w - 134, 174], outline=yellow, width=2)
        for dx in (-9, 0, 9):
            d.ellipse([w - 156 + dx - 2, 150, w - 156 + dx + 2, 154], fill=yellow)
        d.text((w - 36, 152), "Готово", font=f_nav_b, fill=yellow, anchor="rm")

        date_str = datetime.now().strftime("%d.%m.%Y, %H:%M")
        d.text((w // 2, 224), date_str, font=f_date, fill=(142, 142, 147), anchor="mm")

        # Заголовок заметки
        h_lines = _im.wrap_lines(d, (title or "Мой план действий").strip(), f_h1, w - 88, max_lines=3)
        y = 264
        for ln in h_lines:
            d.text((44, y), ln, font=f_h1, fill=(28, 28, 30))
            y += 58
        y += 22

        # Пункты-чекбоксы Apple Notes iOS 18
        items = [ln.strip().lstrip("-•*✅ ") for ln in (body or "").splitlines() if ln.strip()][:10]
        if not items:
            items = ["Проверить связку сегодня", "Отключить убыточные адсеты", "Запустить свежие хуки"]
        for idx, item in enumerate(items):
            if y > h - 220:
                break
            checked = idx < max(1, len(items) - 1)
            cx, cy = 62, y + 20
            if checked:
                d.ellipse([cx - 17, cy - 17, cx + 17, cy + 17], fill=yellow)
                d.line([(cx - 8, cy + 1), (cx - 2, cy + 7), (cx + 9, cy - 7)], fill=(255, 255, 255), width=4)
            else:
                d.ellipse([cx - 17, cy - 17, cx + 17, cy + 17], outline=(199, 199, 204), width=3)
            wrapped = _im.wrap_lines(d, item, f_item, w - 148, max_lines=2)
            for wl in wrapped:
                d.text((98, y), wl, font=f_item, fill=(28, 28, 30) if not checked else (120, 120, 126))
                y += 42
            y += 22

        # Нижняя панель Apple Notes iOS 18 с векторными иконками
        tb_y = h - 134
        d.rectangle([0, tb_y, w, h], fill=(249, 249, 251))
        d.line([(0, tb_y), (w, tb_y)], fill=(229, 229, 234), width=1)
        # 4 иконки: чек-лист, скрепка, карандаш, новая заметка
        for idx, ix in enumerate((92, 290, 496, 694)):
            iy = tb_y + 48
            if idx == 0:
                d.ellipse([ix - 15, iy - 15, ix + 15, iy + 15], outline=yellow, width=3)
                d.line([(ix - 6, iy), (ix - 1, iy + 5), (ix + 7, iy - 5)], fill=yellow, width=3)
            elif idx == 1:
                d.rounded_rectangle([ix - 16, iy - 12, ix + 16, iy + 12], radius=5, outline=yellow, width=3)
                d.ellipse([ix - 6, iy - 6, ix + 6, iy + 6], outline=yellow, width=2)
            elif idx == 2:
                d.line([(ix - 12, iy + 12), (ix + 12, iy - 12)], fill=yellow, width=4)
                d.ellipse([ix - 14, iy + 10, ix - 8, iy + 16], fill=yellow)
            else:
                d.rounded_rectangle([ix - 14, iy - 14, ix + 14, iy + 14], radius=5, outline=yellow, width=3)
                d.line([(ix + 2, iy - 2), (ix + 16, iy - 16)], fill=yellow, width=3)

        _im.draw_ios_chrome(canvas, theme="light")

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
        # ios18 Lockscreen Push — рендерим через фотореалистичный iPhone 16 Pro / iOS 18 Playwright движок!
        app_name = (title or "Уведомление").strip()[:32]
        msg_body = (body or "Вам доступен закрытый бонус -50%!").strip()
        tmp_path = image_gen.generate_push(
            app_name,
            msg_body,
            int(time.time() * 1000) % 999999,
            custom_bg_bytes=img1_bytes,
        )
        try:
            with open(tmp_path, "rb") as f:
                raw = f.read()
        finally:
            try:
                os.remove(tmp_path)
            except Exception:
                pass
        return raw, hashlib.md5(raw).hexdigest()[:10]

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
        try:
            import video_gen as _vg
            eng = _vg.synthesize_speech(tr, geo_code.lower(), mp3_path, gender=gender, style="promo")
            voice_used = f"GPT-4o Human ({'Ash' if gender == 'male' else 'Coral'})" if eng == "ai_human" else voice
        except Exception:
            _synth_edge_tts_sync(tr, voice, mp3_path)
            voice_used = voice
        est_sec = max(3.5, len(tr.split()) / 2.3)
        srt_text = _build_simple_srt(tr, est_sec)
        return {"geo": geo_code, "lang": lang_name, "voice": voice_used, "text": tr, "mp3": mp3_path, "srt": srt_text}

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

_METAMASK_CACHE = {"ts": 0.0, "bl": set(), "wl": set()}
_METAMASK_LOCK = threading.Lock()


def _get_metamask_lists() -> tuple[set[str], set[str]]:
    now = time.time()
    if _METAMASK_CACHE["bl"] and (now - _METAMASK_CACHE["ts"] < 3600.0):
        return _METAMASK_CACHE["bl"], _METAMASK_CACHE["wl"]
    with _METAMASK_LOCK:
        now = time.time()
        if _METAMASK_CACHE["bl"] and (now - _METAMASK_CACHE["ts"] < 3600.0):
            return _METAMASK_CACHE["bl"], _METAMASK_CACHE["wl"]
        try:
            r = requests.get(
                "https://raw.githubusercontent.com/MetaMask/eth-phishing-detect/main/src/config.json",
                headers={"User-Agent": "MetaBreaker-KTGuard/11.0"},
                timeout=12,
            )
            if r.status_code == 200:
                j = r.json()
                bl = {str(x).strip().lower() for x in (j.get("blacklist") or []) if x}
                wl = {str(x).strip().lower() for x in (j.get("whitelist") or []) if x}
                if bl:
                    _METAMASK_CACHE["bl"] = bl
                    _METAMASK_CACHE["wl"] = wl
                    _METAMASK_CACHE["ts"] = now
        except Exception:
            pass
    return _METAMASK_CACHE["bl"], _METAMASK_CACHE["wl"]


def check_domain_kt(url_or_host: str) -> dict:
    """Полная проверка домена на КТ (Красная Табличка): Google Safe Browsing + MetaMask Phishing + Cloudflare Security DNS."""
    raw = (url_or_host or "").strip()
    if not raw.startswith(("http://", "https://")):
        raw = "https://" + raw
    host = (urllib.parse.urlparse(raw).hostname or "").strip().lower().rstrip(".")
    if host.startswith("www."):
        bare_host = host[4:]
    else:
        bare_host = host

    res = {
        "host": host,
        "google": "unknown",
        "metamask": "unknown",
        "cloudflare": "unknown",
        "has_kt": False,
        "flagged_by": [],
    }
    if not host:
        return res

    # 1. Google Safe Browsing (Google Transparency Report API v3)
    try:
        r = requests.get(
            "https://transparencyreport.google.com/transparencyreport/api/v3/safebrowsing/status",
            params={"site": host},
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0"},
            timeout=7,
        )
        if r.status_code == 200:
            body = r.text.lstrip()
            if body.startswith(")]}'"):
                body = body.split("\n", 1)[1] if "\n" in body else body[4:]
            arr = json.loads(body)
            row = arr[0] if (isinstance(arr, list) and arr and isinstance(arr[0], list)) else []
            # row = ["sb.ssr", status_code, malware, phishing, unwanted, harmful, ..., domain, ...]
            # status_code 2 или 3 или любой True флаг в [2:6] => КТ от Google!
            st_code = int(row[1]) if len(row) > 1 and isinstance(row[1], (int, float)) else 0
            flags = [bool(x) for x in row[2:6]] if len(row) >= 6 else []
            if st_code in (2, 3) or any(flags):
                res["google"] = "kt"
                res["flagged_by"].append("Google Safe Browsing")
            else:
                res["google"] = "ok"
    except Exception:
        res["google"] = "unknown"

    # 2. MetaMask Official Phishing Detect (eth-phishing-detect)
    try:
        bl, wl = _get_metamask_lists()
        if bl:
            parts = bare_host.split(".")
            candidates = {".".join(parts[i:]) for i in range(max(1, len(parts) - 1))}
            candidates.add(host)
            candidates.add(bare_host)
            if candidates & wl:
                res["metamask"] = "ok"
            elif candidates & bl:
                res["metamask"] = "kt"
                res["flagged_by"].append("MetaMask Phishing")
            else:
                res["metamask"] = "ok"
    except Exception:
        res["metamask"] = "unknown"

    # 3. Cloudflare Security DNS (1.1.1.2 Malware & Phishing Blocklist via DoH)
    try:
        r = requests.get(
            "https://security.cloudflare-dns.com/dns-query",
            params={"name": host, "type": "A"},
            headers={"Accept": "application/dns-json", "User-Agent": "MetaBreaker-KTGuard/11.0"},
            timeout=6,
        )
        if r.status_code == 200:
            j = r.json()
            answers = [str(a.get("data") or "").strip() for a in (j.get("Answer") or [])]
            if any(ip in ("0.0.0.0", "::", "146.112.61.104", "146.112.61.107") for ip in answers):
                res["cloudflare"] = "kt"
                res["flagged_by"].append("Cloudflare Security")
            else:
                res["cloudflare"] = "ok"
    except Exception:
        res["cloudflare"] = "unknown"

    res["has_kt"] = bool(res["flagged_by"])
    return res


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
        r = requests.get(clean_url, timeout=8, allow_redirects=True, headers={"User-Agent": "MetaBreaker-DomainGuard/11.0"})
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

    # Полная проверка на КТ (Google + MetaMask + Cloudflare)
    kt = check_domain_kt(clean_url)

    status = "ok"
    if kt.get("has_kt"):
        status = "kt_flagged"
    elif not ok:
        status = "down"
    elif 0 <= ssl_days <= 7:
        status = "ssl_expiring"

    return {
        "url": clean_url,
        "ok": ok and not kt.get("has_kt"),
        "status": status,
        "code": code,
        "ttfb_ms": ttfb_ms,
        "redirects": redirects,
        "final_url": final_url,
        "ssl_days": ssl_days,
        "kt": kt,
        "error": err,
    }


def check_server_port(host: str, port: int, timeout: float = 4.0) -> dict:
    """Проверяет доступность TCP-порта на удалённом сервере по IP/хосту + измеряет пинг в мс."""
    clean_host = (host or "").strip().lower().replace("http://", "").replace("https://", "").split("/")[0]
    if not clean_host:
        raise ValueError("Укажи IP или хост сервера")
    p = int(port)
    if p < 1 or p > 65535:
        raise ValueError("Порт должен быть в диапазоне 1–65535")

    # Защита от сканирования внутренних приватных адресов сервера
    try:
        ip_str = socket.gethostbyname(clean_host)
        ip_obj = ipaddress.ip_address(ip_str)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved or ip_obj.is_multicast:
            raise ValueError("Локальные/приватные IP-адреса запрещены для мониторинга")
    except ValueError:
        raise
    except Exception:
        ip_str = clean_host

    t0 = time.time()
    try:
        with socket.create_connection((ip_str, p), timeout=timeout):
            ping_ms = max(1, int((time.time() - t0) * 1000))
        return {"host": clean_host, "port": p, "ok": True, "status": "up", "ping_ms": ping_ms, "error": ""}
    except socket.timeout:
        return {"host": clean_host, "port": p, "ok": False, "status": "down", "ping_ms": 0, "error": f"Таймаут (>{int(timeout)}с)"}
    except Exception as e:
        return {"host": clean_host, "port": p, "ok": False, "status": "down", "ping_ms": 0, "error": str(e)[:80]}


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

# 10. ONE-CLICK ПОЛНЫЙ КОММЕРЧЕСКИЙ ЛЕНДИНГ (ЖИВОЙ D2C-ДИЗАЙН БЕЗ ИИ-ШАБЛОНОВ)
def build_full_landing_html(
    product: str,
    price_new: str = "2 990 ₽",
    price_old: str = "5 490 ₽",
    geo: str = "RU",
    offer_url: str = "https://your-offer-link.com",
) -> dict:
    import html as _html

    prompt = (
        f"Продукт: {product}\nЦена: {price_new}, старая цена: {price_old}\nГЕО/Язык: {geo}\n\n"
        f"Напиши живой, спокойный, убедительный коммерческий текст для реального интернет-магазина (БЕЗ эмодзи, БЕЗ капса, БЕЗ кликбейта и инфоцыганства) на языке ГЕО {geo}. "
        f"Строго JSON (без markdown):\n"
        f'{{"brand":"Короткое название бренда (1-2 слова)","eyebrow":"Короткая категория до 4 слов",'
        f'"h1":"Чёткий спокойный заголовок до 7 слов","sub":"Конкретное описание пользы в 1-2 предложениях",'
        f'"benefits":[{{"title":"Преимущество 1","desc":"Короткое пояснение 8-14 слов"}},{{"title":"Преимущество 2","desc":"..."}},{{"title":"Преимущество 3","desc":"..."}},{{"title":"Преимущество 4","desc":"..."}}],'
        f'"specs":["Характеристика 1","Характеристика 2","Характеристика 3"],'
        f'"reviews":[{{"name":"Имя и фамилия","city":"Город","text":"Спокойный конкретный отзыв покупателя"}},{{"name":"...","city":"...","text":"..."}},{{"name":"...","city":"...","text":"..."}}],'
        f'"faq":[{{"q":"Вопрос о доставке","a":"Конкретный ответ"}},{{"q":"Вопрос об оплате","a":"Конкретный ответ"}},{{"q":"Вопрос о гарантии и возврате","a":"Конкретный ответ"}}],'
        f'"cta":"Оформить заказ"}}'
    )
    raw = ask_pollinations(prompt, max_tokens=1500, temperature=0.65)
    data = {}
    try:
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            data = json.loads(m.group(0))
    except Exception:
        data = {}

    def _esc(val: str) -> str:
        return _html.escape(str(val or "").strip())

    brand = _esc(data.get("brand") or (product.split()[0].title() if product.split() else "Studio"))
    eyebrow = _esc(data.get("eyebrow") or "Официальная поставка • В наличии")
    h1 = _esc(data.get("h1") or f"{product} — продуманное решение на каждый день")
    sub = _esc(data.get("sub") or "Надёжные материалы, проверка перед отправкой и быстрая доставка с оплатой при получении.")
    cta = _esc(data.get("cta") or "Оформить заказ")

    raw_bens = data.get("benefits") or []
    benefits_list = []
    for item in raw_bens[:4]:
        if isinstance(item, dict):
            benefits_list.append((_esc(item.get("title") or "Качество"), _esc(item.get("desc") or "")))
        elif isinstance(item, str):
            benefits_list.append((_esc(item), "Проверено на практике и подтверждено отзывами клиентов."))
    if len(benefits_list) < 4:
        defaults = [
            ("Проверенные материалы", "Каждая партия проходит контроль качества перед отправкой со склада."),
            ("Быстрая доставка 1–3 дня", "Отправляем в день заказа с отслеживанием по трек-номеру."),
            ("Оплата при получении", "Сначала осматриваете заказ, и только потом оплачиваете удобным способом."),
            ("Гарантия и возврат 14 дней", "Официальная гарантия 12 месяцев и простой обмен без лишних вопросов."),
        ]
        benefits_list.extend(defaults[len(benefits_list):4])

    specs = [_esc(s) for s in (data.get("specs") or ["Гарантия 12 месяцев", "Доставка 1–3 дня", "Оплата при получении"])][:3]

    raw_revs = data.get("reviews") or [
        {"name": "Алексей Морозов", "city": "Москва", "text": "Заказывал в начале месяца. Приехало аккуратно упакованным за два дня, по качеству полностью соответствует описанию."},
        {"name": "Екатерина Власова", "city": "Санкт-Петербург", "text": "Менеджер перезвонил через 10 минут, уточнил детали. Пользуюсь третью неделю — нареканий нет, всё работает стабильно."},
        {"name": "Дмитрий Соколов", "city": "Казань", "text": "Взял на пробу, понравился сам подход: без предоплаты, спокойно проверил в пункте выдачи и забрал."},
    ]
    raw_faq = data.get("faq") or [
        {"q": "Как быстро доставляется заказ?", "a": "Отправляем в день подтверждения. По крупным городам доставка занимает 1–3 рабочих дня, в регионы — до 5 дней."},
        {"q": "Нужна ли предоплата?", "a": "Нет. Вы можете оплатить заказ картой или наличными непосредственно при получении после осмотра."},
        {"q": "Есть ли гарантия и возврат?", "a": "На все заказы действует гарантия 12 месяцев и право на возврат или обмен в течение 14 дней."},
    ]

    safe_url = _esc(offer_url.strip() or "https://your-offer-link.com")
    safe_pnew = _esc(price_new)
    safe_pold = _esc(price_old)

    specs_html = "".join(
        f'<div class="spec-item"><span class="spec-dot"></span><span>{sp}</span></div>'
        for sp in specs
    )
    ben_html = "".join(
        f'<article class="ben-card"><div class="ben-num">0{i+1}</div><h3>{t}</h3><p>{dsc}</p></article>'
        for i, (t, dsc) in enumerate(benefits_list[:4])
    )
    rev_html = "".join(
        f'<article class="rev-card">'
        f'<div class="rev-head"><div class="rev-av">{_esc((r.get("name") or "К")[0].upper())}</div>'
        f'<div><div class="rev-name">{_esc(r.get("name") or "Покупатель")}</div>'
        f'<div class="rev-city">{_esc(r.get("city") or "Подтверждённый заказ")}</div></div></div>'
        f'<div class="rev-stars" aria-label="5 из 5"><span></span><span></span><span></span><span></span><span></span></div>'
        f'<p class="rev-text">{_esc(r.get("text") or "")}</p></article>'
        for r in raw_revs[:3] if isinstance(r, dict)
    )
    faq_html = "".join(
        f'<details class="faq-item"><summary>{_esc(f.get("q") or "")}</summary><p>{_esc(f.get("a") or "")}</p></details>'
        for f in raw_faq[:3] if isinstance(f, dict)
    )

    html_code = f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{h1} — {brand}</title>
<style>
  :root {{
    --bg: #FAF9F6;
    --surface: #FFFFFF;
    --stone: #F1EFEA;
    --ink: #141413;
    --muted: #5F5E5A;
    --line: #E6E3DC;
    --ok: #166534;
    --ok-bg: #ECFDF3;
    --gold: #D97706;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html {{ scroll-behavior: smooth; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    background: var(--bg); color: var(--ink); line-height: 1.55;
    -webkit-font-smoothing: antialiased;
  }}
  .container {{ max-width: 1080px; margin: 0 auto; padding: 0 20px; }}
  header {{
    position: sticky; top: 0; z-index: 20;
    background: rgba(250, 249, 246, 0.9); backdrop-filter: blur(12px);
    border-bottom: 1px solid var(--line);
  }}
  .nav {{ height: 64px; display: flex; align-items: center; justify-content: space-between; gap: 16px; }}
  .logo {{ font-size: 18px; font-weight: 700; letter-spacing: -0.03em; color: var(--ink); text-decoration: none; }}
  .nav-links {{ display: flex; gap: 26px; }}
  .nav-links a {{ font-size: 14px; color: var(--muted); text-decoration: none; font-weight: 500; }}
  .nav-links a:hover {{ color: var(--ink); }}
  .nav-cta {{
    padding: 9px 18px; border-radius: 9px; background: var(--ink); color: #fff;
    font-size: 13.5px; font-weight: 600; text-decoration: none;
  }}
  .hero {{ padding: 56px 0 64px; display: grid; grid-template-columns: 1.12fr 0.88fr; gap: 44px; align-items: center; }}
  .eyebrow {{
    display: inline-flex; align-items: center; gap: 8px;
    padding: 5px 12px; border-radius: 99px;
    background: var(--ok-bg); color: var(--ok);
    font-size: 12.5px; font-weight: 600; margin-bottom: 18px;
  }}
  .eyebrow-dot {{ width: 7px; height: 7px; border-radius: 50%; background: var(--ok); }}
  h1 {{ font-size: clamp(30px, 4.4vw, 46px); font-weight: 700; line-height: 1.12; letter-spacing: -0.03em; margin-bottom: 16px; }}
  .lead {{ font-size: 16.5px; color: var(--muted); max-width: 520px; margin-bottom: 26px; }}
  .price-row {{ display: flex; align-items: baseline; gap: 14px; margin-bottom: 22px; }}
  .p-new {{ font-size: 34px; font-weight: 700; letter-spacing: -0.025em; }}
  .p-old {{ font-size: 18px; color: #8C8A84; text-decoration: line-through; }}
  .cta-row {{ display: flex; flex-wrap: wrap; align-items: center; gap: 14px; margin-bottom: 24px; }}
  .btn-primary {{
    display: inline-flex; align-items: center; justify-content: center;
    padding: 15px 28px; border-radius: 11px; border: none;
    background: var(--ink); color: #fff; font-size: 15.5px; font-weight: 600;
    text-decoration: none; cursor: pointer; transition: opacity .15s ease;
  }}
  .btn-primary:hover {{ opacity: 0.88; }}
  .stock-note {{ font-size: 13px; color: var(--muted); }}
  .specs {{ display: flex; flex-wrap: wrap; gap: 18px; padding-top: 18px; border-top: 1px solid var(--line); }}
  .spec-item {{ display: flex; align-items: center; gap: 7px; font-size: 13.5px; color: var(--muted); font-weight: 500; }}
  .spec-dot {{ width: 5px; height: 5px; border-radius: 50%; background: var(--ink); }}

  .hero-card {{
    background: var(--surface); border: 1px solid var(--line); border-radius: 20px;
    padding: 26px; display: flex; flex-direction: column; gap: 18px;
  }}
  .hero-visual {{
    background: var(--stone); border-radius: 14px; padding: 34px 24px;
    display: flex; flex-direction: column; justify-content: space-between; min-height: 250px;
  }}
  .hv-tag {{ font-size: 12px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.08em; color: var(--muted); }}
  .hv-title {{ font-size: 24px; font-weight: 700; letter-spacing: -0.025em; margin-top: 12px; line-height: 1.25; }}
  .hv-metrics {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-top: 24px; }}
  .hv-m {{ background: var(--surface); border: 1px solid var(--line); border-radius: 11px; padding: 12px 14px; }}
  .hv-m b {{ display: block; font-size: 19px; letter-spacing: -0.02em; }}
  .hv-m span {{ font-size: 12px; color: var(--muted); }}

  section {{ padding: 64px 0; border-top: 1px solid var(--line); }}
  .sec-head {{ margin-bottom: 32px; max-width: 560px; }}
  .sec-kicker {{ font-size: 12px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.08em; color: var(--muted); margin-bottom: 8px; }}
  h2 {{ font-size: clamp(24px, 3vw, 32px); font-weight: 700; letter-spacing: -0.025em; line-height: 1.2; }}

  .ben-grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 16px; }}
  .ben-card {{ background: var(--surface); border: 1px solid var(--line); border-radius: 16px; padding: 22px; }}
  .ben-num {{ font-size: 12px; font-weight: 700; color: var(--muted); margin-bottom: 14px; letter-spacing: 0.06em; }}
  .ben-card h3 {{ font-size: 16px; font-weight: 650; margin-bottom: 8px; letter-spacing: -0.015em; }}
  .ben-card p {{ font-size: 14px; color: var(--muted); line-height: 1.5; }}

  .steps-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px; }}
  .step-box {{ background: var(--stone); border-radius: 16px; padding: 22px; }}
  .step-box b {{ display: block; font-size: 15px; margin-bottom: 6px; }}
  .step-box p {{ font-size: 14px; color: var(--muted); }}

  .rev-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px; }}
  .rev-card {{ background: var(--surface); border: 1px solid var(--line); border-radius: 16px; padding: 22px; display: flex; flex-direction: column; gap: 12px; }}
  .rev-head {{ display: flex; align-items: center; gap: 12px; }}
  .rev-av {{ width: 38px; height: 38px; border-radius: 50%; background: var(--stone); color: var(--ink); font-weight: 700; font-size: 15px; display: flex; align-items: center; justify-content: center; flex-shrink: 0; }}
  .rev-name {{ font-size: 14.5px; font-weight: 650; }}
  .rev-city {{ font-size: 12.5px; color: var(--muted); }}
  .rev-stars {{ display: flex; gap: 4px; }}
  .rev-stars span {{ width: 12px; height: 12px; background: var(--gold); clip-path: polygon(50% 0%,61% 35%,98% 35%,68% 57%,79% 91%,50% 70%,21% 91%,32% 57%,2% 35%,39% 35%); }}
  .rev-text {{ font-size: 14px; color: #2D2C2A; line-height: 1.55; }}

  .faq-list {{ display: grid; gap: 10px; max-width: 760px; }}
  .faq-item {{ background: var(--surface); border: 1px solid var(--line); border-radius: 14px; padding: 16px 20px; }}
  .faq-item summary {{ font-size: 15px; font-weight: 600; cursor: pointer; list-style: none; display: flex; justify-content: space-between; align-items: center; }}
  .faq-item summary::after {{ content: "+"; font-size: 18px; color: var(--muted); font-weight: 400; }}
  .faq-item[open] summary::after {{ content: "−"; }}
  .faq-item p {{ margin-top: 10px; font-size: 14px; color: var(--muted); line-height: 1.55; }}

  .order-wrap {{
    background: var(--surface); border: 1px solid var(--line); border-radius: 22px;
    padding: 36px; display: grid; grid-template-columns: 1fr 1fr; gap: 36px; align-items: center;
  }}
  .order-form {{ display: grid; gap: 12px; }}
  .field label {{ display: block; font-size: 12.5px; font-weight: 600; color: var(--muted); margin-bottom: 5px; }}
  .field input {{
    width: 100%; padding: 13px 14px; border-radius: 10px;
    border: 1px solid var(--line); background: var(--bg); color: var(--ink); font-size: 15px;
    outline: none;
  }}
  .field input:focus {{ border-color: var(--ink); background: #fff; }}
  .form-note {{ font-size: 12px; color: var(--muted); margin-top: 4px; }}
  footer {{ border-top: 1px solid var(--line); padding: 28px 0 40px; font-size: 13px; color: var(--muted); display: flex; justify-content: space-between; flex-wrap: wrap; gap: 12px; }}

  @media (max-width: 860px) {{
    .nav-links {{ display: none; }}
    .hero, .order-wrap {{ grid-template-columns: 1fr; padding: 28px 0 40px; gap: 24px; }}
    .order-wrap {{ padding: 24px 20px; }}
    .ben-grid {{ grid-template-columns: 1fr 1fr; }}
    .steps-grid, .rev-grid {{ grid-template-columns: 1fr; }}
  }}
  @media (max-width: 520px) {{
    .ben-grid {{ grid-template-columns: 1fr; }}
  }}
</style>
</head>
<body>
<header>
  <div class="container nav">
    <a class="logo" href="#">{brand}</a>
    <nav class="nav-links">
      <a href="#benefits">Преимущества</a>
      <a href="#reviews">Отзывы</a>
      <a href="#faq">Вопросы</a>
    </nav>
    <a class="nav-cta" href="#order">{cta}</a>
  </div>
</header>

<main class="container">
  <div class="hero">
    <div>
      <div class="eyebrow"><span class="eyebrow-dot"></span>{eyebrow}</div>
      <h1>{h1}</h1>
      <p class="lead">{sub}</p>
      <div class="price-row">
        <span class="p-new">{safe_pnew}</span>
        <span class="p-old">{safe_pold}</span>
      </div>
      <div class="cta-row">
        <a class="btn-primary" href="#order">{cta}</a>
        <span class="stock-note">Осталось <b id="stock-n">14</b> шт. по текущей цене</span>
      </div>
      <div class="specs">{specs_html}</div>
    </div>
    <div class="hero-card">
      <div class="hero-visual">
        <div>
          <div class="hv-tag">{brand} • Серия 2026</div>
          <div class="hv-title">{_esc(product)}</div>
        </div>
        <div class="hv-metrics">
          <div class="hv-m"><b>4.9 / 5</b><span>418 отзывов</span></div>
          <div class="hv-m"><b>1–3 дня</b><span>Срок доставки</span></div>
        </div>
      </div>
    </div>
  </div>

  <section id="benefits">
    <div class="sec-head">
      <div class="sec-kicker">Почему выбирают нас</div>
      <h2>Продуманные детали без лишних обещаний</h2>
    </div>
    <div class="ben-grid">{ben_html}</div>
  </section>

  <section>
    <div class="sec-head">
      <div class="sec-kicker">Как получить заказ</div>
      <h2>Три простых шага</h2>
    </div>
    <div class="steps-grid">
      <div class="step-box"><b>01. Оставьте заявку</b><p>Укажите имя и контакт для связи — предоплата не требуется.</p></div>
      <div class="step-box"><b>02. Подтвердите доставку</b><p>Менеджер уточнит удобный адрес или пункт выдачи и отправит трек-номер.</p></div>
      <div class="step-box"><b>03. Оплата при получении</b><p>Осмотрите заказ при получении и оплатите картой или наличными.</p></div>
    </div>
  </section>

  <section id="reviews">
    <div class="sec-head">
      <div class="sec-kicker">Опыт покупателей</div>
      <h2>Отзывы после реального использования</h2>
    </div>
    <div class="rev-grid">{rev_html}</div>
  </section>

  <section id="faq">
    <div class="sec-head">
      <div class="sec-kicker">Частые вопросы</div>
      <h2>Условия доставки и гарантии</h2>
    </div>
    <div class="faq-list">{faq_html}</div>
  </section>

  <section id="order">
    <div class="order-wrap">
      <div>
        <div class="sec-kicker">Заказ без предоплаты</div>
        <h2 style="margin-bottom:12px;">Оформить заявку на {_esc(product)}</h2>
        <p style="color:var(--muted);font-size:15px;margin-bottom:18px;">Фиксируем цену <b>{safe_pnew}</b> на момент заявки. Менеджер свяжется в течение 15 минут.</p>
        <div class="price-row" style="margin-bottom:0;">
          <span class="p-new">{safe_pnew}</span>
          <span class="p-old">{safe_pold}</span>
        </div>
      </div>
      <form class="order-form" onsubmit="event.preventDefault();location.href='{safe_url}'+(location.search||'');">
        <div class="field"><label>Ваше имя</label><input placeholder="Например, Алексей" required></div>
        <div class="field"><label>Телефон или Telegram</label><input placeholder="+7 (999) 000-00-00" required></div>
        <button class="btn-primary" type="submit" style="width:100%;margin-top:4px;">{cta}</button>
        <div class="form-note">Нажимая кнопку, вы соглашаетесь с обработкой контактных данных для подтверждения заказа.</div>
      </form>
    </div>
  </section>
</main>

<div class="container">
  <footer>
    <span>© 2026 {brand}. Все права защищены.</span>
    <span>Политика конфиденциальности • Условия возврата</span>
  </footer>
</div>
</body>
</html>"""

    hp = temp_path(f"mb_landing_{uuid.uuid4().hex[:8]}.html")
    with open(hp, "w", encoding="utf-8") as f:
        f.write(html_code)
    return {"html_path": hp, "h1": h1, "badge": eyebrow, "benefits": [b[0] for b in benefits_list]}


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
