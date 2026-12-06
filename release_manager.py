import html as html_lib
import json
import time
from pathlib import Path

from telebot import types

from config import ADMIN_ID, BASE_DIR, CHANNEL_ID, ask_pollinations, bot, logger
import database

RELEASES_FILE = BASE_DIR / "releases.json"
# Сообщения, которые сам release_manager опубликовал в канал (чтобы handle_channel_post не дублировал рассылку!)
SELF_PUBLISHED_CHANNEL_MSG_IDS: set[int] = set()


def get_latest_release() -> dict:
    if not RELEASES_FILE.exists():
        return {
            "version": "7.0",
            "codename": "APEX MEDIA BUYER OS",
            "title": "🚀 Обновление MetaBreaker AI v7.0",
            "highlights": ["Новые инструменты для медиабаеров уже доступны!"],
            "cta": "👇 Жми «⚡ Студия» и тестируй прямо сейчас!",
        }
    try:
        return json.loads(RELEASES_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        logger.error("Failed reading releases.json: %s", e)
        return {"version": "7.0", "title": "🚀 Обновление MetaBreaker AI", "highlights": [], "cta": ""}


def save_release_draft(version: str, title: str, highlights: list[str], codename: str = "UPDATE", cta: str = "") -> dict:
    data = {
        "version": version.strip(),
        "codename": codename.strip(),
        "title": title.strip(),
        "highlights": [h.strip() for h in highlights if h.strip()],
        "cta": cta.strip() or "👇 Жми «⚡ Студия» и тестируй прямо сейчас!",
    }
    RELEASES_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return data


def is_auto_publish_enabled() -> bool:
    val = database.get_setting("auto_publish_updates", "1")
    return val.strip().lower() in ("1", "true", "yes", "on")


def set_auto_publish_enabled(enabled: bool) -> None:
    database.set_setting("auto_publish_updates", "1" if enabled else "0")


def format_release_html(rel: dict) -> str:
    title = html_lib.escape(str(rel.get("title") or f"🚀 Обновление v{rel.get('version', '')}"))
    items = rel.get("highlights") or []
    bullets = "\n".join(f"• {html_lib.escape(str(x))}" for x in items)
    cta = html_lib.escape(str(rel.get("cta") or "👇 Залетай тестировать прямо сейчас!"))
    bot_un = "MetaBreakerAI"
    return (
        f"<b>{title}</b>\n\n"
        f"{bullets}\n\n"
        f"{cta}\n"
        f"👉 @{bot_un}"
    )


def generate_release_post_ai(version: str, raw_notes: str) -> str:
    prompt = (
        f"Напиши энергичный, продающий пост-анонс обновления Telegram-бота и Mini App @MetaBreakerAI (версия v{version}) "
        f"для канала медиабаеров и арбитражников.\n"
        f"Что нового (тезисы):\n{raw_notes}\n\n"
        f"Требования: чистый текст с эмодзи, чёткие буллиты, без markdown-звёздочек (**), максимум 1400 символов, "
        f"в конце призыв открыть Mini App через @MetaBreakerAI."
    )
    ans = ask_pollinations(prompt, max_tokens=700, temperature=0.7)
    if ans.startswith("ERROR"):
        return f"🚀 <b>Обновление MetaBreaker AI v{html_lib.escape(version)}!</b>\n\n{html_lib.escape(raw_notes)}\n\n👉 @MetaBreakerAI"
    clean = ans.replace("**", "").strip()
    return html_lib.escape(clean)


def _get_live_url() -> str:
    env_p = BASE_DIR / ".env"
    if env_p.exists():
        for ln in env_p.read_text(encoding="utf-8").splitlines():
            if ln.startswith("WEBAPP_URL="):
                u = ln.split("=", 1)[1].strip().rstrip("/")
                if u.startswith("https://"):
                    return u
    return ""


def publish_release(
    version: str | None = None,
    custom_html: str | None = None,
    send_channel: bool = True,
    send_users: bool = True,
    force: bool = False,
) -> dict:
    """
    Публикует релиз в канал (CHANNEL_ID) и/или рассылает всем юзерам бота.
    Защищён от повторной публикации одной и той же версии через SQLite published_releases!
    """
    database.init_db()
    rel = get_latest_release()
    ver = (version or rel.get("version") or "7.0").strip()

    if not force and database.is_release_published(ver):
        return {"ok": False, "already_published": True, "version": ver, "message": f"Версия v{ver} уже была опубликована ранее."}

    post_html = (custom_html or "").strip() or format_release_html(rel)
    title = str(rel.get("title") or f"v{ver}")
    live_url = _get_live_url()

    # Кнопка под постом в канале (ссылка на бота) и в ЛС (прямой запуск Mini App)
    chan_kb = types.InlineKeyboardMarkup()
    chan_kb.add(types.InlineKeyboardButton("⚡ Запустить MetaBreaker AI v" + ver, url="https://t.me/MetaBreakerAI"))

    user_kb = types.InlineKeyboardMarkup()
    if live_url:
        user_kb.add(types.InlineKeyboardButton(f"⚡ Открыть Mini App v{ver}", web_app=types.WebAppInfo(url=live_url)))
    else:
        user_kb.add(types.InlineKeyboardButton("⚡ Открыть @MetaBreakerAI", url="https://t.me/MetaBreakerAI"))

    channel_msg_id = 0
    channel_err = ""
    if send_channel and CHANNEL_ID:
        try:
            sent_m = bot.send_message(CHANNEL_ID, post_html, reply_markup=chan_kb, parse_mode="HTML", disable_web_page_preview=True)
            channel_msg_id = int(sent_m.message_id)
            SELF_PUBLISHED_CHANNEL_MSG_IDS.add(channel_msg_id)
            logger.info("📢 Авто-публикация v%s в канал %s успешна (msg_id=%d)", ver, CHANNEL_ID, channel_msg_id)
        except Exception as e:
            channel_err = str(e)
            logger.error("Ошибка публикации v%s в канал %s: %s", ver, CHANNEL_ID, e)

    users_sent = 0
    users_failed = 0
    if send_users:
        database.cursor.execute("SELECT user_id FROM users")
        uids = [r[0] for r in database.cursor.fetchall()]
        for uid in uids:
            try:
                bot.send_message(uid, post_html, reply_markup=user_kb, parse_mode="HTML", disable_web_page_preview=True)
                users_sent += 1
                time.sleep(0.05)
            except Exception:
                users_failed += 1

    database.mark_release_published(ver, title, channel_msg_id=channel_msg_id, users_sent=users_sent)

    # Уведомляем админа с отчётом о доставке
    try:
        bot.send_message(
            ADMIN_ID,
            f"📢 <b>Авто-публикация релиза v{html_lib.escape(ver)} завершена!</b>\n"
            f"• Канал ({CHANNEL_ID}): {'✅ msg #' + str(channel_msg_id) if channel_msg_id else ('❌ ' + html_lib.escape(channel_err) if channel_err else 'пропущено')}\n"
            f"• Рассылка юзерам: <b>{users_sent}</b> доставлено / {users_failed} ошибок",
            parse_mode="HTML",
        )
    except Exception:
        pass

    return {
        "ok": True,
        "version": ver,
        "channel_msg_id": channel_msg_id,
        "channel_error": channel_err,
        "users_sent": users_sent,
        "users_failed": users_failed,
    }


def auto_publish_if_new(delay_sec: float = 8.0) -> dict | None:
    """Вызывается при старте бота: если вышла новая версия в releases.json и авто-публикация включена — публикует 1 раз."""
    if delay_sec > 0:
        time.sleep(delay_sec)
    database.init_db()
    if not is_auto_publish_enabled():
        logger.info("Авто-публикация обновлений выключена в настройках.")
        return None
    rel = get_latest_release()
    ver = str(rel.get("version") or "").strip()
    if not ver or database.is_release_published(ver):
        return None
    logger.info("🚀 Обнаружена новая неопубликованная версия v%s — запускаю авто-публикацию!", ver)
    return publish_release(version=ver, send_channel=True, send_users=True, force=False)
