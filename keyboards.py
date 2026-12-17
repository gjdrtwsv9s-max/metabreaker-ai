from telebot import types
from database import is_user_admin
from config import AI_PERSONAS


def check_is_admin(user_id: int) -> bool:
    return is_user_admin(user_id)


def get_lang_kb():
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("🇷🇺 Русский", callback_data="lang_ru"),
        types.InlineKeyboardButton("🇺🇸 English", callback_data="lang_en"),
    )
    return markup


def get_dub_lang_kb():
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("🇷🇺 Русский", callback_data="dub_lang_ru"),
        types.InlineKeyboardButton("🇺🇸 English", callback_data="dub_lang_en"),
        types.InlineKeyboardButton("🇪🇸 Español", callback_data="dub_lang_es"),
        types.InlineKeyboardButton("🇩🇪 Deutsch", callback_data="dub_lang_de"),
        types.InlineKeyboardButton("🇫🇷 Français", callback_data="dub_lang_fr"),
        types.InlineKeyboardButton("🇹🇷 Türkçe", callback_data="dub_lang_tr"),
    )
    return markup


def get_sub_style_kb():
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("⚡ TikTok Bold (жёлтый КАПС + обводка)", callback_data="sub_style_tiktok"),
        types.InlineKeyboardButton("🎬 Кино (белый на тёмной плашке)", callback_data="sub_style_cinema"),
        types.InlineKeyboardButton("✨ Неон (голубое свечение)", callback_data="sub_style_neon"),
    )
    return markup


def get_uniq_level_kb():
    markup = types.InlineKeyboardMarkup(row_width=3)
    markup.add(
        types.InlineKeyboardButton("🟢 Лёгкая", callback_data="uniq_lvl_light"),
        types.InlineKeyboardButton("🟡 Средняя", callback_data="uniq_lvl_medium"),
        types.InlineKeyboardButton("🔴 Жёсткая", callback_data="uniq_lvl_hard"),
    )
    return markup


def get_ai_persona_kb(active_key: str = "arbitrage"):
    markup = types.InlineKeyboardMarkup(row_width=2)
    buttons = []
    for key, (label, _) in AI_PERSONAS.items():
        prefix = "✅ " if key == active_key else ""
        buttons.append(types.InlineKeyboardButton(f"{prefix}{label}", callback_data=f"ai_persona_{key}"))
    markup.add(*buttons)
    markup.add(types.InlineKeyboardButton("🧹 Очистить память чата", callback_data="ai_clear_hist"))
    return markup


def get_img_ratio_kb():
    markup = types.InlineKeyboardMarkup(row_width=3)
    markup.add(
        types.InlineKeyboardButton("⬜ 1:1 Пост", callback_data="img_ratio_1:1"),
        types.InlineKeyboardButton("📱 9:16 Reels", callback_data="img_ratio_9:16"),
        types.InlineKeyboardButton("🖥️ 16:9 YouTube", callback_data="img_ratio_16:9"),
    )
    return markup


def get_tts_voice_kb():
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("👨 Мужской голос", callback_data="tts_voice_male"),
        types.InlineKeyboardButton("👩 Женский голос", callback_data="tts_voice_female"),
    )
    return markup


def get_qr_style_kb():
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("💜 Неон", callback_data="qr_style_neon"),
        types.InlineKeyboardButton("🔥 Огонь", callback_data="qr_style_fire"),
        types.InlineKeyboardButton("🌊 Океан", callback_data="qr_style_ocean"),
        types.InlineKeyboardButton("🖤 Графит", callback_data="qr_style_dark"),
    )
    return markup


def get_multi_uniq_kb():
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("📸 Фото ×3", callback_data="muniq_3_0"),
        types.InlineKeyboardButton("📸 Фото ×5", callback_data="muniq_5_0"),
        types.InlineKeyboardButton("📸 Фото ×10", callback_data="muniq_10_0"),
        types.InlineKeyboardButton("🪞 Фото ×5 + Зеркало", callback_data="muniq_5_1"),
        types.InlineKeyboardButton("🎬 Видео ×3 (ZIP)", callback_data="muniq_vid_3"),
        types.InlineKeyboardButton("🎬 Видео ×5 (ZIP)", callback_data="muniq_vid_5"),
    )
    return markup


def get_whitepage_lang_kb():
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("🇺🇸 English", callback_data="wp_lang_EN"),
        types.InlineKeyboardButton("🇷🇺 Русский", callback_data="wp_lang_RU"),
        types.InlineKeyboardButton("🇪🇸 Español", callback_data="wp_lang_ES"),
        types.InlineKeyboardButton("🇩🇪 Deutsch", callback_data="wp_lang_DE"),
    )
    return markup


def get_shop_kb(lang: str = "ru"):
    markup = types.InlineKeyboardMarkup(row_width=1)
    if lang == "en":
        markup.add(
            types.InlineKeyboardButton("⚡ PRO Test-Drive (3 days) — 29 Stars", callback_data="stars_pro_3"),
            types.InlineKeyboardButton("⭐ +25 Credits Pack — 75 Stars", callback_data="stars_pack_25"),
            types.InlineKeyboardButton("⭐ +100 Credits Pack — 250 Stars", callback_data="stars_pack_100"),
            types.InlineKeyboardButton("⭐ Pro Unlimited (30d) — 750 Stars", callback_data="stars_pro_30"),
            types.InlineKeyboardButton("💵 Direct USDT (TRC20 / TON / BEP20)", callback_data="manual_usdt_menu"),
            types.InlineKeyboardButton("💵 Pro Unlimited (30d) — 14.99 USDT (CryptoBot)", callback_data="buy_pro"),
            types.InlineKeyboardButton("💎 Pro Unlimited (30d) — TON (CryptoBot)", callback_data="buy_pro_ton"),
        )
    else:
        markup.add(
            types.InlineKeyboardButton("⚡ Тест-драйв PRO (3 дня) — 29 Stars", callback_data="stars_pro_3"),
            types.InlineKeyboardButton("⭐ Пакет +25 кредитов — 75 Stars", callback_data="stars_pack_25"),
            types.InlineKeyboardButton("⭐ Пакет +100 кредитов — 250 Stars", callback_data="stars_pack_100"),
            types.InlineKeyboardButton("⭐ Подписка Pro (30 дней) — 750 Stars", callback_data="stars_pro_30"),
            types.InlineKeyboardButton("💳 Оплатить USDT напрямую (TRC20 / TON / BEP20)", callback_data="manual_usdt_menu"),
            types.InlineKeyboardButton("💵 Подписка Pro (30 дней) — 14.99 USDT (CryptoBot)", callback_data="buy_pro"),
            types.InlineKeyboardButton("💎 Подписка Pro (30 дней) — TON (CryptoBot)", callback_data="buy_pro_ton"),
        )
    return markup


def get_main_kb(user_id: int, lang: str = "ru", webapp_url: str = ""):
    """Компактное и понятное главное меню (4 ряда — без перегруза!)."""
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    if lang == "en":
        if webapp_url and webapp_url.startswith("https://"):
            markup.row(types.KeyboardButton("⚡ Open Studio", web_app=types.WebAppInfo(url=webapp_url)))
        else:
            markup.row(types.KeyboardButton("⚡ Open Studio"))
        markup.row(types.KeyboardButton("📱 Mockups & Video"), types.KeyboardButton("🎨 Photo & AI"))
        markup.row(types.KeyboardButton("🛠 Tools"), types.KeyboardButton("👤 Profile"))
        if is_user_admin(user_id):
            markup.row(types.KeyboardButton("💳 Subscription"), types.KeyboardButton("👑 Admin Panel"))
        else:
            markup.row(types.KeyboardButton("💳 Subscription"), types.KeyboardButton("🆘 Support"))
    else:
        if webapp_url and webapp_url.startswith("https://"):
            markup.row(types.KeyboardButton("⚡ Открыть Студию", web_app=types.WebAppInfo(url=webapp_url)))
        else:
            markup.row(types.KeyboardButton("⚡ Открыть Студию"))
        markup.row(types.KeyboardButton("📱 Макеты и Видео"), types.KeyboardButton("🎨 Фото и ИИ"))
        markup.row(types.KeyboardButton("🛠 Инструменты"), types.KeyboardButton("👤 Профиль"))
        if is_user_admin(user_id):
            markup.row(types.KeyboardButton("💎 Подписка"), types.KeyboardButton("👑 Админ-панель"))
        else:
            markup.row(types.KeyboardButton("💎 Подписка"), types.KeyboardButton("🆘 Поддержка"))
    return markup


def get_mockups_kb():
    """Компактное меню iPhone-макетов и видео (4 ряда)."""
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.row(types.KeyboardButton("🎬 iPhone Live Видео"), types.KeyboardButton("📱 Пуш"))
    markup.row(types.KeyboardButton("💬 Переписка"), types.KeyboardButton("💳 Платежи (Stripe/PayPal)"))
    markup.row(types.KeyboardButton("💳 Крипто-Чек"), types.KeyboardButton("📝 Генератор отзывов"))
    markup.row(types.KeyboardButton("📥 Видео"), types.KeyboardButton("⬅️ Назад"))
    return markup


def get_mediabuyer_kb():
    """Компактное PRO-меню для медиабаеров (5 рядов вместо 21!)."""
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.row(types.KeyboardButton("💬 Парсер CPA-Чатов"), types.KeyboardButton("🟣 Keitaro PRO"))
    markup.row(types.KeyboardButton("🌐 WhitePage 2.0"), types.KeyboardButton("🌐 Преленд 2.0 (ZIP)"))
    markup.row(types.KeyboardButton("🏭 Матрица Тестов 3×3"), types.KeyboardButton("🌍 Мульти-ГЕО ×5"))
    markup.row(types.KeyboardButton("🛡️ Policy Shield"), types.KeyboardButton("🩺 ИИ-Доктор Кампаний"))
    markup.row(types.KeyboardButton("🤝 Партнёрка 2.0"), types.KeyboardButton("⬅️ Назад"))
    return markup


def get_creative_kb():
    """Компактное меню Фото и ИИ (4 ряда)."""
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.row(types.KeyboardButton("💬 Чат с ИИ"), types.KeyboardButton("🎨 Генерация фото"))
    markup.row(types.KeyboardButton("🚀 Обычная уник."), types.KeyboardButton("✨ Улучшить фото (HD)"))
    markup.row(types.KeyboardButton("🎙️ Озвучка"), types.KeyboardButton("🎧 Транскрибация (Речь → Текст)"))
    markup.row(types.KeyboardButton("🌐 HTML Преленд"), types.KeyboardButton("⬅️ Назад"))
    return markup


def get_ai_kb():
    """Компактное меню ИИ (4 ряда — только сильные инструменты без дублей)."""
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.row(types.KeyboardButton("💬 Чат с ИИ"), types.KeyboardButton("🎨 Генерация фото"))
    markup.row(types.KeyboardButton("🧠 5 Углов Оффера"), types.KeyboardButton("🎬 UGC-ТЗ для актёров"))
    markup.row(types.KeyboardButton("🎙️ Озвучка ×5 ГЕО"), types.KeyboardButton("🎧 Транскрибация (Речь → Текст)"))
    markup.row(types.KeyboardButton("🛡️ Policy Shield"), types.KeyboardButton("⬅️ Назад"))
    return markup


def get_video_kb():
    """Компактное меню Видео (4 ряда — без обрезки и GIF)."""
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.row(types.KeyboardButton("🎬 iPhone Live Видео"), types.KeyboardButton("🚀 AI Reels 9:16"))
    markup.row(types.KeyboardButton("🔤 Авто-Субтитры"), types.KeyboardButton("🗣️ Дубляж видео"))
    markup.row(types.KeyboardButton("📥 Скачать видео"), types.KeyboardButton("✂️ Авто-JumpCut"))
    markup.row(types.KeyboardButton("🎙️ Озвучка"), types.KeyboardButton("⬅️ Назад"))
    return markup


def get_tools_kb():
    """Компактное меню Инструментов (4 ряда — без QR и старого White Page 1.0)."""
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.row(types.KeyboardButton("💬 Парсер CPA-Чатов"), types.KeyboardButton("🛡️ Чекер домена"))
    markup.row(types.KeyboardButton("🌐 WhitePage 2.0"), types.KeyboardButton("🌐 Преленд 2.0 (ZIP)"))
    markup.row(types.KeyboardButton("🔗 Сократить ссылку"), types.KeyboardButton("⚙️ PRO-комбайны"))
    markup.row(types.KeyboardButton("👥 Рефералка"), types.KeyboardButton("⬅️ Назад"))
    return markup


def get_admin_kb():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.row(types.KeyboardButton("📊 Статистика"), types.KeyboardButton("📋 Таблица Pro"))
    markup.row(types.KeyboardButton("💎 Выдать Pro"), types.KeyboardButton("♾️ Pro Навсегда"))
    markup.row(types.KeyboardButton("📥 Экспорт БД (.csv)"), types.KeyboardButton("👑 Сделать админом"))
    markup.row(types.KeyboardButton("🎟️ Промокоды"), types.KeyboardButton("🎁 Бонусы"))
    markup.row(types.KeyboardButton("📢 Пост в канал"), types.KeyboardButton("📢 Рассылка"))
    markup.row(types.KeyboardButton("🚀 Авто-обновы"), types.KeyboardButton("🎫 Тикеты"))
    markup.row(types.KeyboardButton("👥 Рефералы"), types.KeyboardButton("⬅️ Назад"))
    return markup
