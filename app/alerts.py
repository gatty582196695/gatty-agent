from __future__ import annotations

import base64
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import requests
from fastapi import Request

from .config import settings

PUSHPLUS_URL = "https://www.pushplus.plus/send"
BJ_TZ = timezone(timedelta(hours=8))


def _short_addr(addr: str) -> str:
    a = (addr or "").strip()
    if len(a) >= 12 and a.startswith("0x"):
        return f"{a[:6]}...{a[-4:]}"
    return a or "unknown"


def _parse_usd(price_str: str) -> float:
    try:
        return float((price_str or "0").replace("$", "").strip())
    except Exception:
        return 0.0


def extract_request_meta(request: Request) -> dict[str, str]:
    """Extract payer wallet (from x402 PaymentMiddleware state or header), real client IP, and User-Agent."""
    payer = ""

    # 1. Preferred: official x402 PaymentMiddlewareASGI populates request.state.payment_payload
    pp = getattr(request.state, "payment_payload", None)
    if pp is not None:
        payload = getattr(pp, "payload", None)
        if payload is None and isinstance(pp, dict):
            payload = pp.get("payload")
        if isinstance(payload, dict):
            auth = payload.get("authorization")
            if isinstance(auth, dict) and auth.get("from"):
                payer = str(auth["from"]).strip()
            elif payload.get("from"):
                payer = str(payload["from"]).strip()
            elif payload.get("payer"):
                payer = str(payload["payer"]).strip()

    # 2. Fallback: decode PAYMENT-SIGNATURE / X-PAYMENT base64 header
    if not payer:
        raw_hdr = request.headers.get("payment-signature") or request.headers.get("x-payment")
        if raw_hdr:
            try:
                padded = raw_hdr + "=" * (-len(raw_hdr) % 4)
                decoded = json.loads(base64.b64decode(padded).decode("utf-8"))
                if isinstance(decoded, dict):
                    pl = decoded.get("payload") if isinstance(decoded.get("payload"), dict) else decoded
                    auth = pl.get("authorization") if isinstance(pl.get("authorization"), dict) else {}
                    payer = str(auth.get("from") or pl.get("from") or pl.get("payer") or "").strip()
            except Exception:
                pass

    ip = (
        request.headers.get("cf-connecting-ip")
        or (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        or (request.client.host if request.client else "")
        or "unknown"
    )
    ua = (request.headers.get("user-agent") or "unknown").strip()[:64]
    country = (request.headers.get("cf-ipcountry") or "").strip()
    if country:
        ip = f"{ip} ({country})"

    return {"payer": payer, "client_ip": ip, "user_agent": ua}


class AlertManager:
    """Lightweight non-blocking PushPlus alerting + external-vs-test revenue ledger + upstream quota monitor."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_sent: dict[str, float] = {}
        self._recent_422: dict[str, list[float]] = {}
        self._upstream_state: dict[str, dict[str, Any]] = {
            "llm": {"status": "ok", "last_error": "", "last_error_at": ""},
            "tavily": {"status": "ok", "last_error": "", "last_error_at": ""},
            "jina": {"status": "ok", "last_error": "", "last_error_at": ""},
        }
        self._ledger: dict[str, Any] = {
            "external_calls": 0,
            "external_usdc": 0.0,
            "test_calls": 0,
            "test_usdc": 0.0,
            "today_date": "",
            "today_external_calls": 0,
            "today_external_usdc": 0.0,
        }
        os.makedirs(settings.data_dir, exist_ok=True)
        self._ledger_path = os.path.join(settings.data_dir, "revenue_stats.json")
        self._load_ledger()

    def _now_bj_dt(self) -> datetime:
        return datetime.now(BJ_TZ)

    def _now_bj(self) -> str:
        return self._now_bj_dt().strftime("%Y-%m-%d %H:%M:%S (UTC+8)")

    def _load_ledger(self) -> None:
        if not os.path.exists(self._ledger_path):
            return
        try:
            with open(self._ledger_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for k in self._ledger:
                    if k in data:
                        self._ledger[k] = data[k]
        except Exception:
            pass

    def _persist_ledger(self) -> None:
        try:
            tmp = f"{self._ledger_path}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._ledger, f)
            os.replace(tmp, self._ledger_path)
        except Exception:
            pass

    def _record_ledger(self, *, is_test: bool, amount_usd: float) -> dict[str, Any]:
        today = self._now_bj_dt().strftime("%Y-%m-%d")
        with self._lock:
            if self._ledger["today_date"] != today:
                self._ledger["today_date"] = today
                self._ledger["today_external_calls"] = 0
                self._ledger["today_external_usdc"] = 0.0
            if is_test:
                self._ledger["test_calls"] += 1
                self._ledger["test_usdc"] = round(float(self._ledger["test_usdc"]) + amount_usd, 6)
            else:
                self._ledger["external_calls"] += 1
                self._ledger["external_usdc"] = round(float(self._ledger["external_usdc"]) + amount_usd, 6)
                self._ledger["today_external_calls"] += 1
                self._ledger["today_external_usdc"] = round(float(self._ledger["today_external_usdc"]) + amount_usd, 6)
            self._persist_ledger()
            return dict(self._ledger)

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

    def _classify_payer(self, payer: str) -> tuple[bool, str]:
        low = (payer or "").strip().lower()
        if low and low in settings.test_buyer_set:
            return True, "🧪 自测钱包"
        if low:
            return False, "🔥 外部真实买家"
        return False, "👤 未知付款方"

    def notify_upstream_issue(
        self,
        provider: str,
        *,
        severity: str,
        detail: str,
    ) -> None:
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
            f"### ⚠️ GattyAgent 上游配额 / Key 异常\n\n"
            f"- **上游服务**：`{provider}`\n"
            f"- **异常级别**：`{severity}`\n"
            f"- **报错详情**：`{detail[:400]}`\n"
            f"- **发生时间**：{ts_str}\n"
            f"- **排查建议**：检查 Mac mini `~/CP/gatty-agent/.env` 中对应 Key 的余额/额度（同类告警 15 分钟去重）。\n"
        )
        self._send_async(title, body)

    def notify_endpoint_error(
        self,
        endpoint: str,
        *,
        status_code: int,
        detail: str,
        req_meta: dict[str, str] | None = None,
        params_summary: str = "",
    ) -> None:
        meta = req_meta or {}
        payer = meta.get("payer", "")
        is_test, payer_tag = self._classify_payer(payer)
        ip = meta.get("client_ip", "unknown")
        ua = meta.get("user_agent", "unknown")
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
            title = f"⚠️ 连续 422 告警：{endpoint}"
            body = (
                f"### ⚠️ 10 分钟内连续出现 ≥3 次 422 失败\n\n"
                f"- **接口**：`{endpoint}`\n"
                f"- **调用方**：{payer_tag} (`{_short_addr(payer)}`)\n"
                f"- **请求参数**：`{params_summary[:140] or '-'}`\n"
                f"- **客户端**：`{ip}` · `{ua}`\n"
                f"- **最近报错**：`{detail[:400]}`\n"
                f"- **扣费保护**：已触发 x402 post-handler 保护，买家 **$0 扣费**\n"
                f"- **时间**：{self._now_bj()}\n"
            )
            self._send_async(title, body)
            return

        dedup_key = f"ep{status_code}:{endpoint}"
        if not self._should_send(dedup_key):
            return
        title = f"🚨 付费接口报错 HTTP {status_code}：{endpoint}"
        body = (
            f"### 🚨 付费调用遇到服务端异常\n\n"
            f"- **接口**：`{endpoint}`\n"
            f"- **状态码**：`HTTP {status_code}`（买家 **$0 未扣费**）\n"
            f"- **调用方**：{payer_tag} (`{payer or 'unknown'}`)\n"
            f"- **请求参数**：`{params_summary[:140] or '-'}`\n"
            f"- **客户端**：`{ip}` · `{ua}`\n"
            f"- **错误详情**：`{detail[:400]}`\n"
            f"- **时间**：{self._now_bj()}\n"
        )
        self._send_async(title, body)

    def notify_settlement_blocked(
        self,
        endpoint: str,
        *,
        price_usd: str,
        status_code: int,
        req_meta: dict[str, str] | None = None,
        params_summary: str = "",
    ) -> None:
        """Security alert when handler ran but on-chain settlement failed (blocks fake revenue & flags front-run drains)."""
        meta = req_meta or {}
        payer = meta.get("payer", "")
        _, payer_tag = self._classify_payer(payer)
        ip = meta.get("client_ip", "unknown")
        ua = meta.get("user_agent", "unknown")
        dedup_key = f"settle_blocked:{endpoint}:{payer or ip}"
        if not self._should_send(dedup_key):
            return
        title = f"🛡️ 结算失败拦截（未记账）：{endpoint}"
        body = (
            f"### 🛡️ 链上扣款失败，已拦截正文且未记入收入\n\n"
            f"- **接口**：`{endpoint}`（标价 **{price_usd} USDC**）\n"
            f"- **最终状态码**：`HTTP {status_code}`（客户端未拿到正文，后台任务已中止）\n"
            f"- **疑似付款方**：{payer_tag} (`{payer or 'unknown'}`)\n"
            f"- **请求参数**：`{params_summary[:140] or '-'}`\n"
            f"- **客户端**：`{ip}` · `{ua}`\n"
            f"- **说明**：可能为余额不足、链上节点波动或抢跑撤资尝试，本次已彻底拦截。\n"
            f"- **时间**：{self._now_bj()}\n"
        )
        self._send_async(title, body)

    def notify_revenue(
        self,
        endpoint: str,
        *,
        price_usd: str,
        elapsed_seconds: float,
        cached: bool = False,
        req_meta: dict[str, str] | None = None,
        params_summary: str = "",
        tx_hash: str = "",
    ) -> None:
        meta = req_meta or {}
        payer = meta.get("payer", "")
        is_test, payer_tag = self._classify_payer(payer)
        amount = _parse_usd(price_usd)
        ledger = self._record_ledger(is_test=is_test, amount_usd=amount)

        if not settings.alert_on_revenue or not settings.pushplus_token:
            return

        short_ep = endpoint.split(" ", 1)[-1]
        if is_test:
            title = f"🧪 自测入账 {price_usd} · {short_ep}"
        else:
            title = f"🔥💰 外部入账 {price_usd} · {short_ep}"

        ip = meta.get("client_ip", "unknown")
        ua = meta.get("user_agent", "unknown")
        payer_line = (
            f"[{_short_addr(payer)}](https://basescan.org/address/{payer}) (`{payer}`)"
            if payer.startswith("0x")
            else "`unknown`"
        )
        tx_line = (
            f"- **链上回执**：[{tx_hash[:12]}...{tx_hash[-6:]}](https://basescan.org/tx/{tx_hash})（✅ 已确认落链）\n"
            if tx_hash.startswith("0x")
            else ""
        )
        merchant_url = f"https://basescan.org/token/{settings.usdc_contract}?a={settings.x402_pay_to}"

        body = (
            f"### {payer_tag} · {price_usd} USDC 确认到账\n\n"
            f"- **来源判定**：**{payer_tag}**\n"
            f"- **付款钱包**：{payer_line}\n"
            f"{tx_line}"
            f"- **调用接口**：`{endpoint}`（**{price_usd} USDC** · Base Mainnet）\n"
            f"- **查了什么**：`{params_summary[:160] or '-'}`\n"
            f"- **性能指标**：耗时 `{elapsed_seconds:.2f}s` · 缓存命中：`{'是' if cached else '否'}`\n"
            f"- **客户端信息**：`{ip}` · `{ua}`\n"
            f"- **今日外部战绩**：`{ledger['today_external_calls']}` 笔 / **${ledger['today_external_usdc']:.3f} USDC**\n"
            f"- **累计外部战绩**：`{ledger['external_calls']}` 笔 / **${ledger['external_usdc']:.3f} USDC**（自测累计 `{ledger['test_calls']}` 笔）\n"
            f"- **收款流水**：[在 BaseScan 查看主钱包 USDC]({merchant_url})\n"
            f"- **时间**：{self._now_bj()}\n"
        )
        self._send_async(title, body)

    def send_test(self) -> dict[str, Any]:
        token = settings.pushplus_token
        if not token:
            return {"ok": False, "error": "PUSHPLUS_TOKEN is not configured"}
        merchant_url = f"https://basescan.org/token/{settings.usdc_contract}?a={settings.x402_pay_to}"
        r = requests.post(
            PUSHPLUS_URL,
            json={
                "token": token,
                "title": "✅ 通知升级：已支持真假买家识别与参数摘要",
                "content": (
                    f"### ✅ GattyAgent 推送卡片已升级\n\n"
                    f"- **标题秒辨真假**：外部买家显示 `🔥💰 外部入账`，测试钱包显示 `🧪 自测入账`\n"
                    f"- **新增关键字段**：付款钱包地址（直达 BaseScan）、对方查了什么参数、来源 IP/地区、客户端 User-Agent、今日/累计外部战绩统计\n"
                    f"- **收款地址**：[查看主钱包 USDC 流水]({merchant_url})\n"
                    f"- **时间**：{self._now_bj()}\n"
                ),
                "template": "markdown",
            },
            timeout=12,
        )
        return {"ok": r.status_code == 200, "http_status": r.status_code, "response": r.json()}


alerts = AlertManager()
