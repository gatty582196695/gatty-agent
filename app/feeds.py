from __future__ import annotations

import email.utils
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from html import unescape
from typing import Any

from .hk_data import sha256_payload, utc_now_iso
from .telemetry import url_cache

HK_TZ = timezone(timedelta(hours=8))
FEED_UA = "Mozilla/5.0 (compatible; GattyAgent/1.2; +https://api.gattycheng.cloud)"

FEED_CATALOG: dict[str, dict[str, dict[str, str]]] = {
    "hkma": {
        "en": {
            "regulator": "HKMA",
            "feed_type": "press_release",
            "url": "https://www.hkma.gov.hk/eng/other-information/rss/rss_press-release.xml",
        },
        "zh": {
            "regulator": "HKMA",
            "feed_type": "press_release",
            "url": "https://www.hkma.gov.hk/chi/other-information/rss/rss_press-release.xml",
        },
    },
    "hkma_circulars": {
        "en": {
            "regulator": "HKMA",
            "feed_type": "circular",
            "url": "https://www.hkma.gov.hk/eng/other-information/rss/rss_circulars.xml",
        },
        "zh": {
            "regulator": "HKMA",
            "feed_type": "circular",
            "url": "https://www.hkma.gov.hk/chi/other-information/rss/rss_circulars.xml",
        },
    },
    "sfc": {
        "en": {
            "regulator": "SFC",
            "feed_type": "press_release",
            "url": "https://www.sfc.hk/en/RSS-Feeds/Press-releases",
        },
        "zh": {
            "regulator": "SFC",
            "feed_type": "press_release",
            "url": "https://www.sfc.hk/tc/RSS-Feeds/Press-releases",
        },
    },
    "hkex": {
        "en": {
            "regulator": "HKEX",
            "feed_type": "news_release",
            "url": "https://www.hkex.com.hk/Services/RSS-Feeds/News-Releases?sc_lang=en",
        },
        "zh": {
            "regulator": "HKEX",
            "feed_type": "news_release",
            "url": "https://www.hkex.com.hk/Services/RSS-Feeds/News-Releases?sc_lang=zh-HK",
        },
    },
}

ALL_SOURCE_KEYS = ("hkma", "hkma_circulars", "sfc", "hkex")


def _clean_html(raw: str) -> str:
    txt = re.sub(r"(?is)<[^>]+>", " ", raw or "")
    txt = unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


def _parse_pubdate(raw: str) -> tuple[float, str]:
    s = (raw or "").strip()
    if not s:
        return 0.0, ""
    try:
        dt = email.utils.parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=HK_TZ)
        dt_hk = dt.astimezone(HK_TZ)
        return dt_hk.timestamp(), dt_hk.isoformat()
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=HK_TZ)
        dt_hk = dt.astimezone(HK_TZ)
        return dt_hk.timestamp(), dt_hk.isoformat()
    except Exception:
        return 0.0, s


def _fetch_single_rss(source_key: str, lang: str) -> tuple[list[dict[str, Any]], bool]:
    norm_lang = "zh" if (lang or "").lower().startswith("zh") else "en"
    meta = FEED_CATALOG[source_key][norm_lang]
    cache_key = ("rss_feed", source_key, norm_lang)
    cached = url_cache.get(cache_key)
    if cached is not None and isinstance(cached.get("items"), list):
        return list(cached["items"]), True

    url = meta["url"]
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": FEED_UA,
            "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            raw = resp.read(2_000_000)
    except Exception:
        # Fallback to English feed if Chinese circular feed is temporarily unavailable
        if norm_lang == "zh":
            fallback_url = FEED_CATALOG[source_key]["en"]["url"]
            req2 = urllib.request.Request(fallback_url, headers={"User-Agent": FEED_UA})
            with urllib.request.urlopen(req2, timeout=12) as resp:
                raw = resp.read(2_000_000)
        else:
            raise

    root = ET.fromstring(raw)
    items: list[dict[str, Any]] = []
    for node in root.findall(".//item")[:40]:
        title = _clean_html(node.findtext("title") or "")
        link = (node.findtext("link") or "").strip()
        if not title or not link:
            continue
        pub_raw = (node.findtext("pubDate") or "").strip()
        ts, pub_iso = _parse_pubdate(pub_raw)
        desc = _clean_html(node.findtext("description") or "")[:400]
        items.append(
            {
                "regulator": meta["regulator"],
                "feed_type": meta["feed_type"],
                "source_key": source_key,
                "title": title,
                "url": link,
                "published_at": pub_iso,
                "_ts": ts,
                "summary": desc,
            }
        )

    url_cache.set(cache_key, {"items": items})
    return items, False


def run_hk_reg_feed(
    *,
    sources: str = "all",
    lang: str = "en",
    limit: int = 20,
    keyword: str = "",
) -> dict[str, Any]:
    """$0.005 endpoint: Live structured Hong Kong regulatory feed (HKMA press & circulars, SFC, HKEX) with 10-min cache."""
    t0 = time.time()
    norm_lang = "zh" if (lang or "").lower().startswith("zh") else "en"
    clamped_limit = max(1, min(int(limit or 20), 50))
    kw = (keyword or "").strip()

    raw_sources = (sources or "all").strip().lower()
    if not raw_sources or raw_sources == "all":
        selected = list(ALL_SOURCE_KEYS)
    else:
        selected = [
            s.strip()
            for s in re.split(r"[,\s]+", raw_sources)
            if s.strip() in FEED_CATALOG
        ]
        if not selected:
            raise ValueError(
                f"Invalid sources '{sources}'. Valid values: all, hkma, hkma_circulars, sfc, hkex"
            )

    all_items: list[dict[str, Any]] = []
    errors: dict[str, str] = {}
    all_cached = True

    with ThreadPoolExecutor(max_workers=len(selected)) as ex:
        futs = {ex.submit(_fetch_single_rss, sk, norm_lang): sk for sk in selected}
        for fut in as_completed(futs):
            sk = futs[fut]
            try:
                items, was_cached = fut.result()
                all_items.extend(items)
                if not was_cached:
                    all_cached = False
            except Exception as exc:
                errors[sk] = str(exc)
                all_cached = False

    if not all_items:
        raise ValueError(f"All Hong Kong regulatory feeds failed: {errors}")

    # Deduplicate by URL and sort newest-first
    seen: set[str] = set()
    deduped: list[dict[str, Any]] = []
    all_items.sort(key=lambda x: x.get("_ts", 0.0), reverse=True)
    kw_low = kw.lower()
    for it in all_items:
        u = it["url"]
        if u in seen:
            continue
        if kw_low:
            hay = f"{it['title']} {it['summary']} {it['regulator']}".lower()
            if kw_low not in hay:
                continue
        seen.add(u)
        clean_item = {k: v for k, v in it.items() if k != "_ts"}
        deduped.append(clean_item)
        if len(deduped) >= clamped_limit:
            break

    out: dict[str, Any] = {
        "sources": selected,
        "lang": norm_lang,
        "keyword": kw,
        "count": len(deduped),
        "items": deduped,
        "primary_source_urls": [FEED_CATALOG[sk][norm_lang]["url"] for sk in selected],
        "fetched_at_utc": utc_now_iso(),
        "content_sha256": sha256_payload(deduped),
        "cached": all_cached,
        "cache_ttl_seconds": url_cache.ttl_seconds,
        "next_step_hint": (
            "Pass any item url to POST /v1/wechat/raw ($0.008) for raw full text, "
            "POST /v1/ocr/pdf ($0.015) for scanned PDF Markdown OCR, or POST /v1/extract ($0.03) for structured intelligence."
        ),
        "elapsed_seconds": round(time.time() - t0, 3),
    }
    if errors:
        out["partial_feed_warnings"] = errors
    return out
