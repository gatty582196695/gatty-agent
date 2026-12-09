from __future__ import annotations

import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import requests

from .alerts import alerts
from .config import settings
from .extractor import extract_url

_TAVILY_URL = "https://api.tavily.com/search"
_LOCK = threading.Lock()
_CURSOR = 0
_DOWN: dict[str, float] = {}


def tavily_search(
    query: str,
    *,
    max_results: int = 6,
    time_range: str = "",
) -> list[dict[str, Any]]:
    global _CURSOR
    keys = settings.tavily_api_keys
    if not keys:
        raise RuntimeError("TAVILY_API_KEYS is not configured")

    payload: dict[str, Any] = {
        "query": (query or "").strip()[:400],
        "search_depth": "basic",
        "max_results": max(1, min(max_results, 10)),
        "include_answer": False,
    }
    if time_range in ("day", "week", "month", "year"):
        payload["time_range"] = time_range

    last_err = ""
    for _ in range(len(keys)):
        with _LOCK:
            key = keys[_CURSOR % len(keys)]
            _CURSOR += 1
        if time.time() < _DOWN.get(key, 0):
            continue
        try:
            r = requests.post(
                _TAVILY_URL,
                json={**payload, "api_key": key},
                timeout=18,
            )
            if r.status_code == 200:
                data = r.json()
                out: list[dict[str, Any]] = []
                for it in data.get("results") or []:
                    out.append(
                        {
                            "title": (it.get("title") or "").strip(),
                            "url": (it.get("url") or "").strip(),
                            "content": (it.get("content") or "").strip(),
                            "published_date": (it.get("published_date") or "").strip(),
                            "score": float(it.get("score") or 0.0),
                        }
                    )
                alerts.mark_upstream_ok("tavily")
                return out
            if r.status_code in (401, 403):
                _DOWN[key] = time.time() + 86400
                last_err = f"Tavily auth error HTTP {r.status_code}"
                alerts.notify_upstream_issue("tavily", severity="auth_error", detail=last_err)
            elif r.status_code in (402, 429):
                _DOWN[key] = time.time() + (12 * 3600 if r.status_code == 402 else 120)
                last_err = f"Tavily quota/rate HTTP {r.status_code}"
                alerts.notify_upstream_issue(
                    "tavily",
                    severity="quota_exhausted" if r.status_code == 402 else "rate_limited",
                    detail=last_err,
                )
            else:
                last_err = f"Tavily HTTP {r.status_code}"
        except Exception as exc:
            last_err = str(exc)

    alerts.notify_upstream_issue("tavily", severity="all_keys_failed", detail=last_err)
    raise RuntimeError(f"Tavily search unavailable: {last_err}")


def multi_source_gather(
    queries: list[str],
    *,
    max_queries: int = 4,
    per_query_results: int = 5,
    max_pages_to_read: int = 5,
    time_range: str = "",
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Run bounded parallel Tavily queries, deduplicate by URL/domain, and fetch top full-text pages."""
    clean_queries = [q.strip()[:200] for q in queries if (q or "").strip()][
        :max_queries
    ]
    if not clean_queries:
        return [], {"tavily_calls": 0, "candidates": 0, "pages_read": 0}

    raw_results: list[dict[str, Any]] = []
    tavily_calls = 0

    with ThreadPoolExecutor(max_workers=min(4, len(clean_queries))) as ex:
        futs = {
            ex.submit(
                tavily_search,
                q,
                max_results=per_query_results,
                time_range=time_range,
            ): q
            for q in clean_queries
        }
        for fut in as_completed(futs):
            tavily_calls += 1
            try:
                raw_results.extend(fut.result())
            except Exception:
                continue

    # Deduplicate by normalized URL and limit to at most 2 per domain for cross-source diversity
    seen_urls: set[str] = set()
    domain_counts: dict[str, int] = {}
    deduped: list[dict[str, Any]] = []

    raw_results.sort(
        key=lambda x: (
            1 if x.get("published_date") else 0,
            x.get("published_date") or "",
            x.get("score") or 0.0,
        ),
        reverse=True,
    )

    for item in raw_results:
        u = item.get("url") or ""
        if not u or u in seen_urls:
            continue
        host = urllib.parse.urlparse(u).netloc.lower().replace("www.", "")
        if domain_counts.get(host, 0) >= 2:
            continue
        seen_urls.add(u)
        domain_counts[host] = domain_counts.get(host, 0) + 1
        item["domain"] = host
        deduped.append(item)

    # Enrich top pages with full-text extraction (bounded)
    top_for_read = deduped[:max_pages_to_read]
    pages_read = 0
    if top_for_read:
        with ThreadPoolExecutor(max_workers=min(4, len(top_for_read))) as ex:
            futs = {
                ex.submit(extract_url, it["url"], True): it for it in top_for_read
            }
            for fut in as_completed(futs):
                it = futs[fut]
                try:
                    res = fut.result()
                    if res.get("ok") and res.get("text"):
                        it["full_text"] = res["text"][:4000]
                        it["extraction_method"] = res.get("method")
                        if not it.get("published_date") and res.get("published_at"):
                            it["published_date"] = res["published_at"]
                        pages_read += 1
                except Exception:
                    continue

    metrics = {
        "tavily_calls": tavily_calls,
        "candidates": len(deduped),
        "pages_read": pages_read,
    }
    return deduped[: max(max_pages_to_read + 4, 8)], metrics
