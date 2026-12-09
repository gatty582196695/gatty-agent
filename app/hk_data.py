from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html import unescape
from typing import Any

from .telemetry import url_cache

FETCH_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

SFC_VATP_URL = (
    "https://www.sfc.hk/en/Welcome-to-the-Fintech-Contact-Point/Virtual-assets/"
    "Virtual-asset-trading-platforms-operators/Lists-of-virtual-asset-trading-platforms"
)
SFC_ALERT_URL = "https://www.sfc.hk/en/alert-list?category=7"
HKEX_ACTIVE_STOCKS_EN = "https://www1.hkexnews.hk/ncms/script/eds/activestock_sehk_e.json"
HKEX_SEARCH_BASE = "https://www1.hkexnews.hk/search/titleSearchServlet.do"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def sha256_payload(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _clean_html(s: str) -> str:
    txt = re.sub(r"(?is)<br\s*/?>", " ", s or "")
    txt = re.sub(r"(?is)<[^>]+>", " ", txt)
    txt = unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


def _fetch_text(url: str, timeout: int = 18) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": FETCH_UA,
            "Accept": "application/json,text/html,application/xhtml+xml,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9,zh-HK;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(4_000_000).decode("utf-8", "ignore")


# ------------------------------------------------------------------ 1. SFC Hong Kong Crypto Compliance Registry
def _parse_sfc_vatp_tables(html: str) -> dict[str, list[dict[str, Any]]]:
    tables = re.findall(r"(?is)<table[^>]*>.*?</table>", html)
    licensed: list[dict[str, Any]] = []
    applicants: list[dict[str, Any]] = []
    removed_applicants: list[dict[str, Any]] = []
    closing_down: list[dict[str, Any]] = []

    def _rows(tb: str) -> list[list[str]]:
        out: list[list[str]] = []
        for tr in re.findall(r"(?is)<tr[^>]*>(.*?)</tr>", tb):
            cells = [_clean_html(c) for c in re.findall(r"(?is)<td[^>]*>(.*?)</td>", tr)]
            if cells and any(cells):
                # Skip subheader rows like ['', 'English', 'Chinese', ...]
                if len(cells) >= 3 and cells[1].lower() == "english" and cells[2].lower() == "chinese":
                    continue
                out.append(cells)
        return out

    if len(tables) >= 1:
        for c in _rows(tables[0]):
            if len(c) >= 5:
                licensed.append(
                    {
                        "ce_reference": c[0],
                        "operator_en": c[1],
                        "operator_zh": c[2],
                        "platform_name": c[3],
                        "licence_date": c[4],
                        "status": "licensed",
                    }
                )
    if len(tables) >= 2:
        for c in _rows(tables[1]):
            if len(c) >= 4:
                applicants.append(
                    {
                        "operator_en": c[0],
                        "operator_zh": c[1],
                        "platform_name": c[2],
                        "application_date": c[3],
                        "status": "applicant",
                    }
                )
    if len(tables) >= 3:
        for c in _rows(tables[2]):
            if len(c) >= 5:
                removed_applicants.append(
                    {
                        "operator_en": c[0],
                        "operator_zh": c[1],
                        "platform_name": c[2],
                        "application_date": c[3],
                        "removal_date": c[4],
                        "reason": c[5] if len(c) > 5 else "",
                        "status": "removed_applicant",
                    }
                )
    if len(tables) >= 4:
        for c in _rows(tables[3]):
            if len(c) >= 5:
                closing_down.append(
                    {
                        "operator_en": c[0],
                        "operator_zh": c[1],
                        "platform_name": c[2],
                        "addresses": c[3],
                        "close_down_deadline": c[4],
                        "status": "closing_down",
                    }
                )

    return {
        "licensed": licensed,
        "applicants": applicants,
        "removed_applicants": removed_applicants,
        "closing_down": closing_down,
    }


def _parse_sfc_suspicious_vatps(html: str) -> list[dict[str, Any]]:
    tables = re.findall(r"(?is)<table[^>]*>.*?</table>", html)
    if not tables:
        return []
    out: list[dict[str, Any]] = []
    for tr in re.findall(r"(?is)<tr[^>]*>(.*?)</tr>", tables[0]):
        if "virtual asset" not in tr.lower():
            continue
        tds = re.findall(r"(?is)<td[^>]*>(.*?)</td>", tr)
        if len(tds) < 3:
            continue
        href_m = re.search(r'href="([^"]+)"', tds[0])
        alert_url = href_m.group(1) if href_m else SFC_ALERT_URL
        if alert_url.startswith("/"):
            alert_url = "https://www.sfc.hk" + alert_url
        name = re.sub(r"\s*\(New\)\s*$", "", _clean_html(tds[0]), flags=re.I).strip()
        out.append(
            {
                "name": name,
                "category": _clean_html(tds[1]),
                "added_date": _clean_html(tds[2]),
                "alert_url": alert_url,
                "status": "suspicious_alert",
            }
        )
    return out


def _get_sfc_crypto_dataset() -> tuple[dict[str, Any], bool]:
    # Cache SFC dataset for 1 hour (3600s) using dedicated timestamp check inside url_cache
    cache_key = ("sfc_crypto_full",)
    cached = url_cache.get(cache_key)
    if cached is not None:
        return cached, True

    with ThreadPoolExecutor(max_workers=2) as ex:
        f_vatp = ex.submit(_fetch_text, SFC_VATP_URL, 18)
        f_alert = ex.submit(_fetch_text, SFC_ALERT_URL, 22)
        vatp_html = f_vatp.result()
        alert_html = f_alert.result()

    vatp_data = _parse_sfc_vatp_tables(vatp_html)
    suspicious = _parse_sfc_suspicious_vatps(alert_html)
    dataset = {
        "licensed": vatp_data["licensed"],
        "applicants": vatp_data["applicants"],
        "closing_down": vatp_data["closing_down"],
        "removed_applicants": vatp_data["removed_applicants"],
        "suspicious_platforms": suspicious,
        "fetched_at_utc": utc_now_iso(),
    }
    url_cache.set(cache_key, dataset)
    return dataset, False


def _match_record(rec: dict[str, Any], q_low: str) -> bool:
    hay = " ".join(str(v) for v in rec.values()).lower()
    return q_low in hay


def run_sfc_crypto(
    *,
    query: str = "",
    category: str = "all",
) -> dict[str, Any]:
    """$0.008 endpoint: Official Hong Kong SFC Virtual Asset Trading Platform (VATP) compliance & suspicious blacklist check."""
    t0 = time.time()
    norm_cat = (category or "all").strip().lower()
    if norm_cat not in ("all", "licensed", "applicants", "closing_down", "removed", "suspicious"):
        raise ValueError(
            f"Invalid category '{category}'. Use: all, licensed, applicants, closing_down, removed, suspicious"
        )

    dataset, was_cached = _get_sfc_crypto_dataset()
    q = (query or "").strip()
    q_low = q.lower()

    lists_map = {
        "licensed": dataset["licensed"],
        "applicants": dataset["applicants"],
        "closing_down": dataset["closing_down"],
        "removed_applicants": dataset["removed_applicants"],
        "suspicious_platforms": dataset["suspicious_platforms"],
    }

    if q_low:
        matched: dict[str, list[dict[str, Any]]] = {
            k: [r for r in rows if _match_record(r, q_low)]
            for k, rows in lists_map.items()
        }
        verdict = "not_listed"
        for status_key, label in (
            ("licensed", "licensed"),
            ("suspicious_platforms", "suspicious_alert"),
            ("closing_down", "closing_down"),
            ("applicants", "applicant"),
            ("removed_applicants", "removed_applicant"),
        ):
            if matched[status_key]:
                verdict = label
                break
        total_matches = sum(len(v) for v in matched.values())
        core = {
            "mode": "lookup",
            "query": q,
            "verdict": verdict,
            "total_matches": total_matches,
            "matches": matched,
        }
    else:
        cat_to_key = {
            "licensed": ("licensed",),
            "applicants": ("applicants",),
            "closing_down": ("closing_down",),
            "removed": ("removed_applicants",),
            "suspicious": ("suspicious_platforms",),
            "all": tuple(lists_map.keys()),
        }
        selected_keys = cat_to_key[norm_cat]
        data_out = {k: lists_map[k] for k in selected_keys}
        core = {
            "mode": "list",
            "category": norm_cat,
            "counts": {k: len(v) for k, v in data_out.items()},
            "lists": data_out,
        }

    return {
        **core,
        "jurisdiction": "Hong Kong (SFC)",
        "primary_source_urls": [SFC_VATP_URL, SFC_ALERT_URL],
        "fetched_at_utc": dataset["fetched_at_utc"],
        "content_sha256": sha256_payload(core),
        "cached": was_cached,
        "cache_ttl_seconds": url_cache.ttl_seconds,
        "elapsed_seconds": round(time.time() - t0, 3),
    }


# ------------------------------------------------------------------ 2. HKEXnews Official Listed Company Filings
_HKEX_STOCKS_LOCK_CACHE: dict[str, Any] = {"loaded_at": 0.0, "stocks": []}


def _load_hkex_active_stocks() -> list[dict[str, Any]]:
    now = time.time()
    if _HKEX_STOCKS_LOCK_CACHE["stocks"] and now - _HKEX_STOCKS_LOCK_CACHE["loaded_at"] < 6 * 3600:
        return _HKEX_STOCKS_LOCK_CACHE["stocks"]
    raw = _fetch_text(HKEX_ACTIVE_STOCKS_EN, timeout=18)
    stocks = json.loads(raw)
    if isinstance(stocks, list) and stocks:
        _HKEX_STOCKS_LOCK_CACHE["stocks"] = stocks
        _HKEX_STOCKS_LOCK_CACHE["loaded_at"] = now
    return _HKEX_STOCKS_LOCK_CACHE["stocks"]


def _resolve_hkex_stock(query: str) -> dict[str, Any]:
    raw = (query or "").strip()
    if not raw:
        raise ValueError("Parameter 'stock' is required (e.g. '0700', '9988', '00700.HK', or 'TENCENT').")
    stocks = _load_hkex_active_stocks()
    if not stocks:
        raise RuntimeError("Failed to load HKEX active stock directory")

    # Normalize numeric tickers: '700', '0700', '0700.HK', '00700.hk' -> '00700'
    cleaned_num = re.sub(r"\.hk$", "", raw, flags=re.I).strip()
    if cleaned_num.isdigit():
        padded = cleaned_num.zfill(5)
        for s in stocks:
            if str(s.get("c") or "") == padded:
                return s
        raise ValueError(f"HKEX stock code '{padded}' not found in active SEHK listed securities.")

    # Exact or prefix / substring match on English stock name
    q_up = raw.upper()
    for s in stocks:
        if str(s.get("n") or "").upper() == q_up:
            return s
    for s in stocks:
        if str(s.get("n") or "").upper().startswith(q_up):
            return s
    for s in stocks:
        if q_up in str(s.get("n") or "").upper():
            return s
    raise ValueError(f"No active HKEX listed security matched '{raw}'. Try a 4-5 digit stock code like '0700' or '9988'.")


def run_hkex_filings(
    *,
    stock: str,
    days: int = 90,
    limit: int = 15,
    keyword: str = "",
    lang: str = "en",
) -> dict[str, Any]:
    """$0.01 endpoint: Official HKEXnews (披露易) listed company filings & direct PDF URLs with 10-min cache."""
    t0 = time.time()
    norm_lang = "zh" if (lang or "").lower().startswith("zh") else "en"
    clamped_days = max(1, min(int(days or 90), 365))
    clamped_limit = max(1, min(int(limit or 15), 50))
    kw = (keyword or "").strip()

    sec = _resolve_hkex_stock(stock)
    stock_code = str(sec["c"])
    stock_name = str(sec["n"])
    stock_id = int(sec["i"])

    cache_key = ("hkex_filings", stock_code, clamped_days, clamped_limit, kw.lower(), norm_lang)
    cached = url_cache.get(cache_key)
    if cached is not None:
        cached["cached"] = True
        cached["elapsed_seconds"] = round(time.time() - t0, 3)
        return cached

    hk_now = datetime.now(timezone(timedelta(hours=8)))
    from_dt = (hk_now - timedelta(days=clamped_days)).strftime("%Y%m%d")
    to_dt = hk_now.strftime("%Y%m%d")

    params = urllib.parse.urlencode(
        {
            "sortDir": "0",
            "sortByOptions": "DateTime",
            "category": "0",
            "market": "SEHK",
            "stockId": str(stock_id),
            "documentType": "-1",
            "fromDate": from_dt,
            "toDate": to_dt,
            "title": kw,
            "searchType": "0",
            "t1code": "-2",
            "t2Gcode": "-2",
            "t2code": "-2",
            "rowRange": str(clamped_limit),
            "lang": "C" if norm_lang == "zh" else "E",
        }
    )
    req_url = f"{HKEX_SEARCH_BASE}?{params}"
    payload = json.loads(_fetch_text(req_url, timeout=18))
    raw_list = payload.get("result")
    if isinstance(raw_list, str):
        items_raw = json.loads(raw_list) if raw_list.strip() else []
    elif isinstance(raw_list, list):
        items_raw = raw_list
    else:
        items_raw = []

    filings: list[dict[str, Any]] = []
    for it in items_raw[:clamped_limit]:
        flink = (it.get("FILE_LINK") or "").strip()
        full_url = f"https://www1.hkexnews.hk{flink}" if flink.startswith("/") else flink
        filings.append(
            {
                "published_at": (it.get("DATE_TIME") or "").strip(),
                "title": _clean_html(it.get("TITLE") or ""),
                "category": _clean_html(it.get("LONG_TEXT") or it.get("SHORT_TEXT") or ""),
                "file_type": (it.get("FILE_TYPE") or "").strip(),
                "file_size": (it.get("FILE_INFO") or "").strip(),
                "pdf_url": full_url,
            }
        )

    core = {
        "stock_code": stock_code,
        "ticker_hk": f"{int(stock_code):04d}.HK",
        "stock_name": stock_name,
        "hkex_stock_id": stock_id,
        "lang": norm_lang,
        "window_days": clamped_days,
        "keyword": kw,
        "total_matched": int(payload.get("recordCnt") or len(filings)),
        "count": len(filings),
        "filings": filings,
    }
    out = {
        **core,
        "primary_source_url": "https://www1.hkexnews.hk/search/titlesearch.xhtml?lang=" + ("zh" if norm_lang == "zh" else "en"),
        "fetched_at_utc": utc_now_iso(),
        "content_sha256": sha256_payload(core),
        "cached": False,
        "cache_ttl_seconds": url_cache.ttl_seconds,
        "next_step_hint": (
            "Pass any filing pdf_url to POST /v1/ocr/pdf ($0.015) for clean Markdown/table OCR "
            "or POST /v1/extract ($0.03) for structured financial intelligence JSON."
        ),
        "elapsed_seconds": round(time.time() - t0, 3),
    }
    url_cache.set(cache_key, out)
    return out
