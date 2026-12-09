from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import requests

from .config import settings

PUSHPLUS_URL = "https://www.pushplus.plus/send"
BJ_TZ = timezone(timedelta(hours=8))


class AlertManager:
    """Lightweight non-blocking PushPlus alerting + upstream quota monitor with 15-min deduplication."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_sent: dict[str, float] = {}
        self._recent_422: dict[str, list[float]] = {}
        self._upstream_state: dict[str, dict[str, Any]] = {
            "llm": {"status": "ok", "last_error": "", "last_error_at": ""},
            "tavily": {"status": "ok", "last_error": "", "last_error_at": ""},
            "jina": {"status": "ok", "last_error": "", "last_error_at": ""},
        }

    def _now_bj(self) -> str:
        return datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S (UTC+8)")

    def mark_upstream_ok(self, provider: str) -> None:
        with self._lock:
            st = self._upstream_state.get(provider)
            if st is not None and st.get("status") != "ok":
                st["status"] = "ok"
                st["last_error"] = ""

    def upstream_snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {k: dict(v) for k, v in self._upstream_state.items()}

    def _send_async(self, title: str, content_md: str) -> None:
        token = settings.pushplus_token
        if not token:
            return

        def _worker() -> None:
            try:
                requests.post(
                    PUSHPLUS_URL,
                    json={
                        "token": token,
                        "title": title[:80],
                        "content": content_md,
                        "template": "markdown",
                    },
                    timeout=10,
                )
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True, name="pushplus-alert").start()

    def _should_send(self, dedup_key: str, cooldown_seconds: int | None = None) -> bool:
        cd = settings.alert_dedup_seconds if cooldown_seconds is None else cooldown_seconds
        now = time.time()
        with self._lock:
            prev = self._last_sent.get(dedup_key, 0.0)
            if now - prev < cd:
                return False
            self._last_sent[dedup_key] = now
            return True

    def notify_upstream_issue(
        self,
        provider: str,
        *,
        severity: str,
        detail: str,
    ) -> None:
        """Called when LLM / Tavily / Jina hits 401/402/429/quota exhaustion or total failure."""
        ts_str = self._now_bj()
        with self._lock:
            self._upstream_state[provider] = {
                "status": severity,
                "last_error": detail[:240],
                "last_error_at": ts_str,
            }
        dedup_key = f"upstream:{provider}:{severity}"
        if not self._should_send(dedup_key):
            return
        title = f"⚠️ GattyAgent 上游告警：{provider.upper()} ({severity})"
        body = (
            f"### ⚠️ GattyAgent 上游配额/服务异常\n\n"
            f"- **上游服务**：`{provider}`\n"
            f"- **异常级别**：`{severity}`\n"
            f"- **报错详情**：`{detail[:400]}`\n"
            f"- **发生时间**：{ts_str}\n"
            f"- **说明**：同类告警 15 分钟内只推送 1 次；请检查 Mac mini `~/CP/gatty-agent/.env` 对应 Key 余额并及时补充。\n"
        )
        self._send_async(title, body)

    def notify_endpoint_error(
        self,
        endpoint: str,
        *,
        status_code: int,
        detail: str,
    ) -> None:
        """Alert immediately on 500/502, or on >=3 consecutive 422s within 10 minutes."""
        now = time.time()
        if status_code == 422:
            with self._lock:
                arr = [t for t in self._recent_422.get(endpoint, []) if now - t <= 600]
                arr.append(now)
                self._recent_422[endpoint] = arr
                if len(arr) < 3:
                    return
            dedup_key = f"ep422:{endpoint}"
            if not self._should_send(dedup_key):
                return
            title = f"⚠️ GattyAgent 连续 422 告警：{endpoint}"
            body = (
                f"### ⚠️ 10 分钟内连续出现 ≥3 次 422 提取失败\n\n"
                f"- **接口**：`{endpoint}`\n"
                f"- **最近报错**：`{detail[:400]}`\n"
                f"- **扣费保护**：已触发 x402 post-handler 保护，买家未扣费（$0）\n"
                f"- **时间**：{self._now_bj()}\n"
            )
            self._send_async(title, body)
            return

        dedup_key = f"ep{status_code}:{endpoint}"
        if not self._should_send(dedup_key):
            return
        title = f"🚨 GattyAgent 付费接口报错 HTTP {status_code}：{endpoint}"
        body = (
            f"### 🚨 外部付费调用遇到服务端异常\n\n"
            f"- **接口**：`{endpoint}`\n"
            f"- **状态码**：`HTTP {status_code}`（买家未扣费）\n"
            f"- **错误详情**：`{detail[:400]}`\n"
            f"- **时间**：{self._now_bj()}\n"
            f"- **建议**：检查上游 Tavily / Jina / LLM 额度或 Mac mini 容器日志。\n"
        )
        self._send_async(title, body)

    def notify_revenue(
        self,
        endpoint: str,
        *,
        price_usd: str,
        elapsed_seconds: float,
        cached: bool = False,
    ) -> None:
        """Optional celebratory ping when a paid call succeeds (200/202)."""
        if not settings.alert_on_revenue or not settings.pushplus_token:
            return
        title = f"💰 GattyAgent 入账 {price_usd} USDC"
        body = (
            f"### 🎉 收到一笔 Base 主网 USDC 付费调用\n\n"
            f"- **接口**：`{endpoint}`\n"
            f"- **金额**：**{price_usd} USDC**（零手续费直达 `0xE843...F71B`）\n"
            f"- **耗时**：`{elapsed_seconds:.2f}s`（缓存命中：`{'是' if cached else '否'}`）\n"
            f"- **时间**：{self._now_bj()}\n"
        )
        self._send_async(title, body)

    def send_test(self) -> dict[str, Any]:
        """Synchronously send a one-shot test notification to verify PushPlus token."""
        token = settings.pushplus_token
        if not token:
            return {"ok": False, "error": "PUSHPLUS_TOKEN is not configured"}
        r = requests.post(
            PUSHPLUS_URL,
            json={
                "token": token,
                "title": "✅ GattyAgent 微信告警通道测试成功",
                "content": (
                    f"### ✅ GattyAgent PushPlus 实时告警已连通\n\n"
                    f"- **监控范围**：Tavily / Jina / LLM 额度异常、付费接口 500/502 报错、连续 422 失败\n"
                    f"- **到账播报**：已开启（收到 Base 主网 USDC 付费调用自动提醒）\n"
                    f"- **防轰炸机制**：同类告警 `{settings.alert_dedup_seconds}s` 去重\n"
                    f"- **时间**：{self._now_bj()}\n"
                ),
                "template": "markdown",
            },
            timeout=12,
        )
        return {"ok": r.status_code == 200, "http_status": r.status_code, "response": r.json()}


alerts = AlertManager()
