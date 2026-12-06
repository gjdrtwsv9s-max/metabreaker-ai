import threading
import time
from telebot import types

from config import bot, logger, cleanup_temp_dir, WEBAPP_URL
import handlers  # noqa: F401 — регистрирует все обработчики
import release_manager
import autopilot_module


def setup_bot_commands():
    try:
        bot.set_my_commands(
            [
                types.BotCommand("start", "Запустить бота / Главное меню"),
                types.BotCommand("profile", "Профиль, бонус и промокоды"),
                types.BotCommand("daily", "Забрать ежедневный бонус (+2)"),
                types.BotCommand("promo", "Активировать промокод"),
                types.BotCommand("help", "Справка по функциям"),
                types.BotCommand("cancel", "Отменить текущее действие"),
            ]
        )
        if WEBAPP_URL and WEBAPP_URL.startswith("https://"):
            bot.set_chat_menu_button(
                menu_button=types.MenuButtonWebApp(
                    type="web_app",
                    text="⚡ Студия",
                    web_app=types.WebAppInfo(url=WEBAPP_URL),
                )
            )
            logger.info("🌐 Кнопка Mini App привязана: %s", WEBAPP_URL)
    except Exception as e:
        logger.warning("Не удалось обновить меню команд Telegram: %s", e)


if __name__ == "__main__":
    removed = cleanup_temp_dir()
    if removed:
        logger.info("Очищено старых временных файлов: %d", removed)

    setup_bot_commands()
    logger.info("🚀 MetaBreaker AI Bot v10.0 (TITANIUM NEURAL GLASS) запущен! Все модули загружены.")
    # Фоновая авто-публикация релиза в канал и юзерам, если вышла новая версия в releases.json
    threading.Thread(target=release_manager.auto_publish_if_new, kwargs={"delay_sec": 12.0}, daemon=True).start()
    # Фоновый Автопилот v8.0: Keitaro Auto-Guard 24/7 + Авто-дожим Free → PRO
    autopilot_module.start_autopilot_loop()

    while True:
        try:
            bot.infinity_polling(timeout=60, long_polling_timeout=60, skip_pending=True)
        except KeyboardInterrupt:
            logger.info("🛑 Бот остановлен пользователем.")
            break
        except Exception as e:
            logger.exception("Ошибка polling: %s", e)
            time.sleep(5)
