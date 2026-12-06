"""
MetaBreaker AI — Облачный супервизор 24/7 (Docker / Hugging Face Spaces / VPS).
Запускает и контролирует одновременно:
  1. webapp_server.py (FastAPI Mini App на порту WEBAPP_PORT=7860)
  2. main.py (Telegram Bot @MetaBreakerAI)
Также:
  - Автоматически восстанавливает bot_database.db из приватного HF Dataset при старте
  - Каждые 10 минут делает безопасный SQLite-бэкап bot_database.db обратно в HF Dataset
  - Автоматически привязывает постоянный HTTPS URL (https://<SPACE_HOST>) в Telegram MenuButtonWebApp
  - Авто-перезапускает процессы при любом сбое
"""

from __future__ import annotations

import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "bot_database.db"


def _log(msg: str):
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] [CLOUD] {msg}", flush=True)


def _detect_public_url() -> str:
    render_url = (os.getenv("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
    if render_url.startswith("https://"):
        return render_url
    space_host = (os.getenv("SPACE_HOST") or "").strip()
    if space_host:
        return f"https://{space_host}".rstrip("/")
    space_id = (os.getenv("SPACE_ID") or "").strip()
    if "/" in space_id:
        owner, name = space_id.split("/", 1)
        slug = f"{owner}-{name}".lower().replace("_", "-")
        return f"https://{slug}.hf.space"
    env_url = (os.getenv("WEBAPP_URL") or "").strip().rstrip("/")
    if env_url.startswith("https://"):
        return env_url
    return ""


def _restore_db_from_hf():
    hf_token = (os.getenv("HF_TOKEN") or "").strip()
    hf_db_repo = (os.getenv("HF_DB_REPO") or "").strip()
    if not hf_token or not hf_db_repo:
        return
    try:
        from huggingface_hub import hf_hub_download

        _log(f"Восстанавливаю bot_database.db из приватного HF Dataset ({hf_db_repo})...")
        downloaded = hf_hub_download(
            repo_id=hf_db_repo,
            filename="bot_database.db",
            repo_type="dataset",
            token=hf_token,
            local_dir=str(BASE_DIR / "temp"),
        )
        if downloaded and os.path.exists(downloaded) and os.path.getsize(downloaded) > 4096:
            shutil.copy2(downloaded, DB_PATH)
            _log(f"✅ БД восстановлена ({os.path.getsize(DB_PATH)} bytes)!")
    except Exception as e:
        _log(f"ℹ️ Стартовый бэкап БД ещё не найден или пропущен: {e}")

    # Также подтягиваем приватный Windows Setup-установщик для выдачи покупателям
    try:
        from huggingface_hub import hf_hub_download

        setup_dir = BASE_DIR / "dist_setup"
        setup_dir.mkdir(exist_ok=True)
        dl_setup = hf_hub_download(
            repo_id=hf_db_repo,
            filename="CPA_Flood_Chat_Parser_Setup.exe",
            repo_type="dataset",
            token=hf_token,
            local_dir=str(setup_dir),
        )
        if dl_setup and os.path.exists(dl_setup):
            _log(f"💿 Windows Setup подтянут из приватного хранилища ({os.path.getsize(dl_setup)} bytes)!")
    except Exception as e:
        _log(f"ℹ️ Setup-файл в приватном Dataset пропущен: {e}")


def _backup_db_to_hf():
    hf_token = (os.getenv("HF_TOKEN") or "").strip()
    hf_db_repo = (os.getenv("HF_DB_REPO") or "").strip()
    if not hf_token or not hf_db_repo or not DB_PATH.exists():
        return
    snap = BASE_DIR / "temp" / "bot_database_backup.db"
    snap.parent.mkdir(exist_ok=True)
    try:
        src = sqlite3.connect(str(DB_PATH), timeout=15)
        dst = sqlite3.connect(str(snap))
        with dst:
            src.backup(dst)
        dst.close()
        src.close()
        from huggingface_hub import HfApi

        api = HfApi(token=hf_token)
        api.upload_file(
            path_or_fileobj=str(snap),
            path_in_repo="bot_database.db",
            repo_id=hf_db_repo,
            repo_type="dataset",
            commit_message="Auto-backup SQLite DB",
        )
        _log(f"💾 Авто-бэкап bot_database.db синхронизирован ({snap.stat().st_size} bytes)")
    except Exception as e:
        _log(f"⚠️ Ошибка бэкапа БД в HF Dataset: {e}")


def _sync_telegram_webapp_url(url: str):
    if not url or not url.startswith("https://"):
        return
    bot_token = (os.getenv("BOT_TOKEN") or "").strip()
    if not bot_token:
        return
    os.environ["WEBAPP_URL"] = url
    try:
        # Обновляем кнопку меню Telegram на постоянный HTTPS URL облака
        import json

        payload = json.dumps({
            "menu_button": {
                "type": "web_app",
                "text": "⚡ Студия v10",
                "web_app": {"url": url},
            }
        }).encode("utf-8")
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{bot_token}/setChatMenuButton",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            _log(f"🌐 Telegram MenuButtonWebApp привязан к постоянному HTTPS: {url} (HTTP {r.status})")
    except Exception as e:
        _log(f"⚠️ Не удалось обновить MenuButtonWebApp: {e}")


def _background_maintenance(public_url: str, stop_ev: threading.Event):
    """
    Держит Render Free тёплым 24/7: каждые 5 минут шлёт внешний HTTPS-пинг
    через публичный edge-роутер (https://<app>.onrender.com/health?_ka=...),
    а каждые 10 минут делает безопасный бэкап SQLite БД в приватный HF Dataset.
    """
    counter = 0
    # Первый контрольный пинг через 45 секунд после старта
    if not stop_ev.wait(45) and public_url:
        try:
            req = urllib.request.Request(
                f"{public_url}/health?_ka={int(time.time())}",
                headers={"User-Agent": "MetaBreakerKeepAlive/10.0"},
            )
            with urllib.request.urlopen(req, timeout=12) as r:
                _log(f"💓 Keep-Alive стартовый пинг {public_url}/health -> HTTP {r.status}")
        except Exception as e:
            _log(f"⚠️ Keep-Alive стартовый пинг: {e}")

    while not stop_ev.wait(60):
        counter += 1
        if public_url and counter % 5 == 0:
            try:
                req = urllib.request.Request(
                    f"{public_url}/health?_ka={int(time.time())}",
                    headers={"User-Agent": "MetaBreakerKeepAlive/10.0"},
                )
                with urllib.request.urlopen(req, timeout=12) as r:
                    _log(f"💓 Keep-Alive ping ({counter}m) -> HTTP {r.status}")
            except Exception as e:
                _log(f"⚠️ Keep-Alive ping warn: {e}")
        if counter % 10 == 0:
            _backup_db_to_hf()


def main():
    _log("🚀 Старт MetaBreaker AI Cloud Supervisor 24/7...")
    _restore_db_from_hf()

    public_url = _detect_public_url()
    if public_url:
        os.environ["WEBAPP_URL"] = public_url
        _sync_telegram_webapp_url(public_url)
    else:
        _log("ℹ️ SPACE_HOST / WEBAPP_URL не задан — Mini App работает локально на WEBAPP_PORT.")

    env = os.environ.copy()
    # Render задаёт PORT=10000, Hugging Face / локальный Docker — WEBAPP_PORT=7860
    port = (os.getenv("PORT") or os.getenv("WEBAPP_PORT") or "10000").strip()
    env["WEBAPP_PORT"] = port
    env["PORT"] = port
    _log(f"🌐 Mini App будет слушать 0.0.0.0:{port}")

    stop_ev = threading.Event()
    threading.Thread(target=_background_maintenance, args=(public_url, stop_ev), daemon=True).start()

    procs: dict[str, subprocess.Popen] = {}
    scripts = {
        "webapp": [sys.executable, "-u", str(BASE_DIR / "webapp_server.py")],
        "bot": [sys.executable, "-u", str(BASE_DIR / "main.py")],
    }

    def _spawn(name: str):
        _log(f"▶️ Запускаю {name}...")
        procs[name] = subprocess.Popen(scripts[name], cwd=str(BASE_DIR), env=env)

    def _shutdown(*_):
        _log("⏹ Получен сигнал остановки — делаю финальный бэкап БД...")
        stop_ev.set()
        for p in procs.values():
            try:
                p.terminate()
            except Exception:
                pass
        _backup_db_to_hf()
        sys.exit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    _spawn("webapp")
    time.sleep(2.5)
    _spawn("bot")

    while not stop_ev.is_set():
        for name in list(procs.keys()):
            rc = procs[name].poll()
            if rc is not None:
                _log(f"⚠️ Процесс {name} завершился (code={rc}). Перезапускаю через 3с...")
                time.sleep(3)
                _spawn(name)
        time.sleep(3)


if __name__ == "__main__":
    main()
