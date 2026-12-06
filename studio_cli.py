"""
Локальный CLI-помощник для MetaBreaker AI Control Center (.exe).
Позволяет десктопному GUI мгновенно выполнять тяжёлые задачи (OpenCV HD,
мульти-уникализацию, QR-коды, чекер домена, ИИ-чат, рассылки, тикеты),
не раздувая размер .exe файла.
"""
import os
import sys
import json
import zipfile
from pathlib import Path
from PIL import Image

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

import config
import database
import image_gen
import video_gen
import tools_module


def cmd_metrics():
    import psutil
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage(str(BASE_DIR))
    print(
        json.dumps(
            {
                "cpu": round(psutil.cpu_percent(interval=0.15), 1),
                "ram_pct": round(mem.percent, 1),
                "ram_used_mb": mem.used // (1024 * 1024),
                "ram_total_mb": mem.total // (1024 * 1024),
                "disk_free_gb": round(disk.free / (1024**3), 1),
            }
        )
    )


def cmd_multi_uniq(src_path: str, copies: int, mirror: bool, out_dir: str):
    src_p = Path(src_path)
    out_zip = Path(out_dir) / f"{src_p.stem}_unique_{copies}x.zip"
    hashes = []
    temp_files = []
    with Image.open(src_p) as img:
        src_copy = img.copy()
    try:
        with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as zf:
            for i in range(1, copies + 1):
                vp = config.temp_path(f"desk_mu_{i}.jpg")
                temp_files.append(vp)
                md5 = video_gen._make_unique_photo_variant(src_copy, vp, i, allow_mirror=mirror)
                hashes.append(md5)
                zf.write(vp, arcname=f"{src_p.stem}_{i:02d}_{md5}.jpg")
    finally:
        config.safe_remove(*temp_files)
    print(json.dumps({"ok": True, "path": str(out_zip), "hashes": hashes}))


def cmd_hd_enhance(src_path: str):
    src_p = Path(src_path)
    out_p = src_p.with_name(f"{src_p.stem}_HD.jpg")
    image_gen.enhance_photo_hd(str(src_p), str(out_p))
    print(json.dumps({"ok": True, "path": str(out_p)}))


def cmd_qr(data: str, style: str, out_dir: str):
    tmp = tools_module.generate_styled_qr(data, int(os.getpid()), style=style)
    out_p = Path(out_dir) / f"MetaBreaker_QR_{style}.png"
    Path(tmp).replace(out_p)
    print(json.dumps({"ok": True, "path": str(out_p)}))


def cmd_domain(domain: str):
    import re
    raw_html = tools_module.check_domain_pro(domain)
    plain = re.sub(r"<[^>]+>", "", raw_html)
    print(json.dumps({"ok": True, "report": plain}))


def cmd_ai(prompt: str, persona: str):
    sys_prompt = config.AI_PERSONAS.get(persona, config.AI_PERSONAS["arbitrage"])[1]
    ans = config.ask_pollinations(prompt, max_tokens=1400, system_prompt=sys_prompt)
    print(json.dumps({"ok": not ans.startswith("ERROR"), "answer": ans}))


def cmd_notify(user_id: int, text: str):
    config.bot.send_message(user_id, text, parse_mode="HTML")
    print(json.dumps({"ok": True}))


def cmd_channel_post(text: str):
    config.bot.send_message(config.CHANNEL_ID, text, parse_mode="HTML")
    print(json.dumps({"ok": True, "channel": config.CHANNEL_ID}))


def cmd_broadcast(text: str, audience: str):
    import time
    database.init_db()
    if audience == "pro":
        database.cursor.execute("SELECT user_id FROM users WHERE is_pro = 1")
    elif audience == "free":
        database.cursor.execute("SELECT user_id FROM users WHERE COALESCE(is_pro, 0) = 0")
    else:
        database.cursor.execute("SELECT user_id FROM users")
    users = [r[0] for r in database.cursor.fetchall()]
    ok, fail = 0, 0
    for uid in users:
        try:
            config.bot.send_message(uid, text, parse_mode="HTML")
            ok += 1
            time.sleep(0.05)
        except Exception:
            fail += 1
    print(json.dumps({"ok": True, "total": len(users), "sent": ok, "failed": fail}))


def _update_env_key(key: str, value: str):
    env_path = BASE_DIR / ".env"
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    found = False
    new_lines = []
    for ln in lines:
        if ln.startswith(f"{key}="):
            new_lines.append(f"{key}={value}")
            found = True
        else:
            new_lines.append(ln)
    if not found:
        new_lines.append(f"{key}={value}")
    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def cmd_set_webapp_url(url: str, domain: str = ""):
    from telebot import types
    clean_url = url.strip().rstrip("/")
    _update_env_key("WEBAPP_URL", clean_url)
    if domain:
        _update_env_key("DOMAIN_NAME", domain.strip())
    if clean_url.startswith("https://"):
        import time as _t
        btn = types.MenuButtonWebApp(
            type="web_app",
            text="⚡ Студия",
            web_app=types.WebAppInfo(url=clean_url),
        )
        for _attempt in range(5):
            try:
                config.bot.set_chat_menu_button(menu_button=btn)
                break
            except Exception:
                _t.sleep(1.5)
        # Также принудительно обновляем кнопку лично для админа, чтобы Telegram сбросил кэш
        for _attempt in range(3):
            try:
                config.bot.set_chat_menu_button(chat_id=config.ADMIN_ID, menu_button=btn)
                break
            except Exception:
                _t.sleep(1.0)
    print(json.dumps({"ok": True, "url": clean_url}))


def cmd_dnspod_check(domain: str):
    import dns.resolver
    import requests as req

    dom = domain.strip().lower().replace("https://", "").replace("http://", "").split("/")[0]
    try:
        public_ip = req.get("https://api.ipify.org", timeout=6).text.strip()
    except Exception:
        public_ip = "не удалось определить"

    ns_found = []
    a_found = []
    if dom and "." in dom:
        try:
            ns_found = sorted(r.to_text().rstrip(".").lower() for r in dns.resolver.resolve(dom, "NS", lifetime=4))
        except Exception:
            pass
        try:
            a_found = [r.to_text() for r in dns.resolver.resolve(dom, "A", lifetime=4)]
        except Exception:
            pass

    dnspod_ok = any("dnspod" in ns for ns in ns_found)
    print(
        json.dumps(
            {
                "ok": True,
                "domain": dom,
                "public_ip": public_ip,
                "ns_expected": ["a.dnspod.com", "b.dnspod.com", "c.dnspod.com"],
                "ns_found": ns_found,
                "a_found": a_found,
                "dnspod_ok": dnspod_ok,
            }
        )
    )


def cmd_release_status():
    import release_manager
    database.init_db()
    rel = release_manager.get_latest_release()
    ver = str(rel.get("version") or "7.0")
    print(json.dumps({
        "ok": True,
        "version": ver,
        "title": rel.get("title", ""),
        "auto_publish": release_manager.is_auto_publish_enabled(),
        "is_published": database.is_release_published(ver),
        "history": database.list_published_releases(8),
        "preview": release_manager.format_release_html(rel),
    }))


def cmd_release_toggle(enabled_str: str):
    import release_manager
    database.init_db()
    en = enabled_str.strip().lower() in ("1", "true", "yes", "on")
    release_manager.set_auto_publish_enabled(en)
    print(json.dumps({"ok": True, "auto_publish": en}))


def cmd_release_ai_draft(version: str, notes: str):
    import release_manager
    post = release_manager.generate_release_post_ai(version, notes)
    print(json.dumps({"ok": True, "post": post}))


def cmd_release_publish(version: str, custom_text: str, send_users_str: str, force_str: str):
    import release_manager
    res = release_manager.publish_release(
        version=version or None,
        custom_html=custom_text or None,
        send_channel=True,
        send_users=(send_users_str == "1"),
        force=(force_str == "1"),
    )
    print(json.dumps(res))


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        action = sys.argv[1]
        if action == "metrics":
            cmd_metrics()
        elif action == "multi_uniq":
            cmd_multi_uniq(sys.argv[2], int(sys.argv[3]), sys.argv[4] == "1", sys.argv[5])
        elif action == "hd":
            cmd_hd_enhance(sys.argv[2])
        elif action == "qr":
            cmd_qr(sys.argv[2], sys.argv[3], sys.argv[4])
        elif action == "domain":
            cmd_domain(sys.argv[2])
        elif action == "ai":
            cmd_ai(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "arbitrage")
        elif action == "notify":
            cmd_notify(int(sys.argv[2]), sys.argv[3])
        elif action == "channel":
            cmd_channel_post(sys.argv[2])
        elif action == "broadcast":
            cmd_broadcast(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "all")
        elif action == "set_webapp_url":
            cmd_set_webapp_url(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "")
        elif action == "dnspod_check":
            cmd_dnspod_check(sys.argv[2] if len(sys.argv) > 2 else "")
        elif action == "release_status":
            cmd_release_status()
        elif action == "release_toggle":
            cmd_release_toggle(sys.argv[2])
        elif action == "release_ai_draft":
            cmd_release_ai_draft(sys.argv[2], sys.argv[3])
        elif action == "release_publish":
            cmd_release_publish(
                sys.argv[2] if len(sys.argv) > 2 else "",
                sys.argv[3] if len(sys.argv) > 3 else "",
                sys.argv[4] if len(sys.argv) > 4 else "1",
                sys.argv[5] if len(sys.argv) > 5 else "1",
            )
        else:
            print(json.dumps({"ok": False, "error": f"Unknown action: {action}"}))
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}))
