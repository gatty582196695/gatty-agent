from __future__ import annotations

import base64
import json
import re
import threading
import time
import urllib.parse
from collections import defaultdict
from typing import Any, Callable, Awaitable

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

from .alerts import alerts, extract_request_meta
from .config import settings
from .telemetry import sla_metrics


def _normalize_path(raw_path: str) -> str:
    p = urllib.parse.unquote(raw_path or "/")
    p = re.sub(r"/+", "/", p)
    if len(p) > 1 and p.endswith("/"):
        p = p[:-1]
    return p.lower()


def _parse_settlement_header(raw_hdr: str | None) -> tuple[bool, str, str]:
    """Decode x402 PAYMENT-RESPONSE header -> (success, tx_hash, verified_payer)."""
    if not raw_hdr:
        return False, "", ""
    try:
        padded = raw_hdr + "=" * (-len(raw_hdr) % 4)
        data = json.loads(base64.b64decode(padded).decode("utf-8"))
        if not isinstance(data, dict):
            return False, "", ""
        ok = bool(data.get("success"))
        tx = str(data.get("transaction") or "").strip()
        payer = str(data.get("payer") or "").strip()
        return ok, tx, payer
    except Exception:
        return False, "", ""


class WalletConcurrencyGuard:
    """Limits concurrent in-flight paid requests per payer wallet to block same-balance race attacks."""

    def __init__(self, max_per_wallet: int = 1) -> None:
        self._lock = threading.Lock()
        self._in_flight: dict[str, int] = defaultdict(int)
        self._max = max(1, int(max_per_wallet))

    def try_acquire(self, payer: str) -> bool:
        key = (payer or "").strip().lower()
        if not key:
            return True
        with self._lock:
            if self._in_flight[key] >= self._max:
                return False
            self._in_flight[key] += 1
            return True

    def release(self, payer: str) -> None:
        key = (payer or "").strip().lower()
        if not key:
            return
        with self._lock:
            cur = self._in_flight.get(key, 0)
            if cur <= 1:
                self._in_flight.pop(key, None)
            else:
                self._in_flight[key] = cur - 1


class AbuseGuard:
    """Sliding-window rate limiter against 422 upstream-burn abuse and /mcp request floods."""

    def __init__(
        self,
        *,
        max_422_per_10m: int = 8,
        mcp_max_rpm: int = 60,
    ) -> None:
        self._lock = threading.Lock()
        self._strikes_422: dict[str, list[float]] = defaultdict(list)
        self._mcp_hits: dict[str, list[float]] = defaultdict(list)
        self._max_422 = max(3, int(max_422_per_10m))
        self._mcp_max_rpm = max(10, int(mcp_max_rpm))

    @staticmethod
    def _clean_ip(ip_with_country: str) -> str:
        return (ip_with_country or "").split(" ", 1)[0].strip().lower()

    def is_blocked_422(self, payer: str, client_ip: str) -> bool:
        now = time.time()
        cutoff = now - 600.0
        keys = []
        if payer and payer.strip():
            keys.append("w:" + payer.strip().lower())
        ip_clean = self._clean_ip(client_ip)
        if ip_clean and ip_clean not in ("unknown", "127.0.0.1", "::1"):
            keys.append("ip:" + ip_clean)
        if not keys:
            return False
        with self._lock:
            for k in keys:
                arr = [t for t in self._strikes_422.get(k, []) if t >= cutoff]
                if arr:
                    self._strikes_422[k] = arr
                else:
                    self._strikes_422.pop(k, None)
                if len(arr) >= self._max_422:
                    return True
        return False

    def record_422(self, payer: str, client_ip: str) -> None:
        now = time.time()
        cutoff = now - 600.0
        with self._lock:
            if payer and payer.strip():
                k = "w:" + payer.strip().lower()
                arr = [t for t in self._strikes_422.get(k, []) if t >= cutoff]
                arr.append(now)
                self._strikes_422[k] = arr
            ip_clean = self._clean_ip(client_ip)
            if ip_clean and ip_clean not in ("unknown", "127.0.0.1", "::1"):
                k = "ip:" + ip_clean
                arr = [t for t in self._strikes_422.get(k, []) if t >= cutoff]
                arr.append(now)
                self._strikes_422[k] = arr

    def allow_mcp_request(self, client_ip: str) -> bool:
        ip_clean = self._clean_ip(client_ip)
        if not ip_clean or ip_clean in ("unknown", "127.0.0.1", "::1"):
            return True
        now = time.time()
        cutoff = now - 60.0
        with self._lock:
            arr = [t for t in self._mcp_hits.get(ip_clean, []) if t >= cutoff]
            if len(arr) >= self._mcp_max_rpm:
                self._mcp_hits[ip_clean] = arr
                return False
            arr.append(now)
            self._mcp_hits[ip_clean] = arr
            # Periodically prune stale map entries to bound memory
            if len(self._mcp_hits) > 2000:
                stale = [k for k, v in self._mcp_hits.items() if not v or v[-1] < cutoff]
                for k in stale:
                    self._mcp_hits.pop(k, None)
            return True


wallet_guard = WalletConcurrencyGuard(max_per_wallet=settings.max_concurrent_per_wallet)
abuse_guard = AbuseGuard(
    max_422_per_10m=settings.max_422_per_window,
    mcp_max_rpm=settings.mcp_max_rpm_per_ip,
)


class PaidSettlementGuardMiddleware(BaseHTTPMiddleware):
    """Wraps PaymentMiddlewareASGI to:
    1. Enforce per-wallet in-flight concurrency locks (blocks same-balance race attacks).
    2. Rate-limit repeated HTTP 422 upstream-burn attempts per wallet/IP.
    3. Defer async job worker launch (POST /v1/research/deep) until on-chain settlement succeeds.
    4. Emit revenue alerts & ledger updates ONLY after verified PAYMENT-RESPONSE success=True.
    """

    def __init__(self, app: ASGIApp, paid_route_keys: list[str]) -> None:
        super().__init__(app)
        self._paid_routes: set[tuple[str, str]] = set()
        for key in paid_route_keys:
            parts = key.strip().split(" ", 1)
            if len(parts) == 2:
                self._paid_routes.add((parts[0].upper(), _normalize_path(parts[1])))

    def _is_paid_route(self, method: str, path: str) -> bool:
        return (method.upper(), _normalize_path(path)) in self._paid_routes

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if not self._is_paid_route(request.method, request.url.path):
            return await call_next(request)

        # Unpaid discovery probes (no payment header) pass directly to PaymentMiddlewareASGI -> 402
        has_payment_hdr = bool(
            request.headers.get("payment-signature") or request.headers.get("x-payment")
        )
        if not has_payment_hdr:
            return await call_next(request)

        req_meta = extract_request_meta(request)
        payer = req_meta.get("payer", "")
        client_ip = req_meta.get("client_ip", "unknown")

        # 1. Anti-422 upstream-burn guard (blocks repeated crafted 422 Vision/Jina burn)
        if abuse_guard.is_blocked_422(payer, client_ip):
            return JSONResponse(
                status_code=429,
                content={
                    "error": "rate_limited_422",
                    "detail": "Too many failed (HTTP 422) extraction requests in the last 10 minutes. Retry after cooldown.",
                    "charged_usdc": "0",
                },
                headers={"Retry-After": "120"},
            )

        # 2. Per-wallet concurrency lock (blocks concurrent same-balance front-run races)
        acquired = wallet_guard.try_acquire(payer)
        if not acquired:
            return JSONResponse(
                status_code=429,
                content={
                    "error": "wallet_concurrency_limit",
                    "detail": "A paid request from this wallet is already in flight. Wait for settlement to complete and retry.",
                    "charged_usdc": "0",
                },
                headers={"Retry-After": "2"},
            )

        request.state.revenue_context = None
        request.state.post_settlement_start = None
        request.state.post_settlement_abort = None

        try:
            response = await call_next(request)
        except Exception:
            abort_fn = getattr(request.state, "post_settlement_abort", None)
            if callable(abort_fn):
                try:
                    abort_fn()
                except Exception:
                    pass
            raise
        finally:
            wallet_guard.release(payer)

        # Track 422 strikes for anti-burn limiter
        if response.status_code == 422:
            abuse_guard.record_422(payer, client_ip)
            return response

        rev_ctx: dict[str, Any] | None = getattr(request.state, "revenue_context", None)
        start_fn = getattr(request.state, "post_settlement_start", None)
        abort_fn = getattr(request.state, "post_settlement_abort", None)

        if rev_ctx is None:
            return response

        pay_resp_hdr = response.headers.get("payment-response") or response.headers.get(
            "x-payment-response"
        )
        settled_ok, tx_hash, verified_payer = _parse_settlement_header(pay_resp_hdr)

        if 200 <= response.status_code < 300 and settled_ok:
            # Launch deferred async worker (e.g. deep research) ONLY after on-chain settlement succeeded
            if callable(start_fn):
                try:
                    start_fn()
                except Exception:
                    pass

            final_meta = dict(rev_ctx.get("req_meta") or req_meta)
            if verified_payer:
                final_meta["payer"] = verified_payer

            sla_metrics.record(
                rev_ctx["endpoint"],
                ok=True,
                latency_ms=float(rev_ctx["elapsed_seconds"]) * 1000.0,
                cached=bool(rev_ctx.get("cached")),
                status_code=response.status_code,
            )
            alerts.notify_revenue(
                rev_ctx["endpoint"],
                price_usd=rev_ctx["price_usd"],
                elapsed_seconds=float(rev_ctx["elapsed_seconds"]),
                cached=bool(rev_ctx.get("cached")),
                req_meta=final_meta,
                params_summary=str(rev_ctx.get("params_summary") or ""),
                tx_hash=tx_hash,
            )
            return response

        # Handler returned 2xx, yet on-chain settlement FAILED (e.g. front-run balance drain)
        if callable(abort_fn):
            try:
                abort_fn()
            except Exception:
                pass

        alerts.notify_settlement_blocked(
            endpoint=rev_ctx["endpoint"],
            price_usd=rev_ctx["price_usd"],
            status_code=response.status_code,
            req_meta=rev_ctx.get("req_meta") or req_meta,
            params_summary=str(rev_ctx.get("params_summary") or ""),
        )
        return response
