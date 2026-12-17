import csv
import io
import sqlite3
import threading
from datetime import datetime, timedelta

from config import bot, ADMIN_ID, DB_PATH, logger

VALID_SECTIONS = frozenset({"creative", "ai", "video", "tools"})

_conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
_conn.execute("PRAGMA journal_mode=WAL;")
_conn.execute("PRAGMA busy_timeout=5000;")

db_lock = threading.RLock()
_local = threading.local()


def get_local_cursor():
    if not hasattr(_local, "cursor"):
        _local.cursor = _conn.cursor()
    return _local.cursor


class ThreadSafeCursor:
    def execute(self, *args, **kwargs):
        with db_lock:
            return get_local_cursor().execute(*args, **kwargs)

    def executemany(self, *args, **kwargs):
        with db_lock:
            return get_local_cursor().executemany(*args, **kwargs)

    def fetchone(self):
        with db_lock:
            return get_local_cursor().fetchone()

    def fetchall(self):
        with db_lock:
            return get_local_cursor().fetchall()

    def fetchmany(self, size=None):
        with db_lock:
            return get_local_cursor().fetchmany(size)

    @property
    def lastrowid(self):
        return get_local_cursor().lastrowid

    @property
    def rowcount(self):
        return get_local_cursor().rowcount

    @property
    def description(self):
        return get_local_cursor().description


class ThreadSafeConn:
    def commit(self):
        with db_lock:
            _conn.commit()

    def rollback(self):
        with db_lock:
            _conn.rollback()

    def close(self):
        with db_lock:
            _conn.close()


cursor = ThreadSafeCursor()
conn = ThreadSafeConn()


def init_db():
    with db_lock:
        cursor.execute(
            """CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                join_date TEXT,
                cred_creative INTEGER DEFAULT 10,
                cred_ai INTEGER DEFAULT 10,
                cred_video INTEGER DEFAULT 10,
                cred_tools INTEGER DEFAULT 10,
                is_pro INTEGER DEFAULT 0,
                pro_until TEXT DEFAULT NULL,
                referred_by INTEGER,
                ops_count INTEGER DEFAULT 0,
                lang TEXT DEFAULT NULL,
                is_admin INTEGER DEFAULT 0,
                last_daily TEXT DEFAULT NULL
            )"""
        )

        migrations = [
            "ALTER TABLE users ADD COLUMN cred_creative INTEGER DEFAULT 10",
            "ALTER TABLE users ADD COLUMN cred_ai INTEGER DEFAULT 10",
            "ALTER TABLE users ADD COLUMN cred_video INTEGER DEFAULT 10",
            "ALTER TABLE users ADD COLUMN cred_tools INTEGER DEFAULT 10",
            "ALTER TABLE users ADD COLUMN is_pro INTEGER DEFAULT 0",
            "ALTER TABLE users ADD COLUMN pro_until TEXT DEFAULT NULL",
            "ALTER TABLE users ADD COLUMN referred_by INTEGER",
            "ALTER TABLE users ADD COLUMN ops_count INTEGER DEFAULT 0",
            "ALTER TABLE users ADD COLUMN lang TEXT DEFAULT NULL",
            "ALTER TABLE users ADD COLUMN is_admin INTEGER DEFAULT 0",
            "ALTER TABLE users ADD COLUMN last_daily TEXT DEFAULT NULL",
            "ALTER TABLE users ADD COLUMN last_spin TEXT DEFAULT NULL",
            "ALTER TABLE users ADD COLUMN daily_streak INTEGER DEFAULT 0",
            "ALTER TABLE users ADD COLUMN pro_nudge_sent INTEGER DEFAULT 0",
            "ALTER TABLE users ADD COLUMN partner_balance_stars INTEGER DEFAULT 0",
            "ALTER TABLE users ADD COLUMN partner_earned_total INTEGER DEFAULT 0",
            "ALTER TABLE users ADD COLUMN cpa_parser_until TEXT DEFAULT NULL",
        ]
        for sql in migrations:
            try:
                cursor.execute(sql)
            except sqlite3.OperationalError:
                pass

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                username TEXT,
                message TEXT,
                status TEXT,
                admin_reply TEXT
            )"""
        )

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS payments (
                invoice_id TEXT PRIMARY KEY,
                user_id INTEGER,
                amount TEXT,
                created_at TEXT
            )"""
        )

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS promocodes (
                code TEXT PRIMARY KEY,
                reward_type TEXT NOT NULL,
                reward_value INTEGER NOT NULL,
                max_uses INTEGER DEFAULT 100,
                used_count INTEGER DEFAULT 0,
                created_at TEXT
            )"""
        )

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS promo_redemptions (
                code TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                redeemed_at TEXT,
                PRIMARY KEY (code, user_id)
            )"""
        )

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS campaigns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                offer TEXT NOT NULL,
                geo TEXT DEFAULT 'RU',
                source TEXT DEFAULT 'FB',
                spend REAL DEFAULT 0.0,
                leads INTEGER DEFAULT 0,
                payout REAL DEFAULT 0.0,
                commission_pct REAL DEFAULT 0.0,
                tax_pct REAL DEFAULT 0.0,
                note TEXT DEFAULT '',
                created_at TEXT
            )"""
        )

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                summary TEXT DEFAULT '',
                download_url TEXT DEFAULT '',
                created_at TEXT
            )"""
        )

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS user_quests (
                user_id INTEGER NOT NULL,
                quest_id TEXT NOT NULL,
                claimed_at TEXT,
                PRIMARY KEY (user_id, quest_id)
            )"""
        )

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS published_releases (
                version TEXT PRIMARY KEY,
                title TEXT,
                published_at TEXT,
                channel_msg_id INTEGER DEFAULT 0,
                users_sent INTEGER DEFAULT 0
            )"""
        )

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS bot_settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )"""
        )

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS keitaro_configs (
                user_id INTEGER PRIMARY KEY,
                base_url TEXT NOT NULL,
                api_key TEXT NOT NULL,
                postback_token TEXT UNIQUE NOT NULL,
                notify_leads INTEGER DEFAULT 1,
                updated_at TEXT
            )"""
        )

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS keitaro_postbacks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                subid TEXT,
                status TEXT,
                payout REAL DEFAULT 0.0,
                currency TEXT DEFAULT 'USD',
                campaign TEXT DEFAULT '',
                offer TEXT DEFAULT '',
                country TEXT DEFAULT '',
                created_at TEXT
            )"""
        )

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS keitaro_guard (
                user_id INTEGER PRIMARY KEY,
                enabled INTEGER DEFAULT 0,
                max_spend_zero_leads REAL DEFAULT 50.0,
                min_roi_alert REAL DEFAULT -30.0,
                check_domains INTEGER DEFAULT 1,
                daily_digest INTEGER DEFAULT 1,
                last_digest_date TEXT DEFAULT ''
            )"""
        )

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS teams (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                owner_id INTEGER NOT NULL,
                invite_code TEXT UNIQUE NOT NULL,
                created_at TEXT
            )"""
        )

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS team_members (
                team_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                role TEXT DEFAULT 'buyer',
                joined_at TEXT,
                PRIMARY KEY (team_id, user_id)
            )"""
        )

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS team_assets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                team_id INTEGER NOT NULL,
                author_id INTEGER NOT NULL,
                author_name TEXT,
                title TEXT NOT NULL,
                note TEXT DEFAULT '',
                download_url TEXT DEFAULT '',
                created_at TEXT
            )"""
        )

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS domain_monitors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                url TEXT NOT NULL,
                last_status TEXT DEFAULT 'pending',
                last_code INTEGER DEFAULT 0,
                ssl_days INTEGER DEFAULT -1,
                kt_json TEXT DEFAULT '',
                last_checked TEXT DEFAULT '',
                created_at TEXT
            )"""
        )
        try:
            cursor.execute("ALTER TABLE domain_monitors ADD COLUMN kt_json TEXT DEFAULT ''")
        except Exception:
            pass

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS server_monitors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                host TEXT NOT NULL,
                port INTEGER NOT NULL,
                label TEXT DEFAULT '',
                last_status TEXT DEFAULT 'pending',
                ping_ms INTEGER DEFAULT 0,
                last_checked TEXT DEFAULT '',
                created_at TEXT
            )"""
        )

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT DEFAULT ''
            )"""
        )

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS manual_payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT DEFAULT '',
                plan_key TEXT NOT NULL,
                plan_title TEXT DEFAULT '',
                network TEXT DEFAULT 'TRC20',
                amount_usdt REAL DEFAULT 0,
                exact_amount TEXT DEFAULT '',
                wallet TEXT DEFAULT '',
                txid TEXT DEFAULT '',
                status TEXT DEFAULT 'pending',
                created_at TEXT,
                reviewed_at TEXT DEFAULT ''
            )"""
        )

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS partner_payouts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                stars_amount INTEGER NOT NULL,
                target TEXT DEFAULT '',
                currency TEXT DEFAULT 'STARS',
                payout_amount_text TEXT DEFAULT '',
                status TEXT DEFAULT 'pending',
                created_at TEXT
            )"""
        )
        for _pp_col in (
            "ALTER TABLE partner_payouts ADD COLUMN currency TEXT DEFAULT 'STARS'",
            "ALTER TABLE partner_payouts ADD COLUMN payout_amount_text TEXT DEFAULT ''",
        ):
            try:
                cursor.execute(_pp_col)
            except Exception:
                pass

        cursor.execute(
            """CREATE TABLE IF NOT EXISTS parser_licenses (
                kid TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                tier TEXT NOT NULL,
                key_str TEXT NOT NULL,
                exp_ts INTEGER DEFAULT 0,
                expires_label TEXT DEFAULT '',
                hwid TEXT DEFAULT '',
                revoked INTEGER DEFAULT 0,
                created_at TEXT
            )"""
        )
        conn.commit()


def is_user_admin(user_id: int) -> bool:
    if user_id == ADMIN_ID:
        return True
    try:
        with db_lock:
            cursor.execute("SELECT is_admin FROM users WHERE user_id = ?", (user_id,))
            res = cursor.fetchone()
            return bool(res and res[0] == 1)
    except Exception as e:
        logger.error("Admin check failed for %s: %s", user_id, e)
        return False


def is_user_pro(user_id: int) -> bool:
    with db_lock:
        cursor.execute("SELECT is_pro, pro_until FROM users WHERE user_id = ?", (user_id,))
        res = cursor.fetchone()
        if not res or res[0] != 1:
            return False
        pro_until = res[1]
        if not pro_until or str(pro_until).strip().lower() == "lifetime":
            return True
        try:
            expiry = datetime.strptime(str(pro_until).strip(), "%Y-%m-%d %H:%M")
            if datetime.now() <= expiry:
                return True
            cursor.execute("UPDATE users SET is_pro = 0 WHERE user_id = ?", (user_id,))
            conn.commit()
            return False
        except ValueError:
            return True


def get_pro_until(user_id: int) -> str | None:
    with db_lock:
        cursor.execute("SELECT pro_until FROM users WHERE user_id = ?", (user_id,))
        res = cursor.fetchone()
        return res[0] if res else None


def grant_pro(user_id: int, days: int = 30) -> str:
    """Выдаёт или продлевает PRO (days <= 0 -> PRO ∞ НАВСЕГДА)."""
    now = datetime.now()
    with db_lock:
        cursor.execute(
            "INSERT OR IGNORE INTO users (user_id, join_date) VALUES (?, ?)",
            (user_id, now.strftime("%Y-%m-%d %H:%M")),
        )
        if days <= 0:
            cursor.execute(
                "UPDATE users SET is_pro = 1, pro_until = 'lifetime' WHERE user_id = ?",
                (user_id,),
            )
            conn.commit()
            return "∞ НАВСЕГДА"

        cursor.execute("SELECT is_pro, pro_until FROM users WHERE user_id = ?", (user_id,))
        res = cursor.fetchone()
        base = now
        if res and res[0] == 1 and res[1]:
            if str(res[1]).strip().lower() == "lifetime":
                return "∞ НАВСЕГДА"
            try:
                cur_exp = datetime.strptime(str(res[1]).strip(), "%Y-%m-%d %H:%M")
                if cur_exp > now:
                    base = cur_exp
            except ValueError:
                pass
        new_expiry = (base + timedelta(days=days)).strftime("%Y-%m-%d %H:%M")
        cursor.execute(
            "UPDATE users SET is_pro = 1, pro_until = ? WHERE user_id = ?",
            (new_expiry, user_id),
        )
        conn.commit()
    return new_expiry


def revoke_pro(user_id: int) -> bool:
    """Снимает статус PRO у пользователя."""
    with db_lock:
        cursor.execute("UPDATE users SET is_pro = 0, pro_until = NULL WHERE user_id = ?", (user_id,))
        changed = cursor.rowcount > 0
        conn.commit()
        return changed


def find_user_id_by_query(raw: str) -> int | None:
    """Находит user_id по числовому ID или по @username в таблице users."""
    q = (raw or "").strip()
    if not q:
        return None
    if q.isdigit():
        return int(q)
    uname = q.lstrip("@").lower()
    if not uname:
        return None
    with db_lock:
        cursor.execute("SELECT user_id FROM users WHERE LOWER(COALESCE(username, '')) = ? LIMIT 1", (uname,))
        row = cursor.fetchone()
        return int(row[0]) if row else None


def get_pro_users() -> list[dict]:
    """Возвращает список всех активных PRO-пользователей (сортировка: Навсегда сверху, далее по дате)."""
    now = datetime.now()
    out: list[dict] = []
    expired_ids: list[int] = []
    with db_lock:
        cursor.execute(
            """SELECT user_id, username, first_name, join_date, pro_until,
                      COALESCE(ops_count, 0), COALESCE(is_admin, 0), cpa_parser_until
               FROM users
               WHERE is_pro = 1
               ORDER BY CASE WHEN LOWER(COALESCE(pro_until, '')) = 'lifetime' OR pro_until IS NULL THEN 0 ELSE 1 END,
                        pro_until DESC, ops_count DESC"""
        )
        rows = cursor.fetchall()
        for r in rows:
            uid, uname, fname, jdate, p_until, ops, is_adm, parser_until = r
            raw_u = (str(p_until).strip() if p_until is not None else "")
            is_life = (not raw_u) or raw_u.lower() == "lifetime"
            days_left = 99999
            until_label = "∞ НАВСЕГДА"
            if not is_life:
                try:
                    exp_dt = datetime.strptime(raw_u, "%Y-%m-%d %H:%M")
                    if now > exp_dt:
                        expired_ids.append(uid)
                        continue
                    days_left = max(1, int(((exp_dt - now).total_seconds() + 86399) // 86400))
                    until_label = f"{raw_u[:10]} ({days_left}д)"
                except ValueError:
                    is_life = True
                    until_label = "∞ НАВСЕГДА"
            out.append({
                "user_id": uid,
                "username": uname or "",
                "first_name": fname or "User",
                "join_date": jdate or "—",
                "pro_until": raw_u or "lifetime",
                "until_label": until_label,
                "is_lifetime": is_life,
                "days_left": days_left,
                "ops_count": int(ops or 0),
                "is_admin": bool(is_adm),
                "has_parser": bool(parser_until) or bool(is_adm),
            })
        if expired_ids:
            for euid in expired_ids:
                cursor.execute("UPDATE users SET is_pro = 0 WHERE user_id = ?", (euid,))
            conn.commit()
    return out


def export_pro_users_csv(path: str) -> tuple[str, int]:
    """Экспортирует таблицу всех активных PRO-пользователей в Excel CSV (UTF-8 BOM)."""
    users = get_pro_users()
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["#", "User ID", "Username", "Имя", "Срок PRO", "Навсегда", "Операций", "Парсер VIP", "Дата рег."])
        for idx, u in enumerate(users, 1):
            w.writerow([
                idx,
                u["user_id"],
                f"@{u['username']}" if u["username"] else "—",
                u["first_name"],
                "∞ НАВСЕГДА" if u["is_lifetime"] else u["pro_until"],
                "Да" if u["is_lifetime"] else "Нет",
                u["ops_count"],
                "Да" if u["has_parser"] else "Нет",
                u["join_date"],
            ])
    return path, len(users)


def has_cpa_parser_access(user_id: int) -> bool:
    """Отдельный платный VIP-аддон «Парсер CPA-Чатов» (обычный PRO его НЕ открывает; админу всегда доступен)."""
    if is_user_admin(user_id):
        return True
    with db_lock:
        cursor.execute("SELECT cpa_parser_until FROM users WHERE user_id = ?", (user_id,))
        res = cursor.fetchone()
        if not res or not res[0]:
            return False
        val = str(res[0]).strip()
        if val.lower() == "lifetime":
            return True
        try:
            expiry = datetime.strptime(val, "%Y-%m-%d %H:%M")
            return datetime.now() <= expiry
        except ValueError:
            return False


def get_cpa_parser_status(user_id: int) -> dict:
    if is_user_admin(user_id):
        return {"has_access": True, "until": "НАВСЕГДА (ADMIN)", "is_lifetime": True}
    with db_lock:
        cursor.execute("SELECT cpa_parser_until FROM users WHERE user_id = ?", (user_id,))
        res = cursor.fetchone()
        val = str(res[0]).strip() if res and res[0] else ""
    if not val:
        return {"has_access": False, "until": None, "is_lifetime": False}
    if val.lower() == "lifetime":
        return {"has_access": True, "until": "НАВСЕГДА", "is_lifetime": True}
    try:
        expiry = datetime.strptime(val, "%Y-%m-%d %H:%M")
        active = datetime.now() <= expiry
        return {"has_access": active, "until": val if active else None, "is_lifetime": False}
    except ValueError:
        return {"has_access": False, "until": None, "is_lifetime": False}


def grant_cpa_parser_access(user_id: int, days: int = 30) -> str:
    """Выдаёт/продлевает отдельный VIP-доступ к Парсеру CPA-Чатов (days <= 0 -> НАВСЕГДА)."""
    now = datetime.now()
    with db_lock:
        cursor.execute(
            "INSERT OR IGNORE INTO users (user_id, join_date) VALUES (?, ?)",
            (user_id, now.strftime("%Y-%m-%d %H:%M")),
        )
        if days <= 0:
            cursor.execute("UPDATE users SET cpa_parser_until = 'lifetime' WHERE user_id = ?", (user_id,))
            conn.commit()
            return "НАВСЕГДА"
        cursor.execute("SELECT cpa_parser_until FROM users WHERE user_id = ?", (user_id,))
        res = cursor.fetchone()
        base = now
        if res and res[0]:
            val = str(res[0]).strip()
            if val.lower() == "lifetime":
                return "НАВСЕГДА"
            try:
                cur_exp = datetime.strptime(val, "%Y-%m-%d %H:%M")
                if cur_exp > now:
                    base = cur_exp
            except ValueError:
                pass
        new_expiry = (base + timedelta(days=days)).strftime("%Y-%m-%d %H:%M")
        cursor.execute("UPDATE users SET cpa_parser_until = ? WHERE user_id = ?", (new_expiry, user_id))
        conn.commit()
    return new_expiry


def save_parser_license(
    kid: str,
    user_id: int,
    tier: str,
    key_str: str,
    exp_ts: int,
    expires_label: str,
) -> None:
    with db_lock:
        cursor.execute(
            """INSERT OR REPLACE INTO parser_licenses
               (kid, user_id, tier, key_str, exp_ts, expires_label, hwid, revoked, created_at)
               VALUES (?, ?, ?, ?, ?, ?, '', 0, ?)""",
            (kid, int(user_id), tier, key_str, int(exp_ts), expires_label, datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        conn.commit()


def get_user_latest_license(user_id: int) -> dict | None:
    with db_lock:
        cursor.execute(
            """SELECT kid, tier, key_str, exp_ts, expires_label, hwid, revoked, created_at
               FROM parser_licenses
               WHERE user_id = ? AND revoked = 0
               ORDER BY created_at DESC, rowid DESC LIMIT 1""",
            (int(user_id),),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return {
            "kid": row[0],
            "tier": row[1],
            "key": row[2],
            "exp_ts": row[3],
            "expires_label": row[4],
            "hwid": row[5] or "",
            "revoked": bool(row[6]),
            "created_at": row[7] or "",
        }


def revoke_parser_license(kid: str) -> bool:
    with db_lock:
        cursor.execute("UPDATE parser_licenses SET revoked = 1 WHERE kid = ?", (kid.strip().upper(),))
        changed = cursor.rowcount > 0
        conn.commit()
        return changed


def check_license_online_db(kid: str, hwid: str = "") -> tuple[bool, str]:
    """Проверяет отзыв ключа (revoked) и привязывает HWID для не-ADMIN лицензий."""
    with db_lock:
        cursor.execute(
            "SELECT tier, hwid, revoked FROM parser_licenses WHERE kid = ?",
            (kid.strip().upper(),),
        )
        row = cursor.fetchone()
        if not row:
            # Если ключ выдан офлайн/на другом инстансе — доверяем Ed25519 подписи
            return True, "ok"
        tier, bound_hwid, revoked = row[0], (row[1] or ""), int(row[2] or 0)
        if revoked:
            return False, "Лицензия отозвана администратором"
        if tier == "ADMIN":
            return True, "admin_ok"
        if hwid:
            if not bound_hwid:
                cursor.execute("UPDATE parser_licenses SET hwid = ? WHERE kid = ?", (hwid, kid.strip().upper()))
                conn.commit()
            elif bound_hwid != hwid:
                return False, f"Ключ уже активирован на другом ПК ({bound_hwid})"
        return True, "ok"


def add_credits_all(user_id: int, amount: int) -> None:
    with db_lock:
        cursor.execute(
            "INSERT OR IGNORE INTO users (user_id, join_date) VALUES (?, ?)",
            (user_id, datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        cursor.execute(
            """UPDATE users
               SET cred_creative = cred_creative + ?,
                   cred_ai = cred_ai + ?,
                   cred_video = cred_video + ?,
                   cred_tools = cred_tools + ?
               WHERE user_id = ?""",
            (amount, amount, amount, amount, user_id),
        )
        conn.commit()


# --- ЕЖЕДНЕВНЫЙ БОНУС ---

def claim_daily_bonus(user_id: int, bonus_amount: int = 2) -> tuple[bool, str]:
    """Выдает +2 кредита во все разделы раз в 24 часа."""
    now = datetime.now()
    with db_lock:
        cursor.execute("SELECT last_daily FROM users WHERE user_id = ?", (user_id,))
        res = cursor.fetchone()
        if res and res[0]:
            try:
                last_dt = datetime.strptime(res[0], "%Y-%m-%d %H:%M")
                diff = now - last_dt
                if diff < timedelta(hours=24):
                    rem = timedelta(hours=24) - diff
                    hours = rem.seconds // 3600
                    mins = (rem.seconds % 3600) // 60
                    return False, f"⏳ Следующий бонус будет доступен через <b>{hours}ч {mins}м</b>."
            except ValueError:
                pass

        add_credits_all(user_id, bonus_amount)
        cursor.execute(
            "UPDATE users SET last_daily = ? WHERE user_id = ?",
            (now.strftime("%Y-%m-%d %H:%M"), user_id),
        )
        conn.commit()
    return True, f"🎁 Ежедневный бонус получен! Начислено <b>+{bonus_amount}</b> кредита во все разделы."


# --- КОЛЕСО ФОРТУНЫ (1 РАЗ В 24 ЧАСА) ---

WHEEL_SEGMENTS = [
    {"id": 0, "label": "+2 кредита", "type": "credits", "value": 2, "weight": 30},
    {"id": 1, "label": "+3 кредита", "type": "credits", "value": 3, "weight": 26},
    {"id": 2, "label": "+5 кредитов", "type": "credits", "value": 5, "weight": 20},
    {"id": 3, "label": "+10 кредитов", "type": "credits", "value": 10, "weight": 12},
    {"id": 4, "label": "+20 кредитов", "type": "credits", "value": 20, "weight": 7},
    {"id": 5, "label": "💎 1 день PRO!", "type": "pro", "value": 1, "weight": 5},
]


def spin_fortune_wheel(user_id: int) -> dict:
    """Крутит колесо фортуны раз в 24 часа, считает серию дней и начисляет приз."""
    import random

    now = datetime.now()
    with db_lock:
        cursor.execute("SELECT last_spin, COALESCE(daily_streak, 0) FROM users WHERE user_id = ?", (user_id,))
        res = cursor.fetchone()
        streak = 1
        if res and res[0]:
            try:
                last_dt = datetime.strptime(res[0], "%Y-%m-%d %H:%M")
                diff = now - last_dt
                if diff < timedelta(hours=24):
                    rem = timedelta(hours=24) - diff
                    h = rem.seconds // 3600
                    m = (rem.seconds % 3600) // 60
                    return {
                        "ok": False,
                        "message": f"⏳ Следующий спин колеса через {h}ч {m}м!",
                        "streak": res[1] or 0,
                    }
                streak = (res[1] or 0) + 1 if diff <= timedelta(hours=48) else 1
            except ValueError:
                streak = 1

        weights = [s["weight"] for s in WHEEL_SEGMENTS]
        prize = random.choices(WHEEL_SEGMENTS, weights=weights, k=1)[0]

        if prize["type"] == "pro":
            exp = grant_pro(user_id, days=prize["value"])
            msg = f"🎉 ДЖЕКПОТ! Выпал {prize['label']} (активен до {exp})! Серия: {streak} дн."
        else:
            bonus = prize["value"] + (1 if streak >= 3 else 0)
            add_credits_all(user_id, bonus)
            extra = " (+1 за серию 🔥)" if streak >= 3 else ""
            msg = f"🎉 Выигрыш: +{bonus} кредитов во все разделы{extra}! Серия: {streak} дн."

        cursor.execute(
            "UPDATE users SET last_spin = ?, daily_streak = ? WHERE user_id = ?",
            (now.strftime("%Y-%m-%d %H:%M"), streak, user_id),
        )
        conn.commit()
    return {
        "ok": True,
        "segment_id": prize["id"],
        "label": prize["label"],
        "message": msg,
        "streak": streak,
    }


# --- ПРОМОКОДЫ ---

def create_promocode(code: str, reward_type: str, reward_value: int, max_uses: int = 100) -> bool:
    code = code.strip().upper()
    if reward_type not in ("credits", "pro") or reward_value <= 0 or max_uses <= 0 or not code:
        return False
    with db_lock:
        cursor.execute(
            """INSERT OR REPLACE INTO promocodes (code, reward_type, reward_value, max_uses, used_count, created_at)
               VALUES (?, ?, ?, ?, 0, ?)""",
            (code, reward_type, reward_value, max_uses, datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        conn.commit()
    return True


def list_promocodes() -> list[tuple]:
    with db_lock:
        cursor.execute(
            "SELECT code, reward_type, reward_value, used_count, max_uses FROM promocodes ORDER BY created_at DESC LIMIT 20"
        )
        return cursor.fetchall()


def redeem_promocode(user_id: int, raw_code: str) -> tuple[bool, str]:
    code = raw_code.strip().upper()
    with db_lock:
        cursor.execute(
            "SELECT reward_type, reward_value, max_uses, used_count FROM promocodes WHERE code = ?",
            (code,),
        )
        row = cursor.fetchone()
        if not row:
            return False, "❌ Промокод не найден или введен с ошибкой."

        reward_type, reward_value, max_uses, used_count = row
        if used_count >= max_uses:
            return False, "😔 Лимит активаций этого промокода уже исчерпан."

        cursor.execute(
            "SELECT 1 FROM promo_redemptions WHERE code = ? AND user_id = ?",
            (code, user_id),
        )
        if cursor.fetchone():
            return False, "⚠️ Ты уже активировал этот промокод ранее."

        cursor.execute(
            "INSERT INTO promo_redemptions (code, user_id, redeemed_at) VALUES (?, ?, ?)",
            (code, user_id, datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        cursor.execute("UPDATE promocodes SET used_count = used_count + 1 WHERE code = ?", (code,))
        conn.commit()

    if reward_type == "pro":
        expiry = grant_pro(user_id, days=reward_value)
        return True, f"🎉 Промокод <code>{code}</code> активирован!\n💎 Выдана подписка <b>Pro на {reward_value} дн.</b> (до {expiry})."
    else:
        add_credits_all(user_id, reward_value)
        return True, f"🎉 Промокод <code>{code}</code> активирован!\n🎁 Начислено <b>+{reward_value} кредитов</b> во все разделы!"


# --- ПЛАТЕЖИ ---

def is_invoice_used(invoice_id: str) -> bool:
    with db_lock:
        cursor.execute("SELECT 1 FROM payments WHERE invoice_id = ?", (str(invoice_id),))
        return cursor.fetchone() is not None


def mark_invoice_used(invoice_id: str, user_id: int, amount: str) -> None:
    with db_lock:
        cursor.execute(
            "INSERT OR IGNORE INTO payments (invoice_id, user_id, amount, created_at) VALUES (?, ?, ?, ?)",
            (str(invoice_id), user_id, str(amount), datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        conn.commit()


# --- КРЕДИТЫ ---

def get_credits(user_id: int, section: str) -> int:
    if section not in VALID_SECTIONS:
        raise ValueError(f"Unknown credits section: {section}")
    if is_user_admin(user_id) or is_user_pro(user_id):
        return 9999
    with db_lock:
        cursor.execute(f"SELECT cred_{section} FROM users WHERE user_id = ?", (user_id,))
        res = cursor.fetchone()
        return res[0] if res and res[0] is not None else 0


def spend_credit(user_id: int, section: str) -> None:
    if section not in VALID_SECTIONS:
        raise ValueError(f"Unknown credits section: {section}")
    with db_lock:
        if not is_user_admin(user_id) and not is_user_pro(user_id):
            cursor.execute(
                f"UPDATE users SET cred_{section} = MAX(0, cred_{section} - 1) WHERE user_id = ?",
                (user_id,),
            )
        cursor.execute("UPDATE users SET ops_count = COALESCE(ops_count, 0) + 1 WHERE user_id = ?", (user_id,))
        conn.commit()


def check_credits(user_id: int, section: str, message=None) -> bool:
    if is_user_admin(user_id):
        return True
    if get_credits(user_id, section) <= 0:
        if message:
            bot.reply_to(
                message,
                "❌ Лимиты этого раздела исчерпаны.\n"
                "🎁 Забери <b>ежедневный бонус</b> в «👤 Профиль», введи промокод, пригласи друга (+10 кредитов) или оформи <b>💎 Pro</b>!",
                parse_mode="HTML",
            )
        return False
    return True


# --- СТАТИСТИКА И ЭКСПОРТ ---

def get_stats():
    with db_lock:
        cursor.execute("SELECT COUNT(*) FROM users")
        total_users = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM users WHERE is_pro = 1")
        total_pro = cursor.fetchone()[0]
        cursor.execute("SELECT SUM(ops_count) FROM users")
        total_ops = cursor.fetchone()[0] or 0
        cursor.execute("SELECT COUNT(*) FROM tickets WHERE status = 'open'")
        open_tickets = cursor.fetchone()[0]
    return total_users, total_pro, total_ops, open_tickets


def get_detailed_stats() -> dict:
    now = datetime.now()
    day_ago = (now - timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
    week_ago = (now - timedelta(days=7)).strftime("%Y-%m-%d %H:%M")
    with db_lock:
        total_users, total_pro, total_ops, open_tickets = get_stats()
        cursor.execute("SELECT COUNT(*) FROM users WHERE join_date >= ?", (day_ago,))
        new_24h = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM users WHERE join_date >= ?", (week_ago,))
        new_7d = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM promocodes")
        promos_count = cursor.fetchone()[0]
        cursor.execute(
            "SELECT first_name, username, user_id, COALESCE(ops_count, 0) FROM users ORDER BY ops_count DESC LIMIT 5"
        )
        top_users = cursor.fetchall()
    return {
        "total_users": total_users,
        "total_pro": total_pro,
        "total_ops": total_ops,
        "open_tickets": open_tickets,
        "new_24h": new_24h,
        "new_7d": new_7d,
        "promos_count": promos_count,
        "top_users": top_users,
    }


def export_users_csv() -> io.BytesIO:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "user_id",
            "username",
            "first_name",
            "join_date",
            "is_pro",
            "pro_until",
            "is_admin",
            "ops_count",
            "cred_creative",
            "cred_ai",
            "cred_video",
            "cred_tools",
            "referred_by",
            "lang",
        ]
    )
    with db_lock:
        cursor.execute(
            """SELECT user_id, username, first_name, join_date, is_pro, pro_until, is_admin,
                      ops_count, cred_creative, cred_ai, cred_video, cred_tools, referred_by, lang
               FROM users ORDER BY join_date DESC"""
        )
        for row in cursor.fetchall():
            writer.writerow(row)
    bio = io.BytesIO(buf.getvalue().encode("utf-8-sig"))
    bio.name = f"users_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
    return bio


# --- ПРОФИТ-ТРЕКЕР СВЯЗОК (MEDIA BUYER OS v6.0) ---

def add_campaign(
    user_id: int,
    offer: str,
    geo: str,
    source: str,
    spend: float,
    leads: int,
    payout: float,
    commission_pct: float = 0.0,
    tax_pct: float = 0.0,
    note: str = "",
) -> int:
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    with db_lock:
        cursor.execute(
            """INSERT INTO campaigns
               (user_id, offer, geo, source, spend, leads, payout, commission_pct, tax_pct, note, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (user_id, offer[:80], geo[:20], source[:20], float(spend), int(leads), float(payout), float(commission_pct), float(tax_pct), note[:160], now),
        )
        conn.commit()
        return int(cursor.lastrowid)


def list_campaigns(user_id: int, limit: int = 50) -> list[dict]:
    with db_lock:
        cursor.execute(
            """SELECT id, offer, geo, source, spend, leads, payout, commission_pct, tax_pct, note, created_at
               FROM campaigns WHERE user_id = ? ORDER BY id DESC LIMIT ?""",
            (user_id, limit),
        )
        rows = cursor.fetchall()
    out = []
    for r in rows:
        cid, offer, geo, source, spend, leads, payout, comm, tax, note, created_at = r
        gross_spend = spend * (1.0 + (comm + tax) / 100.0)
        revenue = leads * payout
        profit = revenue - gross_spend
        roi = (profit / gross_spend * 100.0) if gross_spend > 0 else 0.0
        cpa = (gross_spend / leads) if leads > 0 else 0.0
        verdict = "scale" if roi >= 25 else ("hold" if roi >= 0 else "stop")
        out.append({
            "id": cid,
            "offer": offer,
            "geo": geo,
            "source": source,
            "spend": round(spend, 2),
            "gross_spend": round(gross_spend, 2),
            "leads": leads,
            "payout": round(payout, 2),
            "revenue": round(revenue, 2),
            "profit": round(profit, 2),
            "roi": round(roi, 1),
            "cpa": round(cpa, 2),
            "commission_pct": comm,
            "tax_pct": tax,
            "note": note,
            "verdict": verdict,
            "created_at": created_at,
        })
    return out


def delete_campaign(user_id: int, cid: int) -> bool:
    with db_lock:
        cursor.execute("DELETE FROM campaigns WHERE id = ? AND user_id = ?", (cid, user_id))
        deleted = cursor.rowcount > 0
        conn.commit()
        return deleted


# --- МОИ ПРОЕКТЫ (ИСТОРИЯ ГЕНЕРАЦИЙ) ---

def log_project(user_id: int, kind: str, title: str, summary: str = "", download_url: str = "") -> int:
    if not user_id:
        return 0
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    with db_lock:
        cursor.execute(
            "INSERT INTO projects (user_id, kind, title, summary, download_url, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, kind[:30], title[:100], summary[:300], download_url[:240], now),
        )
        # Оставляем максимум 40 последних записей на юзера
        cursor.execute(
            """DELETE FROM projects WHERE user_id = ? AND id NOT IN (
                SELECT id FROM projects WHERE user_id = ? ORDER BY id DESC LIMIT 40
            )""",
            (user_id, user_id),
        )
        conn.commit()
        return int(cursor.lastrowid)


def list_projects(user_id: int, limit: int = 25) -> list[dict]:
    with db_lock:
        cursor.execute(
            "SELECT id, kind, title, summary, download_url, created_at FROM projects WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        )
        rows = cursor.fetchall()
    return [
        {
            "id": r[0],
            "kind": r[1],
            "title": r[2],
            "summary": r[3],
            "download_url": r[4],
            "created_at": r[5],
        }
        for r in rows
    ]


# --- QUEST HUB & ЛИДЕРБОРД ---

QUEST_DEFINITIONS = [
    {"id": "ops_3", "title": "Первые 3 запуска", "desc": "Сделай 3 любые генерации в Студии", "target": 3, "metric": "ops", "reward_type": "credits", "reward_val": 5, "reward_label": "+5 кредитов"},
    {"id": "ops_15", "title": "Машина трафика", "desc": "Выполни 15 операций в MetaBreaker", "target": 15, "metric": "ops", "reward_type": "credits", "reward_val": 12, "reward_label": "+12 кредитов"},
    {"id": "ops_50", "title": "Масштаб связок", "desc": "Выполни 50 операций в MetaBreaker", "target": 50, "metric": "ops", "reward_type": "credits", "reward_val": 20, "reward_label": "+20 кредитов"},
    {"id": "ref_1", "title": "Приведи коллегу", "desc": "Пригласи 1 друга по реферальной ссылке", "target": 1, "metric": "refs", "reward_type": "credits", "reward_val": 10, "reward_label": "+10 кредитов"},
    {"id": "ref_3", "title": "Амбассадор баеров", "desc": "Пригласи 3 друзей — забери PRO", "target": 3, "metric": "refs", "reward_type": "pro", "reward_val": 3, "reward_label": "3 дня PRO"},
    {"id": "streak_3", "title": "Серия 3 дня", "desc": "Крути рулетку 3 дня подряд", "target": 3, "metric": "streak", "reward_type": "pro", "reward_val": 1, "reward_label": "1 день PRO"},
]


def _get_user_quest_metrics(user_id: int) -> dict:
    with db_lock:
        cursor.execute("SELECT COALESCE(ops_count, 0), COALESCE(daily_streak, 0) FROM users WHERE user_id = ?", (user_id,))
        row = cursor.fetchone() or (0, 0)
        cursor.execute("SELECT COUNT(*) FROM users WHERE referred_by = ?", (user_id,))
        refs = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM campaigns WHERE user_id = ?", (user_id,))
        camps = cursor.fetchone()[0]
        cursor.execute("SELECT quest_id FROM user_quests WHERE user_id = ?", (user_id,))
        claimed = {r[0] for r in cursor.fetchall()}
    return {"ops": row[0], "streak": row[1], "refs": refs, "campaigns": camps, "claimed": claimed}


def get_quests_status(user_id: int) -> list[dict]:
    m = _get_user_quest_metrics(user_id)
    res = []
    for q in QUEST_DEFINITIONS:
        cur = min(q["target"], int(m.get(q["metric"], 0)))
        is_claimed = q["id"] in m["claimed"]
        res.append({
            "id": q["id"],
            "title": q["title"],
            "desc": q["desc"],
            "progress": cur,
            "target": q["target"],
            "ready": cur >= q["target"] and not is_claimed,
            "claimed": is_claimed,
            "reward_label": q["reward_label"],
        })
    return res


def claim_quest(user_id: int, quest_id: str) -> tuple[bool, str]:
    q = next((x for x in QUEST_DEFINITIONS if x["id"] == quest_id), None)
    if not q:
        return False, "Квест не найден"
    m = _get_user_quest_metrics(user_id)
    if quest_id in m["claimed"]:
        return False, "Награда за этот квест уже получена!"
    if int(m.get(q["metric"], 0)) < q["target"]:
        return False, f"Квест ещё не выполнен ({m.get(q['metric'], 0)}/{q['target']})"
    with db_lock:
        cursor.execute(
            "INSERT OR IGNORE INTO user_quests (user_id, quest_id, claimed_at) VALUES (?, ?, ?)",
            (user_id, quest_id, datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        conn.commit()
    if q["reward_type"] == "pro":
        exp = grant_pro(user_id, days=q["reward_val"])
        return True, f"🎉 Квест выполнен! Выдан PRO на {q['reward_val']} дн. (до {exp})!"
    add_credits_all(user_id, q["reward_val"])
    return True, f"🎉 Квест выполнен! Начислено +{q['reward_val']} кредитов во все разделы!"


def get_leaderboard(limit: int = 8) -> list[dict]:
    with db_lock:
        cursor.execute(
            """SELECT first_name, username, COALESCE(ops_count, 0), is_pro
               FROM users ORDER BY ops_count DESC LIMIT ?""",
            (limit,),
        )
        rows = cursor.fetchall()
    return [
        {
            "rank": i,
            "name": (r[0] or (f"@{r[1]}" if r[1] else "Баер"))[:18],
            "ops": r[2],
            "is_pro": bool(r[3]),
        }
        for i, r in enumerate(rows, 1)
    ]


# --- НАСТРОЙКИ И АВТО-ПУБЛИКАЦИЯ ОБНОВЛЕНИЙ (v7.0) ---

def get_setting(key: str, default: str = "") -> str:
    with db_lock:
        cursor.execute("SELECT value FROM bot_settings WHERE key = ?", (key,))
        row = cursor.fetchone()
    return row[0] if row and row[0] is not None else default


def set_setting(key: str, value: str) -> None:
    with db_lock:
        cursor.execute("INSERT OR REPLACE INTO bot_settings (key, value) VALUES (?, ?)", (key, str(value)))
        conn.commit()


def is_release_published(version: str) -> bool:
    with db_lock:
        cursor.execute("SELECT 1 FROM published_releases WHERE version = ?", (version,))
        return cursor.fetchone() is not None


def mark_release_published(version: str, title: str, channel_msg_id: int = 0, users_sent: int = 0) -> None:
    with db_lock:
        cursor.execute(
            """INSERT OR REPLACE INTO published_releases
               (version, title, published_at, channel_msg_id, users_sent)
               VALUES (?, ?, ?, ?, ?)""",
            (version, title[:140], datetime.now().strftime("%Y-%m-%d %H:%M"), int(channel_msg_id), int(users_sent)),
        )
        conn.commit()


def list_published_releases(limit: int = 10) -> list[dict]:
    with db_lock:
        cursor.execute(
            "SELECT version, title, published_at, channel_msg_id, users_sent FROM published_releases ORDER BY published_at DESC LIMIT ?",
            (limit,),
        )
        rows = cursor.fetchall()
    return [
        {"version": r[0], "title": r[1], "published_at": r[2], "channel_msg_id": r[3], "users_sent": r[4]}
        for r in rows
    ]


# --- ИНТЕГРАЦИЯ С KEITARO (КОНФИГ + S2S POSTBACK) ---

def save_keitaro_config(user_id: int, base_url: str, api_key: str, notify_leads: bool = True) -> dict:
    import secrets
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    clean_url = base_url.strip().rstrip("/")
    if clean_url and not clean_url.startswith(("http://", "https://")):
        clean_url = "https://" + clean_url
    with db_lock:
        cursor.execute("SELECT postback_token FROM keitaro_configs WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        token = row[0] if row and row[0] else secrets.token_urlsafe(12).replace("-", "").replace("_", "")[:16]
        cursor.execute(
            """INSERT OR REPLACE INTO keitaro_configs
               (user_id, base_url, api_key, postback_token, notify_leads, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (user_id, clean_url, api_key.strip(), token, 1 if notify_leads else 0, now),
        )
        conn.commit()
    return {"user_id": user_id, "base_url": clean_url, "api_key": api_key.strip(), "postback_token": token, "notify_leads": notify_leads, "updated_at": now}


def get_keitaro_config(user_id: int) -> dict | None:
    with db_lock:
        cursor.execute(
            "SELECT user_id, base_url, api_key, postback_token, notify_leads, updated_at FROM keitaro_configs WHERE user_id = ?",
            (user_id,),
        )
        r = cursor.fetchone()
    if not r:
        return None
    return {
        "user_id": r[0],
        "base_url": r[1],
        "api_key": r[2],
        "postback_token": r[3],
        "notify_leads": bool(r[4]),
        "updated_at": r[5],
    }


def get_keitaro_config_by_token(token: str) -> dict | None:
    with db_lock:
        cursor.execute(
            "SELECT user_id, base_url, api_key, postback_token, notify_leads, updated_at FROM keitaro_configs WHERE postback_token = ?",
            (token.strip(),),
        )
        r = cursor.fetchone()
    if not r:
        return None
    return {
        "user_id": r[0],
        "base_url": r[1],
        "api_key": r[2],
        "postback_token": r[3],
        "notify_leads": bool(r[4]),
        "updated_at": r[5],
    }


def ensure_keitaro_postback_token(user_id: int) -> str:
    cfg = get_keitaro_config(user_id)
    if cfg and cfg.get("postback_token"):
        return cfg["postback_token"]
    return save_keitaro_config(user_id, "", "", True)["postback_token"]


def log_keitaro_postback(
    user_id: int,
    subid: str,
    status: str,
    payout: float = 0.0,
    currency: str = "USD",
    campaign: str = "",
    offer: str = "",
    country: str = "",
) -> int:
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    with db_lock:
        cursor.execute(
            """INSERT INTO keitaro_postbacks
               (user_id, subid, status, payout, currency, campaign, offer, country, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (user_id, subid[:80], status[:30], float(payout), currency[:10], campaign[:80], offer[:80], country[:20], now),
        )
        cursor.execute(
            """DELETE FROM keitaro_postbacks WHERE user_id = ? AND id NOT IN (
                SELECT id FROM keitaro_postbacks WHERE user_id = ? ORDER BY id DESC LIMIT 60
            )""",
            (user_id, user_id),
        )
        conn.commit()
        return int(cursor.lastrowid)


def list_keitaro_postbacks(user_id: int, limit: int = 25) -> list[dict]:
    with db_lock:
        cursor.execute(
            """SELECT id, subid, status, payout, currency, campaign, offer, country, created_at
               FROM keitaro_postbacks WHERE user_id = ? ORDER BY id DESC LIMIT ?""",
            (user_id, limit),
        )
        rows = cursor.fetchall()
    return [
        {
            "id": r[0],
            "subid": r[1],
            "status": r[2],
            "payout": round(float(r[3] or 0), 2),
            "currency": r[4] or "USD",
            "campaign": r[5] or "",
            "offer": r[6] or "",
            "country": r[7] or "",
            "created_at": r[8],
        }
        for r in rows
    ]


# --- KEITARO AUTO-GUARD 24/7 (v8.0) ---

def save_keitaro_guard(
    user_id: int,
    enabled: bool,
    max_spend_zero_leads: float = 50.0,
    min_roi_alert: float = -30.0,
    check_domains: bool = True,
    daily_digest: bool = True,
) -> dict:
    with db_lock:
        cursor.execute("SELECT last_digest_date FROM keitaro_guard WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        last_d = row[0] if row else ""
        cursor.execute(
            """INSERT OR REPLACE INTO keitaro_guard
               (user_id, enabled, max_spend_zero_leads, min_roi_alert, check_domains, daily_digest, last_digest_date)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (user_id, 1 if enabled else 0, float(max_spend_zero_leads), float(min_roi_alert), 1 if check_domains else 0, 1 if daily_digest else 0, last_d),
        )
        conn.commit()
    return get_keitaro_guard(user_id)


def get_keitaro_guard(user_id: int) -> dict:
    with db_lock:
        cursor.execute(
            "SELECT enabled, max_spend_zero_leads, min_roi_alert, check_domains, daily_digest, last_digest_date FROM keitaro_guard WHERE user_id = ?",
            (user_id,),
        )
        r = cursor.fetchone()
    if not r:
        return {"enabled": False, "max_spend_zero_leads": 50.0, "min_roi_alert": -30.0, "check_domains": True, "daily_digest": True, "last_digest_date": ""}
    return {
        "enabled": bool(r[0]),
        "max_spend_zero_leads": float(r[1]),
        "min_roi_alert": float(r[2]),
        "check_domains": bool(r[3]),
        "daily_digest": bool(r[4]),
        "last_digest_date": r[5] or "",
    }


def list_active_guards() -> list[dict]:
    with db_lock:
        cursor.execute(
            """SELECT g.user_id, g.max_spend_zero_leads, g.min_roi_alert, g.check_domains, g.daily_digest, g.last_digest_date,
                      k.base_url, k.api_key
               FROM keitaro_guard g
               JOIN keitaro_configs k ON k.user_id = g.user_id
               WHERE g.enabled = 1 AND k.base_url != '' AND k.api_key != ''"""
        )
        rows = cursor.fetchall()
    return [
        {
            "user_id": r[0],
            "max_spend_zero_leads": float(r[1]),
            "min_roi_alert": float(r[2]),
            "check_domains": bool(r[3]),
            "daily_digest": bool(r[4]),
            "last_digest_date": r[5] or "",
            "base_url": r[6],
            "api_key": r[7],
        }
        for r in rows
    ]


def mark_guard_digest_sent(user_id: int, date_str: str) -> None:
    with db_lock:
        cursor.execute("UPDATE keitaro_guard SET last_digest_date = ? WHERE user_id = ?", (date_str, user_id))
        conn.commit()


# --- КОМАНДНЫЙ РЕЖИМ (TEAM SPACES v8.0) ---

def create_team(owner_id: int, name: str) -> dict:
    import secrets
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    code = "TEAM-" + secrets.token_hex(3).upper()
    with db_lock:
        cursor.execute("INSERT INTO teams (name, owner_id, invite_code, created_at) VALUES (?, ?, ?, ?)", (name.strip()[:50], owner_id, code, now))
        tid = int(cursor.lastrowid)
        cursor.execute("INSERT OR REPLACE INTO team_members (team_id, user_id, role, joined_at) VALUES (?, ?, 'owner', ?)", (tid, owner_id, now))
        conn.commit()
    return get_user_team(owner_id) or {"id": tid, "name": name, "invite_code": code}


def join_team_by_code(user_id: int, invite_code: str) -> tuple[bool, str]:
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    with db_lock:
        cursor.execute("SELECT id, name FROM teams WHERE UPPER(invite_code) = UPPER(?)", (invite_code.strip(),))
        row = cursor.fetchone()
        if not row:
            return False, "Команда с таким инвайт-кодом не найдена"
        tid, tname = row
        cursor.execute("DELETE FROM team_members WHERE user_id = ?", (user_id,))
        cursor.execute("INSERT OR REPLACE INTO team_members (team_id, user_id, role, joined_at) VALUES (?, ?, 'buyer', ?)", (tid, user_id, now))
        conn.commit()
    return True, f"✅ Вы вступили в команду «{tname}»!"


def leave_team(user_id: int) -> None:
    with db_lock:
        cursor.execute("DELETE FROM team_members WHERE user_id = ?", (user_id,))
        conn.commit()


def add_team_asset(user_id: int, author_name: str, title: str, note: str = "", download_url: str = "") -> bool:
    team = get_user_team(user_id)
    if not team:
        return False
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    with db_lock:
        cursor.execute(
            "INSERT INTO team_assets (team_id, author_id, author_name, title, note, download_url, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (team["id"], user_id, author_name[:30], title[:90], note[:240], download_url[:240], now),
        )
        conn.commit()
    return True


def get_user_team(user_id: int) -> dict | None:
    with db_lock:
        cursor.execute(
            """SELECT t.id, t.name, t.owner_id, t.invite_code, t.created_at, m.role
               FROM team_members m JOIN teams t ON t.id = m.team_id
               WHERE m.user_id = ? LIMIT 1""",
            (user_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        tid, tname, owner_id, code, created_at, my_role = row
        cursor.execute(
            """SELECT m.user_id, COALESCE(u.first_name, 'Баер'), COALESCE(u.ops_count, 0), m.role,
                      COALESCE((SELECT SUM(leads * payout - spend * (1 + (commission_pct + tax_pct)/100.0)) FROM campaigns c WHERE c.user_id = m.user_id), 0)
               FROM team_members m LEFT JOIN users u ON u.user_id = m.user_id
               WHERE m.team_id = ? ORDER BY 5 DESC, 3 DESC""",
            (tid,),
        )
        members = [
            {"user_id": r[0], "name": r[1], "ops": r[2], "role": r[3], "profit": round(float(r[4] or 0), 2)}
            for r in cursor.fetchall()
        ]
        cursor.execute(
            "SELECT id, author_name, title, note, download_url, created_at FROM team_assets WHERE team_id = ? ORDER BY id DESC LIMIT 20",
            (tid,),
        )
        assets = [
            {"id": r[0], "author": r[1], "title": r[2], "note": r[3], "download_url": r[4], "created_at": r[5]}
            for r in cursor.fetchall()
        ]
    return {
        "id": tid,
        "name": tname,
        "owner_id": owner_id,
        "invite_code": code,
        "my_role": my_role,
        "members": members,
        "assets": assets,
        "total_profit": round(sum(m["profit"] for m in members), 2),
        "created_at": created_at,
    }


# --- АВТО-ДОЖИМ FREE -> PRO (24Ч) ---

def get_users_for_pro_nudge(limit: int = 20) -> list[tuple[int, str]]:
    cutoff = (datetime.now() - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M")
    with db_lock:
        cursor.execute(
            """SELECT user_id, COALESCE(first_name, 'друг') FROM users
               WHERE COALESCE(is_pro, 0) = 0 AND COALESCE(is_admin, 0) = 0
                 AND COALESCE(pro_nudge_sent, 0) = 0
                 AND join_date IS NOT NULL AND join_date <= ?
               LIMIT ?""",
            (cutoff, limit),
        )
        return cursor.fetchall()


def mark_pro_nudge_sent(user_id: int) -> None:
    with db_lock:
        cursor.execute("UPDATE users SET pro_nudge_sent = 1 WHERE user_id = ?", (user_id,))
        conn.commit()


# --- МОНИТОР ДОМЕНОВ И ЛЕНДИНГОВ 24/7 (v9.0) ---

def add_domain_monitor(user_id: int, url: str) -> tuple[bool, str]:
    clean = url.strip()
    if not clean:
        return False, "Укажи домен или URL"
    if not clean.startswith(("http://", "https://")):
        clean = "https://" + clean
    clean = clean.rstrip("/")[:180]
    with db_lock:
        cursor.execute("SELECT COUNT(*) FROM domain_monitors WHERE user_id = ?", (user_id,))
        cnt = cursor.fetchone()[0]
        if cnt >= 10:
            return False, "Максимум 10 доменов в мониторинге на аккаунт"
        cursor.execute("SELECT 1 FROM domain_monitors WHERE user_id = ? AND LOWER(url) = LOWER(?)", (user_id, clean))
        if cursor.fetchone():
            return False, "Этот домен уже в мониторинге"
        cursor.execute(
            "INSERT INTO domain_monitors (user_id, url, last_status, last_code, ssl_days, last_checked, created_at) VALUES (?, ?, 'pending', 0, -1, '', ?)",
            (user_id, clean, datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        conn.commit()
    return True, f"✅ Домен {clean} добавлен в мониторинг 24/7!"


def list_domain_monitors(user_id: int) -> list[dict]:
    import json as _json
    with db_lock:
        cursor.execute(
            "SELECT id, url, last_status, last_code, ssl_days, last_checked, created_at, COALESCE(kt_json, '') FROM domain_monitors WHERE user_id = ? ORDER BY id DESC",
            (user_id,),
        )
        rows = cursor.fetchall()
    out = []
    for r in rows:
        kt = {}
        if r[7]:
            try:
                kt = _json.loads(r[7])
            except Exception:
                kt = {}
        out.append({
            "id": r[0], "url": r[1], "status": r[2], "code": r[3],
            "ssl_days": r[4], "checked": r[5], "created_at": r[6], "kt": kt,
        })
    return out


def delete_domain_monitor(user_id: int, mid: int) -> bool:
    with db_lock:
        cursor.execute("DELETE FROM domain_monitors WHERE id = ? AND user_id = ?", (int(mid), user_id))
        ok = cursor.rowcount > 0
        conn.commit()
        return ok


def list_all_domain_monitors(limit: int = 200) -> list[dict]:
    with db_lock:
        cursor.execute(
            "SELECT id, user_id, url, last_status, last_code, ssl_days FROM domain_monitors ORDER BY id ASC LIMIT ?",
            (limit,),
        )
        rows = cursor.fetchall()
    return [
        {"id": r[0], "user_id": r[1], "url": r[2], "last_status": r[3], "last_code": r[4], "ssl_days": r[5]}
        for r in rows
    ]


def update_domain_monitor_state(mid: int, status: str, code: int, ssl_days: int, kt_info: dict | None = None) -> None:
    import json as _json
    kt_s = _json.dumps(kt_info, ensure_ascii=False) if isinstance(kt_info, dict) else None
    with db_lock:
        if kt_s is not None:
            cursor.execute(
                "UPDATE domain_monitors SET last_status = ?, last_code = ?, ssl_days = ?, kt_json = ?, last_checked = ? WHERE id = ?",
                (status[:32], int(code), int(ssl_days), kt_s, datetime.now().strftime("%Y-%m-%d %H:%M"), int(mid)),
            )
        else:
            cursor.execute(
                "UPDATE domain_monitors SET last_status = ?, last_code = ?, ssl_days = ?, last_checked = ? WHERE id = ?",
                (status[:32], int(code), int(ssl_days), datetime.now().strftime("%Y-%m-%d %H:%M"), int(mid)),
            )
        conn.commit()


# --- МОНИТОР СЕРВЕРОВ ПО IP И ПОРТАМ 24/7 ---

def add_server_monitor(user_id: int, host: str, port: int, label: str = "") -> tuple[bool, str]:
    clean_host = (host or "").strip().lower().replace("http://", "").replace("https://", "").split("/")[0]
    if ":" in clean_host and clean_host.count(":") == 1:
        parts = clean_host.split(":", 1)
        clean_host = parts[0].strip()
        if not port and parts[1].strip().isdigit():
            port = int(parts[1].strip())
    if not clean_host:
        return False, "Укажи IP или хост сервера"
    try:
        p = int(port)
    except Exception:
        return False, "Некорректный порт"
    if p < 1 or p > 65535:
        return False, "Порт должен быть от 1 до 65535"
    with db_lock:
        cursor.execute("SELECT COUNT(*) FROM server_monitors WHERE user_id = ?", (user_id,))
        if cursor.fetchone()[0] >= 15:
            return False, "Максимум 15 портов/серверов в мониторинге"
        cursor.execute(
            "SELECT 1 FROM server_monitors WHERE user_id = ? AND LOWER(host) = LOWER(?) AND port = ?",
            (user_id, clean_host, p),
        )
        if cursor.fetchone():
            return False, f"Сервер {clean_host}:{p} уже отслеживается"
        cursor.execute(
            "INSERT INTO server_monitors (user_id, host, port, label, last_status, ping_ms, last_checked, created_at) VALUES (?, ?, ?, ?, 'pending', 0, '', ?)",
            (user_id, clean_host[:120], p, (label or "")[:60], datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        conn.commit()
    return True, f"Сервер {clean_host}:{p} добавлен в мониторинг 24/7"


def list_server_monitors(user_id: int) -> list[dict]:
    with db_lock:
        cursor.execute(
            "SELECT id, host, port, label, last_status, ping_ms, last_checked, created_at FROM server_monitors WHERE user_id = ? ORDER BY id DESC",
            (user_id,),
        )
        rows = cursor.fetchall()
    return [
        {"id": r[0], "host": r[1], "port": r[2], "label": r[3], "status": r[4], "ping_ms": r[5], "checked": r[6], "created_at": r[7]}
        for r in rows
    ]


def delete_server_monitor(user_id: int, sid: int) -> bool:
    with db_lock:
        cursor.execute("DELETE FROM server_monitors WHERE id = ? AND user_id = ?", (int(sid), user_id))
        ok = cursor.rowcount > 0
        conn.commit()
        return ok


def list_all_server_monitors(limit: int = 300) -> list[dict]:
    with db_lock:
        cursor.execute(
            "SELECT id, user_id, host, port, label, last_status, ping_ms FROM server_monitors ORDER BY id ASC LIMIT ?",
            (limit,),
        )
        rows = cursor.fetchall()
    return [
        {"id": r[0], "user_id": r[1], "host": r[2], "port": r[3], "label": r[4], "last_status": r[5], "ping_ms": r[6]}
        for r in rows
    ]


def update_server_monitor_state(sid: int, status: str, ping_ms: int) -> None:
    with db_lock:
        cursor.execute(
            "UPDATE server_monitors SET last_status = ?, ping_ms = ?, last_checked = ? WHERE id = ?",
            (status[:24], int(ping_ms), datetime.now().strftime("%Y-%m-%d %H:%M"), int(sid)),
        )
        conn.commit()


# --- НАСТРОЙКИ (КОШЕЛЬКИ USDT) И ЗАЯВКИ ПРЯМОЙ ОПЛАТЫ USDT ---

def get_setting(key: str, default: str = "") -> str:
    with db_lock:
        cursor.execute("SELECT value FROM app_settings WHERE key = ?", (key,))
        row = cursor.fetchone()
    if row and row[0]:
        return str(row[0])
    return default


def set_setting(key: str, value: str) -> None:
    with db_lock:
        cursor.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key.strip()[:64], (value or "").strip()[:256]),
        )
        conn.commit()


def create_manual_payment(
    user_id: int,
    username: str,
    plan_key: str,
    plan_title: str,
    network: str,
    amount_usdt: float,
    exact_amount: str,
    wallet: str,
    txid: str,
) -> int:
    with db_lock:
        cursor.execute(
            """INSERT INTO manual_payments
               (user_id, username, plan_key, plan_title, network, amount_usdt, exact_amount, wallet, txid, status, created_at, reviewed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, '')""",
            (
                int(user_id), (username or "")[:64], plan_key[:40], plan_title[:80],
                network[:20], float(amount_usdt), exact_amount[:32], wallet[:120],
                txid[:180], datetime.now().strftime("%Y-%m-%d %H:%M"),
            ),
        )
        pid = cursor.lastrowid
        conn.commit()
    return int(pid)


def get_manual_payment(pid: int) -> dict | None:
    with db_lock:
        cursor.execute(
            """SELECT id, user_id, username, plan_key, plan_title, network, amount_usdt, exact_amount, wallet, txid, status, created_at, reviewed_at
               FROM manual_payments WHERE id = ?""",
            (int(pid),),
        )
        r = cursor.fetchone()
    if not r:
        return None
    return {
        "id": r[0], "user_id": r[1], "username": r[2], "plan_key": r[3],
        "plan_title": r[4], "network": r[5], "amount_usdt": r[6], "exact_amount": r[7],
        "wallet": r[8], "txid": r[9], "status": r[10], "created_at": r[11], "reviewed_at": r[12],
    }


def list_manual_payments(user_id: int | None = None, status: str | None = None, limit: int = 30) -> list[dict]:
    q = "SELECT id, user_id, username, plan_key, plan_title, network, amount_usdt, exact_amount, wallet, txid, status, created_at, reviewed_at FROM manual_payments WHERE 1=1"
    args = []
    if user_id is not None:
        q += " AND user_id = ?"
        args.append(int(user_id))
    if status:
        q += " AND status = ?"
        args.append(status)
    q += " ORDER BY id DESC LIMIT ?"
    args.append(int(limit))
    with db_lock:
        cursor.execute(q, tuple(args))
        rows = cursor.fetchall()
    return [
        {
            "id": r[0], "user_id": r[1], "username": r[2], "plan_key": r[3],
            "plan_title": r[4], "network": r[5], "amount_usdt": r[6], "exact_amount": r[7],
            "wallet": r[8], "txid": r[9], "status": r[10], "created_at": r[11], "reviewed_at": r[12],
        }
        for r in rows
    ]


def review_manual_payment(pid: int, new_status: str) -> bool:
    with db_lock:
        cursor.execute(
            "UPDATE manual_payments SET status = ?, reviewed_at = ? WHERE id = ? AND status = 'pending'",
            (new_status[:24], datetime.now().strftime("%Y-%m-%d %H:%M"), int(pid)),
        )
        ok = cursor.rowcount > 0
        conn.commit()
        return ok


# --- ПАРТНЁРСКАЯ ПРОГРАММА 2.0 (РЕВШАРА 25% В STARS) ---

def credit_partner_revshare(buyer_user_id: int, paid_stars: int, pct: int = 25) -> tuple[int | None, int]:
    """Начисляет пригласителю 25% от оплаты Stars/PRO его рефералом."""
    bonus = max(1, int(round(int(paid_stars) * pct / 100.0)))
    with db_lock:
        cursor.execute("SELECT referred_by FROM users WHERE user_id = ?", (buyer_user_id,))
        row = cursor.fetchone()
        if not row or not row[0] or int(row[0]) == int(buyer_user_id):
            return None, 0
        ref_id = int(row[0])
        cursor.execute(
            """UPDATE users
               SET partner_balance_stars = COALESCE(partner_balance_stars, 0) + ?,
                   partner_earned_total = COALESCE(partner_earned_total, 0) + ?
               WHERE user_id = ?""",
            (bonus, bonus, ref_id),
        )
        conn.commit()
    return ref_id, bonus


STAR_USD_VALUE = 0.02  # 750 Stars ≈ $14.99 → $0.02 за 1 Star


def _normalize_payout_currency(currency: str) -> str:
    c = (currency or "USDT").strip().upper()
    if c in ("TON", "GRAM", "TONCOIN"):
        return "TON"
    if c in ("STARS", "STAR", "XTR"):
        return "STARS"
    return "USDT"


def format_payout_equivalent(stars_amount: int, currency: str, ton_usd_rate: float | None = None) -> tuple[str, float]:
    cur = _normalize_payout_currency(currency)
    usd_val = round(int(stars_amount) * STAR_USD_VALUE, 2)
    if cur == "STARS":
        return f"{int(stars_amount)} Stars", float(stars_amount)
    if cur == "TON":
        rate = float(ton_usd_rate or 0)
        if rate <= 0:
            rate = 1.5
        ton_val = round(usd_val / rate, 3)
        return f"{ton_val:.3f} TON (~${usd_val:.2f})", ton_val
    return f"${usd_val:.2f} USDT", usd_val


def get_partner_stats(user_id: int, ton_usd_rate: float | None = None) -> dict:
    with db_lock:
        cursor.execute(
            "SELECT COALESCE(partner_balance_stars, 0), COALESCE(partner_earned_total, 0) FROM users WHERE user_id = ?",
            (user_id,),
        )
        row = cursor.fetchone() or (0, 0)
        cursor.execute("SELECT COUNT(*) FROM users WHERE referred_by = ?", (user_id,))
        refs_total = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM users WHERE referred_by = ? AND is_pro = 1", (user_id,))
        refs_pro = cursor.fetchone()[0]
        cursor.execute(
            """SELECT id, stars_amount, target, COALESCE(currency, 'STARS'), COALESCE(payout_amount_text, ''), status, created_at
               FROM partner_payouts WHERE user_id = ? ORDER BY id DESC LIMIT 10""",
            (user_id,),
        )
        payouts = [
            {
                "id": r[0],
                "stars": r[1],
                "target": r[2],
                "currency": r[3] or "STARS",
                "amount_text": r[4] or f"{r[1]} Stars",
                "status": r[5],
                "created_at": r[6],
            }
            for r in cursor.fetchall()
        ]
    bal_stars = int(row[0])
    bal_usdt = round(bal_stars * STAR_USD_VALUE, 2)
    rate = float(ton_usd_rate or 0)
    bal_ton = round(bal_usdt / rate, 3) if rate > 0 else round(bal_usdt / 1.5, 3)
    return {
        "balance_stars": bal_stars,
        "balance_usdt": bal_usdt,
        "balance_ton": bal_ton,
        "ton_usd_rate": round(rate, 4) if rate > 0 else 0,
        "star_usd_rate": STAR_USD_VALUE,
        "earned_total": int(row[1]),
        "refs_total": int(refs_total),
        "refs_pro": int(refs_pro),
        "revshare_pct": 25,
        "min_payout_stars": 100,
        "payouts": payouts,
    }


def partner_redeem_reward(user_id: int, reward_key: str) -> tuple[bool, str]:
    catalog = {
        "pro_3": (29, "pro", 3, "PRO на 3 дня"),
        "pack_25": (75, "credits", 25, "+25 кредитов во все разделы"),
        "pro_30": (750, "pro", 30, "PRO на 30 дней"),
    }
    if reward_key not in catalog:
        return False, "Неизвестная награда"
    cost, kind, val, label = catalog[reward_key]
    with db_lock:
        cursor.execute("SELECT COALESCE(partner_balance_stars, 0) FROM users WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        bal = int(row[0]) if row else 0
        if bal < cost:
            return False, f"Недостаточно партнёрских Stars ({bal}/{cost})"
        cursor.execute(
            "UPDATE users SET partner_balance_stars = partner_balance_stars - ? WHERE user_id = ?",
            (cost, user_id),
        )
        cursor.execute(
            "INSERT INTO partner_payouts (user_id, stars_amount, target, currency, payout_amount_text, status, created_at) VALUES (?, ?, ?, 'STARS', ?, 'done', ?)",
            (user_id, cost, f"Обмен: {label}", f"{cost} Stars", datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        conn.commit()
    if kind == "pro":
        exp = grant_pro(user_id, days=val)
        return True, f"Обменяно {cost} Stars → {label} (до {exp})"
    add_credits_all(user_id, val)
    return True, f"Обменяно {cost} Stars → {label}"


def partner_request_payout(
    user_id: int,
    target: str,
    currency: str = "USDT",
    ton_usd_rate: float | None = None,
) -> tuple[bool, str, int, str, str]:
    cur = _normalize_payout_currency(currency)
    tgt = (target or "").strip()[:140]
    if not tgt:
        hints = {
            "USDT": "Укажи TRC20 / TON кошелёк или @username (CryptoBot) для выплаты USDT",
            "TON": "Укажи TON-кошелёк (UQ.../EQ...) или @username (CryptoBot) для выплаты TON",
            "STARS": "Укажи свой @username в Telegram для начисления Stars",
        }
        return False, hints[cur], 0, cur, ""
    with db_lock:
        cursor.execute("SELECT COALESCE(partner_balance_stars, 0) FROM users WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        bal = int(row[0]) if row else 0
        if bal < 100:
            return False, f"Минимальный вывод — 100 Stars / $2.00 (сейчас {bal} Stars)", 0, cur, ""
        amount_text, _ = format_payout_equivalent(bal, cur, ton_usd_rate)
        cursor.execute("UPDATE users SET partner_balance_stars = 0 WHERE user_id = ?", (user_id,))
        cursor.execute(
            "INSERT INTO partner_payouts (user_id, stars_amount, target, currency, payout_amount_text, status, created_at) VALUES (?, ?, ?, ?, ?, 'pending', ?)",
            (user_id, bal, tgt, cur, amount_text, datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        conn.commit()
    return True, f"Заявка на вывод {amount_text} ({cur}) отправлена администратору.", bal, cur, amount_text
