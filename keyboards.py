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
            types.InlineKeyboardButton("⚡ PRO Test-Drive (3 days) — 29 Stars 🔥", callback_data="stars_pro_3"),
            types.InlineKeyboardButton("⭐ +25 Credits Pack — 75 Stars", callback_data="stars_pack_25"),
            types.InlineKeyboardButton("⭐ +100 Credits Pack — 250 Stars", callback_data="stars_pack_100"),
            types.InlineKeyboardButton("⭐ Pro Unlimited (30d) — 750 Stars", callback_data="stars_pro_30"),
            types.InlineKeyboardButton("💎 Pro Unlimited (30d) — 14.99 USDT (CryptoBot)", callback_data="buy_pro"),
        )
    else:
        markup.add(
            types.InlineKeyboardButton("⚡ Тест-драйв PRO (3 дня) — 29 Stars 🔥", callback_data="stars_pro_3"),
            types.InlineKeyboardButton("⭐ Пакет +25 кредитов — 75 Stars", callback_data="stars_pack_25"),
            types.InlineKeyboardButton("⭐ Пакет +100 кредитов — 250 Stars", callback_data="stars_pack_100"),
            types.InlineKeyboardButton("⭐ Подписка Pro (30 дней) — 750 Stars", callback_data="stars_pro_30"),
            types.InlineKeyboardButton("💎 Подписка Pro (30 дней) — 14.99 USDT (CryptoBot)", callback_data="buy_pro"),
        )
    return markup


def get_main_kb(user_id: int, lang: str = "ru", webapp_url: str = ""):
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    if lang == "en":
        if webapp_url and webapp_url.startswith("https://"):
            markup.row(
                types.KeyboardButton("🔥 Media Buyer PRO"),
                types.KeyboardButton("⚡ Mini App Studio", web_app=types.WebAppInfo(url=webapp_url)),
            )
        else:
            markup.row(types.KeyboardButton("🔥 Media Buyer PRO"), types.KeyboardButton("⚡ Mini App Studio"))
        markup.row(types.KeyboardButton("🎨 Creatives"), types.KeyboardButton("🤖 AI"))
        markup.row(types.KeyboardButton("📥 Video"), types.KeyboardButton("🛠 Tools"))
        markup.row(types.KeyboardButton("🎡 Wheel & Quests"), types.KeyboardButton("💳 Subscription"))
        markup.row(types.KeyboardButton("👤 Profile"), types.KeyboardButton("👥 Referral"), types.KeyboardButton("🆘 Support"))
        if is_user_admin(user_id):
            markup.row(types.KeyboardButton("👑 Admin Panel"))
    else:
        if webapp_url and webapp_url.startswith("https://"):
            markup.row(
                types.KeyboardButton("🔥 Медиабаер PRO"),
                types.KeyboardButton("⚡ Студия Mini App", web_app=types.WebAppInfo(url=webapp_url)),
            )
        else:
            markup.row(types.KeyboardButton("🔥 Медиабаер PRO"), types.KeyboardButton("⚡ Студия Mini App"))
        markup.row(types.KeyboardButton("🎨 Креативы"), types.KeyboardButton("🤖 ИИ"))
        markup.row(types.KeyboardButton("📥 Видео"), types.KeyboardButton("🛠 Инструменты"))
        markup.row(types.KeyboardButton("🎡 Колесо и Квесты"), types.KeyboardButton("💳 Подписка"))
        markup.row(types.KeyboardButton("👤 Профиль"), types.KeyboardButton("👥 Рефералка"), types.KeyboardButton("🆘 Поддержка"))
        if is_user_admin(user_id):
            markup.row(types.KeyboardButton("👑 Админ-панель"))
    return markup


def get_mediabuyer_kb():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.row(types.KeyboardButton("💬 Парсер CPA-Чатов"), types.KeyboardButton("🎭 Натив UGC Крео"))
    markup.row(types.KeyboardButton("🎙️ Озвучка ×5 ГЕО"), types.KeyboardButton("🌐 WhitePage 2.0"))
    markup.row(types.KeyboardButton("🕵️‍♂️ Spy-Навигатор"), types.KeyboardButton("⚡ Fan Page Пак"))
    markup.row(types.KeyboardButton("🔔 Монитор Доменов"))
    markup.row(types.KeyboardButton("📊 Безубыточность"), types.KeyboardButton("🎣 Квиз-Воронка"))
    markup.row(types.KeyboardButton("🔥 Усталость Крео"), types.KeyboardButton("🤝 Партнёрка 2.0"))
    markup.row(types.KeyboardButton("🟣 Keitaro PRO"), types.KeyboardButton("⚡ Хук-Сплиттер 3×1"))
    markup.row(types.KeyboardButton("✈️ TG Ads ≤160"), types.KeyboardButton("🖼️ Флекс-Карточка"))
    markup.row(types.KeyboardButton("👥 Команда"), types.KeyboardButton("🧠 5 Углов Оффера"))
    markup.row(types.KeyboardButton("🎨 Баннер Товара"), types.KeyboardButton("📊 A/B Значимость"))
    markup.row(types.KeyboardButton("🎬 Видео CTA-Бар"), types.KeyboardButton("🔎 Brand DNA HEX"))
    markup.row(types.KeyboardButton("📅 План Скейла 14д"), types.KeyboardButton("🧪 Pre-Launch Чек"))
    markup.row(types.KeyboardButton("🏭 Матрица Тестов 3×3"), types.KeyboardButton("📐 Auto-Pack 1→4"))
    markup.row(types.KeyboardButton("🌍 Мульти-ГЕО ×5"), types.KeyboardButton("🔥 Spy Ремикс 1-клик"))
    markup.row(types.KeyboardButton("🎠 AI-Карусель 9:16"), types.KeyboardButton("🌐 Преленд 2.0 (ZIP)"))
    markup.row(types.KeyboardButton("🩺 ИИ-Доктор Кампаний"), types.KeyboardButton("🛡️ Policy Shield"))
    markup.row(types.KeyboardButton("🎬 UGC-ТЗ для актёров"), types.KeyboardButton("💬 Комменты под ГЕО"))
    markup.row(types.KeyboardButton("🚀 AI Reels 9:16"), types.KeyboardButton("✂️ Авто-JumpCut"))
    markup.row(types.KeyboardButton("🎚️ Ad-Spec Видео"), types.KeyboardButton("⚡ Speed/Pixel Аудит"))
    markup.row(types.KeyboardButton("🌎 ГЕО-Пульт"), types.KeyboardButton("🏷️ Нейминг + UTM"))
    markup.row(types.KeyboardButton("🧹 Прокси PRO"), types.KeyboardButton("⬅️ Назад"))
    return markup


def get_creative_kb():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.row(types.KeyboardButton("🏭 Матрица Тестов 3×3"), types.KeyboardButton("📐 Auto-Pack 1→4"))
    markup.row(types.KeyboardButton("🌍 Мульти-ГЕО ×5"), types.KeyboardButton("🔥 Spy Ремикс 1-клик"))
    markup.row(types.KeyboardButton("🎠 AI-Карусель 9:16"), types.KeyboardButton("🌐 Преленд 2.0 (ZIP)"))
    markup.row(types.KeyboardButton("🚀 Обычная уник."), types.KeyboardButton("📦 Мульти-Уник (ZIP)"))
    markup.row(types.KeyboardButton("🧠 ИИ-Уникализация"), types.KeyboardButton("✨ Улучшить фото (HD)"))
    markup.row(types.KeyboardButton("✍️ Свой текст"), types.KeyboardButton("🌍 Локализатор"))
    markup.row(types.KeyboardButton("🧽 Убрать вотермарк"), types.KeyboardButton("💧 Свой вотермарк"))
    markup.row(types.KeyboardButton("🛡️ Anti-AI Шум"), types.KeyboardButton("📄 White Page (ZIP)"))
    markup.row(types.KeyboardButton("🌐 HTML Преленд"), types.KeyboardButton("📝 Генератор отзывов"))
    markup.row(types.KeyboardButton("🎬 iPhone Live Видео"), types.KeyboardButton("📱 Пуш"))
    markup.row(types.KeyboardButton("💬 Переписка"), types.KeyboardButton("💳 Крипто-Чек"))
    markup.row(types.KeyboardButton("💳 Скрин Кошелька"), types.KeyboardButton("💳 Платежи (Stripe/PayPal)"))
    markup.row(types.KeyboardButton("⬅️ Назад"))
    return markup


def get_ai_kb():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.row(types.KeyboardButton("✈️ TG Ads ≤160"), types.KeyboardButton("🩺 ИИ-Доктор Кампаний"))
    markup.row(types.KeyboardButton("🛡️ Policy Shield"), types.KeyboardButton("🎬 UGC-ТЗ для актёров"))
    markup.row(types.KeyboardButton("💬 Комменты под ГЕО"), types.KeyboardButton("💬 Чат с ИИ"))
    markup.row(types.KeyboardButton("🎨 Генерация фото"), types.KeyboardButton("🎬 Сценарий Reels/TikTok"))
    markup.row(types.KeyboardButton("📝 Генератор текста"), types.KeyboardButton("🎙️ Озвучка"))
    markup.row(types.KeyboardButton("🎧 Транскрибация (Речь → Текст)"), types.KeyboardButton("⬅️ Назад"))
    return markup


def get_video_kb():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.row(types.KeyboardButton("🎬 iPhone Live Видео"), types.KeyboardButton("⚡ Хук-Сплиттер 3×1"))
    markup.row(types.KeyboardButton("🚀 AI Reels 9:16"), types.KeyboardButton("✂️ Авто-JumpCut"))
    markup.row(types.KeyboardButton("🎚️ Ad-Spec Видео"), types.KeyboardButton("📱 9:16 Reels (Blur)"))
    markup.row(types.KeyboardButton("🔤 Авто-Субтитры"), types.KeyboardButton("🗣️ Дубляж видео"))
    markup.row(types.KeyboardButton("📥 Скачать видео"), types.KeyboardButton("✂️ Обрезка"))
    markup.row(types.KeyboardButton("🎞️ Конвертер (MP3/GIF)"), types.KeyboardButton("⬅️ Назад"))
    return markup


def get_tools_kb():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.row(types.KeyboardButton("🟣 Keitaro PRO"), types.KeyboardButton("⚡ Speed/Pixel Аудит"))
    markup.row(types.KeyboardButton("🌎 ГЕО-Пульт"), types.KeyboardButton("🏷️ Нейминг + UTM"))
    markup.row(types.KeyboardButton("🧹 Прокси PRO"), types.KeyboardButton("🌐 Скачать лендинг (ZIP)"))
    markup.row(types.KeyboardButton("📊 Калькулятор ROI"), types.KeyboardButton("🛡️ Чекер домена"))
    markup.row(types.KeyboardButton("📱 QR-код"), types.KeyboardButton("🔗 Сократить ссылку"))
    markup.row(types.KeyboardButton("🔗 UTM"), types.KeyboardButton("🌐 Чекер прокси"))
    markup.row(types.KeyboardButton("🕵️ Парсер прокси"), types.KeyboardButton("🔗 Keitaro Ссылка"))
    markup.row(types.KeyboardButton("🔀 Spintax"), types.KeyboardButton("🔑 Анти-Бан Ключи"))
    markup.row(types.KeyboardButton("⬅️ Назад"))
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
