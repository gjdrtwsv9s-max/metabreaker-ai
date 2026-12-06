import ipaddress
import socket
import urllib.parse
from datetime import datetime, timedelta

import requests

from config import logger


def _validate_keitaro_url(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    if not url:
        raise ValueError("Укажи URL твоего Keitaro (например https://tracker.yourdomain.com)")
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Некорректный URL Keitaro")
    host = parsed.hostname.lower()
    if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith(".local"):
        raise ValueError("Локальные адреса запрещены")
    try:
        ip_str = socket.gethostbyname(host)
        ip_obj = ipaddress.ip_address(ip_str)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
            raise ValueError("Приватные IP адреса запрещены")
    except ValueError:
        raise
    except Exception:
        pass
    return url


def _k_request(base_url: str, api_key: str, method: str, endpoint: str, json_body: dict | None = None, timeout: int = 12):
    url = _validate_keitaro_url(base_url)
    key = api_key.strip()
    if not key:
        raise ValueError("Укажи Admin API Key из профиля Keitaro")
    full = f"{url}/admin_api/v1/{endpoint.lstrip('/')}"
    headers = {
        "Api-Key": key,
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "MetaBreakerAI-KeitaroClient/7.1",
    }
    try:
        r = requests.request(method.upper(), full, headers=headers, json=json_body, timeout=timeout)
    except requests.exceptions.Timeout:
        raise RuntimeError("Таймаут подключения к серверу Keitaro (проверь URL и доступность порта)")
    except requests.exceptions.RequestException as e:
        raise RuntimeError(f"Ошибка сети при подключении к Keitaro: {e}")

    if r.status_code in (401, 403):
        raise RuntimeError("Keitaro отклонил Api-Key (401/403). Проверь Admin API Key в профиле Keitaro.")
    if r.status_code == 404:
        raise RuntimeError("Эндпоинт /admin_api/v1 не найден (404). Проверь URL трекера (без /admin на конце).")
    if r.status_code >= 400:
        raise RuntimeError(f"Keitaro вернул ошибку HTTP {r.status_code}: {r.text[:220]}")
    try:
        return r.json()
    except Exception:
        raise RuntimeError(f"Keitaro вернул не-JSON ответ (возможно указана неверная ссылка): {r.text[:140]}")


def test_connection(base_url: str, api_key: str) -> dict:
    """Проверяет соединение с Keitaro Admin API v1 и возвращает сводку по кампаниям."""
    camps = _k_request(base_url, api_key, "GET", "campaigns")
    if not isinstance(camps, list):
        raise RuntimeError("Неожиданный ответ от Keitaro API")
    active = sum(1 for c in camps if str(c.get("state", "")).lower() == "active")
    return {
        "ok": True,
        "total_campaigns": len(camps),
        "active_campaigns": active,
        "paused_campaigns": len(camps) - active,
    }


def get_campaigns(base_url: str, api_key: str, limit: int = 50) -> list[dict]:
    """Возвращает список кампаний Keitaro с их ссылками и статусами."""
    raw = _k_request(base_url, api_key, "GET", "campaigns")
    if not isinstance(raw, list):
        return []
    clean_base = _validate_keitaro_url(base_url)
    out = []
    for c in raw[:limit]:
        alias = str(c.get("alias") or "")
        dom = str(c.get("domain") or "").strip().rstrip("/")
        if dom and not dom.startswith(("http://", "https://")):
            dom = "https://" + dom
        camp_url = f"{dom or clean_base}/{alias}" if alias else (dom or clean_base)
        out.append({
            "id": int(c.get("id", 0)),
            "name": str(c.get("name") or f"Campaign #{c.get('id')}"),
            "alias": alias,
            "state": str(c.get("state") or "active"),
            "url": camp_url,
            "cost_type": str(c.get("cost_type") or "CPC"),
            "traffic_source_id": c.get("traffic_source_id"),
            "group_id": c.get("group_id"),
        })
    return out


def toggle_campaign_state(base_url: str, api_key: str, campaign_id: int, new_state: str) -> dict:
    """Включает ('active') или ставит на паузу ('disabled') кампанию Keitaro."""
    st = "active" if new_state.lower() == "active" else "disabled"
    res = _k_request(base_url, api_key, "PUT", f"campaigns/{int(campaign_id)}", json_body={"state": st})
    return {
        "id": int(res.get("id", campaign_id)) if isinstance(res, dict) else campaign_id,
        "name": str(res.get("name", "")) if isinstance(res, dict) else "",
        "state": str(res.get("state", st)) if isinstance(res, dict) else st,
    }


def get_domains(base_url: str, api_key: str) -> list[dict]:
    """Получает список припаркованных доменов Keitaro и их SSL-статус."""
    raw = _k_request(base_url, api_key, "GET", "domains")
    if not isinstance(raw, list):
        return []
    return [
        {
            "id": int(d.get("id", 0)),
            "name": str(d.get("name") or ""),
            "ssl_status": str(d.get("ssl_status") or d.get("network_status") or "unknown"),
            "state": str(d.get("state") or "active"),
            "default_campaign_id": d.get("default_campaign_id"),
        }
        for d in raw[:60]
    ]


def get_offers(base_url: str, api_key: str) -> list[dict]:
    """Получает список офферов из Keitaro."""
    raw = _k_request(base_url, api_key, "GET", "offers")
    if not isinstance(raw, list):
        return []
    return [
        {
            "id": int(o.get("id", 0)),
            "name": str(o.get("name") or ""),
            "payout": float(o.get("payout_value") or 0),
            "currency": str(o.get("payout_currency") or "USD"),
            "country": ", ".join(o.get("country") or []) if isinstance(o.get("country"), list) else str(o.get("country") or ""),
            "state": str(o.get("state") or "active"),
        }
        for o in raw[:60]
    ]


def get_streams(base_url: str, api_key: str, campaign_id: int) -> list[dict]:
    """Получает потоки выбранной кампании."""
    raw = _k_request(base_url, api_key, "GET", f"campaigns/{int(campaign_id)}/streams")
    if not isinstance(raw, list):
        return []
    return [
        {
            "id": int(s.get("id", 0)),
            "name": str(s.get("name") or f"Stream #{s.get('id')}"),
            "type": str(s.get("type") or "regular"),
            "state": str(s.get("state") or "active"),
            "weight": int(s.get("weight") or 100),
        }
        for s in raw[:40]
    ]


def _resolve_range(interval: str) -> dict:
    now = datetime.now()
    iv = interval.strip().lower()
    if iv == "today":
        return {"interval": "today", "timezone": "Europe/Moscow"}
    if iv == "yesterday":
        return {"interval": "yesterday", "timezone": "Europe/Moscow"}
    if iv == "7d":
        return {
            "from": (now - timedelta(days=6)).strftime("%Y-%m-%d 00:00:00"),
            "to": now.strftime("%Y-%m-%d 23:59:59"),
            "timezone": "Europe/Moscow",
        }
    if iv == "30d":
        return {
            "from": (now - timedelta(days=29)).strftime("%Y-%m-%d 00:00:00"),
            "to": now.strftime("%Y-%m-%d 23:59:59"),
            "timezone": "Europe/Moscow",
        }
    return {"interval": "today", "timezone": "Europe/Moscow"}


def get_report(base_url: str, api_key: str, interval: str = "today", group_by: str = "campaign") -> dict:
    """Строит живой отчёт Keitaro (POST /admin_api/v1/report/build) по кампаниям/ГЕО/sub_id."""
    allowed_groups = {"campaign", "country", "offer", "stream", "sub_id_1", "source"}
    grp = group_by if group_by in allowed_groups else "campaign"

    payload = {
        "range": _resolve_range(interval),
        "grouping": [grp],
        "metrics": [
            "clicks",
            "campaign_unique_clicks",
            "conversions",
            "leads",
            "sales",
            "rejected",
            "cost",
            "revenue",
            "profit",
            "roi_confirmed",
            "cr",
            "epc_confirmed",
        ],
        "sort": [{"name": "clicks", "order": "DESC"}],
        "limit": 30,
        "offset": 0,
        "summary": True,
    }
    raw = _k_request(base_url, api_key, "POST", "report/build", json_body=payload, timeout=18)
    rows_raw = raw.get("rows") if isinstance(raw, dict) else []
    summary_raw = raw.get("summary") if isinstance(raw, dict) else {}

    def _num(d: dict, *keys) -> float:
        for k in keys:
            if k in d and d[k] is not None:
                try:
                    return float(d[k])
                except Exception:
                    pass
        return 0.0

    rows = []
    for r in (rows_raw or []):
        clicks = int(_num(r, "clicks"))
        uniques = int(_num(r, "campaign_unique_clicks", "uniques"))
        leads = int(_num(r, "leads", "conversions"))
        sales = int(_num(r, "sales"))
        cost = round(_num(r, "cost"), 2)
        rev = round(_num(r, "revenue", "sale_revenue"), 2)
        profit = round(_num(r, "profit") if "profit" in r else (rev - cost), 2)
        roi = round(_num(r, "roi_confirmed", "roi") if ("roi_confirmed" in r or "roi" in r) else ((profit / cost * 100.0) if cost > 0 else 0.0), 1)
        cr = round(_num(r, "cr") if "cr" in r else ((leads / clicks * 100.0) if clicks > 0 else 0.0), 2)
        epc = round(_num(r, "epc_confirmed", "epc") if ("epc_confirmed" in r or "epc" in r) else ((rev / clicks) if clicks > 0 else 0.0), 3)
        rows.append({
            "name": str(r.get(grp) or r.get("campaign") or "—"),
            "campaign_id": r.get("campaign_id"),
            "clicks": clicks,
            "uniques": uniques,
            "leads": leads,
            "sales": sales,
            "cost": cost,
            "revenue": rev,
            "profit": profit,
            "roi": roi,
            "cr": cr,
            "epc": epc,
        })

    if isinstance(summary_raw, dict) and summary_raw:
        t_clicks = int(_num(summary_raw, "clicks"))
        t_leads = int(_num(summary_raw, "leads", "conversions"))
        t_sales = int(_num(summary_raw, "sales"))
        t_cost = round(_num(summary_raw, "cost"), 2)
        t_rev = round(_num(summary_raw, "revenue", "sale_revenue"), 2)
        t_prof = round(_num(summary_raw, "profit") if "profit" in summary_raw else (t_rev - t_cost), 2)
        t_roi = round((t_prof / t_cost * 100.0) if t_cost > 0 else 0.0, 1)
    else:
        t_clicks = sum(x["clicks"] for x in rows)
        t_leads = sum(x["leads"] for x in rows)
        t_sales = sum(x["sales"] for x in rows)
        t_cost = round(sum(x["cost"] for x in rows), 2)
        t_rev = round(sum(x["revenue"] for x in rows), 2)
        t_prof = round(t_rev - t_cost, 2)
        t_roi = round((t_prof / t_cost * 100.0) if t_cost > 0 else 0.0, 1)

    return {
        "interval": interval,
        "group_by": grp,
        "rows": rows,
        "summary": {
            "clicks": t_clicks,
            "leads": t_leads,
            "sales": t_sales,
            "cost": t_cost,
            "revenue": t_rev,
            "profit": t_prof,
            "roi": t_roi,
        },
    }


def build_postback_url(webapp_base_url: str, token: str) -> str:
    base = webapp_base_url.strip().rstrip("/") or "https://YOUR_MINIAPP_URL"
    return (
        f"{base}/api/keitaro/postback/{token}"
        f"?subid={{subid}}&status={{status}}&payout={{payout}}&currency={{currency}}"
        f"&campaign={{campaign_name}}&offer={{offer_name}}&country={{country}}"
    )
