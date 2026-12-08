from __future__ import annotations

import json
import os
import threading
import time
import urllib.parse
from collections import deque
from datetime import datetime, timezone
from typing import Any

from .config import settings


def normalize_url_for_cache(url: str) -> str:
    """Normalize URL for cache keying: strip whitespace and #fragment, preserve query params (critical for WeChat)."""
    raw = (url or "").strip()
    try:
        p = urllib.parse.urlsplit(raw)
        scheme = p.scheme.lower()
        netloc = p.netloc.lower()
        path = p.path or "/"
        return urllib.parse.urlunsplit((scheme, netloc, path, p.query, ""))
    except Exception:
        return raw


class URLCache:
    """Thread-safe bounded TTL cache (default 10 minutes) for /v1/wechat/raw and /v1/extract."""

    def __init__(self, ttl_seconds: int = 600, max_entries: int = 256) -> None:
        self.ttl_seconds = max(1, int(ttl_seconds))
        self.max_entries = max(16, int(max_entries))
        self._lock = threading.Lock()
        self._store: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}

    def get(self, key: tuple[Any, ...]) -> dict[str, Any] | None:
        now = time.time()
        with self._lock:
            item = self._store.get(key)
            if item is None:
                return None
            expires_at, payload = item
            if now >= expires_at:
                self._store.pop(key, None)
                return None
            return dict(payload)

    def set(self, key: tuple[Any, ...], payload: dict[str, Any]) -> None:
        now = time.time()
        expires_at = now + self.ttl_seconds
        with self._lock:
            # Prune expired entries opportunistically
            if len(self._store) >= self.max_entries:
                expired = [k for k, (exp, _) in self._store.items() if now >= exp]
                for k in expired:
                    self._store.pop(k, None)
                while len(self._store) >= self.max_entries:
                    oldest_key = min(self._store.items(), key=lambda kv: kv[1][0])[0]
                    self._store.pop(oldest_key, None)
            self._store[key] = (expires_at, dict(payload))

    def size(self) -> int:
        now = time.time()
        with self._lock:
            expired = [k for k, (exp, _) in self._store.items() if now >= exp]
            for k in expired:
                self._store.pop(k, None)
            return len(self._store)


def _percentile(sorted_vals: list[float], pct: float) -> float | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 1)
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    f = int(k)
    c = min(f + 1, len(sorted_vals) - 1)
    if f == c:
        return round(sorted_vals[f], 1)
    val = sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)
    return round(val, 1)


class SLAMetrics:
    """Thread-safe rolling SLA telemetry (zero user payloads or PII stored)."""

    def __init__(self, data_dir: str, max_window: int = 200) -> None:
        self.max_window = max_window
        self._lock = threading.Lock()
        self._started_at = time.time()
        self._started_at_iso = datetime.now(timezone.utc).isoformat()
        self._events: deque[dict[str, Any]] = deque(maxlen=max_window)
        self._totals: dict[str, int] = {
            "total": 0,
            "succeeded": 0,
            "failed_no_charge": 0,
            "cache_hits": 0,
        }
        os.makedirs(data_dir, exist_ok=True)
        self._path = os.path.join(data_dir, "sla_stats.json")
        self._load()

    def _load(self) -> None:
        if not os.path.exists(self._path):
            return
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                data = json.load(f)
            totals = data.get("totals") or {}
            for k in self._totals:
                if isinstance(totals.get(k), int):
                    self._totals[k] = totals[k]
            for ev in (data.get("events") or [])[-self.max_window :]:
                if isinstance(ev, dict) and "endpoint" in ev:
                    self._events.append(ev)
        except Exception:
            pass

    def _persist(self) -> None:
        try:
            tmp = f"{self._path}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "totals": self._totals,
                        "events": list(self._events),
                    },
                    f,
                )
            os.replace(tmp, self._path)
        except Exception:
            pass

    def record(
        self,
        endpoint: str,
        *,
        ok: bool,
        latency_ms: float,
        cached: bool = False,
        status_code: int = 200,
    ) -> None:
        ev = {
            "endpoint": endpoint,
            "ok": bool(ok),
            "latency_ms": round(float(latency_ms), 1),
            "cached": bool(cached),
            "status_code": int(status_code),
            "ts": int(time.time()),
        }
        with self._lock:
            self._events.append(ev)
            self._totals["total"] += 1
            if ok:
                self._totals["succeeded"] += 1
            else:
                self._totals["failed_no_charge"] += 1
            if cached:
                self._totals["cache_hits"] += 1
            self._persist()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            events = list(self._events)
            totals = dict(self._totals)

        latencies = sorted(
            float(e["latency_ms"]) for e in events if e.get("ok") and "latency_ms" in e
        )
        win_total = len(events)
        win_ok = sum(1 for e in events if e.get("ok"))
        win_cached = sum(1 for e in events if e.get("cached"))

        per_ep: dict[str, dict[str, Any]] = {}
        ep_groups: dict[str, list[dict[str, Any]]] = {}
        for e in events:
            ep_groups.setdefault(e["endpoint"], []).append(e)

        for ep, items in sorted(ep_groups.items()):
            ep_ok = [x for x in items if x.get("ok")]
            ep_lats = sorted(float(x["latency_ms"]) for x in ep_ok)
            per_ep[ep] = {
                "requests": len(items),
                "success_rate_pct": round(100.0 * len(ep_ok) / len(items), 2),
                "cache_hits": sum(1 for x in items if x.get("cached")),
                "p50_ms": _percentile(ep_lats, 50),
                "p95_ms": _percentile(ep_lats, 95),
            }

        return {
            "started_at": self._started_at_iso,
            "uptime_seconds": round(time.time() - self._started_at, 1),
            "window_size": self.max_window,
            "window_requests": win_total,
            "total_requests": totals["total"],
            "succeeded": totals["succeeded"],
            "failed_no_charge": totals["failed_no_charge"],
            "success_rate_pct": (
                round(100.0 * win_ok / win_total, 2) if win_total else None
            ),
            "cache_hits": totals["cache_hits"],
            "window_cache_hit_rate_pct": (
                round(100.0 * win_cached / win_total, 2) if win_total else None
            ),
            "p50_ms": _percentile(latencies, 50),
            "p95_ms": _percentile(latencies, 95),
            "active_cache_entries": url_cache.size(),
            "cache_ttl_seconds": url_cache.ttl_seconds,
            "per_endpoint": per_ep,
        }


url_cache = URLCache(ttl_seconds=settings.cache_ttl_seconds, max_entries=256)
sla_metrics = SLAMetrics(data_dir=settings.data_dir, max_window=200)
