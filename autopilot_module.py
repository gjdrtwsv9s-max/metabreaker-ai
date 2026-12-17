import threading
import time
from datetime import datetime

import requests
from telebot import types

from config import bot, logger, WEBAPP_URL
import database
import keitaro_module
import empire_module

_AUTOPILOT_STARTED = False
_SENT_ALERTS: set[tuple[int, str, str]] = set()
_LAST_NUDGE_TS = 0.0
_LAST_DOM_TS = 0.0


def _esc(s: str) -> str:
    return (
        str(s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _check_domain_http(domain_name: str) -> tuple[bool, str]:
    dom = domain_name.strip().replace("https://", "").replace("http://", "").split("/")[0]
    if not dom or "." not in dom:
        return True, "skip"
    try:
        r = requests.head(f"https://{dom}", timeout=4, allow_redirects=True, headers={"User-Agent": "MetaBreaker-Guard/8.0"})
        if r.status_code >= 500:
            return False, f"HTTP {r.status_code}"
        return True, f"HTTP {r.status_code}"
    except requests.exceptions.SSLError:
        return False, "Ошибка SSL-сертификата"
    except requests.exceptions.Timeout:
        return False, "Таймаут ответа (>4с)"
    except Exception as e:
        return False, str(e)[:60]


def run_keitaro_guard_cycle(force_user_id: int | None = None) -> dict:
    """Проверяет активных стражей Keitaro: спенд без лидов, низкий ROI, домены/SSL и вечерний P&L дайджест."""
    today_str = datetime.now().strftime("%Y-%m-%d")
    now_hour = datetime.now().hour
    guards = database.list_active_guards()

    if force_user_id is not None:
        cfg = database.get_keitaro_config(force_user_id)
        if not cfg or not cfg.get("base_url") or not cfg.get("api_key"):
            return {"checked": 0, "alerts": 0, "domains_down": 0, "digests": 0, "details": ["Keitaro не подключён"]}
        g = database.get_keitaro_guard(force_user_id)
        guards = [{
            "user_id": force_user_id,
            "max_spend_zero_leads": g["max_spend_zero_leads"],
            "min_roi_alert": g["min_roi_alert"],
            "check_domains": g["check_domains"],
            "daily_digest": g["daily_digest"],
            "last_digest_date": g["last_digest_date"],
            "base_url": cfg["base_url"],
            "api_key": cfg["api_key"],
        }]

    res = {"checked": 0, "alerts": 0, "domains_down": 0, "digests": 0, "details": []}

    for g in guards:
        uid = int(g["user_id"])
        base_url = g["base_url"]
        api_key = g["api_key"]
        max_zero = float(g["max_spend_zero_leads"])
        min_roi = float(g["min_roi_alert"])
        res["checked"] += 1

        try:
            rep = keitaro_module.get_report(base_url, api_key, interval="today", group_by="campaign")
        except Exception as e:
            logger.warning("Keitaro Auto-Guard error for user %s: %s", uid, e)
            res["details"].append(f"Ошибка Keitaro API: {e}")
            continue

        rows = rep.get("rows") or []
        summary = rep.get("summary") or {}

        for row in rows:
            cname = str(row.get("name") or "Кампания")
            cid = row.get("campaign_id")
            cost = float(row.get("cost") or 0)
            leads = int(row.get("leads") or 0) + int(row.get("sales") or 0)
            roi = float(row.get("roi") or 0)
            clicks = int(row.get("clicks") or 0)

            alert_reason = ""
            if cost >= max_zero and leads == 0:
                alert_reason = f"💸 <b>Слив без лидов!</b> Потрачено <b>${cost:.2f}</b> ({clicks} кликов), 0 конверсий (порог ${max_zero:.0f})."
            elif cost >= 20.0 and roi <= min_roi:
                alert_reason = f"📉 <b>Просадка ROI!</b> ROI <b>{roi:.1f}%</b> при спенде <b>${cost:.2f}</b> (порог {min_roi:.0f}%)."

            if alert_reason:
                dedup_key = (uid, f"camp:{cid or cname}", today_str)
                if force_user_id is None and dedup_key in _SENT_ALERTS:
                    continue
                _SENT_ALERTS.add(dedup_key)
                res["alerts"] += 1
                res["details"].append(f"⚠️ {cname}: спенд ${cost:.2f}, лиды {leads}, ROI {roi:.1f}%")

                mk = types.InlineKeyboardMarkup(row_width=2)
                if cid:
                    mk.add(types.InlineKeyboardButton("⏸️ Стоп кампанию", callback_data=f"kt_tog_{cid}_disabled"))
                if WEBAPP_URL and WEBAPP_URL.startswith("https://"):
                    mk.add(types.InlineKeyboardButton("🟣 Открыть Keitaro", web_app=types.WebAppInfo(url=WEBAPP_URL)))
                try:
                    bot.send_message(
                        uid,
                        f"🚨 <b>KEITARO AUTO-GUARD ALERT</b>\n\n"
                        f"🎯 Кампания: <b>{_esc(cname)}</b>\n"
                        f"{alert_reason}\n\n"
                        f"<i>Останови кампанию в 1 клик кнопкой ниже 👇</i>",
                        parse_mode="HTML",
                        reply_markup=mk,
                    )
                except Exception as send_err:
                    logger.warning("Guard alert send failed for %s: %s", uid, send_err)

        # Проверка доменов / SSL
        if g.get("check_domains"):
            try:
                doms = keitaro_module.get_domains(base_url, api_key)
                bad_doms = []
                for d in doms[:6]:
                    if str(d.get("state", "")).lower() != "active":
                        continue
                    dname = str(d.get("name") or "")
                    ssl_st = str(d.get("ssl_status") or "").lower()
                    if any(w in ssl_st for w in ("error", "fail", "expired", "block", "invalid")):
                        bad_doms.append((dname, f"SSL: {ssl_st}"))
                    elif dname:
                        ok_http, msg_http = _check_domain_http(dname)
                        if not ok_http:
                            bad_doms.append((dname, msg_http))

                for dname, reason in bad_doms:
                    dedup_key = (uid, f"dom:{dname}", today_str)
                    if force_user_id is None and dedup_key in _SENT_ALERTS:
                        continue
                    _SENT_ALERTS.add(dedup_key)
                    res["domains_down"] += 1
                    res["details"].append(f"🔴 Домен {dname}: {reason}")
                    try:
                        bot.send_message(
                            uid,
                            f"🛡️ <b>AUTO-GUARD: ПРОБЛЕМА С ДОМЕНОМ</b>\n\n"
                            f"🌐 Домен: <code>{_esc(dname)}</code>\n"
                            f"❌ Причина: <b>{_esc(reason)}</b>\n\n"
                            f"<i>Проверь DNS/SSL в Keitaro, чтобы трафик не уходил в молоко!</i>",
                            parse_mode="HTML",
                        )
                    except Exception:
                        pass
            except Exception as dom_err:
                logger.debug("Guard domains check error for %s: %s", uid, dom_err)

        # Вечерний P&L Дайджест в 22:00+
        if g.get("daily_digest") and force_user_id is None and now_hour >= 22 and g.get("last_digest_date") != today_str:
            clicks_t = int(summary.get("clicks") or 0)
            leads_t = int(summary.get("leads") or 0)
            cost_t = float(summary.get("cost") or 0)
            rev_t = float(summary.get("revenue") or 0)
            prof_t = float(summary.get("profit") or 0)
            roi_t = float(summary.get("roi") or 0)
            if clicks_t > 0 or cost_t > 0 or rev_t > 0:
                sign = "+" if prof_t >= 0 else ""
                top_lines = []
                for r in rows[:3]:
                    top_lines.append(
                        f"• <b>{_esc(r.get('name'))}</b>: ${r.get('profit', 0):+.1f} (ROI {r.get('roi', 0):.0f}%, лидов {r.get('leads', 0)})"
                    )
                top_txt = "\n".join(top_lines) if top_lines else "• Нет активных кампаний"
                try:
                    bot.send_message(
                        uid,
                        f"🌙 <b>ВЕЧЕРНИЙ P&L ДАЙДЖЕСТ KEITARO ({today_str})</b>\n\n"
                        f"👆 Клики: <b>{clicks_t}</b> | 🎯 Лиды: <b>{leads_t}</b>\n"
                        f"💸 Спенд: <b>${cost_t:.2f}</b> | 💰 Доход: <b>${rev_t:.2f}</b>\n"
                        f"📈 Профит: <b>{sign}${prof_t:.2f}</b> | ROI: <b>{roi_t:.1f}%</b>\n\n"
                        f"<b>Топ-3 кампании дня:</b>\n{top_txt}",
                        parse_mode="HTML",
                    )
                    database.mark_guard_digest_sent(uid, today_str)
                    res["digests"] += 1
                except Exception as dig_err:
                    logger.warning("Daily digest send failed for %s: %s", uid, dig_err)

    if force_user_id is not None and not res["details"]:
        res["details"].append("✅ Все кампании и домены в норме — сливов не обнаружено!")
    return res


def run_pro_nudge_cycle() -> int:
    """Мягкий разовый авто-дожим Free → PRO (29 ⭐ на 3 дня) через 24ч после регистрации."""
    if database.get_setting("auto_pro_nudge", "1") != "1":
        return 0

    targets = database.get_users_for_pro_nudge(limit=12)
    sent = 0
    for uid, fname in targets:
        mk = types.InlineKeyboardMarkup(row_width=1)
        mk.add(types.InlineKeyboardButton("⚡ Попробовать PRO 3 дня — 29 ⭐", callback_data="stars_pro_3"))
        if WEBAPP_URL and WEBAPP_URL.startswith("https://"):
            mk.add(types.InlineKeyboardButton("🚀 Открыть Студию v8.0", web_app=types.WebAppInfo(url=WEBAPP_URL)))
        try:
            bot.send_message(
                uid,
                f"👋 Привет, <b>{_esc(fname)}</b>!\n\n"
                f"Ты с нами уже больше суток — успел протестить связки в <b>MetaBreaker AI v8.0</b>?\n\n"
                f"🎁 Для тебя открыт тест-драйв <b>PRO на 3 дня всего за 29 ⭐</b>:\n"
                f"• Безлимит быстрых нейронок <b>GPT-OSS-120B / Qwen 3.8 / FLUX</b>\n"
                f"• Хук-Сплиттер видео 3×1, Матрица 3×3, Преленды 2.0\n"
                f"• Keitaro Auto-Guard 24/7 и безлимитная уникализация\n\n"
                f"<i>Жми кнопку ниже и тестируй на полную мощность 👇</i>",
                parse_mode="HTML",
                reply_markup=mk,
            )
            sent += 1
        except Exception as e:
            logger.debug("PRO nudge skip for %s: %s", uid, e)
        finally:
            database.mark_pro_nudge_sent(uid)
            time.sleep(0.08)
    if sent:
        logger.info("🔥 Авто-дожим Free→PRO отправлен %d юзерам", sent)
    return sent


def run_domain_monitor_cycle(force_user_id: int | None = None) -> dict:
    """Монитор Доменов и Лендингов 24/7 (HTTP + SSL + КТ Google/MetaMask/Cloudflare)!"""
    today_str = datetime.now().strftime("%Y-%m-%d")
    if force_user_id is not None:
        items = [{"id": x["id"], "user_id": force_user_id, "url": x["url"]} for x in database.list_domain_monitors(force_user_id)]
    else:
        items = database.list_all_domain_monitors(limit=200)

    checked = 0
    alerts = 0
    results = []
    for it in items:
        checked += 1
        uid = int(it["user_id"])
        url = it["url"]
        try:
            h = empire_module.check_single_domain_health(url)
        except Exception as e:
            h = {"url": url, "ok": False, "status": "down", "code": 0, "ttfb_ms": 0, "ssl_days": -1, "kt": {}, "error": str(e)}

        database.update_domain_monitor_state(it["id"], h["status"], h["code"], h["ssl_days"], kt_info=h.get("kt"))
        results.append(h)

        if h["status"] in ("kt_flagged", "down", "ssl_expiring"):
            dkey = (uid, f"dm:{it['id']}:{h['status']}", today_str)
            if force_user_id is None and dkey in _SENT_ALERTS:
                continue
            _SENT_ALERTS.add(dkey)
            alerts += 1
            kt = h.get("kt") or {}
            if h["status"] == "kt_flagged":
                who = ", ".join(kt.get("flagged_by") or ["КТ"])
                reason = f"🚨 <b>ОБНАРУЖЕНА КТ (Красная Табличка)!</b>\nИсточники: <b>{_esc(who)}</b>"
            elif h["status"] == "down":
                reason = f"❌ Сайт недоступен ({h['error'] or 'HTTP ' + str(h['code'])})"
            else:
                reason = f"⚠️ SSL истекает через {h['ssl_days']} дн.!"
            try:
                bot.send_message(
                    uid,
                    f"🔔 <b>МОНИТОР ДОМЕНОВ 24/7 — ТРЕВОГА!</b>\n\n"
                    f"🌐 URL: <code>{_esc(url)}</code>\n"
                    f"{reason}\n"
                    f"⏱️ Ответ: {h['ttfb_ms']} мс | SSL: {h['ssl_days']} дн.\n"
                    f"🛡️ КТ: Google={kt.get('google','?')} | MetaMask={kt.get('metamask','?')} | CF={kt.get('cloudflare','?')}\n\n"
                    f"<i>Срочно проверь домен/хостинг, чтобы трафик не сливался впустую!</i>",
                    parse_mode="HTML",
                )
            except Exception:
                pass

    return {"checked": checked, "alerts": alerts, "results": results}


def run_server_monitor_cycle(force_user_id: int | None = None) -> dict:
    """Монитор серверов по IP и TCP-портам 24/7 с пингом и мгновенным алертом в Telegram."""
    today_str = datetime.now().strftime("%Y-%m-%d")
    if force_user_id is not None:
        items = database.list_server_monitors(force_user_id)
        for x in items:
            x["user_id"] = force_user_id
    else:
        items = database.list_all_server_monitors(limit=300)

    checked = 0
    alerts = 0
    results = []
    for it in items:
        checked += 1
        uid = int(it["user_id"])
        host = it["host"]
        port = int(it["port"])
        label = it.get("label") or ""
        try:
            r = empire_module.check_server_port(host, port, timeout=4.0)
        except Exception as e:
            r = {"host": host, "port": port, "ok": False, "status": "down", "ping_ms": 0, "error": str(e)}

        database.update_server_monitor_state(it["id"], r["status"], r["ping_ms"])
        results.append(r)

        if r["status"] == "down":
            dkey = (uid, f"srv:{it['id']}:down", today_str)
            if force_user_id is None and dkey in _SENT_ALERTS:
                continue
            _SENT_ALERTS.add(dkey)
            alerts += 1
            lbl_s = f" ({_esc(label)})" if label else ""
            try:
                bot.send_message(
                    uid,
                    f"🚨 <b>МОНИТОР СЕРВЕРОВ 24/7 — ПОРТ УПАЛ!</b>\n\n"
                    f"🖥️ Сервер: <code>{_esc(host)}:{port}</code>{lbl_s}\n"
                    f"❌ Статус: <b>НЕДОСТУПЕН</b> ({_esc(r.get('error') or 'no response')})\n\n"
                    f"<i>Проверь VPS / firewall / службу на порту {port}.</i>",
                    parse_mode="HTML",
                )
            except Exception:
                pass

    return {"checked": checked, "alerts": alerts, "results": results}


def _autopilot_worker():
    global _LAST_NUDGE_TS, _LAST_DOM_TS
    time.sleep(45.0)
    logger.info("🤖 Autopilot Loop v11.0 запущен (Keitaro Guard 15m + Domain/KT & Server IP:Port 30m + PRO Nudge 60m)")
    while True:
        try:
            run_keitaro_guard_cycle()
        except Exception as e:
            logger.warning("Autopilot Keitaro Guard loop error: %s", e)

        try:
            now_ts = time.time()
            if now_ts - _LAST_DOM_TS >= 1800.0:
                _LAST_DOM_TS = now_ts
                run_domain_monitor_cycle()
                run_server_monitor_cycle()
        except Exception as e:
            logger.warning("Autopilot Domain/Server Monitor loop error: %s", e)

        try:
            now_ts = time.time()
            if now_ts - _LAST_NUDGE_TS >= 3600.0:
                _LAST_NUDGE_TS = now_ts
                run_pro_nudge_cycle()
        except Exception as e:
            logger.warning("Autopilot PRO Nudge loop error: %s", e)

        # Чистим вчерашние ключи дедупликации
        today_str = datetime.now().strftime("%Y-%m-%d")
        stale = [k for k in _SENT_ALERTS if k[2] != today_str]
        for k in stale:
            _SENT_ALERTS.discard(k)

        time.sleep(900.0)


def start_autopilot_loop() -> None:
    global _AUTOPILOT_STARTED
    if _AUTOPILOT_STARTED:
        return
    _AUTOPILOT_STARTED = True
    threading.Thread(target=_autopilot_worker, name="MetaBreakerAutopilot", daemon=True).start()
