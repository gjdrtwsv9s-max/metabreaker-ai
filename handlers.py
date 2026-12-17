import os
import io
import re
import glob
import html as html_lib
import time
import base64
import random
import threading
import urllib.parse
import concurrent.futures
from datetime import datetime

import requests
import yt_dlp
from PIL import Image
from telebot import types

from config import (
    bot,
    ADMIN_ID,
    CHANNEL_ID,
    CRYPTOBOT_TOKEN,
    AI_PERSONAS,
    user_states,
    pending_ai,
    media_groups,
    ai_chat_history,
    ai_chat_persona,
    rate_limit_ts,
    ask_pollinations,
    ask_pollinations_messages,
    ask_pollinations_vision,
    generate_ai_image_bytes,
    temp_path,
    safe_remove,
    logger,
)
from database import (
    init_db,
    check_credits,
    spend_credit,
    cursor,
    conn,
    get_detailed_stats,
    export_users_csv,
    is_user_admin,
    is_user_pro,
    get_pro_until,
    grant_pro,
    add_credits_all,
    claim_daily_bonus,
    spin_fortune_wheel,
    get_quests_status,
    claim_quest,
    save_keitaro_config,
    get_keitaro_config,
    ensure_keitaro_postback_token,
    get_keitaro_guard,
    save_keitaro_guard,
    get_user_team,
    create_team,
    join_team_by_code,
    leave_team,
    create_promocode,
    list_promocodes,
    redeem_promocode,
    is_invoice_used,
    mark_invoice_used,
)
from keyboards import (
    get_lang_kb,
    get_dub_lang_kb,
    get_sub_style_kb,
    get_uniq_level_kb,
    get_ai_persona_kb,
    get_img_ratio_kb,
    get_tts_voice_kb,
    get_qr_style_kb,
    get_multi_uniq_kb,
    get_whitepage_lang_kb,
    get_shop_kb,
    get_main_kb,
    get_mockups_kb,
    get_mediabuyer_kb,
    get_creative_kb,
    get_ai_kb,
    get_video_kb,
    get_tools_kb,
    get_admin_kb,
)
import image_gen
import video_gen
import payment_module
import tools_module
import mediabuyer_module
import autopilot_module
import database
import empire_module
import release_manager
import keitaro_module
import cpa_chat_parser
import iphone_video_gen
import license_issuer

init_db()

DUB_LANG_NAMES = {
    "ru": "Russian",
    "en": "English",
    "es": "Spanish",
    "de": "German",
    "fr": "French",
    "tr": "Turkish",
}

IMG_RATIOS = {
    "1:1": (1024, 1024),
    "9:16": (768, 1344),
    "16:9": (1344, 768),
}

MAX_TG_VIDEO_BYTES = 49 * 1024 * 1024
MAX_CHAT_HISTORY = 12


# --- ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ---

def is_admin(user_id: int) -> bool:
    return is_user_admin(user_id)


def is_rate_limited(user_id: int, cooldown: float = 0.5) -> bool:
    if is_admin(user_id):
        return False
    now = time.time()
    last = rate_limit_ts.get(user_id, 0.0)
    if now - last < cooldown:
        return True
    rate_limit_ts[user_id] = now
    return False


def safe_answer_callback(call_id: str, text: str | None = None, show_alert: bool = False):
    try:
        bot.answer_callback_query(call_id, text=text, show_alert=show_alert)
    except Exception:
        pass


def safe_edit_text(chat_id: int, message_id: int, text: str, **kwargs):
    try:
        bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=text, **kwargs)
    except Exception:
        pass


def safe_delete(chat_id: int, message_id: int):
    try:
        bot.delete_message(chat_id, message_id)
    except Exception:
        pass


def send_long_reply(message, text: str, parse_mode: str | None = None, reply_markup=None):
    """Отправляет длинные сообщения частями по 4000 символов (с безопасным фолбэком без HTML)."""
    chunk_size = 4000
    text = text or "—"
    chunks = [text[i : i + chunk_size] for i in range(0, len(text), chunk_size)]
    for idx, chunk in enumerate(chunks):
        rm = reply_markup if idx == len(chunks) - 1 else None
        try:
            if idx == 0:
                bot.reply_to(message, chunk, parse_mode=parse_mode, reply_markup=rm)
            else:
                bot.send_message(message.chat.id, chunk, parse_mode=parse_mode, reply_markup=rm)
        except Exception:
            plain = re.sub(r"<[^>]+>", "", chunk)
            if idx == 0:
                bot.reply_to(message, plain, reply_markup=rm)
            else:
                bot.send_message(message.chat.id, plain, reply_markup=rm)


def clear_user_flow(user_id: int):
    user_states.pop(user_id, None)
    prefixes = (
        f"w_screen_{user_id}",
        f"w_date_{user_id}",
        f"w_addr_{user_id}",
        f"w_bat_{user_id}",
        f"w_amt_{user_id}",
        f"wm_base_{user_id}",
        f"loc_file_{user_id}",
        f"file_{user_id}",
        f"trim_file_{user_id}",
        f"dub_target_lang_{user_id}",
    )
    for key in prefixes:
        val = user_states.pop(key, None)
        if key == f"wm_base_{user_id}" and isinstance(val, str):
            safe_remove(val)
        elif key == f"file_{user_id}" and isinstance(val, tuple) and len(val) == 2 and val[0] == "photo":
            if isinstance(val[1], str) and os.path.exists(val[1]):
                safe_remove(val[1])


def check_single_proxy(proxy_str: str):
    try:
        if "://" in proxy_str:
            protocol, address = proxy_str.split("://", 1)
            protocol = protocol.lower()
        else:
            protocol, address = "http", proxy_str
        proxy_url = f"{protocol}://{address}"
        proxies = {"http": proxy_url, "https": proxy_url}
        start = time.time()
        r = requests.get("http://ip-api.com/json/?fields=status,countryCode", proxies=proxies, timeout=8)
        latency = int((time.time() - start) * 1000)
        if r.status_code == 200:
            data = r.json()
            if data.get("status") == "success":
                return f"{proxy_str} | {data.get('countryCode', 'UN')} | {latency}ms"
    except Exception:
        pass
    return None


def is_subscribed(user_id: int) -> bool:
    if is_admin(user_id):
        return True
    if not CHANNEL_ID or CHANNEL_ID == "@Твой_Канал":
        return True
    try:
        member = bot.get_chat_member(CHANNEL_ID, user_id)
        if member.status in ("member", "administrator", "creator"):
            return True
    except Exception as e:
        logger.warning("Subscription check failed for %s: %s", user_id, e)
    return False


def get_lang(user_id: int) -> str:
    cursor.execute("SELECT lang FROM users WHERE user_id = ?", (user_id,))
    res = cursor.fetchone()
    return res[0] if res and res[0] else "ru"


def expand_spintax(pattern: str) -> str:
    result = pattern
    for _ in range(25):
        updated = re.sub(r"\{([^{}]+)\}", lambda m: random.choice(m.group(1).split("|")), result)
        if updated == result:
            break
        result = updated
    return result


def _generate_and_send_ai_image(chat_id: int, user_id: int, prompt_raw: str, ratio_key: str, reply_msg=None):
    w, h = IMG_RATIOS.get(ratio_key, (1024, 1024))
    status = (
        bot.reply_to(reply_msg, f"🎨 Улучшаю промпт и рисую ({ratio_key})... 10–25 сек.")
        if reply_msg
        else bot.send_message(chat_id, f"🎨 Рисую новый вариант ({ratio_key})... 10–25 сек.")
    )
    try:
        # Автоматически превращаем русский/короткий промпт в богатый английский промпт
        enhanced = ask_pollinations(
            f"Rewrite and enhance this image generation prompt in English for maximum visual quality, "
            f"lighting, composition, and detail. Keep the exact core idea. Output ONLY the final prompt (under 40 words):\n\n{prompt_raw}",
            max_tokens=100,
            temperature=0.7,
        )
        final_prompt = prompt_raw if enhanced.startswith("ERROR") or len(enhanced) < 5 else enhanced.strip().strip('"')

        img_bytes = generate_ai_image_bytes(final_prompt, width=w, height=h)
        if img_bytes:
            user_states[f"last_img_prompt_{user_id}"] = prompt_raw
            user_states[f"last_img_ratio_{user_id}"] = ratio_key

            bio = io.BytesIO(img_bytes)
            bio.name = "gen_flux.jpg"
            markup = types.InlineKeyboardMarkup(row_width=2)
            markup.add(
                types.InlineKeyboardButton("🔄 Ещё вариант", callback_data="img_regen"),
                types.InlineKeyboardButton("📐 Сменить формат", callback_data="img_pick_ratio"),
            )
            safe_delete(chat_id, status.message_id)
            bot.send_photo(
                chat_id,
                bio,
                caption=f"✅ <b>Готово (FLUX)!</b> ({ratio_key})\n✨ <i>{html_lib.escape(final_prompt[:200])}</i>",
                reply_markup=markup,
                parse_mode="HTML",
            )
            spend_credit(user_id, "ai")
        else:
            safe_edit_text(
                chat_id,
                status.message_id,
                "❌ Сервер FLUX временно перегружен. Попробуй через пару секунд.",
            )
    except requests.exceptions.Timeout:
        safe_edit_text(chat_id, status.message_id, "⏳ Сервер генерации перегружен. Попробуй через минуту.")
    except Exception as e:
        safe_edit_text(chat_id, status.message_id, f"❌ Ошибка генерации: {e}")


def draw_wallet_screens(message, user_id: int):
    status = bot.reply_to(message, "🖌 Рисую скриншоты...")
    screen_choice = user_states.get(f"w_screen_{user_id}")
    date_obj = user_states.get(f"w_date_{user_id}")
    wallet = user_states.get(f"w_addr_{user_id}")
    battery = user_states.get(f"w_bat_{user_id}")
    amount = user_states.get(f"w_amt_{user_id}")
    screens = [1, 2, 3] if screen_choice == "all" else [int(screen_choice)]
    files_to_remove = []

    try:
        if len(screens) == 1:
            out_path = image_gen.generate_wallet(screens[0], date_obj, wallet, battery, amount, message.message_id)
            files_to_remove.append(out_path)
            safe_delete(message.chat.id, status.message_id)
            with open(out_path, "rb") as photo:
                bot.send_photo(message.chat.id, photo, caption=f"✅ Экран {screens[0]} готов!")
        else:
            media_group = []
            for s in screens:
                out_path = image_gen.generate_wallet(s, date_obj, wallet, battery, amount, message.message_id)
                files_to_remove.append(out_path)
                with open(out_path, "rb") as photo:
                    bio = io.BytesIO(photo.read())
                    bio.name = f"screen_{s}.jpg"
                media_group.append(types.InputMediaPhoto(bio, caption=f"Экран {s}"))
            safe_delete(message.chat.id, status.message_id)
            bot.send_media_group(message.chat.id, media_group)
        spend_credit(user_id, "creative")
    except Exception as e:
        logger.error("draw_wallet_screens error: %s", e)
        safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка отрисовки: {e}")
    finally:
        safe_remove(*files_to_remove)
        clear_user_flow(user_id)


# --- СТАРТ, ПРОФИЛЬ И КОМАНДЫ ---

def _register_user_with_referral(user_id: int, username: str | None, first_name: str | None, referrer_id: int | None):
    cursor.execute(
        "INSERT OR IGNORE INTO users (user_id, username, first_name, join_date, referred_by) VALUES (?, ?, ?, ?, ?)",
        (user_id, username, first_name, datetime.now().strftime("%Y-%m-%d %H:%M"), referrer_id),
    )
    inserted = cursor.rowcount > 0
    if not inserted:
        cursor.execute("UPDATE users SET username = ?, first_name = ? WHERE user_id = ?", (username, first_name, user_id))
    conn.commit()

    if inserted and referrer_id and referrer_id != user_id:
        add_credits_all(referrer_id, 10)
        try:
            bot.send_message(
                referrer_id,
                "🎁 <b>Новый реферал!</b>\nПо твоей ссылке зашел новый пользователь. "
                "Тебе начислено по <b>+10 кредитов</b> во все разделы!",
                parse_mode="HTML",
            )
        except Exception:
            pass


def _get_live_webapp_url() -> str:
    """Читает актуальный HTTPS WEBAPP_URL (сначала облачный Render/HF env, затем .env)."""
    from config import BASE_DIR, WEBAPP_URL
    for env_key in ("RENDER_EXTERNAL_URL", "WEBAPP_URL"):
        v = (os.getenv(env_key) or "").strip().rstrip("/")
        if v.startswith("https://") and "serveo" not in v and "lhr.life" not in v:
            return v
    env_p = BASE_DIR / ".env"
    if env_p.exists():
        for line in env_p.read_text(encoding="utf-8").splitlines():
            if line.startswith("WEBAPP_URL="):
                val = line.split("=", 1)[1].strip().rstrip("/")
                if val.startswith("https://"):
                    return val
    return WEBAPP_URL if WEBAPP_URL.startswith("https://") else ""


def send_start_menu(user_id: int, chat_id: int, first_name: str | None, username: str | None, msg_text: str = ""):
    clear_user_flow(user_id)

    args = (msg_text or "").split()
    if len(args) > 1 and args[1].startswith("ref_"):
        try:
            ref_id = int(args[1].replace("ref_", ""))
            if ref_id != user_id:
                user_states[f"pending_ref_{user_id}"] = ref_id
        except ValueError:
            pass

    if not is_subscribed(user_id):
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("📢 Подписаться на канал", url=f"https://t.me/{CHANNEL_ID.replace('@', '')}"))
        markup.add(types.InlineKeyboardButton("✅ Я подписался", callback_data="check_sub"))
        bot.send_message(
            chat_id,
            "👋 Привет! Чтобы пользоваться ботом, подпишись на наш канал с обновлениями.",
            reply_markup=markup,
        )
        return

    referrer_id = user_states.pop(f"pending_ref_{user_id}", None)
    _register_user_with_referral(user_id, username, first_name, referrer_id)

    cursor.execute("SELECT lang FROM users WHERE user_id = ?", (user_id,))
    res = cursor.fetchone()
    lang = res[0] if res and res[0] else None

    if not lang:
        bot.send_message(chat_id, "🇷🇺 Выберите язык / 🇺🇸 Select language:", reply_markup=get_lang_kb())
        return

    cursor.execute("SELECT cred_creative, cred_ai, cred_video, cred_tools FROM users WHERE user_id = ?", (user_id,))
    res_data = cursor.fetchone()
    c_cr, c_ai, c_vid, c_tul = res_data if res_data else (0, 0, 0, 0)

    admin_flag = is_admin(user_id)
    pro_flag = is_user_pro(user_id)

    webapp_url = _get_live_webapp_url()
    if webapp_url:
        try:
            bot.set_chat_menu_button(
                chat_id=chat_id,
                menu_button=types.MenuButtonWebApp(
                    type="web_app",
                    text="⚡ Студия",
                    web_app=types.WebAppInfo(url=webapp_url),
                ),
            )
        except Exception:
            pass

    pro_until = get_pro_until(user_id)
    cursor.execute("SELECT COALESCE(ops_count, 0), COALESCE(referrals_count, 0) FROM users WHERE user_id = ?", (user_id,))
    _st_row = cursor.fetchone() or (0, 0)
    _ops_cnt, _ref_cnt = int(_st_row[0] or 0), int(_st_row[1] or 0)
    if admin_flag:
        sub_line = "👑 Админ (безлимит)" if lang == "ru" else "👑 Admin (Unlimited)"
    elif pro_flag:
        exp_lbl = "∞ Навсегда" if (not pro_until or str(pro_until).strip().lower() == "lifetime") else f"до {pro_until}"
        sub_line = f"💎 PRO ({exp_lbl})"
    else:
        sub_line = "FREE (базовый)" if lang == "ru" else "FREE (Basic)"

    if lang == "en":
        limit_text = "Unlimited (Admin)" if admin_flag else ("Unlimited (Pro)" if pro_flag else f"🎨 {c_cr} · 🤖 {c_ai} · 📥 {c_vid} · 🛠 {c_tul}")
        text = (
            f"👋 Hello, <b>{html_lib.escape(first_name or 'User')}</b>!\n\n"
            f"⚡ <b>MetaBreaker AI — Studio OS</b> (46 tools for media buyers)\n"
            f"💎 <b>Subscription:</b> {sub_line}\n"
            f"📊 <b>Stats:</b> {_ops_cnt} ops · {_ref_cnt} referrals\n"
            f"🎁 <b>Limits:</b> {limit_text}\n\n"
            f"👇 Select a section or open Studio Mini App:"
        )
    else:
        limit_text = "Безлимит (Админ)" if admin_flag else ("Безлимит (Pro)" if pro_flag else f"🎨 {c_cr} · 🤖 {c_ai} · 📥 {c_vid} · 🛠 {c_tul}")
        text = (
            f"👋 Привет, <b>{html_lib.escape(first_name or 'друг')}</b>!\n\n"
            f"⚡ <b>MetaBreaker AI — Studio OS</b> (46 боевых инструментов)\n"
            f"💎 <b>Подписка:</b> {sub_line}\n"
            f"📊 <b>Статистика:</b> {_ops_cnt} оп. · {_ref_cnt} реф.\n"
            f"🎁 <b>Лимиты:</b> {limit_text}\n\n"
            f"👇 Выбери раздел или жми <b>⚡ Открыть Студию</b>:"
        )

    bot.send_message(chat_id, text, reply_markup=get_main_kb(user_id, lang, webapp_url), parse_mode="HTML")

    if webapp_url:
        app_kb = types.InlineKeyboardMarkup()
        btn_lbl = "⚡ Open Studio OS (Mini App)" if lang == "en" else "⚡ Открыть Studio OS (Mini App)"
        app_kb.add(types.InlineKeyboardButton(btn_lbl, web_app=types.WebAppInfo(url=webapp_url)))
        promo_txt = (
            "💎 <b>Launch MetaBreaker Studio OS right inside Telegram:</b>"
            if lang == "en"
            else "💎 <b>Запусти MetaBreaker Studio OS прямо в Telegram (46 инструментов):</b>"
        )
        bot.send_message(chat_id, promo_txt, reply_markup=app_kb, parse_mode="HTML")


def send_profile(message, user_id: int):
    lang = get_lang(user_id)
    cursor.execute(
        "SELECT join_date, cred_creative, cred_ai, cred_video, cred_tools, ops_count FROM users WHERE user_id = ?",
        (user_id,),
    )
    res = cursor.fetchone()
    date, c_cr, c_ai, c_vid, c_tul, ops = res if res else ("—", 0, 0, 0, 0, 0)
    admin_flag = is_admin(user_id)
    pro_flag = is_user_pro(user_id)
    pro_until = get_pro_until(user_id)

    if admin_flag:
        status = "👑 Админ" if lang == "ru" else "👑 Admin"
        limit = "Безлимит" if lang == "ru" else "Unlimited"
    elif pro_flag:
        if not pro_until or str(pro_until).strip().lower() == "lifetime":
            exp_note = " (∞ Навсегда)" if lang == "ru" else " (∞ Lifetime)"
        else:
            exp_note = f" (до {pro_until})" if lang == "ru" else f" (until {pro_until})"
        status = f"💎 Pro{exp_note}"
        limit = "Безлимит" if lang == "ru" else "Unlimited"
    else:
        status = "Юзер" if lang == "ru" else "User"
        limit = f"🎨 {c_cr} | 🤖 {c_ai} | 📥 {c_vid} | 🛠 {c_tul}"

    if lang == "en":
        msg = (
            f"👤 <b>Profile</b>\n\n"
            f"🆔 ID: <code>{user_id}</code>\n"
            f"📅 Joined: {date}\n"
            f"⭐ Status: {status}\n"
            f"⚙️ Operations: <b>{ops}</b>\n"
            f"🎁 Left: <b>{limit}</b>"
        )
        b_daily, b_promo, b_lang = "🎁 Daily Bonus (+2)", "🎟️ Enter Promo Code", "🌐 Change language"
    else:
        msg = (
            f"👤 <b>Профиль</b>\n\n"
            f"🆔 ID: <code>{user_id}</code>\n"
            f"📅 Дата регистрации: {date}\n"
            f"⭐ Статус: {status}\n"
            f"⚙️ Операций: <b>{ops}</b>\n"
            f"🎁 Осталось: <b>{limit}</b>"
        )
        b_daily, b_promo, b_lang = "🎁 Ежедневный бонус (+2)", "🎟️ Ввести промокод", "🌐 Сменить язык"

    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton(b_daily, callback_data="claim_daily"),
        types.InlineKeyboardButton(b_promo, callback_data="enter_promo"),
    )
    markup.add(types.InlineKeyboardButton(b_lang, callback_data="change_lang"))
    bot.reply_to(message, msg, reply_markup=markup, parse_mode="HTML")


@bot.message_handler(commands=["start", "menu"])
def cmd_start(message):
    send_start_menu(
        message.from_user.id,
        message.chat.id,
        message.from_user.first_name,
        message.from_user.username,
        message.text or "",
    )


@bot.message_handler(commands=["cancel"])
def cmd_cancel(message):
    user_id = message.from_user.id
    lang = get_lang(user_id)
    clear_user_flow(user_id)
    text = "✅ Текущее действие отменено." if lang == "ru" else "✅ Current action cancelled."
    bot.reply_to(message, text, reply_markup=get_main_kb(user_id, lang))


@bot.message_handler(commands=["profile"])
def cmd_profile(message):
    send_profile(message, message.from_user.id)


@bot.message_handler(commands=["daily"])
def cmd_daily(message):
    _, msg_text = claim_daily_bonus(message.from_user.id, bonus_amount=2)
    bot.reply_to(message, msg_text, parse_mode="HTML")


@bot.message_handler(commands=["promo"])
def cmd_promo(message):
    args = (message.text or "").split(maxsplit=1)
    if len(args) > 1 and args[1].strip():
        _, msg_text = redeem_promocode(message.from_user.id, args[1])
        bot.reply_to(message, msg_text, parse_mode="HTML")
    else:
        user_states[message.from_user.id] = "waiting_for_promo_redeem"
        bot.reply_to(message, "🎟️ Введи промокод:")


@bot.message_handler(commands=["help"])
def cmd_help(message):
    text = (
        "ℹ️ <b>MetaBreaker AI 3.0 — Справка</b>\n\n"
        "• <b>🎨 Креативы</b> — обычная и <b>Мульти-уникализация (1→10 ZIP + MD5 + EXIF)</b>, HD-улучшение фото, ИИ-хуки, OpenCV-удаление вотермарков, Anti-AI шум, локализатор, <b>генератор White Page (.zip)</b> и HTML-преленды.\n"
        "• <b>🤖 ИИ</b> — чат с памятью (4 роли + фото + голосовые), генерация фото (1:1 / 9:16 / 16:9), <b>сценарии Reels/TikTok</b>, рекламные тексты, нейро-озвучка (муж/жен), транскрибация в текст + .SRT.\n"
        "• <b>📥 Видео</b> — <b>вертикализатор 9:16 Reels (Blur-фон)</b>, авто-субтитры (TikTok / Кино / Неон), дубляж на 6 языков, скачивание, обрезка, MP3/GIF.\n"
        "• <b>🛠 Инструменты</b> — <b>скачиватель лендингов (.zip)</b>, <b>калькулятор ROI/ROAS</b>, чекер домена PRO (DNS/WHOIS/SSL/Geo), градиентные QR-коды, сокращатель ссылок, прокси чекер/парсер, UTM, Keitaro, Spintax, анти-бан ключи.\n"
        "• <b>💳 Оплата</b> — мгновенно через <b>⭐ Telegram Stars</b> или <b>💎 CryptoBot (USDT)</b>.\n\n"
        "<b>Команды:</b> /start • /profile • /daily • /promo • /cancel"
    )
    bot.reply_to(message, text, parse_mode="HTML")


# --- CALLBACKS ---

@bot.callback_query_handler(func=lambda call: call.data == "change_lang")
def change_lang_callback(call):
    safe_answer_callback(call.id)
    bot.send_message(call.message.chat.id, "🇷🇺 Выберите язык / 🇺🇸 Select language:", reply_markup=get_lang_kb())


@bot.callback_query_handler(func=lambda call: call.data == "claim_daily")
def claim_daily_callback(call):
    ok, msg_text = claim_daily_bonus(call.from_user.id, bonus_amount=2)
    safe_answer_callback(call.id, "🎁 Бонус получен!" if ok else "⏳ Еще рано", show_alert=False)
    bot.send_message(call.message.chat.id, msg_text, parse_mode="HTML")


@bot.callback_query_handler(func=lambda call: call.data == "enter_promo")
def enter_promo_callback(call):
    safe_answer_callback(call.id)
    user_states[call.from_user.id] = "waiting_for_promo_redeem"
    bot.send_message(call.message.chat.id, "🎟️ Введи промокод:")


@bot.callback_query_handler(func=lambda call: call.data.startswith("lang_"))
def set_language(call):
    safe_answer_callback(call.id)
    user_id = call.from_user.id
    lang = call.data.split("_", 1)[1]
    if lang not in ("ru", "en"):
        lang = "ru"
    cursor.execute(
        "INSERT OR IGNORE INTO users (user_id, username, first_name, join_date) VALUES (?, ?, ?, ?)",
        (user_id, call.from_user.username, call.from_user.first_name, datetime.now().strftime("%Y-%m-%d %H:%M")),
    )
    cursor.execute("UPDATE users SET lang = ? WHERE user_id = ?", (lang, user_id))
    conn.commit()
    safe_delete(call.message.chat.id, call.message.message_id)
    send_start_menu(user_id, call.message.chat.id, call.from_user.first_name, call.from_user.username)


@bot.callback_query_handler(func=lambda call: call.data == "check_sub")
def check_sub_callback(call):
    if is_subscribed(call.from_user.id):
        safe_answer_callback(call.id, "✅ Подписка подтверждена!")
        safe_delete(call.message.chat.id, call.message.message_id)
        send_start_menu(call.from_user.id, call.message.chat.id, call.from_user.first_name, call.from_user.username)
    else:
        safe_answer_callback(call.id, "❌ Ты еще не подписался на канал!", show_alert=True)


@bot.callback_query_handler(func=lambda call: call.data.startswith("ai_persona_"))
def choose_ai_persona(call):
    user_id = call.from_user.id
    key = call.data.replace("ai_persona_", "")
    if key not in AI_PERSONAS:
        key = "arbitrage"
    ai_chat_persona[user_id] = key
    ai_chat_history[user_id] = []
    user_states[user_id] = "waiting_for_ai_chat"
    label = AI_PERSONAS[key][0]
    safe_answer_callback(call.id, f"Режим: {label}")
    safe_edit_text(
        call.message.chat.id,
        call.message.message_id,
        f"💬 <b>ИИ-Чат активен</b> | Режим: <b>{label}</b>\n\n"
        f"• Я помню контекст последних {MAX_CHAT_HISTORY} сообщений.\n"
        f"• Можешь писать <b>текст</b>, кидать <b>фото</b> (анализ Vision) или <b>голосовые</b>!\n"
        f"• Для выхода нажми «⬅️ Назад» или /cancel.",
        reply_markup=get_ai_persona_kb(key),
        parse_mode="HTML",
    )


@bot.callback_query_handler(func=lambda call: call.data == "ai_clear_hist")
def clear_ai_history_cb(call):
    user_id = call.from_user.id
    ai_chat_history[user_id] = []
    safe_answer_callback(call.id, "🧹 Память диалога очищена!")


@bot.callback_query_handler(func=lambda call: call.data.startswith("img_ratio_"))
def choose_img_ratio(call):
    safe_answer_callback(call.id)
    user_id = call.from_user.id
    ratio = call.data.replace("img_ratio_", "")
    user_states[f"img_ratio_{user_id}"] = ratio
    user_states[user_id] = "waiting_for_ai_image_prompt"
    safe_edit_text(
        call.message.chat.id,
        call.message.message_id,
        f"🎨 Выбран формат: <b>{ratio}</b>.\n"
        f"Напиши, что нарисовать (на любом языке — ИИ автоматически усилит промпт для максимального качества):",
        parse_mode="HTML",
    )


@bot.callback_query_handler(func=lambda call: call.data == "img_pick_ratio")
def pick_img_ratio_again(call):
    safe_answer_callback(call.id)
    bot.send_message(call.message.chat.id, "📐 Выбери формат новой картинки:", reply_markup=get_img_ratio_kb())


@bot.callback_query_handler(func=lambda call: call.data == "img_regen")
def regen_ai_image(call):
    user_id = call.from_user.id
    last_prompt = user_states.get(f"last_img_prompt_{user_id}")
    last_ratio = user_states.get(f"last_img_ratio_{user_id}", "1:1")
    if not last_prompt:
        safe_answer_callback(call.id, "⚠️ Промпт не найден, введи новый.", show_alert=True)
        return
    if not check_credits(user_id, "ai"):
        safe_answer_callback(call.id, "❌ Лимиты раздела ИИ исчерпаны.", show_alert=True)
        return
    safe_answer_callback(call.id, "🔄 Рисую новый вариант...")
    _generate_and_send_ai_image(call.message.chat.id, user_id, last_prompt, last_ratio)


@bot.callback_query_handler(func=lambda call: call.data.startswith("tts_voice_"))
def choose_tts_voice(call):
    safe_answer_callback(call.id)
    user_id = call.from_user.id
    gender = call.data.replace("tts_voice_", "")
    user_states[f"tts_gender_{user_id}"] = gender
    user_states[user_id] = "waiting_for_tts"
    label = "👨 Мужской" if gender == "male" else "👩 Женский"
    safe_edit_text(
        call.message.chat.id,
        call.message.message_id,
        f"🎙️ Выбран голос: <b>{label}</b>.\nТеперь отправь текст (до 1500 символов) — я его озвучу!",
        parse_mode="HTML",
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("sub_style_"))
def choose_sub_style(call):
    safe_answer_callback(call.id)
    user_id = call.from_user.id
    style = call.data.replace("sub_style_", "")
    user_states[f"sub_style_{user_id}"] = style
    user_states[user_id] = "waiting_for_sub_video"
    labels = {"tiktok": "⚡ TikTok Bold", "cinema": "🎬 Кино", "neon": "✨ Неон"}
    safe_edit_text(
        call.message.chat.id,
        call.message.message_id,
        f"🔤 Выбран стиль субтитров: <b>{labels.get(style, style)}</b>.\nТеперь отправь видео (до 20 МБ).",
        parse_mode="HTML",
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("uniq_lvl_"))
def choose_uniq_level(call):
    safe_answer_callback(call.id)
    user_id = call.from_user.id
    lvl = call.data.replace("uniq_lvl_", "")
    user_states[f"uniq_lvl_{user_id}"] = lvl
    user_states[user_id] = "waiting_for_pure_file"
    labels = {"light": "🟢 Лёгкая", "medium": "🟡 Средняя", "hard": "🔴 Жёсткая"}
    safe_edit_text(
        call.message.chat.id,
        call.message.message_id,
        f"🚀 Выбрана уникализация: <b>{labels.get(lvl, lvl)}</b>.\n"
        f"Отправь фото или видео (можно альбомом до 10 шт., видео до 20 МБ).",
        parse_mode="HTML",
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("qr_style_"))
def choose_qr_style(call):
    safe_answer_callback(call.id)
    user_id = call.from_user.id
    style = call.data.replace("qr_style_", "")
    user_states[f"qr_style_{user_id}"] = style
    user_states[user_id] = "waiting_for_qr_data"
    safe_edit_text(
        call.message.chat.id,
        call.message.message_id,
        "📱 Отправь ссылку или любой текст — сгенерирую стильный градиентный QR-код!",
    )


@bot.callback_query_handler(func=lambda call: call.data == "qr_from_short")
def qr_from_short_cb(call):
    user_id = call.from_user.id
    short = user_states.get(f"last_short_url_{user_id}")
    if not short:
        safe_answer_callback(call.id, "⚠️ Ссылка устарела.", show_alert=True)
        return
    safe_answer_callback(call.id, "📱 Рисую QR-код...")
    out = None
    try:
        out = tools_module.generate_styled_qr(short, call.message.message_id, style="neon")
        with open(out, "rb") as f:
            bot.send_photo(call.message.chat.id, f, caption=f"📱 QR-код для <code>{html_lib.escape(short)}</code>", parse_mode="HTML")
    except Exception as e:
        bot.send_message(call.message.chat.id, f"❌ Ошибка QR: {e}")
    finally:
        safe_remove(out)


@bot.callback_query_handler(func=lambda call: call.data.startswith("dub_lang_"))
def choose_dub_lang(call):
    safe_answer_callback(call.id)
    user_id = call.from_user.id
    lang_code = call.data.split("_")[2]
    target_lang = DUB_LANG_NAMES.get(lang_code, "English")
    user_states[f"dub_target_lang_{user_id}"] = target_lang
    user_states[user_id] = "waiting_for_dub_video"
    safe_edit_text(
        call.message.chat.id,
        call.message.message_id,
        f"✅ Выбран язык дубляжа: <b>{target_lang}</b>.\nТеперь отправь видео (до 20 МБ), и я переведу и озвучу его.",
        parse_mode="HTML",
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("reply_"))
def reply_to_ticket(call):
    if not is_admin(call.from_user.id):
        safe_answer_callback(call.id, "⛔ Нет прав доступа.", show_alert=True)
        return
    safe_answer_callback(call.id)
    ticket_id = call.data.split("_")[1]
    user_states[call.from_user.id] = f"replying_to_ticket_{ticket_id}"
    bot.send_message(call.from_user.id, f"✍️ Введи ответ для тикета <b>#{html_lib.escape(ticket_id)}</b>:", parse_mode="HTML")


@bot.callback_query_handler(func=lambda call: call.data.startswith("btype_"))
def handle_bonus_type(call):
    if not is_admin(call.from_user.id):
        safe_answer_callback(call.id, "⛔ Нет прав доступа.", show_alert=True)
        return
    safe_answer_callback(call.id)
    target_id = call.data.split("_")[2]
    user_states[call.from_user.id] = f"waiting_for_bonus_amount_regular_{target_id}"
    safe_edit_text(
        call.message.chat.id,
        call.message.message_id,
        f"🎁 Сколько кредитов начислить пользователю <code>{html_lib.escape(target_id)}</code> (в каждый раздел)?",
        parse_mode="HTML",
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("ai_choice_"))
def handle_ai_choice(call):
    user_id = call.from_user.id
    choice_idx = call.data.split("_")[2]
    chosen_text = pending_ai.get(f"{user_id}_{choice_idx}")
    file_entry = user_states.get(f"file_{user_id}")
    if not chosen_text or not file_entry:
        safe_answer_callback(call.id, "⚠️ Сессия устарела, отправь фото заново.", show_alert=True)
        return

    safe_answer_callback(call.id)
    _, input_path = file_entry
    safe_edit_text(
        call.message.chat.id,
        call.message.message_id,
        f"✅ Выбран заголовок: <b>{html_lib.escape(chosen_text)}</b>\n⏳ Накладываю на фото...",
        parse_mode="HTML",
    )
    op = temp_path(f"ai_out_{user_id}_{random.randint(1000, 9999)}.jpg")
    try:
        with Image.open(input_path) as src:
            result_img = image_gen.draw_wrapped_caption(src, chosen_text, add_gradient=True, font_ratio=0.068)
        result_img.convert("RGB").save(op, "JPEG", quality=95)
        with open(op, "rb") as photo_f:
            bot.send_photo(call.message.chat.id, photo_f, caption="✅ <b>Креатив готов!</b>", parse_mode="HTML")
        spend_credit(user_id, "creative")
    except Exception as e:
        logger.error("handle_ai_choice error: %s", e)
        bot.send_message(call.message.chat.id, f"❌ Ошибка наложения текста: {e}")
    finally:
        safe_remove(input_path, op)
        user_states.pop(user_id, None)
        user_states.pop(f"file_{user_id}", None)
        for i in range(3):
            pending_ai.pop(f"{user_id}_{i}", None)


# --- ОПЛАТА TELEGRAM STARS (XTR) ---

STARS_PRODUCTS = {
    "stars_pro_3": ("⚡ Тест-драйв PRO (3 дня)", "Полный безлимит на все 50+ инструментов Media Buyer OS на 3 дня", 29, "pro", 3),
    "stars_pack_25": ("Пакет +25 кредитов", "Начисление +25 кредитов во все 4 раздела бота", 75, "credits", 25),
    "stars_pack_100": ("Пакет +100 кредитов", "Начисление +100 кредитов во все 4 раздела бота", 250, "credits", 100),
    "stars_pro_30": ("MetaBreaker Pro (30 дней)", "Полный безлимит на все функции бота на 30 дней", 750, "pro", 30),
    "stars_cpa_parser_30": ("💬 Парсер CPA-Чатов (30 дней)", "Отдельный VIP-модуль: безлимитный парсер живых флуд-чатов CPA & MediaBuying (0 людей/ботов, CSV/TXT) на 30 дней", 350, "cpa_parser", 30),
    "stars_cpa_parser_life": ("👑 Парсер CPA-Чатов (НАВСЕГДА)", "Пожизненный безлимитный доступ к VIP-парсеру живых CPA & MediaBuying флуд-чатов + выгрузки CSV/TXT", 990, "cpa_parser", 0),
}


@bot.callback_query_handler(func=lambda call: call.data in STARS_PRODUCTS)
def send_stars_invoice(call):
    safe_answer_callback(call.id)
    title, desc, stars_amount, reward_type, reward_val = STARS_PRODUCTS[call.data]
    payload = f"stars:{call.data}:{call.from_user.id}:{reward_type}:{reward_val}"
    try:
        bot.send_invoice(
            chat_id=call.message.chat.id,
            title=title,
            description=desc,
            invoice_payload=payload,
            provider_token="",
            currency="XTR",
            prices=[types.LabeledPrice(label=title, amount=stars_amount)],
        )
    except Exception as e:
        logger.error("send_stars_invoice error: %s", e)
        bot.send_message(call.message.chat.id, f"❌ Не удалось выставить счёт в Telegram Stars: {e}")


@bot.pre_checkout_query_handler(func=lambda query: True)
def handle_pre_checkout(pre_checkout_query):
    try:
        bot.answer_pre_checkout_query(pre_checkout_query.id, ok=True)
    except Exception as e:
        logger.error("pre_checkout error: %s", e)


@bot.message_handler(content_types=["successful_payment"])
def handle_successful_payment(message):
    sp = message.successful_payment
    user_id = message.from_user.id
    payload = sp.invoice_payload or ""
    charge_id = sp.telegram_payment_charge_id or f"xtr_{user_id}_{int(time.time())}"

    if is_invoice_used(charge_id):
        return

    parts = payload.split(":")
    reward_type = parts[3] if len(parts) >= 5 else "pro"
    reward_val = int(parts[4]) if len(parts) >= 5 else 30

    mark_invoice_used(charge_id, user_id, f"{sp.total_amount} XTR")

    if reward_type == "pro":
        expiry = grant_pro(user_id, days=reward_val)
        bot.reply_to(
            message,
            f"⭐ <b>Оплата Telegram Stars прошла успешно!</b>\n"
            f"💎 Твой статус <b>Pro (Безлимит)</b> активен до <b>{expiry}</b>!",
            parse_mode="HTML",
        )
    elif reward_type == "cpa_parser":
        expiry = database.grant_cpa_parser_access(user_id, days=reward_val)
        bot.reply_to(
            message,
            f"⭐ <b>VIP-модуль «💬 Парсер CPA-Чатов» активирован!</b>\n"
            f"🔓 Доступ в боте и Mini App открыт до: <b>{expiry}</b>\n"
            f"⏳ Генерирую твой персональный Ed25519 ключ и отправляю Windows Setup...",
            parse_mode="HTML",
        )
        _deliver_cpa_parser_license_and_setup(message.chat.id, user_id, days=reward_val)
    else:
        add_credits_all(user_id, reward_val)
        bot.reply_to(
            message,
            f"⭐ <b>Оплата Telegram Stars прошла успешно!</b>\n"
            f"🎁 Начислено <b>+{reward_val} кредитов</b> во все разделы!",
            parse_mode="HTML",
        )

    try:
        ref_id, bonus_stars = database.credit_partner_revshare(user_id, sp.total_amount, pct=25)
        if ref_id and bonus_stars > 0:
            bot.send_message(
                ref_id,
                f"🤝 <b>Партнёрка 2.0 — Вам начислена ревшара 25%!</b>\n\n"
                f"⭐ Бонус: <b>+{bonus_stars} Stars</b> на партнёрский баланс!\n"
                f"<i>Обменяй их на PRO или закажи вывод в разделе 💎 PRO → 🤝 Партнёрка 2.0!</i>",
                parse_mode="HTML",
            )
    except Exception:
        pass

    try:
        bot.send_message(
            ADMIN_ID,
            f"⭐ <b>Новая оплата Telegram Stars!</b>\n"
            f"👤 @{html_lib.escape(message.from_user.username or 'скрыт')} (ID: <code>{user_id}</code>)\n"
            f"💫 Сумма: <b>{sp.total_amount} XTR</b> ({reward_type}: {reward_val})",
            parse_mode="HTML",
        )
    except Exception:
        pass


@bot.callback_query_handler(func=lambda call: call.data.startswith("muniq_"))
def choose_multi_uniq(call):
    safe_answer_callback(call.id)
    user_id = call.from_user.id
    parts = call.data.split("_")
    if parts[1] == "vid":
        copies = int(parts[2])
        user_states[f"muniq_copies_{user_id}"] = copies
        user_states[user_id] = "waiting_for_multi_uniq_video"
        safe_edit_text(
            call.message.chat.id,
            call.message.message_id,
            f"🎬 Выбрано: <b>{copies} уникальных видео-копий (ZIP)</b>.\nОтправь 1 исходное видео (до 20 МБ):",
            parse_mode="HTML",
        )
    else:
        copies = int(parts[1])
        mirror = parts[2] == "1"
        user_states[f"muniq_copies_{user_id}"] = copies
        user_states[f"muniq_mirror_{user_id}"] = mirror
        user_states[user_id] = "waiting_for_multi_uniq_photo"
        m_txt = " + зеркалирование" if mirror else ""
        safe_edit_text(
            call.message.chat.id,
            call.message.message_id,
            f"📦 Выбрано: <b>{copies} уникальных копий фото{m_txt} (ZIP)</b>.\nОтправь 1 исходное фото:",
            parse_mode="HTML",
        )


@bot.callback_query_handler(func=lambda call: call.data.startswith("wp_lang_"))
def choose_whitepage_lang(call):
    safe_answer_callback(call.id)
    user_id = call.from_user.id
    wp_lang = call.data.replace("wp_lang_", "")
    user_states[f"wp_lang_{user_id}"] = wp_lang
    user_states[user_id] = "waiting_for_whitepage_niche"
    safe_edit_text(
        call.message.chat.id,
        call.message.message_id,
        f"📄 Язык White Page: <b>{wp_lang}</b>.\n"
        f"Теперь введи белую нишу (например: <code>coffee shop</code>, <code>fitness studio</code>, <code>ремонт квартир</code>):",
        parse_mode="HTML",
    )


# --- ОПЛАТА CRYPTOBOT ---

CRYPTO_PRODUCTS = {
    "buy_pro": ("14.99", "MetaBreaker Pro (30 дней)", "pro", 30, 750, "USDT"),
    "buy_pro_ton": ("14.99", "MetaBreaker Pro (30 дней)", "pro", 30, 750, "TON"),
    "buy_cpa_parser_30": ("6.99", "VIP Парсер CPA-Чатов (30 дней)", "cpa_parser", 30, 350, "USDT"),
    "buy_cpa_parser_30_ton": ("6.99", "VIP Парсер CPA-Чатов (30 дней)", "cpa_parser", 30, 350, "TON"),
    "buy_cpa_parser_life": ("19.99", "VIP Парсер CPA-Чатов (НАВСЕГДА)", "cpa_parser", 0, 990, "USDT"),
    "buy_cpa_parser_life_ton": ("19.99", "VIP Парсер CPA-Чатов (НАВСЕГДА)", "cpa_parser", 0, 990, "TON"),
}


@bot.callback_query_handler(func=lambda call: call.data in CRYPTO_PRODUCTS)
def process_buy_pro(call):
    safe_answer_callback(call.id)
    user_id = call.from_user.id
    amount_usd, prod_title, prod_kind, prod_days, _, pay_asset = CRYPTO_PRODUCTS[call.data]
    msg = bot.send_message(call.message.chat.id, f"⏳ Создаю счет в CryptoBot ({pay_asset})...")

    try:
        headers = {"Crypto-Pay-API-Token": CRYPTOBOT_TOKEN}
        inv_payload = f"user_{user_id}" if prod_kind == "pro" else f"cpaparser_{prod_days}_{user_id}"
        if pay_asset == "TON":
            payload = {
                "currency_type": "fiat",
                "fiat": "USD",
                "accepted_assets": "TON",
                "amount": amount_usd,
                "description": f"{prod_title} (TON) для {user_id}",
                "payload": inv_payload,
            }
            price_label = f"${amount_usd} в TON (по курсу CryptoBot)"
        else:
            payload = {
                "asset": "USDT",
                "amount": amount_usd,
                "description": f"{prod_title} для {user_id}",
                "payload": inv_payload,
            }
            price_label = f"{amount_usd} USDT"
        r = requests.post("https://pay.crypt.bot/api/createInvoice", json=payload, headers=headers, timeout=15)
        data = r.json()

        if data.get("ok"):
            inv = data["result"]
            invoice_id = str(inv["invoice_id"])
            pay_url = inv["bot_invoice_url"]
            user_states[f"pay_inv_{user_id}"] = invoice_id

            markup = types.InlineKeyboardMarkup()
            markup.add(types.InlineKeyboardButton(f"💸 Оплатить {pay_asset} в CryptoBot", url=pay_url))
            markup.add(types.InlineKeyboardButton("✅ Я оплатил (Проверить)", callback_data=f"check_pay_{invoice_id}"))
            safe_edit_text(
                call.message.chat.id,
                msg.message_id,
                text=(
                    f"💳 <b>Счет #{invoice_id} создан!</b>\n"
                    f"📦 Товар: <b>{prod_title}</b>\n"
                    f"💵 К оплате: <b>{price_label}</b> по кнопке ниже.\n"
                    f"После оплаты нажми «Я оплатил», чтобы я проверил статус."
                ),
                reply_markup=markup,
                parse_mode="HTML",
            )
        else:
            safe_edit_text(call.message.chat.id, msg.message_id, "❌ Ошибка CryptoBot API. Проверь токен в .env.")
    except Exception as e:
        safe_edit_text(call.message.chat.id, msg.message_id, f"❌ Ошибка создания счета: {e}")


@bot.callback_query_handler(func=lambda call: call.data == "check_pay" or call.data.startswith("check_pay_"))
def check_payment(call):
    safe_answer_callback(call.id)
    user_id = call.from_user.id
    invoice_id = call.data.split("_", 2)[2] if call.data.startswith("check_pay_") else user_states.get(f"pay_inv_{user_id}")
    safe_edit_text(call.message.chat.id, call.message.message_id, "⏳ <b>Проверяю оплату в CryptoBot...</b>", parse_mode="HTML")

    try:
        headers = {"Crypto-Pay-API-Token": CRYPTOBOT_TOKEN}
        params = {"status": "paid"}
        if invoice_id:
            params["invoice_ids"] = str(invoice_id)

        r = requests.get("https://pay.crypt.bot/api/getInvoices", headers=headers, params=params, timeout=15)
        data = r.json()

        paid_invoice = None
        valid_payloads = {f"user_{user_id}", f"cpaparser_30_{user_id}", f"cpaparser_0_{user_id}"}
        if data.get("ok"):
            for inv in data.get("result", {}).get("items", []):
                inv_id = str(inv.get("invoice_id", ""))
                if (
                    inv.get("payload") in valid_payloads
                    and inv.get("status") == "paid"
                    and inv_id
                    and not is_invoice_used(inv_id)
                ):
                    paid_invoice = inv
                    break

        if paid_invoice:
            inv_id = str(paid_invoice["invoice_id"])
            inv_pl = str(paid_invoice.get("payload", ""))
            mark_invoice_used(inv_id, user_id, paid_invoice.get("amount", "14.99"))
            user_states.pop(f"pay_inv_{user_id}", None)

            if inv_pl.startswith("cpaparser_"):
                days = int(inv_pl.split("_")[1])
                expiry = database.grant_cpa_parser_access(user_id, days=days)
                rev_base = 350 if days > 0 else 990
                user_msg = (
                    f"🎉 <b>Оплата подтверждена!</b>\n"
                    f"💬 VIP-модуль <b>«Парсер CPA-Чатов»</b> активирован до <b>{expiry}</b>!\n"
                    f"Жми /parse_chats или открой вкладку «💬 CPA-Чаты» в Mini App."
                )
                adm_prod = f"VIP Парсер CPA-Чатов ({expiry})"
            else:
                expiry = grant_pro(user_id, days=30)
                rev_base = 750
                user_msg = f"🎉 <b>Оплата подтверждена!</b>\nТвой статус: <b>Pro (Безлимит)</b> активен до <b>{expiry}</b>."
                adm_prod = f"Pro (до {expiry})"

            try:
                paid_asset = str(paid_invoice.get("paid_asset") or paid_invoice.get("asset") or "USDT").upper()
                ref_id, bonus_stars = database.credit_partner_revshare(user_id, rev_base, pct=25)
                if ref_id and bonus_stars > 0:
                    usdt_eq = round(bonus_stars * 0.02, 2)
                    bot.send_message(
                        ref_id,
                        f"🤝 <b>Партнёрка — Ревшара 25% ({paid_asset} CryptoBot)!</b>\n"
                        f"Начислено <b>+{bonus_stars} Stars</b> (≈ ${usdt_eq:.2f} USDT).\n"
                        f"Вывести можно в USDT, TON или Stars в разделе «Партнёрка» в Студии.",
                        parse_mode="HTML",
                    )
            except Exception:
                pass

            safe_edit_text(
                call.message.chat.id,
                call.message.message_id,
                text=user_msg,
                parse_mode="HTML",
            )
            if inv_pl.startswith("cpaparser_"):
                _deliver_cpa_parser_license_and_setup(call.message.chat.id, user_id, days=int(inv_pl.split("_")[1]))
            bot.send_message(
                ADMIN_ID,
                f"💰 <b>Успешная оплата!</b>\nЮзер @{html_lib.escape(call.from_user.username or 'скрыт')} "
                f"(ID: <code>{user_id}</code>) купил {adm_prod} (счет #{inv_id}).",
                parse_mode="HTML",
            )
        else:
            retry_cb = f"check_pay_{invoice_id}" if invoice_id else "check_pay"
            retry_markup = types.InlineKeyboardMarkup()
            retry_markup.add(types.InlineKeyboardButton("🔄 Проверить еще раз", callback_data=retry_cb))
            safe_edit_text(
                call.message.chat.id,
                call.message.message_id,
                text="⏳ <b>Оплата пока не найдена.</b>\n\nПодожди 1–2 минуты и нажми «Проверить еще раз».",
                reply_markup=retry_markup,
                parse_mode="HTML",
            )
            markup = types.InlineKeyboardMarkup()
            markup.add(types.InlineKeyboardButton("✅ Выдать Pro вручную", callback_data=f"manual_pro_{user_id}"))
            bot.send_message(
                ADMIN_ID,
                f"⚠️ <b>Юзер нажал «Я оплатил», но API не нашел оплату!</b>\n\n"
                f"👤 @{html_lib.escape(call.from_user.username or 'скрыт')} | ID: <code>{user_id}</code>\n"
                f"🧾 Счет: <code>{html_lib.escape(str(invoice_id or '—'))}</code>",
                reply_markup=markup,
                parse_mode="HTML",
            )
    except Exception as e:
        safe_edit_text(call.message.chat.id, call.message.message_id, f"❌ Ошибка проверки API: {e}")


@bot.callback_query_handler(func=lambda call: call.data.startswith("manual_pro_"))
def manual_pro_grant(call):
    if not is_admin(call.from_user.id):
        safe_answer_callback(call.id, "⛔ Нет прав доступа.", show_alert=True)
        return
    safe_answer_callback(call.id, "✅ Pro выдан")
    target_id = int(call.data.split("_")[2])
    expiry = grant_pro(target_id, days=30)
    safe_edit_text(
        call.message.chat.id,
        call.message.message_id,
        f"✅ Выдан Pro юзеру <code>{target_id}</code> до <b>{expiry}</b>.",
        parse_mode="HTML",
    )
    try:
        bot.send_message(
            target_id,
            f"🎉 <b>Твой Pro активирован до {expiry}!</b>\nАдминистратор подтвердил оплату. Приятной работы!",
            parse_mode="HTML",
        )
    except Exception:
        pass


@bot.callback_query_handler(func=lambda call: call.data == "bot_spin_wheel" or call.data.startswith(("bot_q_", "mb_geo_", "v7_chk_", "adm_rel_", "kt_")))
def handle_mb_quick_callbacks(call):
    uid = call.from_user.id
    if call.data.startswith("kt_"):
        act = call.data[3:]
        if act == "connect":
            safe_answer_callback(call.id)
            user_states[uid] = "kt_setup"
            bot.send_message(
                call.message.chat.id,
                "🔌 <b>Подключение Keitaro (Admin API v1)</b>\n\n"
                "Отправь в формате:\n<code>https://твой-трекер.com | твой_API_ключ</code>\n\n"
                "<i>Где взять ключ: Keitaro → Профиль (иконка справа сверху) → API Keys → Создать.</i>",
                parse_mode="HTML",
            )
            return
        if act == "postback":
            safe_answer_callback(call.id)
            tok = ensure_keitaro_postback_token(uid)
            pb_url = keitaro_module.build_postback_url(_get_live_webapp_url(), tok)
            bot.send_message(
                call.message.chat.id,
                f"🔔 <b>Твой личный Keitaro S2S Postback URL:</b>\n\n"
                f"<code>{html_lib.escape(pb_url)}</code>\n\n"
                f"Вставь эту ссылку в Keitaro (Кампания → S2S Postbacks или Партнёрка) — каждый новый лид и апрув будет мгновенно прилетать пушем сюда в Telegram!",
                parse_mode="HTML",
            )
            return
        cfg = get_keitaro_config(uid)
        if not cfg or not cfg.get("base_url") or not cfg.get("api_key"):
            safe_answer_callback(call.id, "⚠️ Сначала подключи Keitaro!", show_alert=True)
            return
        safe_answer_callback(call.id, "⏳ Загружаю из Keitaro...")
        try:
            if act in ("rep_today", "rep_7d"):
                iv = "today" if act == "rep_today" else "7d"
                rep = keitaro_module.get_report(cfg["base_url"], cfg["api_key"], iv, "campaign")
                s = rep["summary"]
                rows = "\n".join(
                    f"• <b>{html_lib.escape(r['name'][:26])}</b>: {r['clicks']}кл / {r['leads']}л / {r['sales']}ап | <b>{'+' if r['profit']>=0 else ''}${r['profit']}</b> ({r['roi']}%)"
                    for r in rep["rows"][:10]
                ) or "Данных за период нет."
                bot.send_message(
                    call.message.chat.id,
                    f"📊 <b>Keitaro Статистика ({'Сегодня' if iv=='today' else '7 дней'})</b>\n\n"
                    f"👆 Клики: <b>{s['clicks']}</b> | Лиды: <b>{s['leads']}</b> | Апрув: <b>{s['sales']}</b>\n"
                    f"💸 Спенд: <b>${s['cost']}</b> | Доход: <b>${s['revenue']}</b>\n"
                    f"💰 Профит: <b>{'+' if s['profit']>=0 else ''}${s['profit']} (ROI {s['roi']}%)</b>\n\n{rows}",
                    parse_mode="HTML",
                )
            elif act == "camps":
                camps = keitaro_module.get_campaigns(cfg["base_url"], cfg["api_key"], limit=12)
                if not camps:
                    bot.send_message(call.message.chat.id, "🎯 Кампаний в Keitaro не найдено.")
                    return
                kb = types.InlineKeyboardMarkup(row_width=1)
                lines = ["🎯 <b>Кампании Keitaro (жми кнопку ниже для Стоп/Старт):</b>\n"]
                for c in camps:
                    is_act = c["state"] == "active"
                    lines.append(f"{'🟢' if is_act else '⏸️'} <b>#{c['id']} {html_lib.escape(c['name'][:30])}</b>\n   <code>{html_lib.escape(c['url'])}</code>")
                    kb.add(types.InlineKeyboardButton(
                        f"{'⏸️ Остановить' if is_act else '▶️ Запустить'} #{c['id']} {c['name'][:18]}",
                        callback_data=f"kt_tog_{c['id']}_{'disabled' if is_act else 'active'}",
                    ))
                bot.send_message(call.message.chat.id, "\n".join(lines)[:4000], reply_markup=kb, parse_mode="HTML")
            elif act.startswith("tog_"):
                _, cid_s, new_st = act.split("_", 2)
                res = keitaro_module.toggle_campaign_state(cfg["base_url"], cfg["api_key"], int(cid_s), new_st)
                bot.send_message(call.message.chat.id, f"✅ Кампания <b>#{res['id']}</b> переведена в статус: <b>{res['state'].upper()}</b>", parse_mode="HTML")
            elif act == "assets":
                doms = keitaro_module.get_domains(cfg["base_url"], cfg["api_key"])
                offs = keitaro_module.get_offers(cfg["base_url"], cfg["api_key"])
                d_txt = "\n".join(f"• <code>{html_lib.escape(d['name'])}</code> — SSL: {html_lib.escape(d['ssl_status'])}" for d in doms[:12]) or "—"
                o_txt = "\n".join(f"• {html_lib.escape(o['name'][:30])} — <b>{o['payout']} {html_lib.escape(o['currency'])}</b>" for o in offs[:12]) or "—"
                bot.send_message(call.message.chat.id, f"🌐 <b>Домены Keitaro ({len(doms)}):</b>\n{d_txt}\n\n📦 <b>Офферы ({len(offs)}):</b>\n{o_txt}", parse_mode="HTML")
            elif act == "guard_tog":
                g = get_keitaro_guard(uid)
                new_en = not g["enabled"]
                save_keitaro_guard(uid, new_en, g["max_spend_zero_leads"], g["min_roi_alert"], g["check_domains"], g["daily_digest"])
                bot.send_message(
                    call.message.chat.id,
                    f"🚨 <b>Keitaro Auto-Guard 24/7: {'ВКЛЮЧЁН ✅' if new_en else 'ВЫКЛЮЧЕН ⏸️'}</b>\n"
                    f"Порог слива без лидов: <b>${g['max_spend_zero_leads']:.0f}</b> | ROI алерт: <b>{g['min_roi_alert']:.0f}%</b>\n"
                    f"<i>Тонкая настройка порогов доступна в Mini App → Keitaro!</i>",
                    parse_mode="HTML",
                )
            elif act == "guard_scan":
                bot.send_message(call.message.chat.id, "🔍 Запускаю проверку кампаний и доменов Keitaro...")
                res = autopilot_module.run_keitaro_guard_cycle(force_user_id=uid)
                det = "\n".join(f"• {html_lib.escape(x)}" for x in (res.get("details") or []))
                bot.send_message(call.message.chat.id, f"🛡️ <b>Результат Auto-Guard:</b>\n\n{det}", parse_mode="HTML")
        except Exception as e:
            bot.send_message(call.message.chat.id, f"❌ Ошибка Keitaro: {html_lib.escape(str(e))}", parse_mode="HTML")
        return
    if call.data.startswith("v8_team_"):
        t_act = call.data.replace("v8_team_", "", 1)
        safe_answer_callback(call.id)
        if t_act == "create":
            user_states[uid] = "v8_team_create"
            bot.send_message(call.message.chat.id, "👥 Введи название новой команды (например <code>Apex Buyers Team</code>):", parse_mode="HTML")
        elif t_act == "join":
            user_states[uid] = "v8_team_join"
            bot.send_message(call.message.chat.id, "🔑 Введи инвайт-код команды (например <code>TEAM-A1B2C3</code>):", parse_mode="HTML")
        elif t_act == "leave":
            leave_team(uid)
            bot.send_message(call.message.chat.id, "👋 Ты вышел из команды.")
        return
    if call.data.startswith("v9_dm_"):
        dm_act = call.data.replace("v9_dm_", "", 1)
        safe_answer_callback(call.id)
        if dm_act == "add":
            user_states[uid] = "v9_dm_add"
            bot.send_message(call.message.chat.id, "🌐 Отправь домен или URL лендинга для мониторинга 24/7 (например <code>https://my-offer.site</code>):", parse_mode="HTML")
        elif dm_act == "check":
            bot.send_message(call.message.chat.id, "🔍 Проверяю все твои домены и SSL-сертификаты...")
            res = autopilot_module.run_domain_monitor_cycle(force_user_id=uid)
            lines = []
            for r in (res.get("results") or []):
                ico = "🟢" if r["status"] == "ok" else ("🟡" if r["status"] == "ssl_expiring" else "🔴")
                lines.append(f"{ico} <code>{html_lib.escape(r['url'])}</code> — HTTP {r['code']} • {r['ttfb_ms']}мс • SSL {r['ssl_days']}д")
            bot.send_message(call.message.chat.id, "🔔 <b>Результат Монитора Доменов:</b>\n\n" + ("\n".join(lines) or "Список доменов пуст."), parse_mode="HTML")
        return
    if call.data.startswith("v9_prt_"):
        p_act = call.data.replace("v9_prt_", "", 1)
        if p_act in ("pro_3", "pack_25", "pro_30"):
            ok, msg = database.partner_redeem_reward(uid, p_act)
            safe_answer_callback(call.id, msg[:190], show_alert=True)
        elif p_act == "payout":
            safe_answer_callback(call.id)
            user_states[uid] = "v9_prt_payout"
            bot.send_message(call.message.chat.id, "💸 Укажи свой <code>@username</code> или USDT TRC20/TON кошелёк для заявки на вывод (от 100 ⭐):", parse_mode="HTML")
        return
    if call.data == "bot_spin_wheel":
        res = spin_fortune_wheel(uid)
        safe_answer_callback(call.id, res.get("message", "Готово!")[:190], show_alert=True)
        return
    if call.data.startswith("bot_q_"):
        qid = call.data.replace("bot_q_", "", 1)
        ok, msg = claim_quest(uid, qid)
        safe_answer_callback(call.id, msg[:190], show_alert=True)
        return
    if call.data.startswith("v7_chk_"):
        src = call.data.replace("v7_chk_", "", 1)
        safe_answer_callback(call.id)
        data = mediabuyer_module.get_prelaunch_checklist(src)
        lines = "\n".join(f"☐ {i}. {html_lib.escape(it)}" for i, it in enumerate(data["items"], 1))
        bot.send_message(call.message.chat.id, f"🧪 <b>Pre-Launch Чек-лист ({src.upper()}):</b>\n\n{lines}", parse_mode="HTML")
        return
    if call.data.startswith("adm_rel_"):
        if not is_admin(uid):
            safe_answer_callback(call.id, "⛔ Только для админа", show_alert=True)
            return
        act = call.data.replace("adm_rel_", "", 1)
        if act == "toggle":
            cur = release_manager.is_auto_publish_enabled()
            release_manager.set_auto_publish_enabled(not cur)
            safe_answer_callback(call.id, f"Авто-публикация: {'ВКЛ ✅' if not cur else 'ВЫКЛ ⏸️'}", show_alert=True)
        elif act == "pubnow":
            safe_answer_callback(call.id, "🚀 Запускаю публикацию обновления...")
            res = release_manager.publish_release(send_channel=True, send_users=True, force=True)
            bot.send_message(
                call.message.chat.id,
                f"✅ <b>Релиз v{res.get('version')} опубликован!</b>\nКанал msg #{res.get('channel_msg_id')} • Юзерам доставлено: <b>{res.get('users_sent')}</b>",
                parse_mode="HTML",
            )
        return
    if call.data.startswith("mb_geo_"):
        code = call.data.replace("mb_geo_", "", 1)
        safe_answer_callback(call.id)
        p = mediabuyer_module.get_geo_pulse(code)
        bot.send_message(
            call.message.chat.id,
            f"🌎 <b>{p['name']}</b> • 🕒 <b>{p['local_time']}</b> ({p['utc_offset']})\n"
            f"<b>{p['status_label']}</b>\n\n"
            f"⏰ Прайм-тайм: <b>{p['prime']}</b>\n"
            f"💵 Валюта: <b>{p['currency']}</b>\n"
            f"📊 CPM / CPC: <b>{p['cpm']}</b> / <b>{p['cpc']}</b>\n"
            f"💳 Платёжки: {p['pay']}\n"
            f"💬 Мессенджеры: {p['messengers']}\n\n"
            f"⚠️ <b>Табу и советы:</b> {html_lib.escape(p['taboo'])}",
            parse_mode="HTML",
        )
        return


# --- ТЕКСТОВЫЙ ОБРАБОТЧИК ---

@bot.message_handler(content_types=["text"])
def handle_text(message):
    user_id = message.from_user.id
    if is_rate_limited(user_id):
        return
    text = (message.text or "").strip()
    state = user_states.get(user_id)
    lang = get_lang(user_id)

    # --- НАВИГАЦИЯ ---
    if text in ("⬅️ Назад", "⬅️ Back"):
        clear_user_flow(user_id)
        live_url = _get_live_webapp_url()
        bot.send_message(
            message.chat.id,
            "🏠 Главное меню (v6.0 Media Buyer OS):" if lang == "ru" else "🏠 Main menu (v6.0 Media Buyer OS):",
            reply_markup=get_main_kb(user_id, lang, live_url),
        )
        return
    elif text in ("🔥 Медиабаер PRO", "🔥 Media Buyer PRO"):
        clear_user_flow(user_id)
        bot.send_message(
            message.chat.id,
            "🔥 <b>Media Buyer OS v6.0 — Боевой комбайн медиабаера!</b>\n\nВыбери инструмент ниже:",
            reply_markup=get_mediabuyer_kb(),
            parse_mode="HTML",
        )
        return
    elif text in ("⚡ Студия Mini App", "⚡ Mini App Studio", "⚡ Открыть Студию", "⚡ Open Studio"):
        clear_user_flow(user_id)
        live_url = _get_live_webapp_url()
        if live_url:
            try:
                bot.set_chat_menu_button(
                    chat_id=message.chat.id,
                    menu_button=types.MenuButtonWebApp(type="web_app", text="⚡ Студия", web_app=types.WebAppInfo(url=live_url)),
                )
            except Exception:
                pass
            kb = types.InlineKeyboardMarkup()
            kb.add(types.InlineKeyboardButton("⚡ Открыть Mini App v6.0", web_app=types.WebAppInfo(url=live_url)))
            bot.send_message(message.chat.id, "🚀 <b>Свежая ссылка на Mini App Studio v6.0 готова — нажимай:</b>", reply_markup=kb, parse_mode="HTML")
        else:
            bot.reply_to(message, "⚠️ Mini App сервер сейчас запускается, попробуй через 5 секунд.")
        return
    elif text in ("🎡 Колесо и Квесты", "🎡 Wheel & Quests"):
        clear_user_flow(user_id)
        quests = get_quests_status(user_id)
        lines = ["🎡 <b>Колесо Фортуны & 🎯 Quest Hub</b>\n\nКрути колесо каждые 24 часа и выполняй задания за бесплатные кредиты и дни PRO:\n"]
        kb = types.InlineKeyboardMarkup(row_width=1)
        kb.add(types.InlineKeyboardButton("🎡 Крутить Колесо Фортуны (бесплатно!)", callback_data="bot_spin_wheel"))
        for q in quests:
            st_ico = "✅" if q["claimed"] else ("🎁" if q["ready"] else "⏳")
            lines.append(f"{st_ico} <b>{q['title']}</b> ({q['progress']}/{q['target']}) → {q['reward_label']}")
            if q["ready"]:
                kb.add(types.InlineKeyboardButton(f"🎁 Забрать: {q['title']} ({q['reward_label']})", callback_data=f"bot_q_{q['id']}"))
        bot.send_message(message.chat.id, "\n".join(lines), reply_markup=kb, parse_mode="HTML")
        return
    elif text == "🌎 ГЕО-Пульт":
        clear_user_flow(user_id)
        kb = types.InlineKeyboardMarkup(row_width=3)
        btns = [types.InlineKeyboardButton(v["name"], callback_data=f"mb_geo_{k}") for k, v in mediabuyer_module.GEO_DATABASE.items()]
        kb.add(*btns)
        bot.send_message(
            message.chat.id,
            "🌎 <b>ГЕО-Пульт Медиабаера</b>\nВыбери страну — покажу живое локальное время, прайм-тайм залива, CPM/CPC, платёжки и табу:",
            reply_markup=kb,
            parse_mode="HTML",
        )
        return
    elif text == "🧪 Pre-Launch Чек":
        clear_user_flow(user_id)
        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton("📘 Facebook Ads", callback_data="v7_chk_facebook"),
            types.InlineKeyboardButton("🎵 TikTok Ads", callback_data="v7_chk_tiktok"),
            types.InlineKeyboardButton("🔍 Google Ads", callback_data="v7_chk_google"),
            types.InlineKeyboardButton("✈️ Telegram Ads", callback_data="v7_chk_telegram"),
        )
        bot.send_message(message.chat.id, "🧪 <b>Выбери источник трафика для Pre-Launch чек-листа:</b>", reply_markup=kb, parse_mode="HTML")
        return
    elif text == "🟣 Keitaro PRO":
        clear_user_flow(user_id)
        cfg = get_keitaro_config(user_id)
        connected = bool(cfg and cfg.get("base_url") and cfg.get("api_key"))
        status_line = f"🟢 Подключён: <code>{html_lib.escape(cfg['base_url'])}</code>" if connected else "🔴 Пока не подключён"
        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton("🔌 Подключить / Сменить", callback_data="kt_connect"),
            types.InlineKeyboardButton("🔔 S2S Postback URL", callback_data="kt_postback"),
            types.InlineKeyboardButton("📊 Стата Сегодня", callback_data="kt_rep_today"),
            types.InlineKeyboardButton("📅 Стата 7 дней", callback_data="kt_rep_7d"),
            types.InlineKeyboardButton("🎯 Кампании (Вкл/Стоп)", callback_data="kt_camps"),
            types.InlineKeyboardButton("🌐 Домены и Офферы", callback_data="kt_assets"),
            types.InlineKeyboardButton("🚨 Auto-Guard Вкл/Выкл", callback_data="kt_guard_tog"),
            types.InlineKeyboardButton("🔍 Проверить сейчас", callback_data="kt_guard_scan"),
        )
        g_st = get_keitaro_guard(user_id)
        g_line = f"🛡️ Auto-Guard 24/7: <b>{'ВКЛ ✅' if g_st['enabled'] else 'ВЫКЛ ⏸️'}</b> (порог ${g_st['max_spend_zero_leads']:.0f} без лидов)"
        bot.send_message(
            message.chat.id,
            f"🟣 <b>Keitaro PRO — Прямая интеграция (Admin API v1 + S2S + Auto-Guard)</b>\n\n"
            f"Статус: {status_line}\n{g_line}\n\n"
            f"Управляй кампаниями, получай алерты о сливе с 1-клик кнопкой Стоп и вечерний P&L дайджест!",
            reply_markup=kb,
            parse_mode="HTML",
        )
        return
    elif text == "👥 Команда":
        clear_user_flow(user_id)
        team = get_user_team(user_id)
        kb = types.InlineKeyboardMarkup(row_width=2)
        if team:
            mem_lines = "\n".join(
                f"• <b>{html_lib.escape(m['name'])}</b> ({m['role']}) — профит <b>${m['profit']:+.0f}</b> | {m['ops']} оп."
                for m in team["members"][:10]
            )
            kb.add(types.InlineKeyboardButton("🚪 Выйти из команды", callback_data="v8_team_leave"))
            bot.send_message(
                message.chat.id,
                f"👥 <b>Команда «{html_lib.escape(team['name'])}»</b>\n"
                f"🔑 Инвайт-код: <code>{team['invite_code']}</code>\n"
                f"💰 Общий профит: <b>${team['total_profit']:+.2f}</b>\n\n"
                f"<b>Участники ({len(team['members'])}):</b>\n{mem_lines}\n\n"
                f"<i>Общая лента крео/связок команды доступна в Mini App → PRO → 👥 Команда!</i>",
                reply_markup=kb,
                parse_mode="HTML",
            )
        else:
            kb.add(
                types.InlineKeyboardButton("➕ Создать команду", callback_data="v8_team_create"),
                types.InlineKeyboardButton("🔑 Вступить по коду", callback_data="v8_team_join"),
            )
            bot.send_message(
                message.chat.id,
                "👥 <b>Командный режим (Team Spaces v8.0)</b>\n\n"
                "Объединяй баеров в команду: общий профит-лидерборд и общая лента лучших креативов/связок!",
                reply_markup=kb,
                parse_mode="HTML",
            )
        return
    elif text == "🔔 Монитор Доменов":
        clear_user_flow(user_id)
        mons = database.list_domain_monitors(user_id)
        lines = "\n".join(
            f"{'🟢' if m['status']=='ok' else ('🟡' if m['status']=='ssl_expiring' else '🔴')} <code>{html_lib.escape(m['url'])}</code> (HTTP {m['code']}, SSL {m['ssl_days']}д)"
            for m in mons
        ) or "Пока нет добавленных доменов."
        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton("➕ Добавить домен", callback_data="v9_dm_add"),
            types.InlineKeyboardButton("🔍 Проверить сейчас", callback_data="v9_dm_check"),
        )
        bot.send_message(
            message.chat.id,
            f"🔔 <b>Монитор Доменов и Лендингов 24/7</b>\n"
            f"Каждые 30 мин проверяю доступность, редиректы и SSL (предупреждаю за 7 дней до истечения) — даже без Keitaro!\n\n{lines}",
            reply_markup=kb,
            parse_mode="HTML",
        )
        return
    elif text == "🤝 Партнёрка 2.0":
        clear_user_flow(user_id)
        ps = database.get_partner_stats(user_id)
        ref_link = f"https://t.me/{bot.get_me().username}?start=ref_{user_id}"
        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton("⚡ PRO 3д (29 ⭐)", callback_data="v9_prt_pro_3"),
            types.InlineKeyboardButton("🎁 +25 кред (75 ⭐)", callback_data="v9_prt_pack_25"),
            types.InlineKeyboardButton("💎 PRO 30д (750 ⭐)", callback_data="v9_prt_pro_30"),
            types.InlineKeyboardButton("💸 Вывод (от 100 ⭐)", callback_data="v9_prt_payout"),
        )
        bot.send_message(
            message.chat.id,
            f"🤝 <b>Партнёрская программа 2.0 — Ревшара 25%!</b>\n\n"
            f"⭐ Баланс: <b>{ps['balance_stars']} Stars</b> (всего заработано: <b>{ps['earned_total']} ⭐</b>)\n"
            f"👥 Приглашено: <b>{ps['refs_total']}</b> (из них PRO: <b>{ps['refs_pro']}</b>)\n\n"
            f"🔗 Твоя партнёрская ссылка:\n<code>{ref_link}</code>\n\n"
            f"<i>С каждой покупки PRO/кредитов твоими рефералами тебе автоматически капает 25% в Stars!</i>",
            reply_markup=kb,
            parse_mode="HTML",
        )
        return
    elif text in ("🔥 Медиабаер PRO", "🔥 Media Buyer PRO", "⚙️ PRO-комбайны"):
        clear_user_flow(user_id)
        bot.send_message(
            message.chat.id,
            "⚙️ <b>PRO-комбайны для медиабаеров</b>\nВыбери инструмент или открой Mini App для полного набора:",
            reply_markup=get_mediabuyer_kb(),
            parse_mode="HTML",
        )
        return
    elif text in ("📱 Макеты и Видео", "📱 Mockups & Video"):
        clear_user_flow(user_id)
        bot.send_message(
            message.chat.id,
            "📱 <b>iPhone-макеты и видео</b>\nВыбери, что сгенерировать:",
            reply_markup=get_mockups_kb(),
            parse_mode="HTML",
        )
        return
    elif text in ("💎 Подписка", "💳 Подписка", "💳 Subscription"):
        clear_user_flow(user_id)
        bot.send_message(
            message.chat.id,
            "💎 <b>Подписка MetaBreaker PRO</b>\nВыбери тариф или пакет кредитов:",
            reply_markup=get_shop_kb(lang),
            parse_mode="HTML",
        )
        return
    elif text in ("🎨 Креативы", "🎨 Creatives", "🎨 Фото и ИИ", "🎨 Photo & AI"):
        clear_user_flow(user_id)
        bot.send_message(message.chat.id, "🎨 <b>Фото и ИИ</b>\nВыбери нужный инструмент:", reply_markup=get_creative_kb(), parse_mode="HTML")
        return
    elif text in ("🤖 ИИ", "🤖 AI"):
        clear_user_flow(user_id)
        bot.send_message(message.chat.id, "🤖 <b>ИИ-Студия</b>", reply_markup=get_ai_kb(), parse_mode="HTML")
        return
    elif text in ("📥 Видео", "📥 Video"):
        clear_user_flow(user_id)
        bot.send_message(message.chat.id, "📥 <b>Видео-Студия</b>", reply_markup=get_video_kb(), parse_mode="HTML")
        return
    elif text in ("🛠 Инструменты", "🛠 Tools"):
        clear_user_flow(user_id)
        bot.send_message(message.chat.id, "🛠 <b>Инструменты</b>", reply_markup=get_tools_kb(), parse_mode="HTML")
        return
    elif text in ("👑 Админ-панель", "👑 Admin Panel") and is_admin(user_id):
        clear_user_flow(user_id)
        bot.send_message(message.chat.id, "👑 <b>Админ-панель PRO</b>", reply_markup=get_admin_kb(), parse_mode="HTML")
        return

    # --- АДМИН ФУНКЦИИ ---
    if is_admin(user_id):
        if text == "📊 Статистика":
            st = get_detailed_stats()
            top_lines = []
            for idx, (fn, un, uid, ops) in enumerate(st["top_users"], 1):
                uname = f"@{html_lib.escape(un)}" if un else f"<code>{uid}</code>"
                top_lines.append(f"{idx}. {html_lib.escape(fn or 'User')} ({uname}) — <b>{ops}</b> оп.")
            top_block = "\n".join(top_lines) if top_lines else "—"
            sys_block = tools_module.get_system_health()
            bot.reply_to(
                message,
                f"📊 <b>Аналитика MetaBreaker AI</b>\n\n"
                f"👥 Всего юзеров: <b>{st['total_users']}</b> (+{st['new_24h']} за 24ч / +{st['new_7d']} за 7д)\n"
                f"💎 Активных Pro: <b>{st['total_pro']}</b>\n"
                f"⚙️ Всего операций: <b>{st['total_ops']}</b>\n"
                f"🎫 Открытых тикетов: <b>{st['open_tickets']}</b> | 🎟️ Промокодов: <b>{st['promos_count']}</b>\n\n"
                f"🏆 <b>Топ-5 активных:</b>\n{top_block}\n\n"
                f"{sys_block}",
                parse_mode="HTML",
            )
            return
        elif text == "📥 Экспорт БД (.csv)":
            bio = export_users_csv()
            bot.send_document(message.chat.id, bio, caption="✅ Выгрузка базы пользователей (.csv)")
            return
        elif text == "🎟️ Промокоды":
            promos = list_promocodes()
            plist = "\n".join(
                f"• <code>{html_lib.escape(c)}</code> — {'💎 Pro ' + str(val) + ' дн.' if rt == 'pro' else '🎁 +' + str(val) + ' кред.'} ({u}/{m})"
                for c, rt, val, u, m in promos
            ) or "Пока нет промокодов."
            user_states[user_id] = "waiting_for_new_promo"
            bot.reply_to(
                message,
                f"🎟️ <b>Активные промокоды:</b>\n{plist}\n\n"
                f"➕ Чтобы создать новый, отправь в формате:\n"
                f"<code>КОД | credits или pro | значение | макс_активаций</code>\n"
                f"Примеры:\n<code>START50 | credits | 50 | 100</code>\n<code>VIP7 | pro | 7 | 20</code>",
                parse_mode="HTML",
            )
            return
        elif text == "📢 Пост в канал":
            user_states[user_id] = "waiting_for_channel_post"
            bot.reply_to(message, "📢 Отправь сообщение (текст/фото/видео/документ) для публикации в канале.")
            return
        elif text == "📢 Рассылка":
            user_states[user_id] = "waiting_for_broadcast"
            bot.reply_to(message, "📢 Отправь сообщение для рассылки всем пользователям.")
            return
        elif text == "🚀 Авто-обновы":
            rel = release_manager.get_latest_release()
            auto_on = release_manager.is_auto_publish_enabled()
            kb = types.InlineKeyboardMarkup(row_width=1)
            kb.add(
                types.InlineKeyboardButton(f"🤖 Авто-публикация: {'ВКЛ ✅' if auto_on else 'ВЫКЛ ⏸️'} (переключить)", callback_data="adm_rel_toggle"),
                types.InlineKeyboardButton(f"🚀 Опубликовать v{rel.get('version')} сейчас (Канал + Юзеры)", callback_data="adm_rel_pubnow"),
            )
            bot.reply_to(
                message,
                f"🚀 <b>Центр Авто-публикации обновлений</b>\n\n"
                f"Текущая версия в <code>releases.json</code>: <b>v{rel.get('version')}</b>\n"
                f"Авто-публикация новых версий при старте: <b>{'ВКЛ ✅' if auto_on else 'ВЫКЛ ⏸️'}</b>\n"
                f"Канал: <code>{CHANNEL_ID}</code>",
                reply_markup=kb,
                parse_mode="HTML",
            )
            return
        elif text == "🎁 Бонусы":
            user_states[user_id] = "waiting_for_bonus_user"
            bot.reply_to(message, "🎁 Введи Telegram ID юзера для начисления кредитов:")
            return
        elif text == "💎 Выдать Pro":
            user_states[user_id] = "waiting_for_grant_pro"
            bot.reply_to(
                message,
                "💎 Введи <code>ID</code> или <code>@username</code> юзера (и при желании срок: <code>30</code>, <code>90</code> или <code>life</code>):\n"
                "Примеры:\n• <code>123456789</code> — Pro на 30 дней\n• <code>123456789 life</code> — Pro ∞ Навсегда\n• <code>@username 90</code> — Pro на 90 дней",
                parse_mode="HTML",
            )
            return
        elif text == "♾️ Pro Навсегда":
            user_states[user_id] = "waiting_for_grant_pro_life"
            bot.reply_to(
                message,
                "♾️ Введи Telegram <code>ID</code> или <code>@username</code> юзера для выдачи <b>Pro ∞ НАВСЕГДА</b>:",
                parse_mode="HTML",
            )
            return
        elif text == "📋 Таблица Pro":
            _send_pro_users_table(message.chat.id, page=0)
            return
        elif text == "👑 Сделать админом":
            user_states[user_id] = "waiting_for_new_admin"
            bot.reply_to(message, "👑 Введи Telegram ID юзера для назначения администратором:")
            return
        elif text == "🎫 Тикеты":
            cursor.execute("SELECT id, username, message FROM tickets WHERE status = 'open' ORDER BY id DESC LIMIT 20")
            tickets = cursor.fetchall()
            if not tickets:
                bot.reply_to(message, "✅ Открытых тикетов нет.")
                return
            for t in tickets:
                markup = types.InlineKeyboardMarkup()
                markup.add(types.InlineKeyboardButton("Ответить", callback_data=f"reply_{t[0]}"))
                bot.send_message(
                    message.chat.id,
                    f"🎫 <b>#{t[0]}</b> от @{html_lib.escape(str(t[1] or 'скрыт'))}\n\n{html_lib.escape(str(t[2] or ''))}",
                    reply_markup=markup,
                    parse_mode="HTML",
                )
            return
        elif text == "👥 Рефералы":
            cursor.execute(
                """SELECT u1.first_name, u1.user_id, u2.first_name, u2.username, u2.user_id, u1.join_date
                   FROM users u1 JOIN users u2 ON u1.referred_by = u2.user_id
                   ORDER BY u1.join_date DESC LIMIT 20"""
            )
            refs = cursor.fetchall()
            if not refs:
                bot.reply_to(message, "Рефералов пока нет.")
                return
            ref_text = "🌳 <b>Последние 20 рефералов:</b>\n\n"
            for r in refs:
                invited_name, invited_id, inviter_name, inviter_username, inviter_id, date = r
                inviter_link = f"@{html_lib.escape(inviter_username)}" if inviter_username else f"ID: {inviter_id}"
                ref_text += (
                    f"👤 <b>{html_lib.escape(invited_name or 'Без имени')}</b> (ID: <code>{invited_id}</code>)\n"
                    f"   ↳ пригласил: {html_lib.escape(inviter_name or 'Без имени')} ({inviter_link})\n"
                    f"   📅 {html_lib.escape(str(date or '—'))}\n\n"
                )
            bot.reply_to(message, ref_text, parse_mode="HTML")
            return

    # --- БИЗНЕС ФУНКЦИИ ---
    if text in ("👥 Рефералка", "👥 Referral"):
        bot_link = f"https://t.me/{bot.get_me().username}?start=ref_{user_id}"
        cursor.execute(
            "SELECT first_name, username, join_date FROM users WHERE referred_by = ? ORDER BY join_date DESC",
            (user_id,),
        )
        refs = cursor.fetchall()
        if refs:
            lines = [
                f"• {html_lib.escape(r[0] or 'User')} (@{html_lib.escape(r[1])}) — {(r[2] or '')[:10]}"
                if r[1]
                else f"• {html_lib.escape(r[0] or 'User')} — {(r[2] or '')[:10]}"
                for r in refs[:20]
            ]
            ref_list = "\n".join(lines) + (f"\n...и еще {len(refs) - 20}" if len(refs) > 20 else "")
        else:
            ref_list = "Пока никого нет 😢" if lang == "ru" else "Nobody yet 😢"

        msg = (
            f"👥 <b>Твоя реферальная ссылка:</b>\n\n<code>{bot_link}</code>\n\n"
            f"За каждого друга ты получишь <b>+10 кредитов</b> во все разделы!\n\n"
            f"<b>Твои рефералы ({len(refs)}):</b>\n{ref_list}"
            if lang == "ru"
            else f"👥 <b>Your referral link:</b>\n\n<code>{bot_link}</code>\n\n"
            f"Get <b>+10 credits</b> to all sections per friend!\n\n"
            f"<b>Your referrals ({len(refs)}):</b>\n{ref_list}"
        )
        bot.reply_to(message, msg, parse_mode="HTML")
        return

    elif text in ("💳 Подписка", "💳 Subscription"):
        msg = (
            "💳 <b>Магазин и подписка Pro</b>\n\n"
            "⭐ <b>Telegram Stars</b> — мгновенная оплата в 2 тапа прямо в Telegram (пакеты кредитов или Pro).\n"
            "💎 <b>CryptoBot (USDT)</b> — безлимитный Pro на 30 дней за <b>14.99 USDT</b>.\n\n"
            "👇 Выбери удобный тариф:"
            if lang == "ru"
            else "💳 <b>Shop & Pro Subscription</b>\n\n"
            "⭐ <b>Telegram Stars</b> — instant 2-tap checkout inside Telegram (credit packs or Pro).\n"
            "💎 <b>CryptoBot (USDT)</b> — 30-day unlimited Pro for <b>14.99 USDT</b>.\n\n"
            "👇 Choose a plan:"
        )
        bot.reply_to(message, msg, reply_markup=get_shop_kb(lang), parse_mode="HTML")
        return

    elif text in ("👤 Профиль", "👤 Profile"):
        send_profile(message, user_id)
        return

    elif text in ("🆘 Поддержка", "🆘 Support"):
        user_states[user_id] = "waiting_for_ticket"
        bot.reply_to(message, "🆘 Опиши свою проблему (можно прикрепить фото или видео):")
        return

    # --- ИНТЕРАКТИВНЫЕ МЕНЮ ЗАПУСКА ---
    if text == "🚀 Обычная уник.":
        bot.reply_to(message, "🚀 Выбери уровень уникализации (очищает EXIF и меняет MD5):", reply_markup=get_uniq_level_kb())
        return
    elif text == "📦 Мульти-Уник (ZIP)":
        bot.reply_to(
            message,
            "📦 <b>Мульти-Уникализатор</b> — из 1 исходника сделаю сразу пак уникальных копий с разными MD5 в ZIP-архиве.\nВыбери формат:",
            reply_markup=get_multi_uniq_kb(),
            parse_mode="HTML",
        )
        return
    elif text == "📄 White Page (ZIP)":
        bot.reply_to(
            message,
            "📄 <b>Генератор White Page</b> — создам чистый корпоративный сайт (index + privacy + terms) в ZIP.\nВыбери язык сайта:",
            reply_markup=get_whitepage_lang_kb(),
            parse_mode="HTML",
        )
        return
    elif text == "💬 Чат с ИИ":
        cur_p = ai_chat_persona.get(user_id, "arbitrage")
        user_states[user_id] = "waiting_for_ai_chat"
        bot.reply_to(
            message,
            f"💬 <b>ИИ-Чат активен</b> | Режим: <b>{AI_PERSONAS[cur_p][0]}</b>\n\n"
            f"• Помню контекст последних {MAX_CHAT_HISTORY} сообщений.\n"
            f"• Принимаю <b>текст</b>, <b>фото</b> (Vision) и <b>голосовые</b> (Whisper)!\n"
            f"• Выбери роль ниже или сразу задавай вопрос:",
            reply_markup=get_ai_persona_kb(cur_p),
            parse_mode="HTML",
        )
        return
    elif text == "🎨 Генерация фото":
        bot.reply_to(message, "🎨 Выбери формат изображения:", reply_markup=get_img_ratio_kb())
        return
    elif text == "🎙️ Озвучка":
        bot.reply_to(message, "🎙️ Выбери голос для нейро-озвучки:", reply_markup=get_tts_voice_kb())
        return
    elif text == "🔤 Авто-Субтитры":
        bot.reply_to(message, "🔤 Выбери стиль субтитров для видео:", reply_markup=get_sub_style_kb())
        return
    elif text == "🗣️ Дубляж видео":
        bot.reply_to(message, "🗣️ Выбери язык, на который нужно перевести и озвучить видео:", reply_markup=get_dub_lang_kb())
        return
    elif text == "📱 QR-код":
        bot.reply_to(message, "📱 Выбери стиль градиента для QR-кода:", reply_markup=get_qr_style_kb())
        return

    action_prompts = {
        "🧠 ИИ-Уникализация": ("waiting_file_for_ai", "🧠 Отправь фото или видео (можно альбомом, видео до 20 МБ)."),
        "✨ Улучшить фото (HD)": ("waiting_for_hd_photo", "✨ Отправь фото — улучшу резкость, свет, контраст и шумоподавление (OpenCV HD)!"),
        "✍️ Свой текст": ("waiting_for_file_for_text", "✍️ Отправь фото или видео, на которое нужно наложить текст."),
        "🌍 Локализатор": ("waiting_for_loc_photo", "🌍 Отправь фото с текстом для перевода."),
        "📱 Пуш": (
            "waiting_for_push_data",
            "📱 <b>Пуш iPhone (iOS 18)</b>\nОтправь 2 строками (с новой строки):\n<code>Т-Банк\nПополнение +45 000 ₽</code>\n\n<i>💡 Для удобства можешь открыть Mini App — там отдельные поля.</i>",
        ),
        "💬 Переписка": (
            "waiting_for_chat_data",
            "💬 <b>Переписка iPhone</b>\nОтправь каждую реплику с новой строки:\n<code>Артём\nПривет, выплата ушла?\nДа, скинул 1 250 USDT!\nОгонь, пришло!</code>",
        ),
        "💳 Крипто-Чек": (
            "waiting_for_crypto_check",
            "💳 <b>Крипто-Чек iOS</b>\nОтправь по строкам (тип, сумма, монета, адрес, TxID):\n<code>sent\n1250\nUSDT\nTXyz...881a</code>",
        ),
        "💳 Скрин Кошелька": ("waiting_wallet_screen", "💳 Выбери экран (<code>1</code>, <code>2</code>, <code>3</code> или <code>all</code>):"),
        "🧽 Убрать вотермарк": ("waiting_for_wm_photo", "🧽 Отправь фото (умное удаление вотермарка в правом нижнем углу через OpenCV Inpainting)."),
        "💧 Свой вотермарк": ("waiting_for_custom_wm_photo", "💧 Отправь фото, на которое добавим твой вотермарк."),
        "📝 Генератор отзывов": (
            "waiting_for_review_data",
            "📝 <b>Отзыв (App Store / Trustpilot)</b>\nОтправь по строкам:\n<code>appstore\nАлексей\n5\nОтличный сервис, всё пришло быстро!</code>",
        ),
        "🌐 HTML Преленд": ("waiting_for_presell_topic", "🌐 Опиши оффер для прелендинга (например: онлайн-курс, фитнес, крипто):"),
        "🛡️ Anti-AI Шум": ("waiting_for_noise_photo", "🛡️ Отправь фото для наложения Anti-AI шума."),
        "💳 Платежи (Stripe/PayPal)": (
            "waiting_for_payment_data",
            "💳 <b>Чек оплаты (Сбер / Т-Банк / Stripe / PayPal)</b>\nОтправь по строкам:\n<code>tbank\n45 000 ₽\nИван К.</code>",
        ),
        "📝 Генератор текста": ("waiting_for_ai_text", "📝 Введи тему оффера — напишу 3 сильных рекламных текста."),
        "🎬 Сценарий Reels/TikTok": ("waiting_for_reels_script", "🎬 Введи тему ролика или оффер — напишу вирусный сценарий для Reels/TikTok/Shorts с хуком 0–3 сек, визуалом, CTA и хэштегами!"),
        "🎧 Транскрибация (Речь → Текст)": ("waiting_for_transcribe", "🎧 Отправь голосовое, аудио (MP3/OGG/WAV) или видео (до 20 МБ) — расшифрую в текст + выдам файл .SRT!"),
        "📱 9:16 Reels (Blur)": ("waiting_for_reels_vertical", "📱 Отправь любое горизонтальное или квадратное видео (до 20 МБ) — переведу в вертикальный формат 9:16 с размытым фоном (как в CapCut)!"),
        "📥 Скачать видео": ("waiting_for_video_url", "📥 Отправь ссылку на видео (YouTube, TikTok, Instagram Reels и др.)."),
        "✂️ Обрезка": ("waiting_for_video_to_trim", "✂️ Отправь видео (до 20 МБ), которое нужно обрезать."),
        "🎞️ Конвертер (MP3/GIF)": ("waiting_for_convert", "🎞️ Отправь видео (до 20 МБ) — извлеку MP3 и сделаю GIF."),
        "🌐 Скачать лендинг (ZIP)": ("waiting_for_landing_url", "🌐 Отправь ссылку на лендинг/сайт — скачаю HTML + CSS + картинки в готовый ZIP-архив:"),
        "📊 Калькулятор ROI": ("waiting_for_roi_calc", "📊 Введи данные связки в формате:\n<code>Расход | Доход | Клики | Лиды</code>\nПример: <code>500 | 820 | 1200 | 35</code>\n(клики и лиды можно не указывать)"),
        "🌐 Чекер прокси": ("waiting_for_proxy_file", "🌐 Отправь <code>.txt</code> файл со списком прокси (по одному на строку)."),
        "🛡️ Чекер домена": ("waiting_for_domain", "🛡️ Отправь домен (например: <code>google.com</code>) — проверю DNS, IP, Geo, SSL, HTTPS и WHOIS:"),
        "🔗 Сократить ссылку": ("waiting_for_shorten_url", "🔗 Отправь длинную ссылку — сокращу её и предложу QR-код:"),
        "🔗 UTM": ("waiting_for_utm", "🔗 Формат: <code>URL | source | medium | campaign | content | term</code>"),
        "🔗 Keitaro Ссылка": ("waiting_for_keitaro", "🔗 Формат: <code>Домен | Оффер ID | Ключ</code>"),
        "🔀 Spintax": ("waiting_for_spintax", "🔀 Формат (поддерживается вложенность): <code>{Привет|{Хай|Йоу}}, {друг|бро}!</code>"),
        "🔑 Анти-Бан Ключи": ("waiting_for_keyword_topic", "🔑 Введи тему оффера для подбора безопасных ключевых слов:"),
        # --- MEDIA BUYER OS v6.0 ---
        "🏭 Матрица Тестов 3×3": ("mb_matrix", "🏭 <b>Матрица Тестов 3×3 (9 крео в ZIP)</b>\nВведи в формате:\n<code>Оффер | ГЕО | Формат (1:1, 4:5 или 9:16)</code>\nПример: <code>Массажёр для шеи | Польша PL | 1:1</code>"),
        "📐 Auto-Pack 1→4": ("mb_autopack", "📐 <b>Auto-Pack 1→4 (ZIP)</b>\nОтправь фото креатива — нарежу под все 4 плейсмента (1:1 Feed, 4:5 IG/FB, 9:16 Reels/TT, 16:9 YT) с уникальными MD5!"),
        "🌍 Мульти-ГЕО ×5": ("mb_multigeo_geos", "🌍 <b>Мульти-ГЕО Локализатор</b>\nНапиши коды до 5 стран через запятую (например: <code>DE, ES, PL, BR, TR</code>):"),
        "🔥 Spy Ремикс 1-клик": ("mb_spyremix", "🔥 <b>Spy Ремикс конкурента в 1 клик</b>\nОтправь фото чужого креатива (в подписи можно указать язык, например <code>Polish</code>, по умолчанию — Русский):"),
        "🎠 AI-Карусель 9:16": ("mb_carousel", "🎠 <b>AI-Карусель 9:16 (5 слайдов в ZIP)</b>\nВведи тему карусели (например: <code>5 ошибок в рекламе Facebook</code>):"),
        "🌐 Преленд 2.0 (ZIP)": ("mb_presell2", "🌐 <b>Боевой Преленд 2.0 (ZIP + UTM + Pixel)</b>\nФормат: <code>Шаблон (quiz/wheel/news/offer) | Оффер | ГЕО | Ссылка на оффер | Pixel ID (опц.)</code>\nПример: <code>quiz | VPN Pro | RU | https://offer.com | 123456789</code>"),
        "🩺 ИИ-Доктор Кампаний": ("mb_doctor", "🩺 <b>ИИ-Доктор Кампаний (Диагностика слива)</b>\nФормат: <code>Источник | CPM | CTR% | Клики | Лиды | Апрув% | Спенд$ | Выплата$</code>\nПример: <code>FB | 12 | 0.8 | 240 | 5 | 45 | 120 | 35</code>"),
        "🛡️ Policy Shield": ("mb_policy", "🛡️ <b>Policy Shield Pro (Анти-Бан Сканер)</b>\nОтправь рекламный текст или URL своего преленда — проверю на триггеры бана FB/TikTok и дам 3 безопасных рерайта:"),
        "🎬 UGC-ТЗ для актёров": ("mb_ugc", "🎬 <b>Генератор ТЗ для UGC-актёров</b>\nФормат: <code>Оффер | ГЕО | Длительность (сек)</code>\nПример: <code>LED-маска | США US | 20</code>"),
        "💬 Комменты под ГЕО": ("mb_comments", "💬 <b>Живые комментарии под ГЕО (+ HTML)</b>\nФормат: <code>Оффер | ГЕО</code>\nПример: <code>Умные часы | Польша PL</code>"),
        "🚀 AI Reels 9:16": ("mb_faceless", "🚀 <b>AI Faceless Reels 9:16 из 1 фразы</b>\nНапиши тему ролика (например: <code>3 привычки успешных медиабаеров</code>) — смонтирую готовый 9:16 MP4 с артами, зумом, озвучкой и субтитрами!"),
        "✂️ Авто-JumpCut": ("mb_jumpcut", "✂️ <b>Авто-JumpCut (Вырезка пауз и тишины)</b>\nОтправь разговорное видео (до 20 МБ) — вырежу тишину и сделаю динамичный монтаж!"),
        "🎚️ Ad-Spec Видео": ("mb_adspec", "🎚️ <b>Ad-Spec Полировщик под FB/TikTok</b>\nОтправь видео (до 25 МБ) — выровняю звук, подгоню под лимит 15с Stories и сожму &lt;15 МБ!"),
        "⚡ Speed/Pixel Аудит": ("mb_speed", "⚡ <b>Speed & Pixel Аудитор + Spy-разбор ленда</b>\nОтправь URL лендинга/преленда — проверю скорость TTFB, пиксели (FB/TT/GTM) и сделаю ИИ-разбор!"),
        "🏷️ Нейминг + UTM": ("mb_naming", "🏷️ <b>Нейминг Кампаний + PRO UTM/SubID</b>\nФормат: <code>URL | Источник (facebook/tiktok/google/telegram) | Трекер (keitaro/binom/utm) | ГЕО | Оффер</code>\nПример: <code>https://trk.site/c | facebook | keitaro | PL | Massager</code>"),
        "🧹 Прокси PRO": ("mb_proxypro", "🧹 <b>PRO-Конвертер & Дедупликатор Прокси</b>\nОтправь список прокси (в любом формате, по одному на строку) — почищу дубли и конвертирую в чистый формат для антидетекта!"),
        # --- APEX MEDIA BUYER OS v7.0 ---
        "🧠 5 Углов Оффера": ("v7_angles", "🧠 <b>ИИ-Шпион Углов (5 боевых углов)</b>\nФормат: <code>Оффер | ГЕО</code>\nПример: <code>Умные часы | Германия DE</code>"),
        "🎨 Баннер Товара": ("v7_banner_photo", "🎨 <b>Конструктор Продуктовых Баннеров</b>\nОтправь фото товара, а в подписи напиши: <code>Заголовок | -50% | КУПИТЬ СЕЙЧАС</code> (подпись опциональна)!"),
        "📊 A/B Значимость": ("v7_abstat", "📊 <b>Калькулятор A/B Стат-Значимости (Z-Test)</b>\nФормат: <code>Клики_A | Лиды_A | Клики_B | Лиды_B</code>\nПример: <code>400 | 12 | 420 | 22</code>"),
        "📅 План Скейла 14д": ("v7_scale", "📅 <b>План Масштабирования Бюджета на 14 дней</b>\nФормат: <code>Старт$ | Цель$ | Шаг% | ROI%</code>\nПример: <code>50 | 1000 | 25 | 35</code>"),
        "🎬 Видео CTA-Бар": ("v7_videobar", "🎬 <b>Видео-Брендирование (CTA-Бар)</b>\nОтправь видео (до 25 МБ) и в подписи напиши: <code>Верхний хук | Нижний CTA</code>!"),
        "🔎 Brand DNA HEX": ("v7_branddna", "🔎 <b>Brand DNA (Экстрактор Палитры)</b>\nОтправь фото креатива — вытащу 5 точных HEX-цветов и готовые CSS-градиенты для преленда!"),
        # --- v8.0 AUTOPILOT & SCALE ---
        "✈️ TG Ads ≤160": ("v8_tgads", "✈️ <b>Генератор Telegram Ads (строго ≤160 символов)</b>\nФормат: <code>Оффер или @канал | ГЕО</code>\nПример: <code>Бот-помощник для арбитражников @MetaBreakerAI | RU</code>"),
        "🖼️ Флекс-Карточка": ("v8_flex", "🖼️ <b>Виральная PNG-карточка «Поделиться результатом»</b>\nФормат: <code>Заголовок | Главная цифра | Подзаголовок | Тема (neon/profit/fire/gold)</code>\nПример: <code>PROFIT DAY | +$1,420 | ROI +118% • ГЕО DE | profit</code>"),
        "⚡ Хук-Сплиттер 3×1": ("v8_hsplit", "⚡ <b>Хук-Сплиттер Видео 3×1 (ZIP)</b>\nОтправь 1 видео (до 25 МБ) и в подписи укажи 3 хука через <code>|</code>:\n<code>Хук 1 | Хук 2 | Хук 3</code>\n(Если не указывать подпись — подставлю 3 пробивных хука сам!)"),
        # --- v9.0 APEX EMPIRE ---
        "🎭 Натив UGC Крео": ("v9_ugc", "🎭 <b>Нативные UGC-крео «Анти-баннерная слепота»</b>\nФормат: <code>Тип (notes / before_after / poll / ios18) | Заголовок | Строки текста</code>\nПример: <code>notes | Мой чек-лист на 2026 | Снизил CPA в 2 раза; Запустил MetaBreaker; Вышел на ROI +140%</code>\n(Или отправь фото с такой же подписью для До/После, Опросника или iOS 18!)"),
        "🎙️ Озвучка ×5 ГЕО": ("v9_mvoice", "🎙️ <b>Мульти-ГЕО Озвучка + SRT Субтитры (ZIP)</b>\nФормат: <code>ГЕО через запятую | Текст скрипта</code>\nПример: <code>DE,ES,PL | Устали переплачивать? Попробуйте наш новый сервис уже сегодня!</code>"),
        "🌐 WhitePage 2.0": ("v9_wp2", "🌐 <b>White Page 2.0 (4-страничный ZIP со статьями и Cookie Banner)</b>\nФормат: <code>Ниша | ГЕО | Бренд (опц.)</code>\nПример: <code>Organic Coffee &amp; Lifestyle | DE | BrewHaus</code>"),
        "🕵️‍♂️ Spy-Навигатор": ("v9_spynav", "🕵️‍♂️ <b>Spy-Навигатор (Meta Ad Library + TikTok + Google + 3 контр-хука)</b>\nФормат: <code>Оффер/Ниша | ГЕО</code>\nПример: <code>Массажёр для шеи | DE</code>"),
        "⚡ Fan Page Пак": ("v9_fppack", "⚡ <b>Генератор Facebook Fan Page Пака (Ава + Обложка FLUX + 5 постов ZIP)</b>\nФормат: <code>Ниша | ГЕО</code>\nПример: <code>Фитнес и здоровье | RU</code>"),
        "📊 Безубыточность": ("v9_be", "📊 <b>Таблица Безубыточности (Апрув × CPC)</b>\nФормат: <code>Выплата$ | CR% | CPC$ | Апрув%</code>\nПример: <code>35 | 3.0 | 0.25 | 50</code>"),
        "🎣 Квиз-Воронка": ("v9_quiz", "🎣 <b>Генератор Виральных Квиз-Воронок (5 вопросов + готовый HTML)</b>\nФормат: <code>Оффер | ГЕО</code>\nПример: <code>Курс по нейросетям | RU</code>"),
        "🔥 Усталость Крео": ("v9_fatigue", "🔥 <b>Детектор Усталости Креатива (Ad Fatigue 0–100%)</b>\nФормат: <code>Frequency | CTR_старт | CTR_сейчас | CPM_старт | CPM_сейчас</code>\nПример: <code>2.6 | 2.8 | 1.4 | 9 | 15</code>"),
    }

    if text == "🎬 iPhone Live Видео":
        clear_user_flow(user_id)
        kb = types.InlineKeyboardMarkup(row_width=1)
        kb.add(
            types.InlineKeyboardButton("💸 Поток Пушей (Lock Screen + звук)", callback_data="ivid:ask:push_rain"),
            types.InlineKeyboardButton("💬 Живая переписка ТГ («печатает...»)", callback_data="ivid:ask:live_chat"),
            types.InlineKeyboardButton("📈 Живой рост баланса + Dynamic Island", callback_data="ivid:ask:balance_surge"),
            types.InlineKeyboardButton("⚡ Мгновенное Демо (Поток пушей)", callback_data="ivid:demo:push_rain"),
            types.InlineKeyboardButton("⚡ Мгновенное Демо (Сбер +45 000 ₽)", callback_data="ivid:demo:balance_surge"),
        )
        bot.reply_to(
            message,
            "🎬 <b>iPhone Live Видео (iOS 18 MP4 9:16 со звуком)</b>\n\n"
            "Эксклюзив MetaBreaker: генерирует <b>живую запись экрана iPhone 16 Pro</b> в HD MP4 со звуками iOS, "
            "анимированным Dynamic Island и уникальным MD5 — идеально под Reels / TikTok / Shorts / FB Ads!\n\n"
            "👇 Выбери режим или запусти мгновенное демо:",
            reply_markup=kb,
            parse_mode="HTML",
        )
        return

    if text in action_prompts:
        new_state, prompt_msg = action_prompts[text]
        user_states[user_id] = new_state
        bot.reply_to(message, prompt_msg, parse_mode="HTML")
        return

    if text == "💬 Парсер CPA-Чатов":
        _send_cpa_chat_parser_menu(message.chat.id, user_id)
        return

    if text == "🕵️ Парсер прокси":
        if not check_credits(user_id, "tools", message):
            return
        status = bot.reply_to(message, "⏳ Собираю HTTP + SOCKS5 прокси и проверяю (30–60 сек)...")
        try:
            sources = [
                ("http://", "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt"),
                ("socks5://", "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/socks5.txt"),
            ]
            proxies_list = []
            for proto, url in sources:
                try:
                    r = requests.get(url, timeout=10)
                    r.raise_for_status()
                    lines = [f"{proto}{ln.strip()}" for ln in r.text.splitlines() if ln.strip()]
                    random.shuffle(lines)
                    proxies_list.extend(lines[:100])
                except Exception as e:
                    logger.warning("Proxy source %s failed: %s", url, e)

            working = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=50) as ex:
                for res in ex.map(check_single_proxy, proxies_list):
                    if res:
                        working.append(res)

            safe_delete(message.chat.id, status.message_id)
            if not working:
                bot.reply_to(message, "❌ Рабочие прокси сейчас не нашлись, попробуй чуть позже.")
                return
            bio = io.BytesIO("\n".join(working).encode("utf-8"))
            bio.name = "parsed_proxies.txt"
            bot.reply_to(message, f"✅ Рабочих: <b>{len(working)}</b> из {len(proxies_list)}", parse_mode="HTML")
            bot.send_document(message.chat.id, bio)
            spend_credit(user_id, "tools")
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка парсера: {e}")
        return

    if not state:
        bot.reply_to(message, "👇 Выбери действие из меню или нажми /help.")
        return

    # --- СОСТОЯНИЯ MEDIA BUYER OS v6.0 ---
    if state == "mb_matrix":
        if not check_credits(user_id, "creative", message):
            return
        parts = [p.strip() for p in text.split("|")]
        offer = parts[0]
        geo = parts[1] if len(parts) > 1 else "Россия / RU"
        ratio = parts[2] if len(parts) > 2 and parts[2] in ("1:1", "4:5", "9:16") else "1:1"
        st_m = bot.reply_to(message, f"🏭 Собираю Матрицу Тестов 3×3 (9 крео + CSV) для <b>{html_lib.escape(offer)}</b>...", parse_mode="HTML")
        zp = None
        try:
            zp, meta = mediabuyer_module.build_matrix_3x3_zip(offer, geo, ratio)
            safe_delete(message.chat.id, st_m.message_id)
            with open(zp, "rb") as f:
                bot.send_document(
                    message.chat.id,
                    f,
                    visible_file_name="MetaBreaker_Matrix_3x3.zip",
                    caption=f"✅ <b>Матрица 3×3 готова!</b>\n9 уникальных крео + <code>adsets_matrix.csv</code> + тексты.\n🔥 Хуки:\n• " + "\n• ".join(html_lib.escape(h) for h in meta["hooks"]),
                    parse_mode="HTML",
                )
            spend_credit(user_id, "creative")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка Матрицы 3×3: {e}")
        finally:
            safe_remove(zp)
        return

    if state == "mb_multigeo_geos":
        geos = [x.strip().upper() for x in text.replace(" ", ",").split(",") if x.strip()]
        user_states[f"mb_geos_{user_id}"] = geos[:5] or ["DE", "ES", "PL"]
        user_states[user_id] = "mb_multigeo_photo"
        bot.reply_to(message, f"🌍 Выбраны ГЕО: <b>{', '.join(user_states[f'mb_geos_{user_id}'])}</b>.\nТеперь отправь исходное фото креатива!", parse_mode="HTML")
        return

    if state == "mb_carousel":
        if not check_credits(user_id, "creative", message):
            return
        st_m = bot.reply_to(message, "🎠 Рисую 5-слайдовую AI-Карусель 9:16 в ZIP...")
        zp = None
        try:
            zp, slides = mediabuyer_module.build_carousel_zip(text, lang="ru", slides_count=5)
            safe_delete(message.chat.id, st_m.message_id)
            with open(zp, "rb") as f:
                bot.send_document(message.chat.id, f, visible_file_name="MetaBreaker_Carousel_9x16.zip", caption=f"✅ <b>AI-Карусель готова ({len(slides)} слайдов 9:16)!</b>", parse_mode="HTML")
            spend_credit(user_id, "creative")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка карусели: {e}")
        finally:
            safe_remove(zp)
        return

    if state == "mb_presell2":
        if not check_credits(user_id, "creative", message):
            return
        parts = [p.strip() for p in text.split("|")]
        tpl = parts[0].lower() if parts[0].lower() in ("quiz", "wheel", "news", "offer") else "quiz"
        offer = parts[1] if len(parts) > 1 else parts[0]
        geo = parts[2] if len(parts) > 2 else "RU"
        offer_url = parts[3] if len(parts) > 3 else "https://your-offer-link.com"
        pixel = parts[4] if len(parts) > 4 else ""
        st_m = bot.reply_to(message, f"🌐 Собираю боевой преленд ({tpl}) с UTM-пробросом...")
        zp = None
        hp = None
        try:
            zp, meta = mediabuyer_module.generate_battle_presell_zip(tpl, offer, geo, offer_url, pixel)
            hp = meta.get("html_path")
            safe_delete(message.chat.id, st_m.message_id)
            if hp and os.path.exists(hp):
                with open(hp, "rb") as hf:
                    bot.send_document(message.chat.id, hf, visible_file_name=f"presell_{tpl}.html", caption=f"✅ <b>Боевой Преленд 2.0 ({tpl.upper()}) готов!</b>\nЗаголовок: {html_lib.escape(meta['headline'])}\nUTM-проброс: ВКЛ\n\n📄 Открой этот HTML-файл прямо на телефоне, а ZIP ниже залей на хостинг / в Keitaro.", parse_mode="HTML")
            with open(zp, "rb") as f:
                bot.send_document(message.chat.id, f, visible_file_name=f"presell_{tpl}.zip", caption=f"📦 Архив для хостинга / Keitaro (<code>index.html</code> внутри)", parse_mode="HTML")
            spend_credit(user_id, "creative")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка преленда: {e}")
        finally:
            safe_remove(zp)
            safe_remove(hp)
        return

    if state == "mb_doctor":
        if not check_credits(user_id, "ai", message):
            return
        st_m = bot.reply_to(message, "🩺 Анализирую воронку кампании...")
        try:
            parts = [p.strip() for p in text.split("|")]
            src = parts[0] if len(parts) > 0 else "FB"
            cpm = float(parts[1]) if len(parts) > 1 else 12.0
            ctr = float(parts[2]) if len(parts) > 2 else 1.0
            clicks = int(float(parts[3])) if len(parts) > 3 else 200
            leads = int(float(parts[4])) if len(parts) > 4 else 4
            app = float(parts[5]) if len(parts) > 5 else 45.0
            spend = float(parts[6]) if len(parts) > 6 else 100.0
            payout = float(parts[7]) if len(parts) > 7 else 35.0
            dg = mediabuyer_module.diagnose_campaign(src, cpm, ctr, clicks, leads, app, spend, payout)
            m = dg["metrics"]
            acts = "\n".join(f"{i+1}. {html_lib.escape(a)}" for i, a in enumerate(dg["actions"]))
            safe_edit_text(
                message.chat.id,
                st_m.message_id,
                f"🩺 <b>Диагноз кампании ({html_lib.escape(src)})</b>\n"
                f"Вердикт: <b>{dg['verdict']}</b> | Health: <b>{dg['health_score']}/100</b>\n"
                f"ROI: <b>{m['roi']}%</b> | Профит: <b>${m['profit']}</b> | CPC: ${m['cpc']} | CR: {m['cr']}% | CPA: ${m['cpa']}\n\n"
                f"🎯 <b>Узкое место:</b> {html_lib.escape(dg['bottleneck'])}\n"
                f"{html_lib.escape(dg['summary'])}\n\n"
                f"<b>Чек-лист действий:</b>\n{acts}",
                parse_mode="HTML",
            )
            spend_credit(user_id, "ai")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Проверь формат: <code>FB | 12 | 0.8 | 240 | 5 | 45 | 120 | 35</code>\n({e})", parse_mode="HTML")
        return

    if state == "mb_policy":
        if not check_credits(user_id, "ai", message):
            return
        st_m = bot.reply_to(message, "🛡️ Сканирую на триггеры модерации FB/TikTok...")
        try:
            sh = mediabuyer_module.scan_policy_shield(text, "Facebook / TikTok Ads")
            trs = "\n".join(f"🔴 <b>{html_lib.escape(str(t.get('phrase','')))}</b> — {html_lib.escape(str(t.get('reason','')))}" for t in (sh.get("triggers") or [])) or "✅ Критичных триггеров не найдено"
            rws = "\n\n".join(f"🟢 <b>Вариант {i+1}:</b>\n{html_lib.escape(str(r))}" for i, r in enumerate(sh.get("safe_rewrites") or []))
            safe_edit_text(
                message.chat.id,
                st_m.message_id,
                f"🛡️ <b>Policy Shield Pro</b>\nРиск бана: <b>{sh.get('risk_score')}/100 ({sh.get('risk_level')})</b>\n\n{trs}\n\n<b>Безопасные рерайты:</b>\n{rws}"[:4000],
                parse_mode="HTML",
            )
            spend_credit(user_id, "ai")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка Policy Shield: {e}")
        return

    if state == "mb_ugc":
        if not check_credits(user_id, "ai", message):
            return
        parts = [p.strip() for p in text.split("|")]
        offer = parts[0]
        geo = parts[1] if len(parts) > 1 else "Россия / RU"
        dur = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 20
        st_m = bot.reply_to(message, "🎬 Пишу посекундное UGC-ТЗ для актёров...")
        try:
            brief = mediabuyer_module.generate_ugc_brief(offer, geo, dur)
            safe_edit_text(message.chat.id, st_m.message_id, tools_module.markdown_to_tg_html(brief)[:4000], parse_mode="HTML")
            spend_credit(user_id, "ai")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка UGC-ТЗ: {e}")
        return

    if state == "mb_comments":
        if not check_credits(user_id, "ai", message):
            return
        parts = [p.strip() for p in text.split("|")]
        offer = parts[0]
        geo = parts[1] if len(parts) > 1 else "Польша / PL"
        st_m = bot.reply_to(message, "💬 Генерирую живые комментарии под ГЕО...")
        try:
            res = mediabuyer_module.generate_geo_comments(offer, geo, 10)
            lines = "\n\n".join(f"👤 <b>{html_lib.escape(str(c.get('name','')))}</b> ({c.get('time','1ч')}, 👍 {c.get('likes',9)}):\n{html_lib.escape(str(c.get('text','')))}" for c in res["comments"])
            safe_edit_text(message.chat.id, st_m.message_id, f"💬 <b>Живые комменты ({html_lib.escape(geo)}):</b>\n\n{lines}"[:4000], parse_mode="HTML")
            bio = io.BytesIO(res["html_snippet"].encode("utf-8"))
            bio.name = "comments_block.html"
            bot.send_document(message.chat.id, bio, caption="✅ Готовый HTML-блок комментариев для преленда")
            spend_credit(user_id, "ai")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка комментов: {e}")
        return

    if state == "mb_faceless":
        if not check_credits(user_id, "video", message):
            return
        st_m = bot.reply_to(message, "🚀 Монтирую AI Faceless Reels 9:16 (сценарий + 3 арта + Ken Burns + озвучка + субтитры ~45с)...")
        out_mp4 = None
        try:
            out_mp4, scenes = video_gen.generate_faceless_reels(text, lang="ru", sub_style="tiktok", gender="male")
            safe_delete(message.chat.id, st_m.message_id)
            with open(out_mp4, "rb") as vf:
                bot.send_video(message.chat.id, vf, caption=f"✅ <b>Готовый AI Reels 9:16!</b>\nТема: <i>{html_lib.escape(text[:80])}</i>", parse_mode="HTML")
            spend_credit(user_id, "video")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка генерации AI Reels: {e}")
        finally:
            safe_remove(out_mp4)
        return

    if state == "mb_speed":
        if not check_credits(user_id, "tools", message):
            return
        st_m = bot.reply_to(message, "⚡ Проверяю скорость TTFB, пиксели и делаю Spy-разбор ленда...")
        try:
            a = mediabuyer_module.audit_landing_speed_and_spy(text)
            safe_edit_text(
                message.chat.id,
                st_m.message_id,
                f"⚡ <b>Speed & Pixel Аудит:</b> {html_lib.escape(a['title'])}\n"
                f"Speed Score: <b>{a['speed_score']}/100</b> | TTFB: <b>{a['ttfb_ms']}мс</b> | Вес HTML: <b>{a['html_kb']} КБ</b>\n"
                f"🎯 Пиксели: <b>{', '.join(a['pixels']) or 'не найдены'}</b> | Mobile: {'✅' if a['mobile_ready'] else '❌'}\n\n"
                f"🕵️ <b>Spy-разбор:</b>\n{tools_module.markdown_to_tg_html(a['ai_teardown'])}"[:4000],
                parse_mode="HTML",
            )
            spend_credit(user_id, "tools")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка аудита: {e}")
        return

    if state == "mb_naming":
        parts = [p.strip() for p in text.split("|")]
        url_in = parts[0]
        src = parts[1] if len(parts) > 1 else "facebook"
        trk = parts[2] if len(parts) > 2 else "keitaro"
        geo = parts[3] if len(parts) > 3 else "PL"
        off = parts[4] if len(parts) > 4 else "OFFER"
        r = mediabuyer_module.build_naming_and_utm(url_in, src, trk, geo, off)
        bot.reply_to(
            message,
            f"🏷️ <b>Нейминг & Tracking URL ({src.upper()} × {trk.upper()})</b>\n\n"
            f"Campaign: <code>{html_lib.escape(r['campaign_name'])}</code>\n"
            f"AdSet: <code>{html_lib.escape(r['adset_name'])}</code>\n"
            f"Ad: <code>{html_lib.escape(r['ad_name'])}</code>\n\n"
            f"🔗 <b>Готовая ссылка с макросами:</b>\n<code>{html_lib.escape(r['tracking_url'])}</code>",
            parse_mode="HTML",
        )
        user_states.pop(user_id, None)
        return

    if state == "mb_proxypro":
        if not check_credits(user_id, "tools", message):
            return
        res = mediabuyer_module.process_proxies_pro(text, out_format="ip_port_user_pass", check_live=False)
        out_txt = "\n".join(res["formatted"]) or "Не найдено валидных прокси"
        bio = io.BytesIO(out_txt.encode("utf-8"))
        bio.name = "clean_proxies_antidetect.txt"
        bot.reply_to(message, f"🧹 <b>Готово!</b> Уникальных: <b>{res['unique_valid_syntax']}</b> (удалено дублей/битых: {res['dupes_or_broken_removed']})", parse_mode="HTML")
        bot.send_document(message.chat.id, bio)
        spend_credit(user_id, "tools")
        user_states.pop(user_id, None)
        return

    # --- СОСТОЯНИЯ APEX v7.0 ---
    if state == "kt_setup":
        parts = [p.strip() for p in text.split("|")]
        if len(parts) < 2:
            bot.reply_to(message, "❌ Формат: <code>https://твой-трекер.com | твой_API_ключ</code>", parse_mode="HTML")
            return
        st_m = bot.reply_to(message, "⏳ Проверяю подключение к Keitaro Admin API v1...")
        try:
            res = keitaro_module.test_connection(parts[0], parts[1])
            saved = save_keitaro_config(user_id, parts[0], parts[1], True)
            pb_url = keitaro_module.build_postback_url(_get_live_webapp_url(), saved["postback_token"])
            safe_edit_text(
                message.chat.id,
                st_m.message_id,
                f"✅ <b>Keitaro успешно подключён!</b>\n\n"
                f"🎯 Кампаний найдено: <b>{res['total_campaigns']}</b> (активных: {res['active_campaigns']})\n"
                f"🔔 Твой S2S Postback URL (для пушей о лидах в ТГ):\n<code>{html_lib.escape(pb_url)}</code>",
                parse_mode="HTML",
            )
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Не удалось подключить Keitaro:\n{html_lib.escape(str(e))}", parse_mode="HTML")
        return

    if state == "v7_angles":
        if not check_credits(user_id, "ai", message):
            return
        parts = [p.strip() for p in text.split("|")]
        offer = parts[0]
        geo = parts[1] if len(parts) > 1 else "Россия / RU"
        st_m = bot.reply_to(message, f"🧠 Генерирую 5 боевых углов для <b>{html_lib.escape(offer)}</b>...", parse_mode="HTML")
        try:
            res = mediabuyer_module.generate_angle_matrix(offer, geo)
            blocks = []
            for i, a in enumerate(res["angles"], 1):
                blocks.append(
                    f"<b>{i}. {html_lib.escape(str(a.get('type','')))}</b> (CTR ~{html_lib.escape(str(a.get('est_ctr','2.8%')))})\n"
                    f"🔥 Хук: <i>{html_lib.escape(str(a.get('hook','')))}</i>\n"
                    f"🎥 Визуал: {html_lib.escape(str(a.get('visual_idea','')))}\n"
                    f"🎯 ЦА: {html_lib.escape(str(a.get('audience','')))}"
                )
            safe_edit_text(message.chat.id, st_m.message_id, f"🧠 <b>5 боевых углов ({html_lib.escape(geo)}):</b>\n\n" + "\n\n".join(blocks), parse_mode="HTML")
            spend_credit(user_id, "ai")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка: {e}")
        return

    if state == "v7_abstat":
        try:
            p = [int(float(x.strip())) for x in text.split("|")]
            if len(p) < 4:
                raise ValueError
            r = mediabuyer_module.calc_ab_significance(p[0], p[1], p[2], p[3])
            bot.reply_to(
                message,
                f"📊 <b>A/B Стат-Значимость (Z-Test)</b>\n\n"
                f"🅰️ Крео A: CR <b>{r['cr_a']}%</b>\n"
                f"🅱️ Крео B: CR <b>{r['cr_b']}%</b> (Лифт: <b>{r['lift_pct']:+.1f}%</b>)\n"
                f"📈 Уверенность: <b>{r['confidence_pct']}%</b> (p={r['p_value']})\n\n"
                f"<b>{r['verdict']}</b>",
                parse_mode="HTML",
            )
            user_states.pop(user_id, None)
        except Exception:
            bot.reply_to(message, "❌ Формат: <code>Клики_A | Лиды_A | Клики_B | Лиды_B</code>\nПример: <code>400 | 12 | 420 | 22</code>", parse_mode="HTML")
        return

    if state == "v7_scale":
        try:
            p = [float(x.strip()) for x in text.split("|")]
            sb = p[0]
            tb = p[1] if len(p) > 1 else sb * 10
            st = p[2] if len(p) > 2 else 25.0
            roi = p[3] if len(p) > 3 else 35.0
            r = mediabuyer_module.build_scaling_roadmap(sb, tb, st, roi, 14)
            rows = "\n".join(f"День {x['day']:02d}: <b>${x['budget']}</b> (+${x['est_profit']}) — {x['action']}" for x in r["schedule"])
            bot.reply_to(
                message,
                f"📅 <b>План масштабирования на 14 дней</b>\n\n{rows}\n\n"
                f"💰 Итого спенд: <b>${r['total_spend']}</b> • Прогноз профита: <b>+${r['total_profit']}</b>\n"
                f"🛡️ <i>{r['stop_loss_rule']}</i>",
                parse_mode="HTML",
            )
            user_states.pop(user_id, None)
        except Exception:
            bot.reply_to(message, "❌ Формат: <code>Старт$ | Цель$ | Шаг% | ROI%</code>\nПример: <code>50 | 1000 | 25 | 35</code>", parse_mode="HTML")
        return

    if state == "v8_tgads":
        if not check_credits(user_id, "ai", message):
            return
        parts = [x.strip() for x in text.split("|")]
        topic = parts[0]
        geo = parts[1] if len(parts) > 1 and parts[1] else "RU"
        st_m = bot.reply_to(message, "✈️ Генерирую 10 объявлений Telegram Ads (≤160 симв.) через GPT-OSS-120B...")
        try:
            res = mediabuyer_module.generate_tg_ads_pack(topic, geo)
            safe_delete(message.chat.id, st_m.message_id)
            ads_txt = "\n\n".join(
                f"<b>{i}. {html_lib.escape(a['angle'])}</b> ({a['chars']}/160)\n<code>{html_lib.escape(a['text'])}</code>"
                for i, a in enumerate(res["ads"], 1)
            )
            ch_txt = "\n".join(f"• {html_lib.escape(c)}" for c in res["channels"][:8])
            send_long_reply(
                message,
                f"✈️ <b>Telegram Ads Пак ({html_lib.escape(geo)})</b>\n\n{ads_txt}\n\n"
                f"🎯 <b>Тематики каналов для таргета:</b>\n{ch_txt}\n\n"
                f"💡 <i>{html_lib.escape(res['cpm_tip'])}</i>",
                parse_mode="HTML",
            )
            spend_credit(user_id, "ai")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка TG Ads: {e}")
        return

    if state == "v8_flex":
        parts = [x.strip() for x in text.split("|")]
        title = parts[0] if parts and parts[0] else "PROFIT REPORT"
        metric = parts[1] if len(parts) > 1 and parts[1] else "+$1,420"
        sub = parts[2] if len(parts) > 2 and parts[2] else "ROI +118% • MetaBreaker OS"
        theme = parts[3].lower() if len(parts) > 3 and parts[3] else "profit"
        try:
            raw_png, _ = mediabuyer_module.build_viral_flex_card(title, metric, sub, None, theme)
            bio = io.BytesIO(raw_png)
            bio.name = "MetaBreaker_Flex.png"
            bot.send_photo(message.chat.id, bio, caption="🖼️ <b>Твоя виральная карточка готова!</b> Делись в чатах и сторис 🔥", parse_mode="HTML")
            user_states.pop(user_id, None)
        except Exception as e:
            bot.reply_to(message, f"❌ Ошибка генерации карточки: {e}")
        return

    if state == "v8_team_create":
        team = create_team(user_id, text)
        bot.reply_to(
            message,
            f"✅ Команда <b>«{html_lib.escape(team['name'])}»</b> создана!\n"
            f"🔑 Инвайт-код для баеров: <code>{team['invite_code']}</code>",
            parse_mode="HTML",
        )
        user_states.pop(user_id, None)
        return

    if state == "v8_team_join":
        ok, msg = join_team_by_code(user_id, text)
        bot.reply_to(message, msg)
        if ok:
            user_states.pop(user_id, None)
        return

    # --- v9.0 APEX EMPIRE ТЕКСТОВЫЕ ХЕНДЛЕРЫ ---
    if state == "v10_cpachats_custom":
        user_states.pop(user_id, None)
        if not database.has_cpa_parser_access(user_id):
            _send_cpa_chat_parser_paywall(message.chat.id)
            return
        _run_cpa_chat_parser_for_user(message.chat.id, user_id, query=text.strip(), category="all")
        return

    if state == "v9_dm_add":
        try:
            clean = empire_module._assert_public_url(text)
            ok, msg = database.add_domain_monitor(user_id, clean)
            bot.reply_to(message, msg)
            if ok:
                user_states.pop(user_id, None)
        except Exception as e:
            bot.reply_to(message, f"❌ {e}")
        return

    if state == "v9_prt_payout":
        ok, msg, amt = database.partner_request_payout(user_id, text)
        bot.reply_to(message, msg)
        if ok:
            user_states.pop(user_id, None)
            try:
                bot.send_message(ADMIN_ID, f"💸 <b>Заявка на вывод Партнёрки 2.0!</b>\nID <code>{user_id}</code> • <b>{amt} ⭐</b> • <code>{html_lib.escape(text)}</code>", parse_mode="HTML")
            except Exception:
                pass
        return

    if state == "v9_ugc":
        if not check_credits(user_id, "creative", message):
            return
        p = [x.strip() for x in text.split("|")]
        kind = p[0].lower() if p and p[0].lower() in ("notes", "before_after", "poll", "ios18") else "notes"
        title = p[1] if len(p) > 1 else "Мой чек-лист на 2026:"
        body = (p[2] if len(p) > 2 else "Снизил CPA в 2 раза;Подключил MetaBreaker;ROI +140%").replace(";", "\n")
        try:
            raw, md5 = empire_module.build_native_ugc_creative(kind, title, body)
            bio = io.BytesIO(raw)
            bio.name = f"ugc_{kind}.jpg"
            bot.send_photo(message.chat.id, bio, caption=f"🎭 <b>Нативный UGC ({kind}) готов!</b> MD5: <code>{md5}</code>", parse_mode="HTML")
            spend_credit(user_id, "creative")
            user_states.pop(user_id, None)
        except Exception as e:
            bot.reply_to(message, f"❌ Ошибка UGC: {e}")
        return

    if state == "v9_mvoice":
        if not check_credits(user_id, "ai", message):
            return
        p = [x.strip() for x in text.split("|", 1)]
        if len(p) < 2:
            bot.reply_to(message, "❌ Формат: <code>DE,ES,PL | Текст скрипта</code>", parse_mode="HTML")
            return
        geos = [g.strip().upper() for g in p[0].split(",") if g.strip()]
        st_m = bot.reply_to(message, f"🎙️ Перевожу и озвучиваю на {', '.join(geos[:5])} + делаю SRT субтитры...")
        zp = None
        try:
            zp, meta = empire_module.build_multigeo_voiceover_zip(p[1], geos)
            safe_delete(message.chat.id, st_m.message_id)
            with open(zp, "rb") as f:
                bot.send_document(message.chat.id, f, visible_file_name="MetaBreaker_MultiGEO_Voice_SRT.zip", caption=f"🎙️ <b>Готово!</b> {meta['count']} стран (MP3 + SRT, {meta['size_kb']} КБ)", parse_mode="HTML")
            spend_credit(user_id, "ai")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка озвучки: {e}")
        finally:
            safe_remove(zp)
        return

    if state == "v9_wp2":
        if not check_credits(user_id, "creative", message):
            return
        p = [x.strip() for x in text.split("|")]
        niche = p[0]
        geo = p[1] if len(p) > 1 and p[1] else "US"
        brand = p[2] if len(p) > 2 else ""
        st_m = bot.reply_to(message, "🌐 Генерирую 4-страничный White Page 2.0 со статьями...")
        zp = None
        try:
            zp, meta = empire_module.build_whitepage_v2_zip(niche, geo, brand)
            safe_delete(message.chat.id, st_m.message_id)
            with open(zp, "rb") as f:
                bot.send_document(message.chat.id, f, visible_file_name=f"WhitePageV2_{meta['geo']}.zip", caption=f"🌐 <b>White Page 2.0 ({meta['brand']}) готов!</b>\n4 HTML-страницы + Cookie Banner + CSS.", parse_mode="HTML")
            spend_credit(user_id, "creative")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка WhitePage 2.0: {e}")
        finally:
            safe_remove(zp)
        return

    if state == "v9_spynav":
        if not check_credits(user_id, "ai", message):
            return
        p = [x.strip() for x in text.split("|")]
        offer = p[0]
        geo = p[1] if len(p) > 1 and p[1] else "DE"
        st_m = bot.reply_to(message, "🕵️‍♂️ Собираю Spy-ссылки и пишу контр-стратегию через GPT-OSS-120B...")
        try:
            res = empire_module.build_spy_navigator(offer, geo)
            safe_delete(message.chat.id, st_m.message_id)
            links_txt = "\n".join(f"• <a href=\"{l['url']}\">{html_lib.escape(l['name'])}</a>" for l in res["links"])
            send_long_reply(message, f"🕵️‍♂️ <b>Spy-Навигатор ({res['geo']})</b>\n\n{links_txt}\n\n<b>🧠 Контр-стратегия и 3 хука:</b>\n{tools_module.markdown_to_tg_html(res['strategy'])}", parse_mode="HTML")
            spend_credit(user_id, "ai")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка Spy-Навигатора: {e}")
        return

    if state == "v9_fppack":
        if not check_credits(user_id, "creative", message):
            return
        p = [x.strip() for x in text.split("|")]
        niche = p[0]
        geo = p[1] if len(p) > 1 and p[1] else "RU"
        st_m = bot.reply_to(message, "⚡ Генерирую Fan Page Пак (Ава + Обложка FLUX + 5 прогревочных постов)...")
        zp = None
        try:
            zp, meta = empire_module.build_fanpage_pack_zip(niche, geo)
            safe_delete(message.chat.id, st_m.message_id)
            with open(zp, "rb") as f:
                bot.send_document(message.chat.id, f, visible_file_name="MetaBreaker_FanPage_Pack.zip", caption=f"⚡ <b>Fan Page «{html_lib.escape(meta['fp_name'])}» готов!</b>\nВнутри: аватар 512×512, обложка 1200×628 и 5 постов.", parse_mode="HTML")
            spend_credit(user_id, "creative")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка FP Пака: {e}")
        finally:
            safe_remove(zp)
        return

    if state == "v9_be":
        try:
            p = [float(x.strip().replace(",", ".")) for x in text.split("|")]
            res = empire_module.calc_breakeven_matrix(p[0], p[1] if len(p) > 1 else 3.0, p[2] if len(p) > 2 else 0.25, p[3] if len(p) > 3 else 50.0)
            hdr = "Апрув \\ CPC | " + " | ".join(f"${c}" for c in res["cpc_cols"])
            rows = [hdr, "-" * len(hdr)]
            for r in res["grid"]:
                rows.append(f"{r['approve_pct']:>3}%       | " + " | ".join(f"{c['roi']:+.0f}%" for c in r["cells"]))
            bot.reply_to(message, f"📊 <b>Матрица Безубыточности (ROI%)</b>\n<pre>{chr(10).join(rows)}</pre>\n{res['verdict']}", parse_mode="HTML")
            user_states.pop(user_id, None)
        except Exception:
            bot.reply_to(message, "❌ Формат: <code>Выплата$ | CR% | CPC$ | Апрув%</code>\nПример: <code>35 | 3.0 | 0.25 | 50</code>", parse_mode="HTML")
        return

    if state == "v9_quiz":
        if not check_credits(user_id, "ai", message):
            return
        p = [x.strip() for x in text.split("|")]
        st_m = bot.reply_to(message, "🎣 Собираю 5-вопросную квиз-воронку + готовый HTML...")
        hp = None
        try:
            res = empire_module.generate_quiz_funnel(p[0], p[1] if len(p) > 1 else "RU")
            hp = res["html_path"]
            safe_delete(message.chat.id, st_m.message_id)
            with open(hp, "rb") as f:
                bot.send_document(message.chat.id, f, visible_file_name="MetaBreaker_Quiz_Funnel.html", caption=f"🎣 <b>Квиз-Воронка готова!</b>\n🎯 {html_lib.escape(res['title'])}\n🎁 Бонус: {html_lib.escape(res['bonus'])}", parse_mode="HTML")
            spend_credit(user_id, "ai")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка Квиза: {e}")
        finally:
            safe_remove(hp)
        return

    if state == "v9_fatigue":
        try:
            p = [float(x.strip().replace(",", ".")) for x in text.split("|")]
            res = empire_module.analyze_ad_fatigue(p[0], p[1], p[2], p[3], p[4])
            acts = "\n".join(f"• {html_lib.escape(a)}" for a in res["actions"])
            bot.reply_to(
                message,
                f"🔥 <b>Детектор Усталости Креатива</b>\n\n"
                f"Индекс выгорания: <b>{res['fatigue_score']}/100</b> — <b>{res['level']}</b>\n"
                f"📉 Падение CTR: <b>{res['ctr_drop_pct']:+.1f}%</b> | 📈 Рост CPM: <b>{res['cpm_rise_pct']:+.1f}%</b>\n"
                f"⏳ Запас жизни: ~<b>{res['days_left_est']} дн.</b>\n\n<b>План действий:</b>\n{acts}",
                parse_mode="HTML",
            )
            user_states.pop(user_id, None)
        except Exception:
            bot.reply_to(message, "❌ Формат: <code>Frequency | CTR_старт | CTR_сейчас | CPM_старт | CPM_сейчас</code>", parse_mode="HTML")
        return

    # --- СОСТОЯНИЯ АДМИНА ---
    if state == "waiting_for_new_promo":
        if not is_admin(user_id):
            clear_user_flow(user_id)
            return
        try:
            parts = [p.strip() for p in text.split("|")]
            if len(parts) < 3:
                raise ValueError
            code = parts[0].upper()
            rtype = parts[1].lower()
            val = int(parts[2])
            max_u = int(parts[3]) if len(parts) > 3 else 100
            if not create_promocode(code, rtype, val, max_u):
                raise ValueError
            bot.reply_to(
                message,
                f"✅ Промокод <code>{html_lib.escape(code)}</code> создан! "
                f"({'Pro на ' + str(val) + ' дн.' if rtype == 'pro' else '+' + str(val) + ' кредитов'}, лимит: {max_u})",
                parse_mode="HTML",
            )
            user_states.pop(user_id, None)
        except Exception:
            bot.reply_to(message, "❌ Неверный формат. Пример: <code>START50 | credits | 50 | 100</code>", parse_mode="HTML")
        return

    elif state == "waiting_for_grant_pro":
        if not is_admin(user_id):
            clear_user_flow(user_id)
            return
        parts = text.split()
        target_id = database.find_user_id_by_query(parts[0]) if parts else None
        if not target_id:
            bot.reply_to(message, "❌ Не найден пользователь. Введи числовой Telegram ID или существующий @username.")
            return
        days = 30
        if len(parts) >= 2:
            raw_d = parts[1].lower()
            if raw_d in ("life", "lifetime", "forever", "0", "inf", "навсегда"):
                days = 0
            elif raw_d.isdigit():
                days = int(raw_d)
        expiry = grant_pro(target_id, days=days)
        bot.reply_to(message, f"✅ Юзеру <code>{target_id}</code> выдан <b>Pro</b> — срок: <b>{expiry}</b>.", parse_mode="HTML")
        try:
            u_note = "🎉 <b>Тебе выдан статус 💎 Pro ∞ НАВСЕГДА!</b>" if days <= 0 else f"🎉 <b>Твой 💎 Pro активирован до {expiry}!</b>"
            bot.send_message(target_id, u_note, parse_mode="HTML")
        except Exception:
            pass
        user_states.pop(user_id, None)
        return

    elif state == "waiting_for_grant_pro_life":
        if not is_admin(user_id):
            clear_user_flow(user_id)
            return
        target_id = database.find_user_id_by_query(text.split()[0]) if text.strip() else None
        if not target_id:
            bot.reply_to(message, "❌ Не найден пользователь. Введи числовой Telegram ID или @username.")
            return
        expiry = grant_pro(target_id, days=0)
        bot.reply_to(message, f"♾️ Юзеру <code>{target_id}</code> выдан <b>💎 Pro {expiry}</b>!", parse_mode="HTML")
        try:
            bot.send_message(target_id, "🎉 <b>Поздравляем! Тебе выдан статус 💎 MetaBreaker PRO ∞ НАВСЕГДА!</b>", parse_mode="HTML")
        except Exception:
            pass
        user_states.pop(user_id, None)
        return

    elif state == "waiting_for_revoke_pro":
        if not is_admin(user_id):
            clear_user_flow(user_id)
            return
        target_id = database.find_user_id_by_query(text.split()[0]) if text.strip() else None
        if not target_id:
            bot.reply_to(message, "❌ Не найден пользователь. Введи числовой Telegram ID или @username.")
            return
        ok = database.revoke_pro(target_id)
        bot.reply_to(
            message,
            f"🚫 Статус Pro снят у юзера <code>{target_id}</code>." if ok else f"❌ Юзер <code>{target_id}</code> не найден в БД.",
            parse_mode="HTML",
        )
        user_states.pop(user_id, None)
        return

    elif state == "waiting_for_new_admin":
        if not is_admin(user_id):
            clear_user_flow(user_id)
            return
        try:
            target_id = int(text)
            cursor.execute("INSERT OR IGNORE INTO users (user_id, join_date) VALUES (?, ?)", (target_id, datetime.now().strftime("%Y-%m-%d %H:%M")))
            cursor.execute("UPDATE users SET is_admin = 1 WHERE user_id = ?", (target_id,))
            conn.commit()
            bot.reply_to(message, f"👑 Юзер <code>{target_id}</code> теперь администратор.", parse_mode="HTML")
            try:
                bot.send_message(target_id, "👑 <b>Тебе выданы права администратора!</b> Нажми /start.", parse_mode="HTML")
            except Exception:
                pass
            user_states.pop(user_id, None)
        except ValueError:
            bot.reply_to(message, "❌ ID должен быть числом.")
        return

    elif state == "waiting_for_bonus_user":
        if not is_admin(user_id):
            clear_user_flow(user_id)
            return
        try:
            target_id = int(text)
            user_states[user_id] = f"waiting_for_bonus_type_{target_id}"
            markup = types.InlineKeyboardMarkup()
            markup.add(types.InlineKeyboardButton("🎁 Выдать кредиты", callback_data=f"btype_regular_{target_id}"))
            bot.reply_to(message, f"Юзер <code>{target_id}</code>. Подтверди выдачу:", reply_markup=markup, parse_mode="HTML")
        except ValueError:
            bot.reply_to(message, "❌ Введи ID числом.")
        return

    elif state.startswith("waiting_for_bonus_amount_"):
        if not is_admin(user_id):
            clear_user_flow(user_id)
            return
        target_id = int(state.split("_")[5])
        try:
            amount = int(text)
            add_credits_all(target_id, amount)
            bot.reply_to(message, f"✅ Юзеру <code>{target_id}</code> начислено по <b>{amount}</b> кредитов.", parse_mode="HTML")
            try:
                bot.send_message(target_id, f"🎁 <b>Бонус от админа:</b> +{amount} кредитов во все разделы!", parse_mode="HTML")
            except Exception:
                pass
            user_states.pop(user_id, None)
        except ValueError:
            bot.reply_to(message, "❌ Введи целое число.")
        return

    elif state.startswith("replying_to_ticket_"):
        if not is_admin(user_id):
            clear_user_flow(user_id)
            return
        tid = state.split("_")[3]
        cursor.execute("UPDATE tickets SET status = 'closed', admin_reply = ? WHERE id = ?", (text, tid))
        conn.commit()
        cursor.execute("SELECT user_id FROM tickets WHERE id = ?", (tid,))
        row = cursor.fetchone()
        if row:
            try:
                bot.send_message(row[0], f"📩 <b>Ответ поддержки #{html_lib.escape(tid)}:</b>\n\n{html_lib.escape(text)}", parse_mode="HTML")
            except Exception:
                pass
        bot.reply_to(message, "✅ Ответ отправлен.")
        user_states.pop(user_id, None)
        return

    elif state == "waiting_for_channel_post":
        if not is_admin(user_id):
            clear_user_flow(user_id)
            return
        try:
            bot.copy_message(chat_id=CHANNEL_ID, from_chat_id=message.chat.id, message_id=message.message_id)
            bot.reply_to(message, "✅ Пост опубликован в канале!")
        except Exception as e:
            bot.reply_to(message, f"❌ Ошибка публикации: {e}")
        user_states.pop(user_id, None)
        return

    elif state == "waiting_for_broadcast":
        if not is_admin(user_id):
            clear_user_flow(user_id)
            return
        _run_broadcast(message)
        user_states.pop(user_id, None)
        return

    # --- ПОЛЬЗОВАТЕЛЬСКИЕ СОСТОЯНИЯ ---
    if state == "waiting_for_promo_redeem":
        _, msg_text = redeem_promocode(user_id, text)
        bot.reply_to(message, msg_text, parse_mode="HTML")
        user_states.pop(user_id, None)
        return

    elif state == "waiting_for_roi_calc":
        report = tools_module.calculate_arbitrage_roi(text)
        bot.reply_to(message, report, parse_mode="HTML")
        if not report.startswith("❌"):
            user_states.pop(user_id, None)
        return

    elif state == "waiting_for_whitepage_niche":
        if not check_credits(user_id, "creative", message):
            return
        wp_lang = user_states.get(f"wp_lang_{user_id}", "EN")
        status = bot.reply_to(message, f"📄 Собираю чистый White Page сайт ({wp_lang}) в ZIP...")
        try:
            bio = tools_module.generate_whitepage_zip(text, lang=wp_lang)
            safe_delete(message.chat.id, status.message_id)
            bot.send_document(
                message.chat.id,
                bio,
                caption=f"✅ <b>White Page готов!</b>\n📁 Внутри: <code>index.html</code>, <code>privacy.html</code>, <code>terms.html</code>",
                parse_mode="HTML",
            )
            spend_credit(user_id, "creative")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка генерации White Page: {e}")
        return

    elif state == "waiting_for_landing_url":
        if not check_credits(user_id, "tools", message):
            return
        status = bot.reply_to(message, "🌐 Скачиваю лендинг (HTML + CSS + картинки) в ZIP...")
        zip_path = None
        try:
            zip_path, assets_cnt = tools_module.download_landing_zip(text, message.message_id)
            safe_delete(message.chat.id, status.message_id)
            with open(zip_path, "rb") as zf:
                bot.send_document(
                    message.chat.id,
                    zf,
                    caption=f"✅ <b>Лендинг скачан!</b>\n📦 Упаковано ресурсов (CSS/картинки): <b>{assets_cnt}</b>",
                    parse_mode="HTML",
                )
            spend_credit(user_id, "tools")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка скачивания лендинга: {e}")
        finally:
            safe_remove(zip_path)
        return

    elif state == "waiting_for_reels_script":
        if not check_credits(user_id, "ai", message):
            return
        status = bot.reply_to(message, "🎬 Пишу вирусный сценарий Reels/TikTok...")
        try:
            prompt = (
                f"Напиши вирусный сценарий короткого вертикального видео (Reels / TikTok / Shorts, 25–35 секунд) на тему: «{text}».\n"
                f"Строго по структуре:\n"
                f"1. 🔥 ХУК (0–3 сек) — цепляющая фраза + что в кадре\n"
                f"2. 🎯 ОСНОВНАЯ ЧАСТЬ (3–22 сек) — боль/интрига/доказательство по сценам\n"
                f"3. 🚀 ПРИЗЫВ К ДЕЙСТВИЮ / CTA (22–30 сек)\n"
                f"4. 🎵 Идея для музыки/монтажа\n"
                f"5. #️⃣ 7 релевантных хэштегов"
            )
            ans = ask_pollinations(prompt, max_tokens=1500, system_prompt=AI_PERSONAS["copywriter"][1])
            if ans.startswith("ERROR"):
                raise RuntimeError(ans)
            safe_delete(message.chat.id, status.message_id)
            send_long_reply(message, tools_module.markdown_to_tg_html(ans), parse_mode="HTML")
            spend_credit(user_id, "ai")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка генерации сценария: {e}")
        return

    elif state == "waiting_for_qr_data":
        if not check_credits(user_id, "tools", message):
            return
        style = user_states.get(f"qr_style_{user_id}", "neon")
        out = None
        try:
            out = tools_module.generate_styled_qr(text, message.message_id, style=style)
            with open(out, "rb") as f:
                bot.send_photo(message.chat.id, f, caption=f"✅ <b>QR-код готов!</b>\n<code>{html_lib.escape(text[:200])}</code>", parse_mode="HTML")
            spend_credit(user_id, "tools")
            user_states.pop(user_id, None)
        except Exception as e:
            bot.reply_to(message, f"❌ Ошибка создания QR: {e}")
        finally:
            safe_remove(out)
        return

    elif state == "waiting_for_shorten_url":
        if not check_credits(user_id, "tools", message):
            return
        status = bot.reply_to(message, "⏳ Сокращаю ссылку...")
        try:
            short = tools_module.shorten_url(text)
            user_states[f"last_short_url_{user_id}"] = short
            markup = types.InlineKeyboardMarkup()
            markup.add(types.InlineKeyboardButton("📱 Сделать QR-код из ссылки", callback_data="qr_from_short"))
            safe_edit_text(
                message.chat.id,
                status.message_id,
                f"🔗 <b>Короткая ссылка:</b>\n<code>{html_lib.escape(short)}</code>",
                reply_markup=markup,
                parse_mode="HTML",
            )
            spend_credit(user_id, "tools")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Не удалось сократить: {e}")
        return

    elif state == "waiting_wallet_screen":
        choice = text.lower()
        if choice not in ("1", "2", "3", "all"):
            bot.reply_to(message, "❌ Напиши <code>1</code>, <code>2</code>, <code>3</code> или <code>all</code>.", parse_mode="HTML")
            return
        user_states[f"w_screen_{user_id}"] = choice
        user_states[user_id] = "waiting_wallet_date"
        bot.reply_to(message, "📅 Введи дату (например: <code>23.10.2026 17:12</code>) или напиши <code>сейчас</code>:", parse_mode="HTML")

    elif state == "waiting_wallet_date":
        if text.lower() == "сейчас":
            user_states[f"w_date_{user_id}"] = datetime.now().replace(second=0, microsecond=0)
        else:
            parsed = None
            for fmt in ("%d.%m.%Y %H:%M", "%d.%m.%Y"):
                try:
                    dt = datetime.strptime(text, fmt)
                    if fmt == "%d.%m.%Y":
                        dt = dt.replace(hour=17, minute=12)
                    parsed = dt
                    break
                except ValueError:
                    continue
            if not parsed:
                bot.reply_to(message, "❌ Не понял дату. Пример: <code>23.10.2026 17:12</code>", parse_mode="HTML")
                return
            user_states[f"w_date_{user_id}"] = parsed
        user_states[user_id] = "waiting_wallet_addr"
        bot.reply_to(message, "👛 Введи TRON-адрес (34 символа на T) или напиши <code>стандарт</code>:", parse_mode="HTML")

    elif state == "waiting_wallet_addr":
        if text.lower() == "стандарт":
            wallet = "TYVWTQK9y7QATbiDyXdB5oRk3Wq8pLm2Nz"
        elif len(text) == 34 and text.startswith("T"):
            wallet = text
        else:
            bot.reply_to(message, "❌ Адрес должен быть длиной 34 символа и начинаться с T.")
            return
        user_states[f"w_addr_{user_id}"] = wallet
        user_states[user_id] = "waiting_wallet_bat"
        bot.reply_to(message, "🔋 Введи заряд батареи от 0 до 100:")

    elif state == "waiting_wallet_bat":
        try:
            bat = int(text.replace("%", "").strip())
            if not 0 <= bat <= 100:
                raise ValueError
        except ValueError:
            bot.reply_to(message, "❌ Введи целое число от 0 до 100.")
            return
        user_states[f"w_bat_{user_id}"] = bat
        screen = user_states.get(f"w_screen_{user_id}")
        if screen in ("1", "all"):
            user_states[user_id] = "waiting_wallet_amt"
            bot.reply_to(message, "💵 Введи сумму в USDT (например: <code>278</code>):", parse_mode="HTML")
        else:
            user_states[f"w_amt_{user_id}"] = 278.0
            draw_wallet_screens(message, user_id)

    elif state == "waiting_wallet_amt":
        try:
            amt = float(text.replace(",", ".").replace("USDT", "").strip())
            if amt <= 0:
                raise ValueError
        except ValueError:
            bot.reply_to(message, "❌ Введи положительное число.")
            return
        user_states[f"w_amt_{user_id}"] = amt
        draw_wallet_screens(message, user_id)

    elif state == "waiting_for_review_data":
        if not check_credits(user_id, "creative", message):
            return
        out = None
        try:
            parts = [x.strip() for x in text.split("|")]
            if len(parts) < 4:
                bot.reply_to(
                    message,
                    "❌ Формат: <code>trustpilot | Имя | 5 | Текст отзыва</code>\n"
                    "Платформы: <code>trustpilot</code>, <code>appstore</code>, <code>wb</code>, <code>ozon</code>, <code>avito</code>",
                    parse_mode="HTML",
                )
                return
            try:
                bot.send_chat_action(message.chat.id, "upload_photo")
            except Exception:
                pass
            rating_digits = re.sub(r"[^0-9.]", "", parts[2])
            rating_val = max(1, min(5, int(float(rating_digits)))) if rating_digits else 5
            review_body = " | ".join(parts[3:]).strip()
            out = image_gen.generate_review(parts[0], parts[1], rating_val, review_body, message.message_id)
            with open(out, "rb") as photo_f:
                bot.send_photo(message.chat.id, photo_f, caption="✅ Отзыв (iPhone iOS 18) готов!")
            user_states.pop(user_id, None)
            spend_credit(user_id, "creative")
        except Exception as e:
            bot.reply_to(message, f"❌ Ошибка: {e}")
        finally:
            safe_remove(out)

    elif state == "waiting_for_presell_topic":
        if not check_credits(user_id, "ai", message):
            return
        status = bot.reply_to(message, "⏳ Собираю коммерческий лендинг (чистый HTML/CSS)...")
        hp = None
        try:
            res = empire_module.build_full_landing_html(text.strip(), "2 990 ₽", "5 490 ₽", "RU", "https://your-offer-link.com")
            hp = res["html_path"]
            safe_delete(message.chat.id, status.message_id)
            with open(hp, "rb") as f:
                bot.send_document(
                    message.chat.id,
                    ("landing.html", f),
                    caption="✅ Лендинг готов! Замени <code>https://your-offer-link.com</code> на свою ссылку.",
                    parse_mode="HTML",
                )
            spend_credit(user_id, "ai")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка: {e}")
        finally:
            safe_remove(hp)

    elif state == "waiting_for_payment_data":
        if not check_credits(user_id, "creative", message):
            return
        out = None
        try:
            parts = [x.strip() for x in text.split("|")]
            if len(parts) < 3:
                bot.reply_to(
                    message,
                    "❌ Формат: <code>stripe | 199 | John Doe</code>\n"
                    "Системы: <code>stripe</code>, <code>paypal</code>, <code>sber</code>, <code>tbank</code>, <code>kaspi</code>",
                    parse_mode="HTML",
                )
                return
            try:
                bot.send_chat_action(message.chat.id, "upload_photo")
            except Exception:
                pass
            out = payment_module.create_payment_receipt(parts[0], parts[1], " | ".join(parts[2:]).strip(), message.message_id)
            with open(out, "rb") as photo_f:
                bot.send_photo(message.chat.id, photo_f, caption="✅ Чек оплаты (iPhone iOS 18) готов!")
            user_states.pop(user_id, None)
            spend_credit(user_id, "creative")
        except Exception as e:
            bot.reply_to(message, f"❌ Ошибка: {e}")
        finally:
            safe_remove(out)

    elif state == "waiting_for_custom_wm_text":
        if not check_credits(user_id, "creative", message):
            return
        ip = user_states.get(f"wm_base_{user_id}")
        if not ip or not os.path.exists(ip):
            bot.reply_to(message, "⚠️ Фото не найдено, отправь заново.")
            clear_user_flow(user_id)
            return
        status = bot.reply_to(message, "⏳ Накладываю вотермарк...")
        op = temp_path(f"wm_custom_out_{message.message_id}.jpg")
        try:
            with Image.open(ip) as src:
                out_img = image_gen.apply_custom_watermark(src, text)
            out_img.convert("RGB").save(op, "JPEG", quality=95)
            safe_delete(message.chat.id, status.message_id)
            with open(op, "rb") as photo_f:
                bot.send_photo(message.chat.id, photo_f, caption="✅ Вотермарк добавлен!")
            spend_credit(user_id, "creative")
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка: {e}")
        finally:
            safe_remove(ip, op)
            user_states.pop(user_id, None)
            user_states.pop(f"wm_base_{user_id}", None)

    elif state == "waiting_for_loc_lang":
        if not check_credits(user_id, "creative", message):
            return
        target_lang = text
        file_id = user_states.get(f"loc_file_{user_id}")
        if not file_id:
            bot.reply_to(message, "⚠️ Фото не найдено, отправь заново.")
            clear_user_flow(user_id)
            return
        status = bot.reply_to(message, "⏳ Распознаю и перевожу текст на фото...")
        input_path = temp_path(f"loc_in_{message.message_id}.jpg")
        out = temp_path(f"loc_out_{message.message_id}.jpg")
        try:
            file_info = bot.get_file(file_id)
            downloaded = bot.download_file(file_info.file_path)
            with open(input_path, "wb") as f:
                f.write(downloaded)
            b64 = base64.b64encode(downloaded).decode("utf-8")
            translated = ask_pollinations_vision(
                f"Прочитай весь текст на картинке и переведи его на {target_lang}. Выведи ТОЛЬКО переведенный текст.",
                b64,
                max_tokens=250,
            )
            if translated.startswith("ERROR"):
                raise RuntimeError(translated)
            translated = translated.strip()
            with Image.open(input_path) as src:
                result_img = image_gen.draw_wrapped_caption(src, translated, add_gradient=True, font_ratio=0.06)
            result_img.convert("RGB").save(out, "JPEG", quality=95)
            safe_delete(message.chat.id, status.message_id)
            with open(out, "rb") as photo_f:
                bot.send_photo(
                    message.chat.id,
                    photo_f,
                    caption=f"✅ <b>Перевод ({html_lib.escape(target_lang)}):</b>\n<i>{html_lib.escape(translated)}</i>",
                    parse_mode="HTML",
                )
            spend_credit(user_id, "creative")
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка перевода: {e}")
        finally:
            safe_remove(input_path, out)
            user_states.pop(user_id, None)
            user_states.pop(f"loc_file_{user_id}", None)

    elif state == "waiting_for_text_to_apply":
        if not check_credits(user_id, "creative", message):
            return
        file_entry = user_states.get(f"file_{user_id}")
        if not file_entry:
            bot.reply_to(message, "⚠️ Файл не найден, отправь заново.")
            clear_user_flow(user_id)
            return
        file_type, file_id = file_entry
        if file_type == "photo":
            status = bot.reply_to(message, "⏳ Накладываю текст на фото...")
            ip = temp_path(f"txt_in_{message.message_id}.jpg")
            op = temp_path(f"txt_out_{message.message_id}.jpg")
            try:
                file_info = bot.get_file(file_id)
                downloaded = bot.download_file(file_info.file_path)
                with open(ip, "wb") as f:
                    f.write(downloaded)
                with Image.open(ip) as src:
                    result_img = image_gen.draw_wrapped_caption(src, text, add_gradient=True, font_ratio=0.068)
                result_img.convert("RGB").save(op, "JPEG", quality=95)
                safe_delete(message.chat.id, status.message_id)
                with open(op, "rb") as photo_f:
                    bot.send_photo(message.chat.id, photo_f, caption="✅ Текст наложен!")
                spend_credit(user_id, "creative")
            except Exception as e:
                safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка наложения: {e}")
            finally:
                safe_remove(ip, op)
        elif file_type == "video":
            if video_gen.apply_custom_text_to_video(message, bot, text, file_id):
                spend_credit(user_id, "creative")
        user_states.pop(user_id, None)
        user_states.pop(f"file_{user_id}", None)

    elif state == "waiting_for_keitaro":
        if not check_credits(user_id, "tools", message):
            return
        parts = [x.strip() for x in text.split("|")]
        if len(parts) < 2:
            bot.reply_to(message, "❌ Формат: <code>domain.com | offer_id | key</code>", parse_mode="HTML")
            return
        domain = re.sub(r"^https?://", "", parts[0]).strip("/")
        offer_id = urllib.parse.quote(parts[1])
        key_part = f"&key={urllib.parse.quote(parts[2])}" if len(parts) > 2 and parts[2] else ""
        link = f"https://{domain}/?offer_id={offer_id}{key_part}&sub_id={{subid}}"
        bot.reply_to(message, f"🔗 <b>Keitaro ссылка:</b>\n<code>{html_lib.escape(link)}</code>", parse_mode="HTML")
        spend_credit(user_id, "tools")
        user_states.pop(user_id, None)

    elif state == "waiting_for_domain":
        if not check_credits(user_id, "tools", message):
            return
        status = bot.reply_to(message, "⏳ Проверяю DNS, IP, Geo, HTTPS, SSL и WHOIS...")
        try:
            report = tools_module.check_domain_pro(text)
            safe_edit_text(message.chat.id, status.message_id, report, parse_mode="HTML")
            spend_credit(user_id, "tools")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка анализа: {e}")

    elif state == "waiting_for_ai_text":
        if not check_credits(user_id, "ai", message):
            return
        status = bot.reply_to(message, "🧠 Пишу продающие тексты...")
        try:
            prompt = f"Напиши 3 ярких продающих варианта текста для рекламы на тему: '{text}'. Каждый вариант пронумеруй, добавь сильный заголовок и CTA."
            resp_text = ask_pollinations(prompt, max_tokens=1400, system_prompt=AI_PERSONAS["copywriter"][1])
            if resp_text.startswith("ERROR"):
                raise RuntimeError(resp_text)
            safe_delete(message.chat.id, status.message_id)
            send_long_reply(message, tools_module.markdown_to_tg_html(resp_text), parse_mode="HTML")
            spend_credit(user_id, "ai")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка: {e}")

    elif state == "waiting_for_ai_chat":
        if not check_credits(user_id, "ai", message):
            return
        _handle_ai_chat_turn(message, user_id, text)

    elif state == "waiting_for_crypto_check":
        if not check_credits(user_id, "creative", message):
            return
        out = None
        try:
            try:
                bot.send_chat_action(message.chat.id, "upload_photo")
            except Exception:
                pass
            out = image_gen.create_crypto_receipt(text, message.message_id)
            if out.startswith("ERROR"):
                bot.reply_to(message, f"❌ {out}")
                out = None
                return
            with open(out, "rb") as photo_f:
                bot.send_photo(message.chat.id, photo_f, caption="✅ Крипто-чек (iPhone iOS 18) готов!")
            spend_credit(user_id, "creative")
            user_states.pop(user_id, None)
        except Exception as e:
            bot.reply_to(message, f"❌ Ошибка: {e}")
        finally:
            safe_remove(out)

    elif state in ("waiting_ivid_push_rain", "waiting_ivid_live_chat", "waiting_ivid_balance_surge"):
        if not check_credits(user_id, "video", message):
            return
        mode = state.replace("waiting_ivid_", "")
        status = bot.reply_to(message, "🎬 Монтирую iPhone Live Видео (iOS 18 MP4 + звук)...")
        out_p = None
        try:
            try:
                bot.send_chat_action(message.chat.id, "upload_video")
            except Exception:
                pass
            res = iphone_video_gen.generate_iphone_live_video(mode, text, message.message_id)
            out_p = res["path"]
            safe_delete(message.chat.id, status.message_id)
            with open(out_p, "rb") as vf:
                bot.send_video(
                    message.chat.id,
                    vf,
                    supports_streaming=True,
                    caption=(
                        f"🎬 <b>iPhone Live Видео готово!</b>\n"
                        f"⏱ {res['duration']}с • 📦 {res['size_mb']} МБ • 🔑 MD5: <code>{res['md5']}</code>"
                    ),
                    parse_mode="HTML",
                )
            spend_credit(user_id, "video")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка рендера: {e}")
        finally:
            safe_remove(out_p)

    elif state == "waiting_for_push_data":
        if not check_credits(user_id, "creative", message):
            return
        out = None
        try:
            if "|" in text:
                app_name, push_text = [x.strip() for x in text.split("|", 1)]
            elif "\n" in text:
                lines = [x.strip() for x in text.splitlines() if x.strip()]
                if len(lines) < 2:
                    raise ValueError("Укажи 2 строки: Приложение и Текст")
                app_name, push_text = lines[0], " ".join(lines[1:])
            else:
                bot.reply_to(
                    message,
                    "❌ Отправь 2 строками:\n<code>Т-Банк\nПополнение +45 000 ₽</code>",
                    parse_mode="HTML",
                )
                return
            try:
                bot.send_chat_action(message.chat.id, "upload_photo")
            except Exception:
                pass
            out = image_gen.generate_push(app_name, push_text, message.message_id)
            with open(out, "rb") as photo_f:
                bot.send_photo(message.chat.id, photo_f, caption="✅ Пуш (iPhone iOS 18) готов!")
            user_states.pop(user_id, None)
            spend_credit(user_id, "creative")
        except Exception as e:
            bot.reply_to(message, f"❌ Ошибка: {e}")
        finally:
            safe_remove(out)

    elif state == "waiting_for_chat_data":
        if not check_credits(user_id, "creative", message):
            return
        out = None
        try:
            parts = [x.strip() for x in (text.split("|") if "|" in text else text.splitlines()) if x.strip()]
            if len(parts) < 2:
                bot.reply_to(
                    message,
                    "❌ Отправь с новой строки:\n<code>Артём\nПривет, выплата ушла?\nДа, скинул 1 250 USDT!</code>",
                    parse_mode="HTML",
                )
                return
            try:
                bot.send_chat_action(message.chat.id, "upload_photo")
            except Exception:
                pass
            out = image_gen.generate_chat(parts[0], parts[1:], message.message_id)
            with open(out, "rb") as photo_f:
                bot.send_photo(message.chat.id, photo_f, caption="✅ Переписка (iPhone iOS 18) готова!")
            user_states.pop(user_id, None)
            spend_credit(user_id, "creative")
        except Exception as e:
            bot.reply_to(message, f"❌ Ошибка: {e}")
        finally:
            safe_remove(out)

    elif state == "waiting_for_keyword_topic":
        if not check_credits(user_id, "tools", message):
            return
        status = bot.reply_to(message, "🧠 ИИ подбирает безопасные ключи...")
        try:
            prompt = f"Для темы '{text}' придумай 10 безопасных ключевых слов (до 3 слов каждое), без триггеров модерации. Выведи списком."
            resp_text = ask_pollinations(prompt, max_tokens=500)
            if resp_text.startswith("ERROR"):
                raise RuntimeError(resp_text)
            safe_delete(message.chat.id, status.message_id)
            bot.reply_to(
                message,
                f"🔑 <b>Ключи для:</b> <i>{html_lib.escape(text)}</i>\n\n{tools_module.markdown_to_tg_html(resp_text)}",
                parse_mode="HTML",
            )
            user_states.pop(user_id, None)
            spend_credit(user_id, "tools")
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка: {e}")

    elif state == "waiting_for_utm":
        if not check_credits(user_id, "tools", message):
            return
        try:
            parts = [p.strip() for p in text.split("|")]
            if len(parts) < 2 or not parts[0]:
                bot.reply_to(message, "❌ Формат: <code>https://site.com | source | medium</code>", parse_mode="HTML")
                return
            url = parts[0]
            utm_dict = {}
            keys = ["utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term"]
            for i, key in enumerate(keys):
                if i + 1 < len(parts) and parts[i + 1]:
                    utm_dict[key] = parts[i + 1]
            sep = "&" if "?" in url else "?"
            final_url = f"{url}{sep}{urllib.parse.urlencode(utm_dict)}"
            bot.reply_to(message, f"🔗 <code>{html_lib.escape(final_url)}</code>", parse_mode="HTML")
            user_states.pop(user_id, None)
            spend_credit(user_id, "tools")
        except Exception:
            bot.reply_to(message, "❌ Ошибка формата.")

    elif state == "waiting_for_video_url":
        if not check_credits(user_id, "video", message):
            return
        status = bot.reply_to(message, "⏳ Скачиваю видео (до 720p)...")
        base_out = temp_path(f"dl_{user_id}_{message.message_id}")
        found_files = []
        try:
            ydl_opts = {
                "format": "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best[height<=720]/best",
                "merge_output_format": "mp4",
                "outtmpl": f"{base_out}.%(ext)s",
                "max_filesize": MAX_TG_VIDEO_BYTES,
                "quiet": True,
                "no_warnings": True,
                "nocheckcertificate": True,
            }
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([text])

            found_files = glob.glob(f"{base_out}.*")
            video_file = next((f for f in found_files if f.endswith(".mp4")), found_files[0] if found_files else None)
            if not video_file or not os.path.exists(video_file):
                safe_edit_text(message.chat.id, status.message_id, "❌ Не удалось скачать видео (возможно >50 МБ).")
                return
            if os.path.getsize(video_file) > MAX_TG_VIDEO_BYTES:
                safe_edit_text(message.chat.id, status.message_id, "❌ Файл больше 50 МБ — лимит Telegram.")
                return
            safe_delete(message.chat.id, status.message_id)
            with open(video_file, "rb") as vid_f:
                bot.send_video(message.chat.id, vid_f, caption="✅ Готово (до 720p)!")
            user_states.pop(user_id, None)
            spend_credit(user_id, "video")
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка скачивания: {e}")
        finally:
            safe_remove(*found_files)

    elif state == "waiting_for_tts":
        if not check_credits(user_id, "ai", message):
            return
        clean_text = text[:1500]
        gender = user_states.get(f"tts_gender_{user_id}", "male")
        status = bot.reply_to(message, "🎙️ Генерирую нейро-озвучку...")
        audio_file = temp_path(f"tts_{user_id}_{message.message_id}.mp3")
        try:
            lang_code = "ru" if re.search(r"[а-яА-ЯёЁ]", clean_text) else "en"
            engine = video_gen.synthesize_speech(clean_text, lang_code, audio_file, gender=gender)
            safe_delete(message.chat.id, status.message_id)
            voice_lbl = "👨 Живой мужской" if gender == "male" else "👩 Живой женский"
            eng_lbl = "GPT-4o Human AI" if engine == "ai_human" else ("Neural HD" if engine in ("edge", "edge_hd") else "Standard")
            cap = f"🎙️ Озвучка готова ({voice_lbl} • {eng_lbl})"
            with open(audio_file, "rb") as audio_f:
                bot.send_audio(message.chat.id, audio_f, caption=cap)
            user_states.pop(user_id, None)
            spend_credit(user_id, "ai")
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка озвучки: {e}")
        finally:
            safe_remove(audio_file)

    elif state and state.startswith("waiting_musdt_tx:"):
        _, plan_key, net, exact = state.split(":", 3)
        txid = text.strip()
        if len(txid) < 4:
            bot.reply_to(message, "❌ Пришли TXID (хеш транзакции) или комментарий перевода.")
            return
        plans_map = {
            "pro_30": (14.99, "MetaBreaker PRO (30 дней)"),
            "pro_life": (59.00, "MetaBreaker PRO (Навсегда)"),
            "pack_30": (2.99, "Пакет +30 кредитов"),
            "pack_100": (6.99, "Пакет +100 кредитов"),
            "cpa_parser_30": (6.99, "Парсер CPA-Чатов (30 дней + EXE)"),
            "cpa_parser_life": (19.99, "Парсер CPA-Чатов (Навсегда + EXE)"),
        }
        usd, title = plans_map.get(plan_key, (14.99, "MetaBreaker PRO (30 дней)"))
        w_key = f"usdt_{net.lower()}"
        wallet = database.get_setting(w_key, os.getenv(f"USDT_WALLET_{net}", "")) or "По договорённости"
        uname = message.from_user.username or message.from_user.first_name or str(user_id)
        pid = database.create_manual_payment(user_id, uname, plan_key, title, net, usd, exact, wallet, txid)
        user_states.pop(user_id, None)
        bot.reply_to(
            message,
            f"✅ <b>Заявка #{pid} отправлена на проверку!</b>\n\n"
            f"📦 Тариф: <b>{html_lib.escape(title)}</b>\n"
            f"🌐 Сеть: <b>USDT ({net})</b> · Сумма: <code>{html_lib.escape(exact)} USDT</code>\n"
            f"🔑 TXID: <code>{html_lib.escape(txid[:80])}</code>\n\n"
            f"Админ проверит поступление в течение 2–10 минут, и доступ активируется автоматически!",
            parse_mode="HTML",
        )
        try:
            mk = types.InlineKeyboardMarkup(row_width=2)
            mk.add(
                types.InlineKeyboardButton("✅ Подтвердить и выдать", callback_data=f"mpay_ok:{pid}"),
                types.InlineKeyboardButton("❌ Отклонить", callback_data=f"mpay_no:{pid}"),
            )
            u_tag = f"@{message.from_user.username}" if message.from_user.username else uname
            bot.send_message(
                ADMIN_ID,
                f"💳 <b>НОВАЯ ЗАЯВКА НА ОПЛАТУ USDT (#{pid})</b>\n\n"
                f"👤 Юзер: <b>{html_lib.escape(u_tag)}</b> (ID: <code>{user_id}</code>)\n"
                f"📦 Тариф: <b>{html_lib.escape(title)}</b>\n"
                f"🌐 Сеть: <b>USDT ({net})</b>\n"
                f"💵 Сумма: <code>{html_lib.escape(exact)} USDT</code>\n"
                f"🔑 TXID / Хэш:\n<code>{html_lib.escape(txid)}</code>",
                parse_mode="HTML",
                reply_markup=mk,
            )
        except Exception:
            pass

    elif state == "waiting_for_trim_times":
        if not check_credits(user_id, "video", message):
            return
        file_id = user_states.get(f"trim_file_{user_id}")
        if not file_id:
            bot.reply_to(message, "⚠️ Видео не найдено, отправь заново.")
            clear_user_flow(user_id)
            return
        try:
            parts = text.replace(",", ".").split()
            if len(parts) != 2:
                raise ValueError("Нужно 2 числа через пробел, например: 5 15")
            start_t, end_t = float(parts[0]), float(parts[1])
            if start_t < 0 or end_t <= start_t:
                raise ValueError("Конечное время должно быть больше начального")
        except ValueError as ve:
            bot.reply_to(message, f"❌ {ve}\nПример: <code>5 15</code>", parse_mode="HTML")
            return

        status = bot.reply_to(message, "⏳ Обрезаю видео...")
        in_path = temp_path(f"trim_in_{user_id}_{message.message_id}.mp4")
        out_path = temp_path(f"trim_out_{user_id}_{message.message_id}.mp4")
        src_clip = None
        sub = None
        try:
            file_info = bot.get_file(file_id)
            downloaded = bot.download_file(file_info.file_path)
            with open(in_path, "wb") as f:
                f.write(downloaded)
            from moviepy.editor import VideoFileClip

            src_clip = VideoFileClip(in_path)
            if start_t >= src_clip.duration:
                safe_edit_text(message.chat.id, status.message_id, f"❌ Начало ({start_t}с) больше длины видео ({src_clip.duration:.1f}с).")
                return
            real_end = min(end_t, src_clip.duration)
            sub = src_clip.subclip(start_t, real_end)
            sub.write_videofile(out_path, codec="libx264", audio_codec="aac", preset="fast", logger=None)
            safe_delete(message.chat.id, status.message_id)
            with open(out_path, "rb") as vid_f:
                bot.send_video(message.chat.id, vid_f, caption=f"✅ Обрезано: {start_t:g}–{real_end:g} сек.")
            spend_credit(user_id, "video")
            user_states.pop(user_id, None)
            user_states.pop(f"trim_file_{user_id}", None)
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка обрезки: {e}")
        finally:
            for c in (sub, src_clip):
                if c is not None:
                    try:
                        c.close()
                    except Exception:
                        pass
            safe_remove(in_path, out_path)

    elif state == "waiting_for_spintax":
        if not check_credits(user_id, "tools", message):
            return
        try:
            results = [expand_spintax(text) for _ in range(10)]
            body = "\n".join(f"{i}. {html_lib.escape(r)}" for i, r in enumerate(results, 1))
            bot.reply_to(message, f"🔀 <b>10 вариантов:</b>\n\n{body}", parse_mode="HTML")
            user_states.pop(user_id, None)
            spend_credit(user_id, "tools")
        except Exception as e:
            bot.reply_to(message, f"❌ Ошибка: {e}")

    elif state == "waiting_for_ai_image_prompt":
        if not check_credits(user_id, "ai", message):
            return
        ratio = user_states.get(f"img_ratio_{user_id}", "1:1")
        _generate_and_send_ai_image(message.chat.id, user_id, text, ratio, reply_msg=message)

    elif state == "waiting_for_ticket":
        cursor.execute(
            "INSERT INTO tickets (user_id, username, message, status) VALUES (?, ?, ?, 'open')",
            (user_id, message.from_user.username or "скрыт", text),
        )
        conn.commit()
        tid = cursor.lastrowid
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("Ответить", callback_data=f"reply_{tid}"))
        bot.send_message(
            ADMIN_ID,
            f"🎫 <b>Тикет #{tid}</b> от @{html_lib.escape(message.from_user.username or str(user_id))}\n\n{html_lib.escape(text)}",
            reply_markup=markup,
            parse_mode="HTML",
        )
        bot.reply_to(message, f"✅ Тикет <b>#{tid}</b> отправлен в поддержку!", parse_mode="HTML")
        user_states.pop(user_id, None)


def _handle_ai_chat_turn(message, user_id: int, user_text: str):
    persona_key = ai_chat_persona.get(user_id, "arbitrage")
    system_prompt = AI_PERSONAS[persona_key][1]
    history = ai_chat_history.setdefault(user_id, [])
    history.append({"role": "user", "content": user_text})
    if len(history) > MAX_CHAT_HISTORY:
        history[:] = history[-MAX_CHAT_HISTORY:]

    status = bot.reply_to(message, "🧠 Думаю...")
    try:
        msgs = [{"role": "system", "content": system_prompt}, *history]
        resp_text = ask_pollinations_messages(msgs, max_tokens=1600)
        if resp_text.startswith("ERROR"):
            history.pop()
            raise RuntimeError(resp_text)
        history.append({"role": "assistant", "content": resp_text})
        if len(history) > MAX_CHAT_HISTORY:
            history[:] = history[-MAX_CHAT_HISTORY:]

        safe_delete(message.chat.id, status.message_id)
        formatted = tools_module.markdown_to_tg_html(resp_text)
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("🧹 Очистить память", callback_data="ai_clear_hist"))
        send_long_reply(message, formatted, parse_mode="HTML", reply_markup=markup)
        spend_credit(user_id, "ai")
    except Exception as e:
        safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка ИИ: {e}")


def _run_broadcast(message):
    cursor.execute("SELECT user_id FROM users")
    users = cursor.fetchall()
    success, failed, removed = 0, 0, 0
    wait = bot.send_message(message.chat.id, f"⏳ Начинаю рассылку на {len(users)} пользователей...")
    for (uid,) in users:
        try:
            bot.copy_message(chat_id=uid, from_chat_id=message.chat.id, message_id=message.message_id)
            success += 1
            time.sleep(0.06)
        except Exception as e:
            err_s = str(e).lower()
            if any(k in err_s for k in ("bot was blocked", "user is deactivated", "chat not found", "forbidden: 403")):
                cursor.execute("DELETE FROM users WHERE user_id = ?", (uid,))
                conn.commit()
                removed += 1
            failed += 1
    safe_edit_text(
        message.chat.id,
        wait.message_id,
        f"✅ <b>Рассылка завершена!</b>\n📩 Доставлено: <b>{success}</b>\n❌ Ошибок: <b>{failed}</b> (удалено мертвых: {removed})",
        parse_mode="HTML",
    )


# --- МЕДИА-ГРУППЫ (ДО handle_media!) ---

@bot.message_handler(content_types=["photo", "video"], func=lambda m: m.media_group_id is not None)
def handle_media_group(message):
    user_id = message.from_user.id
    state = user_states.get(user_id)
    if state not in ("waiting_for_pure_file", "waiting_file_for_ai"):
        return
    group_id = message.media_group_id
    if group_id not in media_groups:
        media_groups[group_id] = {"messages": [], "user_id": user_id, "state": state}
        threading.Timer(2.5, process_media_group, args=[group_id]).start()
    media_groups[group_id]["messages"].append(message)


def process_media_group(group_id: str):
    if group_id not in media_groups:
        return
    group = media_groups.pop(group_id)
    messages = group["messages"]
    state = group["state"]
    chat_id = messages[0].chat.id
    user_id = group["user_id"]
    lvl = user_states.get(f"uniq_lvl_{user_id}", "medium")

    status = bot.send_message(chat_id, f"📦 Принял альбом ({len(messages)} шт.), начинаю обработку...")
    success = 0
    for msg in messages:
        if not check_credits(user_id, "creative", msg):
            bot.send_message(chat_id, "⚠️ Лимиты раздела закончились.")
            break
        try:
            ok = False
            if state == "waiting_for_pure_file":
                if msg.content_type == "photo":
                    ok = video_gen.process_pure_photo(msg, bot, level=lvl)
                elif msg.content_type == "video":
                    if msg.video.file_size <= 20 * 1024 * 1024:
                        ok = video_gen.process_pure_video(msg, bot)
            elif state == "waiting_file_for_ai":
                if msg.content_type == "photo":
                    texts, ip = video_gen.process_ai_photo(msg, bot)
                    if texts and ip:
                        op = temp_path(f"ai_batch_{msg.message_id}.jpg")
                        try:
                            with Image.open(ip) as src:
                                result_img = image_gen.draw_wrapped_caption(src, texts[0], add_gradient=True)
                            result_img.convert("RGB").save(op, "JPEG", quality=95)
                            with open(op, "rb") as photo_f:
                                bot.send_photo(chat_id, photo_f, caption=f"🔥 <i>{html_lib.escape(texts[0])}</i>", parse_mode="HTML")
                            ok = True
                        finally:
                            safe_remove(op, ip)
                elif msg.content_type == "video":
                    if msg.video.file_size <= 20 * 1024 * 1024:
                        ok = video_gen.process_ai_video(msg, bot)
            if ok:
                success += 1
                spend_credit(user_id, "creative")
                time.sleep(0.5)
        except Exception as e:
            logger.error("process_media_group item error: %s", e)

    safe_delete(chat_id, status.message_id)
    bot.send_message(chat_id, f"✅ Альбом обработан: <b>{success}/{len(messages)}</b>", parse_mode="HTML")
    user_states.pop(user_id, None)


# --- ОБРАБОТЧИК МЕДИА (ВКЛЮЧАЯ ГОЛОСОВЫЕ И АУДИО!) ---

@bot.message_handler(content_types=["video", "photo", "sticker", "animation", "document", "voice", "audio"])
def handle_media(message):
    user_id = message.from_user.id
    state = user_states.get(user_id)
    if not state:
        return

    # --- ФОТО И ГОЛОСОВЫЕ ПРЯМО В ИИ-ЧАТЕ ---
    if state == "waiting_for_ai_chat":
        if not check_credits(user_id, "ai", message):
            return
        if message.content_type == "photo":
            status = bot.reply_to(message, "👁️ Анализирую фото через Vision ИИ...")
            try:
                file_info = bot.get_file(message.photo[-1].file_id)
                downloaded = bot.download_file(file_info.file_path)
                b64 = base64.b64encode(downloaded).decode("utf-8")
                prompt = message.caption or "Подробно проанализируй это изображение и дай полезные выводы на русском."
                ans = ask_pollinations_vision(prompt, b64, max_tokens=600)
                if ans.startswith("ERROR"):
                    raise RuntimeError(ans)
                safe_delete(message.chat.id, status.message_id)
                send_long_reply(message, tools_module.markdown_to_tg_html(ans), parse_mode="HTML")
                spend_credit(user_id, "ai")
            except Exception as e:
                safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка Vision: {e}")
            return
        elif message.content_type in ("voice", "audio"):
            status = bot.reply_to(message, "🎧 Распознаю голосовое...")
            try:
                fid = message.voice.file_id if message.content_type == "voice" else message.audio.file_id
                ext = "ogg" if message.content_type == "voice" else "mp3"
                downloaded = bot.download_file(bot.get_file(fid).file_path)
                spoken_text, _ = video_gen.transcribe_media_file(downloaded, f"chat.{ext}")
                safe_delete(message.chat.id, status.message_id)
                if not spoken_text:
                    bot.reply_to(message, "❌ Не удалось распознать речь.")
                    return
                bot.reply_to(message, f"🗣️ <i>«{html_lib.escape(spoken_text)}»</i>", parse_mode="HTML")
                _handle_ai_chat_turn(message, user_id, spoken_text)
            except Exception as e:
                safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка распознавания: {e}")
            return
        return

    # --- ТРАНСКРИБАЦИЯ (VOICE / AUDIO / VIDEO -> ТЕКСТ + .SRT) ---
    if state == "waiting_for_transcribe":
        if message.content_type not in ("voice", "audio", "video"):
            bot.reply_to(message, "❌ Отправь голосовое сообщение, аудио или видео (до 20 МБ).")
            return
        if message.content_type == "video" and message.video.file_size > 20 * 1024 * 1024:
            bot.reply_to(message, "❌ Видео должно быть не больше 20 МБ.")
            return
        if not check_credits(user_id, "ai", message):
            return
        status = bot.reply_to(message, "🎧 Расшифровываю речь через Whisper Large v3...")
        try:
            if message.content_type == "voice":
                fid, fname = message.voice.file_id, "voice.ogg"
            elif message.content_type == "audio":
                fid, fname = message.audio.file_id, message.audio.file_name or "audio.mp3"
            else:
                fid, fname = message.video.file_id, "video.mp4"

            downloaded = bot.download_file(bot.get_file(fid).file_path)
            full_text, srt_content = video_gen.transcribe_media_file(downloaded, fname)
            safe_delete(message.chat.id, status.message_id)
            if not full_text:
                bot.reply_to(message, "❌ Речь в файле не распознана.")
                return
            send_long_reply(message, f"📝 <b>Расшифровка:</b>\n\n{html_lib.escape(full_text)}", parse_mode="HTML")
            if srt_content.strip():
                bio = io.BytesIO(srt_content.encode("utf-8"))
                bio.name = "subtitles.srt"
                bot.send_document(message.chat.id, bio, caption="📄 Готовый файл субтитров (.srt)")
            spend_credit(user_id, "ai")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка транскрибации: {e}")
        return

    # --- МУЛЬТИ-УНИКАЛИЗАТОР И 9:16 REELS ---
    if state == "waiting_for_multi_uniq_photo":
        if message.content_type != "photo":
            bot.reply_to(message, "❌ Нужно отправить фото.")
            return
        if not check_credits(user_id, "creative", message):
            return
        copies = user_states.get(f"muniq_copies_{user_id}", 5)
        mirror = user_states.get(f"muniq_mirror_{user_id}", False)
        if video_gen.process_multi_unique_photo(message, bot, copies=copies, allow_mirror=mirror):
            user_states.pop(user_id, None)
            spend_credit(user_id, "creative")
        return

    if state == "waiting_for_multi_uniq_video":
        if message.content_type != "video":
            bot.reply_to(message, "❌ Нужно отправить видео.")
            return
        if message.video.file_size > 20 * 1024 * 1024:
            bot.reply_to(message, "❌ Видео должно быть не больше 20 МБ.")
            return
        if not check_credits(user_id, "creative", message):
            return
        copies = user_states.get(f"muniq_copies_{user_id}", 3)
        if video_gen.process_multi_unique_video(message, bot, copies=copies):
            user_states.pop(user_id, None)
            spend_credit(user_id, "creative")
        return

    if state == "waiting_for_reels_vertical":
        if message.content_type != "video":
            bot.reply_to(message, "❌ Нужно отправить видео.")
            return
        if message.video.file_size > 20 * 1024 * 1024:
            bot.reply_to(message, "❌ Видео должно быть не больше 20 МБ.")
            return
        if not check_credits(user_id, "video", message):
            return
        if video_gen.process_reels_verticalize(message, bot):
            user_states.pop(user_id, None)
            spend_credit(user_id, "video")
        return

    # --- APEX v7.0 МЕДИА-ХЕНДЛЕРЫ ---
    if state == "v7_banner_photo":
        if message.content_type != "photo":
            bot.reply_to(message, "❌ Отправь фото товара.")
            return
        if not check_credits(user_id, "creative", message):
            return
        cap_parts = [x.strip() for x in (message.caption or "").split("|")]
        headline = cap_parts[0] if cap_parts and cap_parts[0] else "ХИТ СЕЗОНА"
        badge = cap_parts[1] if len(cap_parts) > 1 else "-50%"
        cta = cap_parts[2] if len(cap_parts) > 2 else "ЗАБРАТЬ СО СКИДКОЙ →"
        st_m = bot.reply_to(message, "🎨 Собираю рекламный баннер товара...")
        try:
            raw = bot.download_file(bot.get_file(message.photo[-1].file_id).file_path)
            img_b, md5 = mediabuyer_module.build_product_banner(raw, headline, badge, cta, style="neon", ratio="1:1")
            safe_delete(message.chat.id, st_m.message_id)
            bio = io.BytesIO(img_b); bio.name = f"banner_{md5}.jpg"
            bot.send_photo(message.chat.id, bio, caption=f"✅ <b>Баннер готов!</b>\n🔑 MD5: <code>{md5}</code>", parse_mode="HTML")
            spend_credit(user_id, "creative")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка баннера: {e}")
        return

    if state == "v7_branddna":
        if message.content_type != "photo":
            bot.reply_to(message, "❌ Отправь фото креатива.")
            return
        try:
            raw = bot.download_file(bot.get_file(message.photo[-1].file_id).file_path)
            res = mediabuyer_module.extract_brand_dna(raw)
            pal = "\n".join(f"• <code>{c['hex']}</code> — {c['pct']}% ({c['tone']})" for c in res["palette"])
            bot.reply_to(
                message,
                f"🔎 <b>Brand DNA Палитра креатива:</b>\n\n{pal}\n\n"
                f"🎨 <b>CSS фон преленда:</b>\n<code>{html_lib.escape(res['css_bg'])}</code>\n"
                f"🔥 <b>CSS кнопка CTA:</b>\n<code>{html_lib.escape(res['css_btn'])}</code>\n\n"
                f"💡 {html_lib.escape(res['tip'])}",
                parse_mode="HTML",
            )
            user_states.pop(user_id, None)
        except Exception as e:
            bot.reply_to(message, f"❌ Ошибка Brand DNA: {e}")
        return

    if state == "v7_videobar":
        if message.content_type != "video":
            bot.reply_to(message, "❌ Отправь видео (до 25 МБ).")
            return
        if not check_credits(user_id, "video", message):
            return
        cap_parts = [x.strip() for x in (message.caption or "").split("|")]
        top_t = cap_parts[0] if cap_parts and cap_parts[0] else "🔥 СМОТРИ ДО КОНЦА"
        bot_t = cap_parts[1] if len(cap_parts) > 1 else "👇 СКИДКА -50% ПО ССЫЛКЕ"
        st_m = bot.reply_to(message, "🎬 Вшиваю верхнюю и нижнюю CTA-плашки в видео...")
        op = None
        try:
            raw = bot.download_file(bot.get_file(message.video.file_id).file_path)
            op, stats = mediabuyer_module.stamp_video_cta_bar(raw, top_t, bot_t)
            safe_delete(message.chat.id, st_m.message_id)
            with open(op, "rb") as vf:
                bot.send_video(message.chat.id, vf, caption=f"✅ <b>Видео с CTA-баром готово!</b>\n🔑 MD5: <code>{stats['md5']}</code> • {stats['size_mb']} МБ", parse_mode="HTML")
            spend_credit(user_id, "video")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка CTA-бара: {e}")
        finally:
            safe_remove(op)
        return

    if state == "v8_hsplit":
        if message.content_type != "video":
            bot.reply_to(message, "❌ Отправь видео (до 25 МБ).")
            return
        if not check_credits(user_id, "video", message):
            return
        hooks = [x.strip() for x in (message.caption or "").split("|") if x.strip()][:3]
        st_m = bot.reply_to(message, "⚡ Нарезаю 3 сплит-тест видео с разными 0-3с хуками и уникальными MD5...")
        zp = None
        try:
            raw = bot.download_file(bot.get_file(message.video.file_id).file_path)
            zp, meta = mediabuyer_module.build_hook_splitter_zip(raw, hooks)
            safe_delete(message.chat.id, st_m.message_id)
            cap = "⚡ <b>Хук-Сплиттер 3×1 готов!</b>\n" + "\n".join(
                f"• <code>{x['file']}</code> (MD5: <code>{x['md5']}</code>)" for x in meta["files"]
            )
            with open(zp, "rb") as zf:
                bot.send_document(message.chat.id, zf, visible_file_name="MetaBreaker_HookSplitter_3x1.zip", caption=cap, parse_mode="HTML")
            spend_credit(user_id, "video")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка Хук-Сплиттера: {e}")
        finally:
            safe_remove(zp)
        return

    if state == "v9_ugc":
        if message.content_type != "photo":
            bot.reply_to(message, "❌ Отправь фото с подписью: <code>before_after | Заголовок</code> (или poll / ios18).", parse_mode="HTML")
            return
        if not check_credits(user_id, "creative", message):
            return
        p = [x.strip() for x in (message.caption or "before_after | РЕЗУЛЬТАТ ЗА 7 ДНЕЙ").split("|")]
        kind = p[0].lower() if p and p[0].lower() in ("notes", "before_after", "poll", "ios18") else "before_after"
        title = p[1] if len(p) > 1 else "РЕЗУЛЬТАТ ЗА 7 ДНЕЙ"
        body = (p[2] if len(p) > 2 else "🔥 ДА, ХОЧУ!;👀 ПОСМОТРЕТЬ").replace(";", "\n")
        try:
            raw_in = bot.download_file(bot.get_file(message.photo[-1].file_id).file_path)
            raw_out, md5 = empire_module.build_native_ugc_creative(kind, title, body, img1_bytes=raw_in)
            bio = io.BytesIO(raw_out)
            bio.name = f"ugc_{kind}.jpg"
            bot.send_photo(message.chat.id, bio, caption=f"🎭 <b>Нативный UGC ({kind}) готов!</b> MD5: <code>{md5}</code>", parse_mode="HTML")
            spend_credit(user_id, "creative")
            user_states.pop(user_id, None)
        except Exception as e:
            bot.reply_to(message, f"❌ Ошибка UGC: {e}")
        return

    # --- MEDIA BUYER OS v6.0 МЕДИА-ХЕНДЛЕРЫ ---
    if state == "mb_autopack":
        if message.content_type != "photo":
            bot.reply_to(message, "❌ Отправь фото креатива.")
            return
        if not check_credits(user_id, "creative", message):
            return
        st_m = bot.reply_to(message, "📐 Нарезаю Auto-Pack 4 плейсмента (1:1, 4:5, 9:16, 16:9)...")
        zp = None
        try:
            raw = bot.download_file(bot.get_file(message.photo[-1].file_id).file_path)
            zp, items = mediabuyer_module.build_autopack_zip(raw, uniq=True)
            safe_delete(message.chat.id, st_m.message_id)
            cap = "✅ <b>Auto-Pack 4 плейсмента готов!</b>\n" + "\n".join(f"• {x['name']} ({x['size']}) — <code>{x['md5']}</code>" for x in items)
            with open(zp, "rb") as f:
                bot.send_document(message.chat.id, f, visible_file_name="MetaBreaker_AutoPack_4x.zip", caption=cap, parse_mode="HTML")
            spend_credit(user_id, "creative")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка Auto-Pack: {e}")
        finally:
            safe_remove(zp)
        return

    if state == "mb_multigeo_photo":
        if message.content_type != "photo":
            bot.reply_to(message, "❌ Отправь фото креатива.")
            return
        if not check_credits(user_id, "creative", message):
            return
        geos = user_states.get(f"mb_geos_{user_id}", ["DE", "ES", "PL"])
        st_m = bot.reply_to(message, f"🌍 Локализую креатив на {', '.join(geos)}...")
        zp = None
        try:
            raw = bot.download_file(bot.get_file(message.photo[-1].file_id).file_path)
            zp, results = mediabuyer_module.build_multigeo_zip(raw, geos)
            safe_delete(message.chat.id, st_m.message_id)
            cap = "✅ <b>Мульти-ГЕО пакет готов!</b>\n" + "\n".join(f"• <b>{r['geo']}:</b> {html_lib.escape(r['hook'])}" for r in results)
            with open(zp, "rb") as f:
                bot.send_document(message.chat.id, f, visible_file_name="MetaBreaker_MultiGEO.zip", caption=cap, parse_mode="HTML")
            spend_credit(user_id, "creative")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка Мульти-ГЕО: {e}")
        finally:
            safe_remove(zp)
        return

    if state == "mb_spyremix":
        if message.content_type != "photo":
            bot.reply_to(message, "❌ Отправь фото чужого креатива.")
            return
        if not check_credits(user_id, "creative", message):
            return
        target_lang = (message.caption or "Russian").strip()
        st_m = bot.reply_to(message, f"🔥 Делаю 100% уникальный Spy Ремикс ({html_lib.escape(target_lang)})...", parse_mode="HTML")
        op = temp_path(f"bot_remix_{message.message_id}.jpg")
        try:
            raw = bot.download_file(bot.get_file(message.photo[-1].file_id).file_path)
            bio = io.BytesIO()
            with Image.open(io.BytesIO(raw)) as im:
                rgb = im.convert("RGB"); rgb.thumbnail((900, 900)); rgb.save(bio, "JPEG", quality=85)
            b64 = base64.b64encode(bio.getvalue()).decode("utf-8")
            ans = ask_pollinations_vision(
                f'Analyze this ad creative and design a fresh remake. Output STRICT JSON: {{"image_prompt_en": "photorealistic ad background no text", "hook": "short 3-5 word headline in {target_lang}"}}',
                b64, max_tokens=220, temperature=0.8,
            )
            m = re.search(r"\{.*\}", ans, flags=re.DOTALL)
            parsed = __import__("json").loads(m.group(0)) if m else {}
            img_prompt = str(parsed.get("image_prompt_en") or "modern luxury advertising visual, 8k, no text")
            hook = str(parsed.get("hook") or "Узнай прямо сейчас!")
            bg = mediabuyer_module._fetch_ai_bg(img_prompt, 1024, 1024, random.randint(0, 4))
            final_img = image_gen.draw_wrapped_caption(bg, hook, add_gradient=True, font_ratio=0.068)
            final_img.convert("RGB").save(op, "JPEG", quality=95)
            new_md5 = image_gen.compute_file_md5(op)[:10]
            safe_delete(message.chat.id, st_m.message_id)
            with open(op, "rb") as pf:
                bot.send_photo(message.chat.id, pf, caption=f"🔥 <b>Spy Ремикс готов!</b>\nХук: <i>{html_lib.escape(hook)}</i>\n🔑 Новый MD5: <code>{new_md5}</code>", parse_mode="HTML")
            spend_credit(user_id, "creative")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка Spy Ремикса: {e}")
        finally:
            safe_remove(op)
        return

    if state == "mb_jumpcut":
        if message.content_type != "video":
            bot.reply_to(message, "❌ Отправь видео (до 20 МБ).")
            return
        if not check_credits(user_id, "video", message):
            return
        st_m = bot.reply_to(message, "✂️ Вырезаю паузы и тишину (Jump-Cut)...")
        op = None
        try:
            raw = bot.download_file(bot.get_file(message.video.file_id).file_path)
            op, stats = mediabuyer_module.process_video_jumpcut(raw)
            safe_delete(message.chat.id, st_m.message_id)
            with open(op, "rb") as vf:
                bot.send_video(message.chat.id, vf, caption=f"✂️ <b>Jump-Cut готов!</b> {stats['orig_sec']}с → <b>{stats['new_sec']}с</b> (склеек: {stats['cuts']})", parse_mode="HTML")
            spend_credit(user_id, "video")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка Jump-Cut: {e}")
        finally:
            safe_remove(op)
        return

    if state == "mb_adspec":
        if message.content_type != "video":
            bot.reply_to(message, "❌ Отправь видео (до 25 МБ).")
            return
        if not check_credits(user_id, "video", message):
            return
        st_m = bot.reply_to(message, "🎚️ Полирую видео под FB/TikTok (громкость + лимит 15с + <15 МБ)...")
        op = None
        try:
            raw = bot.download_file(bot.get_file(message.video.file_id).file_path)
            op, stats = mediabuyer_module.process_video_adspec(raw, target_sec=15.0, normalize_audio=True)
            safe_delete(message.chat.id, st_m.message_id)
            with open(op, "rb") as vf:
                bot.send_video(message.chat.id, vf, caption=f"🎚️ <b>Ad-Spec готово!</b> {stats['new_sec']}с • {stats['size_mb']} МБ • скорость {stats['speed']}×", parse_mode="HTML")
            spend_credit(user_id, "video")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, st_m.message_id, f"❌ Ошибка Ad-Spec: {e}")
        finally:
            safe_remove(op)
        return

    # --- HD УЛУЧШЕНИЕ ФОТО (OPENCV) ---
    if state == "waiting_for_hd_photo":
        if message.content_type != "photo":
            bot.reply_to(message, "❌ Отправь фото.")
            return
        if not check_credits(user_id, "creative", message):
            return
        status = bot.reply_to(message, "✨ Улучшаю качество фото (HD Enhance)...")
        ip = temp_path(f"hd_in_{message.message_id}.jpg")
        op = temp_path(f"hd_out_{message.message_id}.jpg")
        try:
            downloaded = bot.download_file(bot.get_file(message.photo[-1].file_id).file_path)
            with open(ip, "wb") as f:
                f.write(downloaded)
            image_gen.enhance_photo_hd(ip, op)
            safe_delete(message.chat.id, status.message_id)
            with open(op, "rb") as photo_f:
                bot.send_photo(message.chat.id, photo_f, caption="✅ <b>Фото улучшено (HD CLAHE + Sharpness)!</b>", parse_mode="HTML")
            spend_credit(user_id, "creative")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка HD-улучшения: {e}")
        finally:
            safe_remove(ip, op)
        return

    if state == "waiting_for_channel_post":
        if not is_admin(user_id):
            clear_user_flow(user_id)
            return
        try:
            bot.copy_message(chat_id=CHANNEL_ID, from_chat_id=message.chat.id, message_id=message.message_id)
            bot.reply_to(message, "✅ Пост опубликован в канале!")
        except Exception as e:
            bot.reply_to(message, f"❌ Ошибка публикации: {e}")
        user_states.pop(user_id, None)
        return

    if state == "waiting_for_broadcast":
        if not is_admin(user_id):
            clear_user_flow(user_id)
            return
        _run_broadcast(message)
        user_states.pop(user_id, None)
        return

    if state == "waiting_for_sub_video":
        if message.content_type != "video":
            bot.reply_to(message, "❌ Нужно отправить видео.")
            return
        if message.video.file_size > 20 * 1024 * 1024:
            bot.reply_to(message, "❌ Видео должно быть не больше 20 МБ.")
            return
        if not check_credits(user_id, "video", message):
            return
        style = user_states.get(f"sub_style_{user_id}", "tiktok")
        if video_gen.process_subtitles(message, bot, style=style):
            user_states.pop(user_id, None)
            spend_credit(user_id, "video")
        return

    if state == "waiting_for_dub_video":
        if message.content_type != "video":
            bot.reply_to(message, "❌ Нужно отправить видео.")
            return
        if message.video.file_size > 20 * 1024 * 1024:
            bot.reply_to(message, "❌ Видео должно быть не больше 20 МБ.")
            return
        if not check_credits(user_id, "video", message):
            return
        target_lang = user_states.get(f"dub_target_lang_{user_id}", "English")
        if video_gen.process_dubbing(message, bot, target_lang):
            user_states.pop(user_id, None)
            user_states.pop(f"dub_target_lang_{user_id}", None)
            spend_credit(user_id, "video")
        return

    if state == "waiting_for_noise_photo":
        if message.content_type != "photo":
            bot.reply_to(message, "❌ Нужно отправить фото.")
            return
        if not check_credits(user_id, "creative", message):
            return
        status = bot.reply_to(message, "⏳ Накладываю Anti-AI шум...")
        ip = temp_path(f"noise_in_{message.message_id}.jpg")
        op = temp_path(f"noise_out_{message.message_id}.jpg")
        try:
            downloaded = bot.download_file(bot.get_file(message.photo[-1].file_id).file_path)
            with open(ip, "wb") as f:
                f.write(downloaded)
            image_gen.apply_ai_noise(ip, op)
            safe_delete(message.chat.id, status.message_id)
            with open(op, "rb") as photo_f:
                bot.send_photo(message.chat.id, photo_f, caption="✅ Anti-AI шум наложен!")
            user_states.pop(user_id, None)
            spend_credit(user_id, "creative")
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка: {e}")
        finally:
            safe_remove(ip, op)
        return

    if state == "waiting_for_custom_wm_photo":
        if message.content_type != "photo":
            bot.reply_to(message, "❌ Нужно отправить фото.")
            return
        if not check_credits(user_id, "creative", message):
            return
        downloaded = bot.download_file(bot.get_file(message.photo[-1].file_id).file_path)
        ip = temp_path(f"wm_custom_in_{message.message_id}.jpg")
        with open(ip, "wb") as f:
            f.write(downloaded)
        user_states[f"wm_base_{user_id}"] = ip
        user_states[user_id] = "waiting_for_custom_wm_text"
        bot.reply_to(message, "💧 Введи текст вотермарка:")
        return

    if state == "waiting_for_wm_photo":
        if message.content_type != "photo":
            bot.reply_to(message, "❌ Нужно отправить фото.")
            return
        if not check_credits(user_id, "creative", message):
            return
        status = bot.reply_to(message, "🧽 Убираю вотермарк (OpenCV Inpainting)...")
        ip = temp_path(f"wm_in_{message.message_id}.jpg")
        op = temp_path(f"wm_out_{message.message_id}.jpg")
        try:
            downloaded = bot.download_file(bot.get_file(message.photo[-1].file_id).file_path)
            with open(ip, "wb") as f:
                f.write(downloaded)
            with Image.open(ip) as src:
                result_img = image_gen.remove_watermark_blur(src)
            result_img.convert("RGB").save(op, "JPEG", quality=95)
            safe_delete(message.chat.id, status.message_id)
            with open(op, "rb") as photo_f:
                bot.send_photo(message.chat.id, photo_f, caption="✅ Готово! (OpenCV Inpainting)")
            user_states.pop(user_id, None)
            spend_credit(user_id, "creative")
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка: {e}")
        finally:
            safe_remove(ip, op)
        return

    if state == "waiting_for_proxy_file":
        if message.content_type != "document":
            bot.reply_to(message, "❌ Нужно отправить .txt документ.")
            return
        if not check_credits(user_id, "tools", message):
            return
        status = bot.reply_to(message, "⏳ Проверяю прокси...")
        try:
            downloaded = bot.download_file(bot.get_file(message.document.file_id).file_path)
            proxies_list = [p.strip() for p in downloaded.decode("utf-8", errors="ignore").splitlines() if p.strip()][:500]
            working = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=50) as ex:
                for res in ex.map(check_single_proxy, proxies_list):
                    if res:
                        working.append(res)
            safe_delete(message.chat.id, status.message_id)
            if not working:
                bot.reply_to(message, "❌ Все прокси нерабочие.")
                return
            bio = io.BytesIO("\n".join(working).encode("utf-8"))
            bio.name = "working_proxies.txt"
            bot.reply_to(message, f"✅ Рабочих: <b>{len(working)}</b> из {len(proxies_list)}", parse_mode="HTML")
            bot.send_document(message.chat.id, bio)
            spend_credit(user_id, "tools")
            user_states.pop(user_id, None)
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка проверки: {e}")
        return

    if state == "waiting_for_video_to_trim":
        if message.content_type != "video":
            bot.reply_to(message, "❌ Нужно отправить видео.")
            return
        if message.video.file_size > 20 * 1024 * 1024:
            bot.reply_to(message, "❌ Видео должно быть не больше 20 МБ.")
            return
        user_states[f"trim_file_{user_id}"] = message.video.file_id
        user_states[user_id] = "waiting_for_trim_times"
        bot.reply_to(message, "✂️ Введи начало и конец в секундах: <code>5 15</code>", parse_mode="HTML")
        return

    if state == "waiting_for_convert":
        if message.content_type != "video":
            bot.reply_to(message, "❌ Нужно отправить видео.")
            return
        if message.video.file_size > 20 * 1024 * 1024:
            bot.reply_to(message, "❌ Видео должно быть не больше 20 МБ.")
            return
        if not check_credits(user_id, "video", message):
            return
        status = bot.reply_to(message, "⏳ Конвертирую в MP3 и GIF...")
        ip = temp_path(f"conv_in_{user_id}_{message.message_id}.mp4")
        mp3 = temp_path(f"conv_{user_id}_{message.message_id}.mp3")
        gif = temp_path(f"conv_{user_id}_{message.message_id}.gif")
        clip = None
        gif_clip = None
        try:
            downloaded = bot.download_file(bot.get_file(message.video.file_id).file_path)
            with open(ip, "wb") as f:
                f.write(downloaded)
            from moviepy.editor import VideoFileClip

            clip = VideoFileClip(ip)
            has_audio = clip.audio is not None
            if has_audio:
                clip.audio.write_audiofile(mp3, logger=None)
            gif_clip = clip.subclip(0, min(5.0, clip.duration))
            if gif_clip.w > 480:
                gif_clip = gif_clip.resize(width=480)
            gif_clip.write_gif(gif, fps=10, logger=None)

            safe_delete(message.chat.id, status.message_id)
            if has_audio and os.path.exists(mp3):
                with open(mp3, "rb") as mp3_f:
                    bot.send_audio(message.chat.id, mp3_f, caption="🎵 Аудио (MP3)")
            with open(gif, "rb") as gif_f:
                bot.send_animation(message.chat.id, gif_f, caption="🎞️ GIF (первые 5 сек.)")
            user_states.pop(user_id, None)
            spend_credit(user_id, "video")
        except Exception as e:
            safe_edit_text(message.chat.id, status.message_id, f"❌ Ошибка конвертации: {e}")
        finally:
            for c in (gif_clip, clip):
                if c is not None:
                    try:
                        c.close()
                    except Exception:
                        pass
            safe_remove(ip, mp3, gif)
        return

    if state == "waiting_for_loc_photo":
        if message.content_type != "photo":
            bot.reply_to(message, "❌ Нужно отправить фото.")
            return
        if not check_credits(user_id, "creative", message):
            return
        user_states[f"loc_file_{user_id}"] = message.photo[-1].file_id
        user_states[user_id] = "waiting_for_loc_lang"
        bot.reply_to(message, "🌍 На какой язык перевести текст на фото?")
        return

    if state == "waiting_for_ticket":
        cursor.execute(
            "INSERT INTO tickets (user_id, username, message, status) VALUES (?, ?, ?, 'open')",
            (user_id, message.from_user.username or "скрыт", message.caption or "Медиа"),
        )
        conn.commit()
        tid = cursor.lastrowid
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("Ответить", callback_data=f"reply_{tid}"))
        bot.send_message(
            ADMIN_ID,
            f"🎫 <b>Тикет #{tid}</b> (медиа) от @{html_lib.escape(message.from_user.username or str(user_id))}",
            reply_markup=markup,
            parse_mode="HTML",
        )
        bot.forward_message(ADMIN_ID, message.chat.id, message.message_id)
        bot.reply_to(message, f"✅ Тикет <b>#{tid}</b> отправлен в поддержку!", parse_mode="HTML")
        user_states.pop(user_id, None)
        return

    if state.startswith("replying_to_ticket_"):
        if not is_admin(user_id):
            clear_user_flow(user_id)
            return
        tid = state.split("_")[3]
        cursor.execute("UPDATE tickets SET status = 'closed', admin_reply = 'Медиа' WHERE id = ?", (tid,))
        conn.commit()
        cursor.execute("SELECT user_id FROM tickets WHERE id = ?", (tid,))
        row = cursor.fetchone()
        if row:
            try:
                bot.send_message(row[0], f"📩 <b>Ответ поддержки #{html_lib.escape(tid)}:</b>", parse_mode="HTML")
                bot.copy_message(chat_id=row[0], from_chat_id=message.chat.id, message_id=message.message_id)
            except Exception:
                pass
        bot.reply_to(message, "✅ Ответ отправлен.")
        user_states.pop(user_id, None)
        return

    if state == "waiting_for_pure_file":
        if not check_credits(user_id, "creative", message):
            return
        lvl = user_states.get(f"uniq_lvl_{user_id}", "medium")
        if message.content_type == "photo":
            if video_gen.process_pure_photo(message, bot, level=lvl):
                user_states.pop(user_id, None)
                spend_credit(user_id, "creative")
        elif message.content_type == "video":
            if message.video.file_size > 20 * 1024 * 1024:
                bot.reply_to(message, "❌ Видео должно быть не больше 20 МБ.")
                return
            if video_gen.process_pure_video(message, bot):
                user_states.pop(user_id, None)
                spend_credit(user_id, "creative")
        return

    if state == "waiting_file_for_ai":
        if not check_credits(user_id, "creative", message):
            return
        if message.content_type == "photo":
            texts, ip = video_gen.process_ai_photo(message, bot)
            if texts and ip:
                user_states[f"file_{user_id}"] = ("photo", ip)
                user_states[user_id] = "waiting_ai_choice"
                markup = types.InlineKeyboardMarkup()
                for i, t in enumerate(texts[:3]):
                    markup.add(types.InlineKeyboardButton(text=f"🔥 {t}", callback_data=f"ai_choice_{i}"))
                    pending_ai[f"{user_id}_{i}"] = t
                bot.reply_to(message, "🧠 Выбери лучший заголовок:", reply_markup=markup)
        elif message.content_type == "video":
            if message.video.file_size > 20 * 1024 * 1024:
                bot.reply_to(message, "❌ Видео должно быть не больше 20 МБ.")
                return
            if video_gen.process_ai_video(message, bot):
                user_states.pop(user_id, None)
                spend_credit(user_id, "creative")
        return

    if state == "waiting_for_file_for_text":
        if not check_credits(user_id, "creative", message):
            return
        if message.content_type == "video":
            if message.video.file_size > 20 * 1024 * 1024:
                bot.reply_to(message, "❌ Видео должно быть не больше 20 МБ.")
                return
            user_states[f"file_{user_id}"] = ("video", message.video.file_id)
        elif message.content_type == "photo":
            user_states[f"file_{user_id}"] = ("photo", message.photo[-1].file_id)
        else:
            bot.reply_to(message, "❌ Отправь фото или видео.")
            return
        user_states[user_id] = "waiting_for_text_to_apply"
        bot.reply_to(message, "✍️ Файл получен! Теперь напиши текст для наложения:")


# --- v10.0 ПАРСЕР ФЛУД-ЧАТОВ ПО CPA И MEDIABUYING (ОТДЕЛЬНЫЙ ПЛАТНЫЙ VIP-МОДУЛЬ) ---

def _send_cpa_chat_parser_paywall(chat_id: int):
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton("⭐ Открыть на 30 дней — 350 Stars", callback_data="stars_cpa_parser_30"),
        types.InlineKeyboardButton("👑 Открыть НАВСЕГДА — 990 Stars", callback_data="stars_cpa_parser_life"),
        types.InlineKeyboardButton("💵 CryptoBot USDT: 30 дней — 6.99 USDT", callback_data="buy_cpa_parser_30"),
        types.InlineKeyboardButton("💎 CryptoBot TON: 30 дней — $6.99 в TON", callback_data="buy_cpa_parser_30_ton"),
        types.InlineKeyboardButton("💵 CryptoBot USDT: НАВСЕГДА — 19.99 USDT", callback_data="buy_cpa_parser_life"),
        types.InlineKeyboardButton("💎 CryptoBot TON: НАВСЕГДА — $19.99 в TON", callback_data="buy_cpa_parser_life_ton"),
    )
    bot.send_message(
        chat_id,
        "🔒 <b>VIP-Модуль: Парсер Флуд-Чатов по CPA &amp; MediaBuying</b>\n\n"
        "Это <b>отдельная платная функция</b> (не входит в обычную подписку PRO) для арбитражников и медиабаеров:\n"
        "• 💬 Ищет и live-валидирует <b>строго открытые ЧАТЫ</b> (супергруппы с живыми участниками и онлайном)\n"
        "• 🛡 Жёстко отсекает личные аккаунты людей, каналы и ботов\n"
        "• 🔥 Умный фильтр «Только флуд и общение» (без бирж и вакансий) + разбивка по вертикалям (FB, Нутра, Гемблинг, Google/TT, Global)\n"
        "• 🕸️ Snowball-краулинг привязанных флудилок из описаний CPA-каналов\n"
        "• 📊 Мгновенная выгрузка в <b>Excel CSV</b> и <b>TXT</b> без лимита запусков!\n\n"
        "👇 Выбери тариф, доступ откроется автоматически за 2 секунды:",
        reply_markup=kb,
        parse_mode="HTML",
    )


_SETUP_FILE_ID_CACHE: str | None = None


def _send_setup_installer_doc(chat_id: int, caption: str = ""):
    global _SETUP_FILE_ID_CACHE
    setup_path = license_issuer.get_setup_exe_path()
    cap = caption or (
        "💿 <b>CPA_Flood_Chat_Parser_Setup.exe (Windows 10/11)</b>\n"
        "Запусти установщик, вставь свой лицензионный ключ <code>MBCP-...</code> — и парси живые CPA &amp; MediaBuying флуд-чаты прямо с ПК без захода в Telegram!"
    )
    if _SETUP_FILE_ID_CACHE:
        try:
            bot.send_document(chat_id, _SETUP_FILE_ID_CACHE, caption=cap, parse_mode="HTML")
            return
        except Exception:
            _SETUP_FILE_ID_CACHE = None
    if setup_path and setup_path.exists():
        try:
            with open(setup_path, "rb") as f:
                sent = bot.send_document(chat_id, ("CPA_Flood_Chat_Parser_Setup.exe", f), caption=cap, parse_mode="HTML")
                if sent and getattr(sent, "document", None):
                    _SETUP_FILE_ID_CACHE = sent.document.file_id
        except Exception as e:
            bot.send_message(chat_id, f"⚠️ Не удалось отправить Setup-файл автоматически ({e}). Скачай его во вкладке Mini App → 🛠 Тулзы → 💬 CPA-Чаты.")
    else:
        bot.send_message(chat_id, "⚠️ Файл Setup пока не собран на сервере — обратись к администратору.")


def _deliver_cpa_parser_license_and_setup(chat_id: int, user_id: int, days: int = 30, tier: str | None = None):
    try:
        lic = license_issuer.issue_license(user_id=user_id, days=days, tier=tier, save_to_db=True)
        bot.send_message(
            chat_id,
            f"🔑 <b>ТВОЯ ПЕРСОНАЛЬНАЯ ЛИЦЕНЗИЯ НА WINDOWS-ПРИЛОЖЕНИЕ</b>\n\n"
            f"🆔 ID лицензии: <code>{lic['kid']}</code>\n"
            f"💎 Тариф: <b>{lic['tier']}</b>\n"
            f"⏳ Срок действия: <b>{lic['expires_label']}</b>\n\n"
            f"📋 <b>Лицензионный ключ (нажми чтобы скопировать):</b>\n"
            f"<code>{lic['key']}</code>\n\n"
            f"📌 <b>Как установить:</b>\n"
            f"1. Скачай и запусти <b>CPA_Flood_Chat_Parser_Setup.exe</b> ниже\n"
            f"2. Вставь ключ <code>MBCP-...</code> прямо в установщике (или при первом запуске)\n"
            f"3. Пользуйся автономным парсером без захода в Telegram!\n\n"
            f"💡 <i>Также парсер безлимитно открыт прямо в боте (/parse_chats) и Mini App!</i>",
            parse_mode="HTML",
        )
        _send_setup_installer_doc(chat_id)
    except Exception as e:
        logger.error("License delivery error: %s", e)
        bot.send_message(chat_id, f"⚠️ Ошибка генерации ключа лицензии: {e}")


def _send_cpa_chat_parser_menu(chat_id: int, user_id: int):
    if not database.has_cpa_parser_access(user_id):
        _send_cpa_chat_parser_paywall(chat_id)
        return
    st = database.get_cpa_parser_status(user_id)
    ef = user_states.get(f"cpac_ef_{user_id}", "both")
    ef_lbl = {"both": "🔥 Чаты + Каналы", "chats": "💬 Только чаты", "channels": "📢 Только каналы"}.get(ef, "🔥 Чаты + Каналы")
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.row(
        types.InlineKeyboardButton(f"{'✅ ' if ef=='both' else ''}🔥 Чаты+Каналы", callback_data="cpac_ef:both"),
        types.InlineKeyboardButton(f"{'✅ ' if ef=='chats' else ''}💬 Чаты", callback_data="cpac_ef:chats"),
        types.InlineKeyboardButton(f"{'✅ ' if ef=='channels' else ''}📢 Каналы", callback_data="cpac_ef:channels"),
    )
    kb.add(
        types.InlineKeyboardButton("🌐 Все CPA & MediaBuying", callback_data="cpac_cat:all"),
        types.InlineKeyboardButton("🔥 Флудилки / Общение", callback_data="cpac_cat:flood"),
        types.InlineKeyboardButton("📱 FB / Meta Ads", callback_data="cpac_cat:fb"),
        types.InlineKeyboardButton("💊 Нутра / Товарка", callback_data="cpac_cat:nutra"),
        types.InlineKeyboardButton("🎰 Гемблинг / Беттинг", callback_data="cpac_cat:gambling"),
        types.InlineKeyboardButton("🔍 Google / TT / УБТ", callback_data="cpac_cat:google_tt"),
        types.InlineKeyboardButton("🌍 Global EN MediaBuying", callback_data="cpac_cat:global"),
        types.InlineKeyboardButton("✍️ Свои ключевые слова", callback_data="cpac_custom"),
        types.InlineKeyboardButton("🔑 Мой ключ лицензии", callback_data="cpac_my_key"),
        types.InlineKeyboardButton("💿 Скачать Setup (.exe)", callback_data="cpac_get_setup"),
    )
    bot.send_message(
        chat_id,
        f"💬📢 <b>VIP-Парсер CPA &amp; MediaBuying Чатов и Каналов</b>\n"
        f"🔓 Доступ активен: <b>{st.get('until') or 'АКТИВЕН'}</b> (безлимит)\n"
        f"🎯 Режим поиска: <b>{ef_lbl}</b>\n\n"
        f"🛡 Live-проверка через <code>t.me</code> — находит живые чаты и каналы, жёстко отсеивая людей и ботов!\n"
        f"📊 Выдаёт участников/подписчиков + онлайн + файлы <b>Excel CSV</b> и <b>TXT</b>.\n\n"
        f"👇 Выбери режим и вертикаль (или <code>/parse_chats нутра, fb</code>):",
        reply_markup=kb,
        parse_mode="HTML",
    )


def _run_cpa_chat_parser_for_user(chat_id: int, user_id: int, query: str = "", category: str = "all"):
    if not database.has_cpa_parser_access(user_id):
        _send_cpa_chat_parser_paywall(chat_id)
        return
    ef = user_states.get(f"cpac_ef_{user_id}", "both")
    st_msg = bot.send_message(
        chat_id,
        "🔎 <b>Парсю живые CPA &amp; MediaBuying чаты и каналы...</b>\n"
        "⏳ Ищу кандидатов и проверяю каждого через live <code>t.me</code> (отсекаю людей и ботов). Обычно 10–25 сек.",
        parse_mode="HTML",
    )
    try:
        res = cpa_chat_parser.parse_cpa_flood_chats(
            query=query,
            category=category,
            only_flood=True,
            min_members=30,
            min_online=0,
            max_results=60,
            snowball_depth=1,
            entity_filter=ef,
        )
        safe_delete(chat_id, st_msg.message_id)
        report_html = cpa_chat_parser.format_chats_telegram_html(res, limit=20)
        bot.send_message(chat_id, report_html, parse_mode="HTML", disable_web_page_preview=True)
        if res.get("found_count", 0) > 0:
            for fpath, fname, cap in (
                (res["csv_path"], "MetaBreaker_CPA_Chats_Channels.csv", f"📊 Excel CSV (💬 {res['chats_count']} чат. + 📢 {res['channels_count']} кан.)"),
                (res["txt_path"], "MetaBreaker_CPA_Chats_Channels.txt", f"📋 TXT-список ссылок ({res['found_count']} шт.)"),
            ):
                try:
                    with open(fpath, "rb") as f:
                        bot.send_document(chat_id, (fname, f), caption=cap)
                except Exception:
                    pass
                finally:
                    safe_remove(fpath)
            safe_remove(res.get("json_path", ""))
    except Exception as e:
        safe_edit_text(chat_id, st_msg.message_id, f"❌ Ошибка парсера: {e}")


@bot.message_handler(commands=["parse_chats", "cpachats"])
def cmd_parse_chats(message):
    user_id = message.from_user.id
    if not database.has_cpa_parser_access(user_id):
        _send_cpa_chat_parser_paywall(message.chat.id)
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) > 1 and parts[1].strip():
        _run_cpa_chat_parser_for_user(message.chat.id, user_id, query=parts[1].strip(), category="all")
    else:
        _send_cpa_chat_parser_menu(message.chat.id, user_id)


@bot.message_handler(commands=["grant_parser"])
def cmd_grant_parser(message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 2 or not parts[1].isdigit():
        bot.reply_to(message, "Использование: <code>/grant_parser &lt;user_id&gt; [days|life]</code>", parse_mode="HTML")
        return
    target_uid = int(parts[1])
    days = 0 if (len(parts) >= 3 and parts[2].lower() in ("life", "lifetime", "0", "forever")) else (int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 30)
    exp = database.grant_cpa_parser_access(target_uid, days=days)
    bot.reply_to(message, f"✅ Выдан VIP-доступ к Парсеру CPA-Чатов для <code>{target_uid}</code> до <b>{exp}</b>! Генерирую ключ и отправляю Setup пользователю...", parse_mode="HTML")
    try:
        _deliver_cpa_parser_license_and_setup(target_uid, target_uid, days=days)
    except Exception:
        pass


@bot.message_handler(commands=["gen_key"])
def cmd_gen_key(message):
    """Админ-команда: выпустить Ed25519 лицензионный ключ вручную (/gen_key [30|life|admin] [uid])."""
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    mode = (parts[1].lower() if len(parts) >= 2 else "30")
    uid = int(parts[2]) if (len(parts) >= 3 and parts[2].isdigit()) else message.from_user.id
    if mode in ("admin", "adm", "inf"):
        lic = license_issuer.issue_license(user_id=uid, days=0, tier="ADMIN", save_to_db=True)
    elif mode in ("life", "lifetime", "0", "forever"):
        lic = license_issuer.issue_license(user_id=uid, days=0, tier="LIFE", save_to_db=True)
    else:
        d = int(mode) if mode.isdigit() else 30
        lic = license_issuer.issue_license(user_id=uid, days=d, save_to_db=True)
    bot.reply_to(
        message,
        f"🔑 <b>Выпущен лицензионный ключ Ed25519!</b>\n\n"
        f"🆔 ID: <code>{lic['kid']}</code>\n"
        f"👤 UID: <code>{lic['user_id']}</code>\n"
        f"💎 Тариф: <b>{lic['tier']}</b>\n"
        f"⏳ Срок: <b>{lic['expires_label']}</b>\n\n"
        f"<code>{lic['key']}</code>",
        parse_mode="HTML",
    )


@bot.message_handler(commands=["revoke_license"])
def cmd_revoke_license(message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 2:
        bot.reply_to(message, "Использование: <code>/revoke_license L-XXXXXXXX</code>", parse_mode="HTML")
        return
    kid = parts[1].strip().upper()
    ok = database.revoke_parser_license(kid)
    bot.reply_to(message, f"{'🚫 Лицензия ' + kid + ' отозвана!' if ok else '❌ Лицензия ' + kid + ' не найдена в базе.'}")


@bot.callback_query_handler(func=lambda c: c.data and (c.data.startswith("cpac_cat:") or c.data.startswith("cpac_ef:") or c.data in ("cpac_custom", "cpac_my_key", "cpac_get_setup")))
def handle_cpac_callbacks(call):
    user_id = call.from_user.id
    chat_id = call.message.chat.id
    if not database.has_cpa_parser_access(user_id):
        safe_answer_callback(call.id, "🔒 Это отдельный платный VIP-модуль!", show_alert=True)
        _send_cpa_chat_parser_paywall(chat_id)
        return
    if call.data.startswith("cpac_ef:"):
        ef = call.data.split(":", 1)[1]
        if ef in ("both", "chats", "channels"):
            user_states[f"cpac_ef_{user_id}"] = ef
        safe_answer_callback(call.id, "✅ Режим поиска переключён!")
        safe_delete(chat_id, call.message.message_id)
        _send_cpa_chat_parser_menu(chat_id, user_id)
        return
    if call.data == "cpac_my_key":
        safe_answer_callback(call.id)
        lic = database.get_user_latest_license(user_id)
        if not lic:
            tier = "ADMIN" if is_admin(user_id) else None
            days = 0 if (is_admin(user_id) or database.get_cpa_parser_status(user_id).get("is_lifetime")) else 30
            lic = license_issuer.issue_license(user_id=user_id, days=days, tier=tier, save_to_db=True)
        bot.send_message(
            chat_id,
            f"🔑 <b>Твой активный ключ CPA Flood Chat Parser PRO</b>\n\n"
            f"🆔 ID: <code>{lic['kid']}</code>\n"
            f"💎 Тариф: <b>{lic['tier']}</b>\n"
            f"⏳ Действует: <b>{lic['expires_label']}</b>\n\n"
            f"<code>{lic['key']}</code>",
            parse_mode="HTML",
        )
        return
    if call.data == "cpac_get_setup":
        safe_answer_callback(call.id, "💿 Отправляю Windows Setup...")
        _send_setup_installer_doc(chat_id)
        return
    if call.data == "cpac_custom":
        safe_answer_callback(call.id)
        user_states[user_id] = "v10_cpachats_custom"
        bot.send_message(
            chat_id,
            "✍️ Введи ключевые слова через запятую (например: <code>нутра, первобил, keitaro</code> или <code>гемблинг, ppc</code>):",
            parse_mode="HTML",
        )
        return
    cat = call.data.split(":", 1)[1]
    safe_answer_callback(call.id, "🚀 Запускаю парсер чатов...")
    _run_cpa_chat_parser_for_user(chat_id, user_id, query="", category=cat)


# --- ТАБЛИЦА PRO-ЮЗЕРОВ И АДМИН-КОМАНДЫ PRO НАВСЕГДА ---

def _render_pro_users_table(page: int = 0, per_page: int = 15) -> tuple[str, types.InlineKeyboardMarkup]:
    users = database.get_pro_users()
    total = len(users)
    life_cnt = sum(1 for u in users if u["is_lifetime"])
    temp_cnt = total - life_cnt
    pages = max(1, (total + per_page - 1) // per_page)
    page = max(0, min(page, pages - 1))
    chunk = users[page * per_page : (page + 1) * per_page]

    header = (
        f"💎 <b>ТАБЛИЦА PRO-ПОЛЬЗОВАТЕЛЕЙ</b>\n"
        f"👥 Всего активных PRO: <b>{total}</b>  (♾️ Навсегда: <b>{life_cnt}</b> • ⏳ Срочных: <b>{temp_cnt}</b>)\n"
    )
    if not chunk:
        body = "\n<i>Активных PRO-пользователей пока нет.</i>"
    else:
        rows = [
            f"{'#':>2} | {'Юзер':<14} | {'ID':<11} | {'Срок':<13} | {'Оп.'}",
            "-" * 54,
        ]
        for idx, u in enumerate(chunk, start=page * per_page + 1):
            label = (f"@{u['username']}" if u["username"] else u["first_name"])[:14]
            term = "∞ НАВСЕГДА" if u["is_lifetime"] else u["until_label"][:13]
            rows.append(f"{idx:>2} | {label:<14} | {str(u['user_id']):<11} | {term:<13} | {u['ops_count']}")
        table_txt = html_lib.escape("\n".join(rows))
        body = f"\n<pre>{table_txt}</pre>\n<i>Стр. {page + 1}/{pages} • Нажми ID или используй /grant_pro, /revoke_pro</i>"

    kb = types.InlineKeyboardMarkup(row_width=2)
    nav_btns = []
    if page > 0:
        nav_btns.append(types.InlineKeyboardButton("⬅️ Пред.", callback_data=f"pro_tbl:page:{page - 1}"))
    if page < pages - 1:
        nav_btns.append(types.InlineKeyboardButton("След. ➡️", callback_data=f"pro_tbl:page:{page + 1}"))
    if nav_btns:
        kb.row(*nav_btns)
    kb.add(
        types.InlineKeyboardButton("♾️ Выдать Pro Навсегда", callback_data="pro_tbl:grant_life"),
        types.InlineKeyboardButton("❌ Забрать Pro", callback_data="pro_tbl:revoke"),
        types.InlineKeyboardButton("📥 Скачать Excel (.csv)", callback_data="pro_tbl:csv"),
        types.InlineKeyboardButton("🔄 Обновить", callback_data=f"pro_tbl:page:{page}"),
    )
    return header + body, kb


def _send_pro_users_table(chat_id: int, page: int = 0, edit_msg_id: int | None = None):
    txt, kb = _render_pro_users_table(page=page)
    if edit_msg_id:
        safe_edit_text(chat_id, edit_msg_id, txt, reply_markup=kb, parse_mode="HTML")
    else:
        bot.send_message(chat_id, txt, reply_markup=kb, parse_mode="HTML")


@bot.message_handler(commands=["pro_users", "protable"])
def cmd_pro_users(message):
    if not is_admin(message.from_user.id):
        return
    _send_pro_users_table(message.chat.id, page=0)


@bot.message_handler(commands=["grant_pro"])
def cmd_grant_pro(message):
    """Админ-команда: /grant_pro <id|@username> [days|life]"""
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 2:
        bot.reply_to(
            message,
            "Использование:\n"
            "• <code>/grant_pro 123456789 life</code> — Pro ∞ Навсегда\n"
            "• <code>/grant_pro @username life</code> — по @username\n"
            "• <code>/grant_pro 123456789 30</code> — на 30 дней",
            parse_mode="HTML",
        )
        return
    target_id = database.find_user_id_by_query(parts[1])
    if not target_id:
        bot.reply_to(message, "❌ Пользователь не найден (укажи числовой Telegram ID или существующий @username).")
        return
    days = 0
    if len(parts) >= 3:
        raw_d = parts[2].lower()
        days = 0 if raw_d in ("life", "lifetime", "forever", "0", "inf", "навсегда") else (int(raw_d) if raw_d.isdigit() else 30)
    else:
        days = 0  # По умолчанию /grant_pro <id> без срока -> навсегда (удобно!)
    expiry = grant_pro(target_id, days=days)
    bot.reply_to(message, f"✅ Юзеру <code>{target_id}</code> выдан <b>💎 Pro</b>: <b>{expiry}</b>!", parse_mode="HTML")
    try:
        u_note = "🎉 <b>Поздравляем! Тебе выдан 💎 MetaBreaker PRO ∞ НАВСЕГДА!</b>" if days <= 0 else f"🎉 <b>Твой 💎 Pro активирован до {expiry}!</b>"
        bot.send_message(target_id, u_note, parse_mode="HTML")
    except Exception:
        pass


@bot.message_handler(commands=["revoke_pro"])
def cmd_revoke_pro(message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 2:
        bot.reply_to(message, "Использование: <code>/revoke_pro &lt;id|@username&gt;</code>", parse_mode="HTML")
        return
    target_id = database.find_user_id_by_query(parts[1])
    if not target_id:
        bot.reply_to(message, "❌ Пользователь не найден.")
        return
    ok = database.revoke_pro(target_id)
    bot.reply_to(message, f"🚫 Pro снят у <code>{target_id}</code>." if ok else "❌ Пользователь не найден в БД.", parse_mode="HTML")


@bot.callback_query_handler(func=lambda c: c.data and c.data.startswith("pro_tbl:"))
def handle_pro_table_callbacks(call):
    user_id = call.from_user.id
    if not is_admin(user_id):
        safe_answer_callback(call.id, "⛔ Только для администратора.", show_alert=True)
        return
    parts = call.data.split(":")
    action = parts[1] if len(parts) > 1 else "page"
    if action == "page":
        pg = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        safe_answer_callback(call.id)
        _send_pro_users_table(call.message.chat.id, page=pg, edit_msg_id=call.message.message_id)
    elif action == "grant_life":
        safe_answer_callback(call.id)
        user_states[user_id] = "waiting_for_grant_pro_life"
        bot.send_message(
            call.message.chat.id,
            "♾️ Введи Telegram <code>ID</code> или <code>@username</code> юзера для выдачи <b>💎 Pro ∞ НАВСЕГДА</b>:",
            parse_mode="HTML",
        )
    elif action == "revoke":
        safe_answer_callback(call.id)
        user_states[user_id] = "waiting_for_revoke_pro"
        bot.send_message(
            call.message.chat.id,
            "❌ Введи Telegram <code>ID</code> или <code>@username</code> юзера, у которого забрать Pro:",
            parse_mode="HTML",
        )
    elif action == "csv":
        safe_answer_callback(call.id, "📥 Формирую Excel CSV...")
        csv_p = temp_path(f"MetaBreaker_PRO_Users_{int(time.time())}.csv")
        try:
            _, cnt = database.export_pro_users_csv(csv_p)
            with open(csv_p, "rb") as f:
                bot.send_document(call.message.chat.id, ("MetaBreaker_PRO_Users.csv", f), caption=f"💎 Таблица PRO-пользователей ({cnt} чел.)")
        except Exception as e:
            bot.send_message(call.message.chat.id, f"❌ Ошибка экспорта: {e}")
        finally:
            safe_remove(csv_p)


@bot.callback_query_handler(func=lambda c: c.data and c.data.startswith("ivid:"))
def handle_iphone_live_video_callbacks(call):
    user_id = call.from_user.id
    parts = call.data.split(":")
    action = parts[1] if len(parts) > 1 else "ask"
    mode = parts[2] if len(parts) > 2 else "push_rain"
    safe_answer_callback(call.id)

    if action == "demo":
        if not check_credits(user_id, "video", call.message):
            return
        demos = {
            "push_rain": (
                "Т-Банк | Пополнение +45 000 ₽. Баланс: 184 920 ₽\n"
                "СберБанк | Зачисление +28 500 ₽ • СБП\n"
                "Binance | Deposit Confirmed: +1 250.00 USDT\n"
                "Telegram | Артём: Выплата пришла, льём дальше!"
            ),
            "live_chat": "Артём | Привет! Выплата уже ушла? | Да, отправил 1 250 USDT на TRC20! | Огонь, уже на кошельке!",
            "balance_surge": "sber | 14500 | 45000 | Выплата CPA-партнёрки",
        }
        status = bot.send_message(call.message.chat.id, "🎬 Монтирую демо iPhone Live Видео (iOS 18 MP4 + звук)...")
        out_p = None
        try:
            res = iphone_video_gen.generate_iphone_live_video(mode, demos.get(mode, ""), call.message.message_id)
            out_p = res["path"]
            safe_delete(call.message.chat.id, status.message_id)
            with open(out_p, "rb") as vf:
                bot.send_video(
                    call.message.chat.id,
                    vf,
                    supports_streaming=True,
                    caption=(
                        f"🎬 <b>iPhone Live Видео (Демо) готово!</b>\n"
                        f"⏱ {res['duration']}с • 📦 {res['size_mb']} МБ • 🔑 MD5: <code>{res['md5']}</code>"
                    ),
                    parse_mode="HTML",
                )
            spend_credit(user_id, "video")
        except Exception as e:
            safe_edit_text(call.message.chat.id, status.message_id, f"❌ Ошибка рендера: {e}")
        finally:
            safe_remove(out_p)
        return

    prompts = {
        "push_rain": (
            "💸 <b>Поток живых Пушей на iPhone Lock Screen</b>\n\n"
            "Отправь от 2 до 6 уведомлений (по одному на строку, формат <code>Приложение | Текст</code>):\n"
            "<code>Т-Банк | Пополнение +45 000 ₽\nСберБанк | Зачисление +28 500 ₽\nBinance | +1 250 USDT</code>"
        ),
        "live_chat": (
            "💬 <b>Живая переписка Telegram (с эффектом «печатает...»)</b>\n\n"
            "Формат: <code>Имя | Сообщение 1 | Сообщение 2 | Сообщение 3</code>\n"
            "Пример: <code>Артём | Привет, выплата ушла? | Да, скинул 1 250 USDT! | Огонь, пришло!</code>"
        ),
        "balance_surge": (
            "📈 <b>Живой рост баланса + Dynamic Island</b>\n\n"
            "Формат: <code>стиль (sber/tbank/crypto/stripe/kaspi) | было | пришло | отправитель</code>\n"
            "Пример: <code>sber | 14500 | 45000 | Выплата CPA-партнёрки</code>"
        ),
    }
    user_states[user_id] = f"waiting_ivid_{mode}"
    bot.send_message(call.message.chat.id, prompts.get(mode, prompts["push_rain"]), parse_mode="HTML")


# --- ПРЯМАЯ ОПЛАТА USDT (TRC20 / TON / BEP20) С РУЧНЫМ АПРУВОМ АДМИНА ---

_MANUAL_USDT_PLANS_BOT = {
    "pro_30": (14.99, "MetaBreaker PRO (30 дней)", "pro", 30, 750),
    "pro_life": (59.00, "MetaBreaker PRO (Навсегда)", "pro", 0, 2950),
    "pack_30": (2.99, "Пакет +30 кредитов", "credits", 30, 150),
    "pack_100": (6.99, "Пакет +100 кредитов", "credits", 100, 350),
    "cpa_parser_30": (6.99, "Парсер CPA-Чатов (30 дней + EXE)", "cpa_parser", 30, 350),
    "cpa_parser_life": (19.99, "Парсер CPA-Чатов (Навсегда + EXE)", "cpa_parser", 0, 990),
}


@bot.message_handler(commands=["setwallet", "wallets"])
def cmd_set_wallet(message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 3:
        w_trc = database.get_setting("usdt_trc20", os.getenv("USDT_WALLET_TRC20", "")) or "не задан"
        w_ton = database.get_setting("usdt_ton", os.getenv("USDT_WALLET_TON", "")) or "не задан"
        w_bep = database.get_setting("usdt_bep20", os.getenv("USDT_WALLET_BEP20", "")) or "не задан"
        bot.reply_to(
            message,
            f"💳 <b>Кошельки для прямой оплаты USDT:</b>\n\n"
            f"• TRC20: <code>{html_lib.escape(w_trc)}</code>\n"
            f"• TON: <code>{html_lib.escape(w_ton)}</code>\n"
            f"• BEP20: <code>{html_lib.escape(w_bep)}</code>\n\n"
            f"Чтобы задать или изменить:\n"
            f"<code>/setwallet trc20 T...</code>\n"
            f"<code>/setwallet ton UQ...</code>\n"
            f"<code>/setwallet bep20 0x...</code>",
            parse_mode="HTML",
        )
        return
    net = parts[1].strip().lower()
    addr = parts[2].strip()
    if net not in ("trc20", "ton", "bep20"):
        bot.reply_to(message, "❌ Сеть должна быть: <code>trc20</code>, <code>ton</code> или <code>bep20</code>", parse_mode="HTML")
        return
    database.set_setting(f"usdt_{net}", addr)
    bot.reply_to(message, f"✅ Кошелёк <b>USDT ({net.upper()})</b> сохранён:\n<code>{html_lib.escape(addr)}</code>", parse_mode="HTML")


@bot.callback_query_handler(func=lambda c: c.data == "manual_usdt_menu" or (c.data and c.data.startswith(("musdt_plan:", "musdt_net:", "musdt_tx:"))))
def handle_manual_usdt_flow(call):
    safe_answer_callback(call.id)
    uid = call.from_user.id
    data = call.data or ""
    if data == "manual_usdt_menu":
        mk = types.InlineKeyboardMarkup(row_width=1)
        for k, (usd, title, _, _, _) in _MANUAL_USDT_PLANS_BOT.items():
            mk.add(types.InlineKeyboardButton(f"{title} — ${usd:.2f} USDT", callback_data=f"musdt_plan:{k}"))
        bot.send_message(
            call.message.chat.id,
            "💳 <b>Прямая оплата USDT (без CryptoBot и Stars)</b>\n\n"
            "Переводишь USDT напрямую на кошелёк (TRC20 / TON / BEP20), скидываешь TXID — админ проверяет за 2–10 мин и включает доступ.\n\n"
            "Выбери нужный тариф:",
            parse_mode="HTML",
            reply_markup=mk,
        )
        return

    if data.startswith("musdt_plan:"):
        pk = data.split(":", 1)[1]
        if pk not in _MANUAL_USDT_PLANS_BOT:
            return
        usd, title, _, _, _ = _MANUAL_USDT_PLANS_BOT[pk]
        mk = types.InlineKeyboardMarkup(row_width=3)
        mk.add(
            types.InlineKeyboardButton("TRC20", callback_data=f"musdt_net:{pk}:TRC20"),
            types.InlineKeyboardButton("TON", callback_data=f"musdt_net:{pk}:TON"),
            types.InlineKeyboardButton("BEP20", callback_data=f"musdt_net:{pk}:BEP20"),
        )
        bot.send_message(
            call.message.chat.id,
            f"📦 Тариф: <b>{html_lib.escape(title)}</b> (${usd:.2f})\n\nВыбери удобную сеть для перевода USDT:",
            parse_mode="HTML",
            reply_markup=mk,
        )
        return

    if data.startswith("musdt_net:"):
        _, pk, net = data.split(":", 2)
        if pk not in _MANUAL_USDT_PLANS_BOT:
            return
        usd, title, _, _, _ = _MANUAL_USDT_PLANS_BOT[pk]
        tail = (uid % 89) + 11
        exact = f"{usd:.2f}{tail:02d}"
        wallet = database.get_setting(f"usdt_{net.lower()}", os.getenv(f"USDT_WALLET_{net}", ""))
        mk = types.InlineKeyboardMarkup(row_width=1)
        mk.add(types.InlineKeyboardButton("✅ Я оплатил — отправить TXID", callback_data=f"musdt_tx:{pk}:{net}:{exact}"))
        if wallet:
            w_block = f"📬 Кошелёк <b>USDT ({net})</b>:\n<code>{html_lib.escape(wallet)}</code>\n\n"
        else:
            w_block = "📬 Кошелёк уточни у админа или нажми «Я оплатил» после перевода по согласованным реквизитам.\n\n"
        bot.send_message(
            call.message.chat.id,
            f"💳 <b>Оплата {html_lib.escape(title)}</b>\n\n"
            f"🌐 Сеть: <b>USDT ({net})</b>\n"
            f"💵 Точная сумма: <code>{exact} USDT</code>\n"
            f"{w_block}"
            f"<i>Уникальные цифры в конце суммы помогают мгновенно найти твой перевод. После отправки нажми кнопку ниже и пришли TXID (хеш).</i>",
            parse_mode="HTML",
            reply_markup=mk,
        )
        return

    if data.startswith("musdt_tx:"):
        _, pk, net, exact = data.split(":", 3)
        user_states[uid] = f"waiting_musdt_tx:{pk}:{net}:{exact}"
        bot.send_message(
            call.message.chat.id,
            "🔑 Отправь <b>TXID (хеш транзакции)</b> ответным сообщением (или скрин/комментарий с временем перевода):",
            parse_mode="HTML",
        )


@bot.callback_query_handler(func=lambda c: c.data and c.data.startswith(("mpay_ok:", "mpay_no:")))
def handle_manual_payment_admin_review(call):
    if not is_admin(call.from_user.id):
        safe_answer_callback(call.id, "⛔ Только для администратора.", show_alert=True)
        return
    action, raw_pid = call.data.split(":", 1)
    pid = int(raw_pid)
    rec = database.get_manual_payment(pid)
    if not rec:
        safe_answer_callback(call.id, "Заявка не найдена", show_alert=True)
        return
    if rec["status"] != "pending":
        safe_answer_callback(call.id, f"Уже обработано ({rec['status']})", show_alert=True)
        return

    uid = int(rec["user_id"])
    pk = rec["plan_key"]
    _, title, kind, val, rev_base = _MANUAL_USDT_PLANS_BOT.get(pk, (rec["amount_usdt"], rec["plan_title"], "pro", 30, 750))

    if action == "mpay_ok":
        database.review_manual_payment(pid, "approved")
        if kind == "pro":
            if val == 0:
                database.grant_pro_forever(uid)
                u_msg = "💎 <b>MetaBreaker PRO (НАВСЕГДА) активирован!</b>"
            else:
                exp = database.grant_pro(uid, days=val)
                u_msg = f"💎 <b>MetaBreaker PRO активирован до {exp}!</b>"
        elif kind == "credits":
            database.add_extra_credits(uid, val)
            u_msg = f"⚡ <b>Начислено +{val} кредитов</b> во все разделы!"
        elif kind == "cpa_parser":
            exp = database.grant_cpa_parser_access(uid, days=val)
            u_msg = f"💬 <b>VIP Парсер CPA-Чатов активирован ({exp})!</b>"
        else:
            exp = database.grant_pro(uid, days=30)
            u_msg = f"💎 <b>MetaBreaker PRO активирован до {exp}!</b>"

        try:
            ref_id, bonus_stars = database.credit_partner_revshare(uid, rev_base, pct=25)
            if ref_id and bonus_stars > 0:
                bot.send_message(
                    ref_id,
                    f"🤝 <b>Партнёрка — начислена ревшара 25% (USDT)!</b>\nНачислено: <b>+{bonus_stars} Stars</b>.",
                    parse_mode="HTML",
                )
        except Exception:
            pass

        try:
            bot.send_message(
                uid,
                f"✅ <b>Оплата по заявке #{pid} подтверждена!</b>\n\n{u_msg}\n\nСпасибо за покупку — переоткрой Mini App, статус уже обновился!",
                parse_mode="HTML",
            )
        except Exception:
            pass
        safe_answer_callback(call.id, f"✅ Заявка #{pid} одобрена и выдана!")
        try:
            bot.edit_message_text(
                call.message.text + f"\n\n✅ <b>ОДОБРЕНО И ВЫДАНО</b> ({datetime.now().strftime('%H:%M')})",
                call.message.chat.id,
                call.message.message_id,
                parse_mode="HTML",
            )
        except Exception:
            pass
    else:
        database.review_manual_payment(pid, "rejected")
        try:
            bot.send_message(
                uid,
                f"❌ <b>Заявка #{pid} отклонена</b> (перевод не найден).\nЕсли это ошибка — напиши в поддержку и приложи скрин транзакции.",
                parse_mode="HTML",
            )
        except Exception:
            pass
        safe_answer_callback(call.id, f"❌ Заявка #{pid} отклонена")
        try:
            bot.edit_message_text(
                call.message.text + f"\n\n❌ <b>ОТКЛОНЕНО</b> ({datetime.now().strftime('%H:%M')})",
                call.message.chat.id,
                call.message.message_id,
                parse_mode="HTML",
            )
        except Exception:
            pass


# --- АВТО-ПЕРЕСЫЛКА ПОСТОВ ИЗ КАНАЛА В БОТ ---

@bot.channel_post_handler(content_types=["text", "photo", "video", "document"])
def handle_channel_post(message):
    if message.chat.username != CHANNEL_ID.replace("@", "") and str(message.chat.id) != str(CHANNEL_ID):
        return
    # Не дублируем посты, которые release_manager сам опубликовал и разослал!
    if message.message_id in release_manager.SELF_PUBLISHED_CHANNEL_MSG_IDS:
        release_manager.SELF_PUBLISHED_CHANNEL_MSG_IDS.discard(message.message_id)
        return
    cursor.execute("SELECT user_id FROM users")
    users = cursor.fetchall()
    success, failed = 0, 0
    for (uid,) in users:
        try:
            bot.copy_message(chat_id=uid, from_chat_id=message.chat.id, message_id=message.message_id)
            success += 1
            time.sleep(0.05)
        except Exception:
            failed += 1
    try:
        bot.send_message(
            ADMIN_ID,
            f"📢 <b>Пост из канала разослан!</b>\n✅ Доставлено: {success}\n❌ Ошибок: {failed}",
            parse_mode="HTML",
        )
    except Exception:
        pass
