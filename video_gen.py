import io
import html as html_lib
import base64
import random
import asyncio
import concurrent.futures
import zipfile

import cv2
import edge_tts
import gtts
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

if not hasattr(Image, "ANTIALIAS"):
    Image.ANTIALIAS = Image.Resampling.LANCZOS

from moviepy.editor import VideoFileClip, ImageClip, CompositeVideoClip, AudioFileClip
from moviepy.audio.fx.all import volumex
from moviepy.video.fx.all import resize, speedx, colorx
from proglog import ProgressBarLogger

from config import (
    whisper_client,
    ask_pollinations,
    ask_pollinations_vision,
    generate_ai_image_bytes,
    temp_path,
    safe_remove,
    logger,
)
from image_gen import load_font, _wrap_text_to_width, compute_file_md5

# ---------- ЯЗЫКИ И ГОЛОСА ----------

LANG_MAP = {
    "russian": "ru", "русский": "ru", "рус": "ru", "ru": "ru",
    "english": "en", "английский": "en", "англ": "en", "en": "en",
    "spanish": "es", "испанский": "es", "исп": "es", "es": "es",
    "french": "fr", "французский": "fr", "фран": "fr", "fr": "fr",
    "german": "de", "немецкий": "de", "нем": "de", "de": "de",
    "italian": "it", "итальянский": "it", "итал": "it", "it": "it",
    "portuguese": "pt", "португальский": "pt", "порт": "pt", "pt": "pt",
    "arabic": "ar", "арабский": "ar", "араб": "ar", "ar": "ar",
    "chinese": "zh-CN", "китайский": "zh-CN", "кит": "zh-CN", "zh-CN": "zh-CN",
    "japanese": "ja", "японский": "ja", "япон": "ja", "ja": "ja",
    "korean": "ko", "корейский": "ko", "кор": "ko", "ko": "ko",
    "turkish": "tr", "турецкий": "tr", "тур": "tr", "tr": "tr",
    "ukrainian": "uk", "украинский": "uk", "укр": "uk", "uk": "uk",
    "polish": "pl", "польский": "pl", "пол": "pl", "pl": "pl",
}

EDGE_VOICE_MAP = {
    "ru": "ru-RU-DmitryNeural",
    "en": "en-US-ChristopherNeural",
    "es": "es-ES-AlvaroNeural",
    "fr": "fr-FR-HenriNeural",
    "de": "de-DE-ConradNeural",
    "it": "it-IT-DiegoNeural",
    "pt": "pt-BR-AntonioNeural",
    "tr": "tr-TR-AhmetNeural",
    "uk": "uk-UA-OstapNeural",
    "pl": "pl-PL-MarekNeural",
    "ar": "ar-SA-HamedNeural",
    "zh-CN": "zh-CN-YunxiNeural",
    "ja": "ja-JP-KeitaNeural",
    "ko": "ko-KR-InJoonNeural",
}

EDGE_FEMALE_VOICE_MAP = {
    "ru": "ru-RU-SvetlanaNeural",
    "en": "en-US-AriaNeural",
    "es": "es-ES-ElviraNeural",
    "fr": "fr-FR-DeniseNeural",
    "de": "de-DE-KatjaNeural",
    "tr": "tr-TR-EmelNeural",
    "pl": "pl-PL-ZofiaNeural",
    "it": "it-IT-ElsaNeural",
    "pt": "pt-BR-FranciscaNeural",
    "uk": "uk-UA-PolinaNeural",
}

HUMAN_AI_VOICES = {
    "male": "ash",
    "female": "coral",
    "ash": "ash",
    "onyx": "onyx",
    "verse": "verse",
    "coral": "coral",
    "nova": "nova",
    "sage": "sage",
    "alloy": "alloy",
    "ballad": "ballad",
}

HUMAN_AI_STYLE_PROMPTS = {
    "natural": (
        "Voice Affect: Authentic, warm, conversational real human speaker. "
        "Tone: Natural, relaxed, genuine, zero robotic cadence. "
        "Pacing: Natural human rhythm with subtle micro-pauses and realistic breathing. "
        "Delivery: Speak as a real person recording a voice message or UGC video on an iPhone."
    ),
    "promo": (
        "Voice Affect: Confident, charismatic commercial voiceover artist. "
        "Tone: Engaging, trustworthy, persuasive, crisp articulation. "
        "Pacing: Dynamic and clear, emphasizing key benefits naturally."
    ),
    "energy": (
        "Voice Affect: Energetic, upbeat short-form creator for TikTok and Reels. "
        "Tone: Enthusiastic, lively, punchy hooks with genuine excitement. "
        "Pacing: Brisk, engaging, conversational."
    ),
    "calm": (
        "Voice Affect: Calm, composed, empathetic expert narrator. "
        "Tone: Reassuring, clear, warm and authoritative. "
        "Pacing: Measured, smooth, easy to listen to."
    ),
}

_LANG_NAME_FOR_TTS = {
    "ru": "Russian", "en": "English", "es": "Spanish", "fr": "French",
    "de": "German", "it": "Italian", "pt": "Portuguese", "tr": "Turkish",
    "uk": "Ukrainian", "pl": "Polish", "ar": "Arabic", "zh-CN": "Chinese",
    "ja": "Japanese", "ko": "Korean",
}


def _split_tts_chunks(text: str, max_chars: int = 720) -> list[str]:
    import re as _re
    if len(text) <= max_chars:
        return [text]
    parts = _re.split(r"(?<=[.!?…\n])\s+", text)
    chunks: list[str] = []
    cur = ""
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if len(cur) + len(p) + 1 <= max_chars:
            cur = f"{cur} {p}".strip() if cur else p
        else:
            if cur:
                chunks.append(cur)
            if len(p) > max_chars:
                for i in range(0, len(p), max_chars):
                    chunks.append(p[i:i + max_chars].strip())
                cur = ""
            else:
                cur = p
    if cur:
        chunks.append(cur)
    return chunks or [text[:max_chars]]


def _generate_speech_human_ai(
    text: str,
    lang_code: str,
    output_file: str,
    gender: str = "male",
    style: str = "natural",
    voice_preset: str = "",
) -> bool:
    """Бесплатная человеческая ИИ-озвучка (OpenAI GPT-4o-mini-TTS через openai.fm) с живой интонацией."""
    import requests as _req

    vkey = (voice_preset or "").strip().lower()
    voice = HUMAN_AI_VOICES.get(vkey) or HUMAN_AI_VOICES.get(gender, "ash")
    lang_en = _LANG_NAME_FOR_TTS.get(lang_code, "Russian")
    base_prompt = HUMAN_AI_STYLE_PROMPTS.get((style or "natural").strip().lower(), HUMAN_AI_STYLE_PROMPTS["natural"])
    full_prompt = f"Language: Native {lang_en} pronunciation without foreign accent. {base_prompt}"
    vibe_map = {"natural": "Friendly", "promo": "Confident", "energy": "Enthusiastic", "calm": "Calm"}
    vibe = vibe_map.get((style or "natural").strip().lower(), "Friendly")

    chunks = _split_tts_chunks(text, max_chars=720)[:6]
    audio_parts: list[bytes] = []
    for ch in chunks:
        r = _req.post(
            "https://www.openai.fm/api/generate",
            data={"input": ch, "prompt": full_prompt, "voice": voice, "vibe": vibe},
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
                "Origin": "https://www.openai.fm",
                "Referer": "https://www.openai.fm/",
            },
            timeout=18,
        )
        ct = (r.headers.get("content-type") or "").lower()
        if r.status_code != 200 or len(r.content) < 1500 or ("audio" not in ct and "octet-stream" not in ct):
            logger.warning("Human AI TTS (openai.fm) rejected: status=%s ct=%s len=%d", r.status_code, ct, len(r.content))
            return False
        audio_parts.append(r.content)

    with open(output_file, "wb") as f:
        for part in audio_parts:
            f.write(part)
    return True


def _resolve_tts_lang(target_lang: str) -> str:
    tl = (target_lang or "").lower().strip()
    if tl in LANG_MAP:
        return LANG_MAP[tl]
    for key, code in LANG_MAP.items():
        if key in tl or tl in key:
            return code
    return "en"


async def _generate_speech_edge(text: str, voice: str, output_file: str, rate: str = "+0%", timeout: float = 18.0):
    communicate = edge_tts.Communicate(text, voice, rate=rate)
    await asyncio.wait_for(communicate.save(output_file), timeout=timeout)


def synthesize_speech(
    text: str,
    lang_code: str,
    output_file: str,
    gender: str = "male",
    rate: str = "+0%",
    voice_override: str | None = None,
    style: str = "natural",
    voice_preset: str = "",
) -> str:
    """Генерирует живую человеческую ИИ-озвучку: 1) OpenAI GPT-4o Human TTS -> 2) Edge MultilingualNeural HD -> 3) Edge Neural -> 4) gTTS."""
    import re as _re
    clean_text = _re.sub(r"[\U00010000-\U0010ffff]", "", (text or "")).strip()[:5000]
    if not _re.search(r"[A-Za-zА-Яа-яЁё0-9]", clean_text):
        raise ValueError("Недостаточно распознаваемого текста для озвучки")

    # 1. Приоритет: живой человеческий ИИ-голос (OpenAI GPT-4o-mini-TTS через openai.fm)
    if not voice_override:
        try:
            if _generate_speech_human_ai(
                clean_text,
                lang_code,
                output_file,
                gender=gender,
                style=style,
                voice_preset=voice_preset,
            ):
                return "ai_human"
        except Exception as e:
            logger.warning("Human AI TTS failed (%s: %s), falling back to Edge Multilingual HD", type(e).__name__, e)

    # 2. Резерв #1: Edge MultilingualNeural HD (звучит намного естественнее обычных голосов и стабильно отвечает)
    if voice_override:
        edge_candidates = [voice_override]
    else:
        hd_multi = "en-US-AvaMultilingualNeural" if gender == "female" else "en-US-AndrewMultilingualNeural"
        native = (
            EDGE_FEMALE_VOICE_MAP.get(lang_code, EDGE_VOICE_MAP.get(lang_code, "en-US-AriaNeural"))
            if gender == "female"
            else EDGE_VOICE_MAP.get(lang_code, "en-US-ChristopherNeural")
        )
        edge_candidates = [hd_multi, native] if native != hd_multi else [hd_multi]

    for v in edge_candidates:
        try:
            def _run_edge(v_name=v):
                asyncio.run(_generate_speech_edge(clean_text, v_name, output_file, rate=rate, timeout=18.0))

            try:
                asyncio.get_running_loop()
                in_running_loop = True
            except RuntimeError:
                in_running_loop = False

            if in_running_loop:
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                    ex.submit(_run_edge).result(timeout=22)
            else:
                _run_edge()
            return "edge_hd" if "Multilingual" in v else "edge"
        except Exception as e:
            logger.warning("Edge-TTS (%s) failed (%s: %s)", v, type(e).__name__, e)

    # 3. Аварийный фолбэк: gTTS
    tts = gtts.gTTS(text=clean_text, lang=lang_code)
    tts.save(output_file)
    return "gtts"


def _seg(seg, key, default=0):
    try:
        return seg.get(key, default)
    except AttributeError:
        val = getattr(seg, key, default)
        return default if val is None else val


def _safe_delete(bot, chat_id: int, message_id: int):
    try:
        bot.delete_message(chat_id, message_id)
    except Exception:
        pass


def _safe_edit(bot, chat_id: int, message_id: int, text: str, **kwargs):
    try:
        bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=text, **kwargs)
    except Exception:
        pass


def _fmt_srt_time(s: float) -> str:
    h = int(s // 3600)
    m = int((s % 3600) // 60)
    sec = int(s % 60)
    ms = int((s - int(s)) * 1000)
    return f"{h:02d}:{m:02d}:{sec:02d},{ms:03d}"


def _render_caption_overlay(
    text: str,
    width: int,
    height: int,
    add_gradient: bool = False,
    add_pill: bool = False,
    font_ratio: float = 0.065,
    style: str = "cinema",
) -> Image.Image:
    """
    Создает прозрачный RGBA-слой с текстом.
    Стили:
      - 'cinema': белый шрифт + полупрозрачная тёмная плашка
      - 'tiktok': крупный ярко-жёлтый/белый КАПС + толстая чёрная обводка и тень (Reels/Shorts)
      - 'neon':   циановое неоновое свечение + чёткий белый текст
    """
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    display_text = text.strip().upper() if style == "tiktok" else text.strip()
    ratio = font_ratio * 1.15 if style == "tiktok" else font_ratio
    fs = min(max(int(width * ratio), 26), 104)
    font = load_font(fs, is_bold=True)
    draw = ImageDraw.Draw(overlay)

    max_w = int(width * 0.86)
    lines = _wrap_text_to_width(draw, display_text, font, max_w)
    line_spacing = int(fs * 0.24)
    metrics = []
    max_line_w = 0
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        lw = bbox[2] - bbox[0]
        lh = max(fs, bbox[3] - bbox[1])
        metrics.append((line, lw, lh))
        max_line_w = max(max_line_w, lw)

    total_h = sum(m[2] for m in metrics) + line_spacing * max(0, len(metrics) - 1)
    bottom_margin = max(48, int(height * (0.12 if style == "tiktok" else 0.07)))
    start_y = max(20, height - total_h - bottom_margin)

    if add_gradient:
        grad_h = min(height, max(int(height * 0.30), total_h + bottom_margin + 60))
        grad = Image.new("L", (1, height), color=0)
        gy0 = height - grad_h
        for y in range(gy0, height):
            grad.putpixel((0, y), int(215 * ((y - gy0) / max(1, grad_h))))
        black = Image.new("RGBA", (width, height), (0, 0, 0, 255))
        overlay.paste(black, mask=grad.resize((width, height)))
        draw = ImageDraw.Draw(overlay)

    if add_pill and style == "cinema":
        pad_x = max(22, int(fs * 0.5))
        pad_y = max(14, int(fs * 0.32))
        px1 = max(16, (width - max_line_w) / 2 - pad_x)
        px2 = min(width - 16, (width + max_line_w) / 2 + pad_x)
        py1 = max(10, start_y - pad_y)
        py2 = min(height - 10, start_y + total_h + pad_y)
        draw.rounded_rectangle([px1, py1, px2, py2], radius=max(16, fs // 2), fill=(0, 0, 0, 175))

    if style == "neon":
        glow_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        gdraw = ImageDraw.Draw(glow_layer)
        yc = start_y
        for line, lw, lh in metrics:
            gdraw.text(((width - lw) / 2, yc), line, fill=(0, 238, 255, 255), font=font, stroke_width=max(4, fs // 10), stroke_fill=(0, 195, 255, 255))
            yc += lh + line_spacing
        glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=max(6, fs // 8)))
        overlay = Image.alpha_composite(overlay, glow_layer)
        draw = ImageDraw.Draw(overlay)

    stroke_w = max(4, fs // 10) if style == "tiktok" else max(2, fs // 16)
    text_fill = "#FFE600" if style == "tiktok" else "white"
    y_cursor = start_y
    for line, lw, lh in metrics:
        x = (width - lw) / 2
        if style == "tiktok":
            draw.text((x + 4, y_cursor + 5), line, fill=(0, 0, 0, 200), font=font, stroke_width=stroke_w, stroke_fill=(0, 0, 0, 200))
        draw.text((x, y_cursor), line, fill=text_fill, font=font, stroke_width=stroke_w, stroke_fill="black")
        y_cursor += lh + line_spacing

    return overlay


class TelegramProgressLogger(ProgressBarLogger):
    def __init__(self, bot, chat_id, message_id):
        super().__init__()
        self.bot = bot
        self.chat_id = chat_id
        self.message_id = message_id
        self.last_percent = -10

    def bars_callback(self, bar, attr, value, old_value=None):
        if attr == "index":
            total = self.bars[bar].get("total", 0)
            if total > 0:
                percent = int((value / total) * 100)
                if percent >= self.last_percent + 20:
                    self.last_percent = percent
                    _safe_edit(self.bot, self.chat_id, self.message_id, f"⏳ Обработка видео... ({percent}%)")


# ---------- УНИКАЛИЗАЦИЯ С ОТЧЕТОМ MD5 ----------

def process_pure_photo(message, bot, level: str = "medium") -> bool:
    status = bot.reply_to(message, "🧠 Уникализирую фото и очищаю EXIF...")
    ip = temp_path(f"pure_in_{message.message_id}.jpg")
    op = temp_path(f"pure_out_{message.message_id}.jpg")
    try:
        file_info = bot.get_file(message.photo[-1].file_id)
        downloaded = bot.download_file(file_info.file_path)
        with open(ip, "wb") as f:
            f.write(downloaded)

        old_md5 = compute_file_md5(ip)[:12]

        with Image.open(ip) as src:
            img = src.convert("RGBA")

        w, h = img.size
        if level == "hard":
            scale = random.uniform(1.015, 1.03)
            noise_amp = 6
            angle = random.uniform(-0.8, 0.8)
            img = img.rotate(angle, resample=Image.Resampling.BICUBIC, expand=False)
        elif level == "light":
            scale = random.uniform(1.003, 1.007)
            noise_amp = 2
        else:
            scale = random.uniform(1.006, 1.014)
            noise_amp = 4

        img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
        img = img.resize((w, h), Image.Resampling.LANCZOS)

        img = ImageEnhance.Color(img).enhance(random.uniform(1.02, 1.07))
        img = ImageEnhance.Contrast(img).enhance(random.uniform(1.01, 1.05))
        img = ImageEnhance.Brightness(img).enhance(random.uniform(1.005, 1.03))

        img_array = np.array(img, dtype=np.int16)
        noise = np.random.randint(-noise_amp, noise_amp + 1, img_array.shape, dtype=np.int16)
        img_array = np.clip(img_array + noise, 0, 255).astype(np.uint8)
        img = Image.fromarray(img_array, mode="RGBA")

        draw = ImageDraw.Draw(img)
        for _ in range(24):
            x = random.randint(0, max(0, w - 1))
            y = random.randint(0, max(0, h - 1))
            draw.point((x, y), fill=(random.randint(0, 255), random.randint(0, 255), random.randint(0, 255), 90))

        # Сохранение без EXIF
        img.convert("RGB").save(op, "JPEG", quality=random.randint(89, 95))
        new_md5 = compute_file_md5(op)[:12]

        _safe_delete(bot, message.chat.id, status.message_id)
        with open(op, "rb") as photo_f:
            bot.send_photo(
                message.chat.id,
                photo_f,
                caption=(
                    f"✅ <b>Фото уникализировано!</b> (EXIF очищен)\n"
                    f"🔑 MD5: <code>{old_md5}</code> → <code>{new_md5}</code>"
                ),
                parse_mode="HTML",
            )
        return True
    except Exception as e:
        logger.error("process_pure_photo error: %s", e)
        _safe_edit(bot, message.chat.id, status.message_id, f"❌ Ошибка уникализации фото: {e}")
        return False
    finally:
        safe_remove(ip, op)


def process_pure_video(message, bot) -> bool:
    status = bot.reply_to(message, "🧠 Уникализирую видео без кропа...")
    ip = temp_path(f"pure_in_{message.message_id}.mp4")
    op = temp_path(f"pure_out_{message.message_id}.mp4")
    src_clip = None
    out_clip = None
    try:
        file_info = bot.get_file(message.video.file_id)
        downloaded = bot.download_file(file_info.file_path)
        with open(ip, "wb") as f:
            f.write(downloaded)

        old_md5 = compute_file_md5(ip)[:12]
        src_clip = VideoFileClip(ip)
        out_clip = src_clip.fx(speedx, random.uniform(1.01, 1.02))
        out_clip = out_clip.fx(colorx, random.uniform(1.02, 1.05))
        if out_clip.audio:
            out_clip = out_clip.set_audio(out_clip.audio.fx(volumex, random.uniform(1.01, 1.05)))
        out_clip = out_clip.set_fps(29.97 if random.choice([True, False]) else 30)

        out_clip.write_videofile(
            op,
            codec="libx264",
            audio_codec="aac",
            bitrate="3500k",
            preset="fast",
            logger=TelegramProgressLogger(bot, message.chat.id, status.message_id),
        )
        new_md5 = compute_file_md5(op)[:12]

        _safe_delete(bot, message.chat.id, status.message_id)
        with open(op, "rb") as vid_f:
            bot.send_video(
                message.chat.id,
                vid_f,
                caption=(
                    f"✅ <b>Видео уникализировано!</b>\n"
                    f"🔑 MD5: <code>{old_md5}</code> → <code>{new_md5}</code>"
                ),
                parse_mode="HTML",
            )
        return True
    except Exception as e:
        logger.error("process_pure_video error: %s", e)
        _safe_edit(bot, message.chat.id, status.message_id, f"❌ Ошибка уникализации видео: {e}")
        return False
    finally:
        for c in (out_clip, src_clip):
            if c is not None:
                try:
                    c.close()
                except Exception:
                    pass
        safe_remove(ip, op)



# ---------- ИИ ВИДЕО И ФОТО ----------

def process_ai_photo(message, bot):
    status = bot.reply_to(message, "🧠 ИИ анализирует фото...")
    ip = temp_path(f"ai_in_{message.message_id}.jpg")
    try:
        file_info = bot.get_file(message.photo[-1].file_id)
        downloaded = bot.download_file(file_info.file_path)
        with open(ip, "wb") as f:
            f.write(downloaded)

        b64 = base64.b64encode(downloaded).decode("utf-8")
        prompt = (
            "Посмотри на изображение и придумай ровно 3 коротких цепляющих рекламных заголовка на русском "
            "(до 5 слов каждый). Выведи только 3 строки, без нумерации, кавычек и пояснений."
        )
        resp_text = ask_pollinations_vision(prompt, b64, max_tokens=180)
        if resp_text.startswith("ERROR"):
            raise RuntimeError(resp_text)

        texts = [t.strip("1234567890. -*•\"'«»") for t in resp_text.strip().splitlines() if t.strip()]
        texts = [t for t in texts if t][:3]
        if not texts:
            raise RuntimeError("ИИ не вернул варианты заголовков")

        _safe_delete(bot, message.chat.id, status.message_id)
        return texts, ip
    except Exception as e:
        logger.error("process_ai_photo error: %s", e)
        safe_remove(ip)
        _safe_edit(bot, message.chat.id, status.message_id, f"❌ Ошибка Vision ИИ: {e}")
        return None, None


def process_ai_video(message, bot) -> bool:
    status = bot.reply_to(message, "🧠 ИИ анализирует видео...")
    ip = temp_path(f"ai_in_{message.message_id}.mp4")
    op = temp_path(f"ai_out_{message.message_id}.mp4")
    png = temp_path(f"ovl_{message.message_id}.png")
    src_clip = None
    final = None
    try:
        file_info = bot.get_file(message.video.file_id)
        downloaded = bot.download_file(file_info.file_path)
        with open(ip, "wb") as f:
            f.write(downloaded)

        src_clip = VideoFileClip(ip)
        frame = src_clip.get_frame(max(0.0, src_clip.duration / 2))
        bio = io.BytesIO()
        Image.fromarray(frame).save(bio, "JPEG", quality=85)
        b64 = base64.b64encode(bio.getvalue()).decode("utf-8")

        prompt = (
            "Посмотри на кадр из видео и придумай 1 короткий кликбейтный заголовок на русском (до 4 слов). "
            "Выведи ТОЛЬКО заголовок, без кавычек и пояснений."
        )
        hook = ask_pollinations_vision(prompt, b64, max_tokens=60)
        if hook.startswith("ERROR"):
            raise RuntimeError(hook)
        hook = hook.strip().splitlines()[0].strip(" \"'«»*#.-")

        clip = src_clip.fx(speedx, random.uniform(1.03, 1.07))
        resized = clip.fx(resize, 1.05)
        rw, rh = resized.size
        clip = resized.crop(
            x1=int(rw * 0.025),
            y1=int(rh * 0.025),
            x2=int(rw * 0.975),
            y2=int(rh * 0.975),
        )
        if clip.audio:
            clip = clip.set_audio(clip.audio.fx(volumex, random.uniform(0.95, 1.05)))
        clip = clip.fx(colorx, random.uniform(0.96, 1.05)).set_fps(random.choice([25, 29.97, 30]))

        overlay = _render_caption_overlay(hook, clip.w, clip.h, add_gradient=True, font_ratio=0.07)
        overlay.save(png)

        txt_clip = ImageClip(png, transparent=True).set_duration(clip.duration).set_position(("center", "bottom"))
        final = CompositeVideoClip([clip, txt_clip])

        final.write_videofile(
            op,
            codec="libx264",
            audio_codec="aac",
            bitrate="3000k",
            preset="fast",
            logger=TelegramProgressLogger(bot, message.chat.id, status.message_id),
        )

        _safe_delete(bot, message.chat.id, status.message_id)
        with open(op, "rb") as vid_f:
            bot.send_video(
                message.chat.id,
                vid_f,
                caption=f"✅ <b>Готово!</b>\n🔥 Хук: <i>«{html_lib.escape(hook)}»</i>",
                parse_mode="HTML",
            )
        return True
    except Exception as e:
        logger.error("process_ai_video error: %s", e)
        _safe_edit(bot, message.chat.id, status.message_id, f"❌ Ошибка ИИ-видео: {e}")
        return False
    finally:
        for c in (final, src_clip):
            if c is not None:
                try:
                    c.close()
                except Exception:
                    pass
        safe_remove(ip, op, png)


# ---------- АВТО-СУБТИТРЫ PRO (3 СТИЛЯ) ----------

def process_subtitles(message, bot, style: str = "tiktok") -> bool:
    style_labels = {"tiktok": "⚡ TikTok Bold", "cinema": "🎬 Кино", "neon": "✨ Неон"}
    status = bot.reply_to(message, f"⏳ Распознаю речь для субтитров ({style_labels.get(style, style)})...")
    ip = temp_path(f"sub_in_{message.message_id}.mp4")
    op = temp_path(f"sub_out_{message.message_id}.mp4")
    audio_path = temp_path(f"sub_audio_{message.message_id}.mp3")
    clip = None
    final = None
    sub_clips = []
    try:
        file_info = bot.get_file(message.video.file_id)
        downloaded = bot.download_file(file_info.file_path)
        with open(ip, "wb") as f:
            f.write(downloaded)

        clip = VideoFileClip(ip)
        if not clip.audio:
            _safe_edit(bot, message.chat.id, status.message_id, "❌ В видео нет звуковой дорожки.")
            return False

        clip.audio.write_audiofile(audio_path, logger=None)
        with open(audio_path, "rb") as audio_file:
            transcription = whisper_client.audio.transcriptions.create(
                model="whisper-large-v3",
                file=audio_file,
                response_format="verbose_json",
            )

        segments = getattr(transcription, "segments", None) or []
        if not segments:
            _safe_edit(bot, message.chat.id, status.message_id, "❌ Не удалось распознать речь в видео.")
            return False

        _safe_edit(bot, message.chat.id, status.message_id, f"🔤 Рендерю субтитры ({len(segments)} фраз)...")

        for segment in segments:
            start = max(0.0, float(_seg(segment, "start", 0)))
            end = min(float(clip.duration), float(_seg(segment, "end", start + 1.0)))
            txt = (_seg(segment, "text", "") or "").strip()
            if not txt or end <= start:
                continue

            rgba_img = _render_caption_overlay(
                txt,
                clip.w,
                clip.h,
                add_gradient=False,
                add_pill=(style == "cinema"),
                font_ratio=0.056,
                style=style,
            )
            sc = ImageClip(np.array(rgba_img), ismask=False).set_start(start).set_end(end)
            sub_clips.append(sc)

        if not sub_clips:
            _safe_edit(bot, message.chat.id, status.message_id, "❌ Не удалось сформировать субтитры.")
            return False

        final = CompositeVideoClip([clip, *sub_clips])
        final.write_videofile(
            op,
            codec="libx264",
            audio_codec="aac",
            preset="fast",
            logger=TelegramProgressLogger(bot, message.chat.id, status.message_id),
        )

        _safe_delete(bot, message.chat.id, status.message_id)
        with open(op, "rb") as vid_f:
            bot.send_video(
                message.chat.id,
                vid_f,
                caption=f"✅ <b>Субтитры наложены!</b> ({style_labels.get(style, style)})",
                parse_mode="HTML",
            )
        return True
    except Exception as e:
        logger.error("process_subtitles error: %s", e)
        _safe_edit(bot, message.chat.id, status.message_id, f"❌ Ошибка субтитров: {e}")
        return False
    finally:
        for c in [final, *sub_clips, clip]:
            if c is not None:
                try:
                    c.close()
                except Exception:
                    pass
        safe_remove(audio_path, ip, op)


# ---------- ТРАНСКРИБАЦИЯ (VOICE / AUDIO / VIDEO -> ТЕКСТ + .SRT) ----------

def transcribe_media_file(file_bytes: bytes, filename: str) -> tuple[str, str]:
    """Распознает речь через Whisper Large v3. Возвращает (полный_текст, содержимое_srt)."""
    in_path = temp_path(f"stt_{random.randint(10000, 99999)}_{filename}")
    audio_path = temp_path(f"stt_aud_{random.randint(10000, 99999)}.mp3")
    clip = None
    try:
        with open(in_path, "wb") as f:
            f.write(file_bytes)

        target_path = in_path
        if filename.lower().endswith((".mp4", ".mov", ".mkv", ".webm")):
            clip = VideoFileClip(in_path)
            if not clip.audio:
                raise RuntimeError("В видео нет звуковой дорожки")
            clip.audio.write_audiofile(audio_path, logger=None)
            target_path = audio_path

        with open(target_path, "rb") as af:
            tr = whisper_client.audio.transcriptions.create(
                model="whisper-large-v3",
                file=af,
                response_format="verbose_json",
            )

        full_text = (getattr(tr, "text", "") or "").strip()
        segments = getattr(tr, "segments", None) or []
        srt_lines = []
        for idx, seg in enumerate(segments, 1):
            st = _fmt_srt_time(float(_seg(seg, "start", 0)))
            en = _fmt_srt_time(float(_seg(seg, "end", 0)))
            tx = (_seg(seg, "text", "") or "").strip()
            if tx:
                srt_lines.append(f"{idx}\n{st} --> {en}\n{tx}\n")

        return full_text, "\n".join(srt_lines)
    finally:
        if clip is not None:
            try:
                clip.close()
            except Exception:
                pass
        safe_remove(in_path, audio_path)


def apply_custom_text_to_video(message, bot, text: str, file_id: str) -> bool:
    status = bot.reply_to(message, "⏳ Накладываю текст на видео...")
    ip = temp_path(f"txt_in_{message.message_id}.mp4")
    op = temp_path(f"txt_out_{message.message_id}.mp4")
    png = temp_path(f"txt_ovl_{message.message_id}.png")
    clip = None
    final = None
    try:
        file_info = bot.get_file(file_id)
        downloaded = bot.download_file(file_info.file_path)
        with open(ip, "wb") as f:
            f.write(downloaded)

        clip = VideoFileClip(ip)
        overlay = _render_caption_overlay(text, clip.w, clip.h, add_gradient=True, font_ratio=0.068)
        overlay.save(png)

        txt_clip = ImageClip(png, transparent=True).set_duration(clip.duration).set_position(("center", "bottom"))
        final = CompositeVideoClip([clip, txt_clip])
        final.write_videofile(
            op,
            codec="libx264",
            audio_codec="aac",
            preset="fast",
            logger=TelegramProgressLogger(bot, message.chat.id, status.message_id),
        )

        _safe_delete(bot, message.chat.id, status.message_id)
        with open(op, "rb") as vid_f:
            bot.send_video(message.chat.id, vid_f, caption="✅ <b>Текст наложен!</b>", parse_mode="HTML")
        return True
    except Exception as e:
        logger.error("apply_custom_text_to_video error: %s", e)
        _safe_edit(bot, message.chat.id, status.message_id, f"❌ Ошибка наложения на видео: {e}")
        return False
    finally:
        for c in (final, clip):
            if c is not None:
                try:
                    c.close()
                except Exception:
                    pass
        safe_remove(ip, op, png)


# ---------- ДУБЛЯЖ ----------

def process_dubbing(message, bot, target_lang: str) -> bool:
    safe_lang = html_lib.escape(target_lang)
    status = bot.reply_to(message, f"⏳ Готовлю дубляж на <b>{safe_lang}</b>...", parse_mode="HTML")
    ip = temp_path(f"dub_in_{message.message_id}.mp4")
    op = temp_path(f"dub_out_{message.message_id}.mp4")
    src_audio = temp_path(f"dub_audio_{message.message_id}.mp3")
    voice_audio = temp_path(f"dub_voice_{message.message_id}.mp3")
    clip = None
    new_audio = None
    final = None

    try:
        file_info = bot.get_file(message.video.file_id)
        downloaded = bot.download_file(file_info.file_path)
        with open(ip, "wb") as f:
            f.write(downloaded)

        clip = VideoFileClip(ip)
        if not clip.audio:
            _safe_edit(bot, message.chat.id, status.message_id, "❌ В видео нет звуковой дорожки — дубляж невозможен.")
            return False

        clip.audio.write_audiofile(src_audio, logger=None)

        with open(src_audio, "rb") as audio_file:
            transcription = whisper_client.audio.transcriptions.create(
                model="whisper-large-v3",
                file=audio_file,
                response_format="verbose_json",
            )
        original_text = (getattr(transcription, "text", "") or "").strip()
        if not original_text:
            _safe_edit(bot, message.chat.id, status.message_id, "❌ Не удалось распознать речь в видео.")
            return False

        _safe_edit(bot, message.chat.id, status.message_id, f"🌐 Перевожу на <b>{safe_lang}</b>...", parse_mode="HTML")
        prompt = (
            f"Переведи следующий текст на язык «{target_lang}». "
            f"Сохрани смысл, динамику и интонацию для озвучки видео. "
            f"Выведи ТОЛЬКО перевод, без комментариев и кавычек:\n\n{original_text}"
        )
        translated = ask_pollinations(prompt, max_tokens=2000)
        if translated.startswith("ERROR"):
            raise RuntimeError(translated)
        translated = translated.strip()
        if not translated:
            raise RuntimeError("Перевод пустой")

        _safe_edit(bot, message.chat.id, status.message_id, "🎙️ Генерирую нейросетевую озвучку...")
        lang_code = _resolve_tts_lang(target_lang)
        synthesize_speech(translated, lang_code, voice_audio)

        _safe_edit(bot, message.chat.id, status.message_id, "🎬 Собираю финальное видео...")
        new_audio = AudioFileClip(voice_audio)
        if new_audio.duration > clip.duration:
            new_audio = new_audio.subclip(0, clip.duration)

        final = clip.set_audio(new_audio)
        final.write_videofile(
            op,
            codec="libx264",
            audio_codec="aac",
            bitrate="3000k",
            preset="fast",
            logger=TelegramProgressLogger(bot, message.chat.id, status.message_id),
        )

        _safe_delete(bot, message.chat.id, status.message_id)
        with open(op, "rb") as vid_f:
            bot.send_video(
                message.chat.id,
                vid_f,
                caption=f"✅ <b>Дубляж готов!</b>\n🌐 Язык: <b>{safe_lang}</b>",
                parse_mode="HTML",
            )
        return True
    except Exception as e:
        logger.error("process_dubbing error: %s", e)
        _safe_edit(bot, message.chat.id, status.message_id, f"❌ Ошибка дубляжа: {e}")
        return False
    finally:
        for c in (final, new_audio, clip):
            if c is not None:
                try:
                    c.close()
                except Exception:
                    pass
        safe_remove(ip, op, src_audio, voice_audio)


# ---------- МУЛЬТИ-УНИКАЛИЗАТОР (1 -> N УНИКАЛЬНЫХ КОПИЙ В ZIP) ----------

def _make_unique_photo_variant(src_img: Image.Image, out_path: str, idx: int, allow_mirror: bool = False) -> str:
    img = src_img.convert("RGBA")
    w, h = img.size
    if allow_mirror and idx % 2 == 1:
        img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)

    angle = random.uniform(-1.1, 1.1)
    img = img.rotate(angle, resample=Image.Resampling.BICUBIC, expand=False)

    crop_pct = random.uniform(0.008, 0.022)
    dx, dy = int(w * crop_pct), int(h * crop_pct)
    if w - 2 * dx > 40 and h - 2 * dy > 40:
        img = img.crop((dx, dy, w - dx, h - dy)).resize((w, h), Image.Resampling.LANCZOS)

    img = ImageEnhance.Color(img).enhance(random.uniform(0.95, 1.09))
    img = ImageEnhance.Contrast(img).enhance(random.uniform(0.96, 1.07))
    img = ImageEnhance.Brightness(img).enhance(random.uniform(0.97, 1.05))

    arr = np.array(img, dtype=np.int16)
    noise = np.random.randint(-5, 6, arr.shape, dtype=np.int16)
    arr = np.clip(arr + noise, 0, 255).astype(np.uint8)
    img = Image.fromarray(arr, mode="RGBA")

    draw = ImageDraw.Draw(img)
    for _ in range(30):
        draw.point(
            (random.randint(0, max(0, w - 1)), random.randint(0, max(0, h - 1))),
            fill=(random.randint(0, 255), random.randint(0, 255), random.randint(0, 255), 80),
        )

    img.convert("RGB").save(out_path, "JPEG", quality=random.randint(87, 95))
    return compute_file_md5(out_path)[:10]


def process_multi_unique_photo(message, bot, copies: int = 5, allow_mirror: bool = False) -> bool:
    copies = max(2, min(10, int(copies)))
    status = bot.reply_to(message, f"📦 Генерирую <b>{copies}</b> уникальных копий фото...", parse_mode="HTML")
    ip = temp_path(f"muniq_in_{message.message_id}.jpg")
    zip_out = temp_path(f"unique_pack_{copies}x_{message.message_id}.zip")
    variant_paths = []
    try:
        downloaded = bot.download_file(bot.get_file(message.photo[-1].file_id).file_path)
        with open(ip, "wb") as f:
            f.write(downloaded)
        orig_md5 = compute_file_md5(ip)[:10]

        hashes = []
        with Image.open(ip) as src:
            src_copy = src.copy()

        with zipfile.ZipFile(zip_out, "w", zipfile.ZIP_DEFLATED) as zf:
            for i in range(1, copies + 1):
                vp = temp_path(f"muniq_{message.message_id}_{i}.jpg")
                variant_paths.append(vp)
                md5 = _make_unique_photo_variant(src_copy, vp, i, allow_mirror=allow_mirror)
                hashes.append(f"#{i}: <code>{md5}</code>")
                zf.write(vp, arcname=f"unique_{i:02d}_{md5}.jpg")

        _safe_delete(bot, message.chat.id, status.message_id)
        with open(zip_out, "rb") as zf_rb:
            bot.send_document(
                message.chat.id,
                zf_rb,
                caption=(
                    f"✅ <b>Готов пак из {copies} уникальных фото!</b> (EXIF очищен)\n"
                    f"🔑 Оригинал MD5: <code>{orig_md5}</code>\n" + " | ".join(hashes[:6])
                ),
                parse_mode="HTML",
            )
        return True
    except Exception as e:
        logger.error("process_multi_unique_photo error: %s", e)
        _safe_edit(bot, message.chat.id, status.message_id, f"❌ Ошибка мульти-уникализации: {e}")
        return False
    finally:
        safe_remove(ip, zip_out, *variant_paths)


def process_multi_unique_video(message, bot, copies: int = 3) -> bool:
    copies = max(2, min(5, int(copies)))
    status = bot.reply_to(message, f"📦 Генерирую <b>{copies}</b> уникальных видео-копий (видео + аудио)...", parse_mode="HTML")
    ip = temp_path(f"muniq_vid_in_{message.message_id}.mp4")
    zip_out = temp_path(f"unique_video_pack_{copies}x_{message.message_id}.zip")
    variant_paths = []
    try:
        downloaded = bot.download_file(bot.get_file(message.video.file_id).file_path)
        with open(ip, "wb") as f:
            f.write(downloaded)
        orig_md5 = compute_file_md5(ip)[:10]

        hashes = []
        with zipfile.ZipFile(zip_out, "w", zipfile.ZIP_DEFLATED) as zf:
            for i in range(1, copies + 1):
                _safe_edit(bot, message.chat.id, status.message_id, f"🎬 Рендерю уникальную копию {i}/{copies}...")
                vp = temp_path(f"muniq_vid_{message.message_id}_{i}.mp4")
                variant_paths.append(vp)
                src_clip = VideoFileClip(ip)
                out_clip = None
                try:
                    spd = random.uniform(1.01, 1.045)
                    out_clip = src_clip.fx(speedx, spd)
                    out_clip = out_clip.fx(colorx, random.uniform(0.95, 1.07))
                    if out_clip.audio:
                        out_clip = out_clip.set_audio(out_clip.audio.fx(volumex, random.uniform(0.94, 1.08)))
                    out_clip = out_clip.set_fps(random.choice([25, 29.97, 30]))
                    out_clip.write_videofile(
                        vp,
                        codec="libx264",
                        audio_codec="aac",
                        bitrate=f"{random.randint(2600, 3600)}k",
                        preset="ultrafast",
                        logger=None,
                    )
                finally:
                    for c in (out_clip, src_clip):
                        if c is not None:
                            try:
                                c.close()
                            except Exception:
                                pass
                md5 = compute_file_md5(vp)[:10]
                hashes.append(f"#{i}: <code>{md5}</code>")
                zf.write(vp, arcname=f"unique_video_{i:02d}_{md5}.mp4")

        _safe_delete(bot, message.chat.id, status.message_id)
        with open(zip_out, "rb") as zf_rb:
            bot.send_document(
                message.chat.id,
                zf_rb,
                caption=(
                    f"✅ <b>Готов пак из {copies} уникальных видео!</b>\n"
                    f"🔑 Оригинал MD5: <code>{orig_md5}</code>\n" + " | ".join(hashes)
                ),
                parse_mode="HTML",
            )
        return True
    except Exception as e:
        logger.error("process_multi_unique_video error: %s", e)
        _safe_edit(bot, message.chat.id, status.message_id, f"❌ Ошибка мульти-видео: {e}")
        return False
    finally:
        safe_remove(ip, zip_out, *variant_paths)


# ---------- ВЕРТИКАЛИЗАТОР 9:16 (REELS / SHORTS / TIKTOK С BLUR-ФОНОМ) ----------

def _make_916_blur_frame(frame: np.ndarray, target_w: int = 720, target_h: int = 1280) -> np.ndarray:
    """Преобразует кадр любого формата в 9:16 с размытым фоном (как в CapCut)."""
    h, w = frame.shape[:2]
    # 1. Размытый фон, заполняющий весь 9:16
    scale_bg = max(target_w / w, target_h / h)
    bg_w, bg_h = int(w * scale_bg), int(h * scale_bg)
    bg = cv2.resize(frame, (bg_w, bg_h), interpolation=cv2.INTER_LINEAR)
    x0 = max(0, (bg_w - target_w) // 2)
    y0 = max(0, (bg_h - target_h) // 2)
    bg = bg[y0 : y0 + target_h, x0 : x0 + target_w]
    bg = cv2.GaussianBlur(bg, (51, 51), 0)
    bg = (bg.astype(np.float32) * 0.65).astype(np.uint8)

    # 2. Основной кадр по центру без искажений
    scale_fg = min(target_w / w, target_h / h)
    fg_w, fg_h = max(2, int(w * scale_fg)), max(2, int(h * scale_fg))
    fg = cv2.resize(frame, (fg_w, fg_h), interpolation=cv2.INTER_AREA)

    ox = (target_w - fg_w) // 2
    oy = (target_h - fg_h) // 2
    bg[oy : oy + fg_h, ox : ox + fg_w] = fg
    return bg


def process_reels_verticalize(message, bot) -> bool:
    status = bot.reply_to(message, "📱 Перевожу видео в 9:16 (Reels/Shorts) с размытым фоном...")
    ip = temp_path(f"reels_in_{message.message_id}.mp4")
    op = temp_path(f"reels_out_{message.message_id}.mp4")
    src_clip = None
    out_clip = None
    try:
        downloaded = bot.download_file(bot.get_file(message.video.file_id).file_path)
        with open(ip, "wb") as f:
            f.write(downloaded)

        src_clip = VideoFileClip(ip)
        out_clip = src_clip.fl_image(lambda fr: _make_916_blur_frame(fr, 720, 1280))
        out_clip.write_videofile(
            op,
            codec="libx264",
            audio_codec="aac",
            bitrate="3200k",
            preset="fast",
            logger=TelegramProgressLogger(bot, message.chat.id, status.message_id),
        )

        _safe_delete(bot, message.chat.id, status.message_id)
        with open(op, "rb") as vid_f:
            bot.send_video(
                message.chat.id,
                vid_f,
                caption="✅ <b>Готово! Видео в формате 9:16 (Reels / TikTok / Shorts) с Blur-фоном.</b>",
                parse_mode="HTML",
            )
        return True
    except Exception as e:
        logger.error("process_reels_verticalize error: %s", e)
        _safe_edit(bot, message.chat.id, status.message_id, f"❌ Ошибка конвертации 9:16: {e}")
        return False
    finally:
        for c in (out_clip, src_clip):
            if c is not None:
                try:
                    c.close()
                except Exception:
                    pass
        safe_remove(ip, op)


# ---------- AI FACELESS REELS 9:16 (ИЗ ОДНОЙ ФРАЗЫ -> ГОТОВОЕ ВИДЕО!) ----------

def _ken_burns_scene(
    pil_img: Image.Image,
    duration: float,
    target_w: int = 720,
    target_h: int = 1280,
    zoom_in: bool = True,
    overlay_rgba: Image.Image | None = None,
):
    """Создаёт плавный анимированный клип с эффектом Ken Burns + быстрый NumPy-блендинг субтитров."""
    from moviepy.editor import VideoClip

    # Масштабируем с запасом 1.16x для плавного зума
    src = pil_img.convert("RGB")
    sw, sh = src.size
    need_w, need_h = int(target_w * 1.16), int(target_h * 1.16)
    scale = max(need_w / sw, need_h / sh)
    resized = src.resize((int(sw * scale), int(sh * scale)), Image.Resampling.LANCZOS)
    rw, rh = resized.size
    cx0, cy0 = (rw - need_w) // 2, (rh - need_h) // 2
    base_np = np.array(resized.crop((cx0, cy0, cx0 + need_w, cy0 + need_h)))

    fg_pre = inv_alpha = None
    if overlay_rgba is not None:
        ov_np = np.array(overlay_rgba.convert("RGBA"), dtype=np.float32)
        alpha = ov_np[:, :, 3:4] / 255.0
        fg_pre = ov_np[:, :, :3] * alpha
        inv_alpha = 1.0 - alpha

    def make_frame(t: float):
        prog = min(1.0, max(0.0, t / max(0.01, duration)))
        z = (1.0 + 0.14 * prog) if zoom_in else (1.14 - 0.14 * prog)
        cw = int(need_w / z)
        ch = int(need_h / z)
        x1 = max(0, (need_w - cw) // 2)
        y1 = max(0, (need_h - ch) // 2)
        crop = base_np[y1 : y1 + ch, x1 : x1 + cw]
        frame = cv2.resize(crop, (target_w, target_h), interpolation=cv2.INTER_LINEAR)
        if fg_pre is not None:
            frame = np.clip(frame.astype(np.float32) * inv_alpha + fg_pre, 0, 255).astype(np.uint8)
        return frame

    return VideoClip(make_frame, duration=duration).set_fps(24)


def generate_faceless_reels(topic: str, lang: str = "ru", sub_style: str = "tiktok", gender: str = "male") -> tuple[str, list[dict]]:
    """
    Генерирует готовый вертикальный 9:16 ролик (Reels/Shorts/TikTok) из одной фразы:
    1) ИИ пишет 3 сцены (озвучка + английский промпт для арта),
    2) Параллельно генерируются 3 вертикальных 9:16 арта,
    3) Нейроозвучка (Edge-TTS/gTTS) под каждую сцену,
    4) Ken Burns zoom + стильные субтитры + быстрая сборка в MP4!
    """
    import json
    import re
    import urllib.parse
    import requests
    from moviepy.editor import concatenate_videoclips

    lang_name = "Russian" if lang == "ru" else "English"
    prompt = (
        f"Create a punchy 3-scene viral vertical short video (Reels/TikTok) about: '{topic}'. "
        f"Voiceover language: {lang_name}. Keep each scene narration short (6-11 words, energetic, viral hook style). "
        f"Return STRICT JSON array of 3 objects (no markdown, no extra text):\n"
        f'[{{"narration": "...", "visual_en": "cinematic vertical 9:16 dark aesthetic ..."}}]'
    )
    raw = ask_pollinations(prompt, max_tokens=500, temperature=0.8)
    m = re.search(r"\[.*\]", raw, flags=re.DOTALL)
    try:
        scenes = json.loads(m.group(0) if m else raw)
        if not isinstance(scenes, list) or len(scenes) < 2:
            raise ValueError
        scenes = scenes[:3]
    except Exception:
        scenes = [
            {"narration": f"Знаешь главный секрет про {topic}?", "visual_en": f"cinematic dramatic vertical scene about {topic}, dark neon lighting, 8k, no text"},
            {"narration": "90% людей упускают одну простую деталь каждый день.", "visual_en": f"futuristic glowing aesthetic visual representing {topic}, ultra detailed, 8k, no text"},
            {"narration": "Сохраняй и действуй прямо сейчас!", "visual_en": f"epic inspiring triumphant scene about {topic}, golden rim lighting, 8k, no text"},
        ]

    tag = f"reel_{random.randint(10000, 99999)}"
    temp_files = []
    clips_to_close = []
    scene_clips = []
    out_mp4 = temp_path(f"faceless_{tag}.mp4")

    def _fetch_scene_img(idx: int, visual_en: str) -> Image.Image:
        raw_img = generate_ai_image_bytes(visual_en + ", vertical 9:16, no text", width=720, height=1280, timeout=20)
        if raw_img:
            try:
                return Image.open(io.BytesIO(raw_img)).convert("RGB")
            except Exception as ie:
                logger.warning("Scene %d image decode failed: %s", idx, ie)
        y_grid = np.linspace(0, 1, 1280)[:, None, None]
        c1 = np.array([[[25 + idx * 15, 20, 65 + idx * 25]]], dtype=np.float32)
        c2 = np.array([[[10, 45 + idx * 20, 85]]], dtype=np.float32)
        grad_arr = (c1 * (1 - y_grid) + c2 * y_grid).astype(np.uint8)
        return Image.fromarray(np.repeat(grad_arr, 720, axis=1), mode="RGB")

    try:
        # Параллельно скачиваем все 3 вертикальных арта (~18с макс вместо 105с)
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
            img_futures = [
                ex.submit(_fetch_scene_img, idx, str(sc.get("visual_en") or f"cinematic vertical art {topic}, 8k, no text").strip())
                for idx, sc in enumerate(scenes)
            ]
            scene_imgs = [f.result() for f in img_futures]

        for idx, sc in enumerate(scenes):
            narration = str(sc.get("narration") or topic).strip()

            # 1. Озвучка сцены
            aud_path = temp_path(f"{tag}_aud_{idx}.mp3")
            temp_files.append(aud_path)
            synthesize_speech(narration, "ru" if lang == "ru" else "en", aud_path, gender=gender)
            aclip = AudioFileClip(aud_path)
            clips_to_close.append(aclip)
            dur = max(2.2, float(aclip.duration) + 0.25)

            # 2. Ken Burns + быстрый NumPy-блендинг стильных субтитров
            ovl = _render_caption_overlay(
                narration,
                720,
                1280,
                add_gradient=True,
                add_pill=(sub_style == "cinema"),
                font_ratio=0.065,
                style=sub_style,
            )
            vclip = _ken_burns_scene(
                scene_imgs[idx],
                dur,
                720,
                1280,
                zoom_in=(idx % 2 == 0),
                overlay_rgba=ovl,
            ).set_audio(aclip)
            clips_to_close.append(vclip)
            scene_clips.append(vclip)

        final = concatenate_videoclips(scene_clips, method="chain")
        clips_to_close.append(final)
        final.write_videofile(
            out_mp4,
            fps=24,
            codec="libx264",
            audio_codec="aac",
            bitrate="2400k",
            preset="ultrafast",
            threads=4,
            logger=None,
        )
        return out_mp4, scenes
    finally:
        for c in reversed(clips_to_close):
            try:
                c.close()
            except Exception:
                pass
        safe_remove(*temp_files)
