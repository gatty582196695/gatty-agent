from __future__ import annotations

import json
import re
import threading
import time
from collections import deque
from typing import Any, Optional

from openai import OpenAI

from .alerts import alerts
from .config import settings


class _RateLimiter:
    """Sliding-window per-minute RPM cap to guarantee GattyAgent never saturates upstream quotas."""

    def __init__(self, max_rpm: int):
        self.max_rpm = max(1, max_rpm)
        self._lock = threading.Lock()
        self._ts: deque[float] = deque()

    def acquire(self) -> None:
        while True:
            wait_for = 0.0
            with self._lock:
                now = time.monotonic()
                while self._ts and now - self._ts[0] >= 60.0:
                    self._ts.popleft()
                if len(self._ts) < self.max_rpm:
                    self._ts.append(now)
                    return
                wait_for = 60.0 - (now - self._ts[0]) + 0.05
            time.sleep(min(wait_for, 2.0))


_limiter = _RateLimiter(settings.llm_max_rpm)
_key_lock = threading.Lock()
_backup_cursor = 0
_key_cooldown: dict[str, float] = {}


def _ordered_keys() -> list[str]:
    """Primary-first priority ordering: always try keys[0] first when healthy;
    only fall back to round-robin backup keys (keys[1:]) if primary is rate-limited or cooling down.
    """
    global _backup_cursor
    keys = settings.llm_api_keys
    if not keys:
        return []
    primary = keys[0]
    backups = keys[1:]
    with _key_lock:
        if backups:
            start = _backup_cursor % len(backups)
            _backup_cursor += 1
            ordered_backups = backups[start:] + backups[:start]
        else:
            ordered_backups = []
        ordered = [primary] + ordered_backups
        now = time.time()
        return [k for k in ordered if now >= _key_cooldown.get(k, 0)] + [
            k for k in ordered if now < _key_cooldown.get(k, 0)
        ]


def _mask_key(key: str) -> str:
    return f"****{key[-4:]}" if len(key) >= 4 else "****"


def _mark_down(key: str, seconds: float = 30.0) -> None:
    with _key_lock:
        _key_cooldown[key] = time.time() + seconds


def _extract_json_block(text: str) -> Optional[dict[str, Any]]:
    raw = (text or "").strip()
    if not raw:
        return None
    # Strip fenced markdown blocks if present
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw, re.IGNORECASE)
    if m:
        raw = m.group(1).strip()
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {"data": parsed}
    except json.JSONDecodeError:
        pass
    # Fallback: locate outermost {...}
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        try:
            parsed = json.loads(raw[start : end + 1])
            return parsed if isinstance(parsed, dict) else {"data": parsed}
        except json.JSONDecodeError:
            return None
    return None


def chat_text(
    system: str,
    user: str,
    *,
    model: Optional[str] = None,
    max_tokens: int = 8000,
    temperature: float = 0.2,
    timeout: float = 120.0,
) -> str:
    keys = _ordered_keys()
    if not keys:
        raise RuntimeError("LLM_API_KEYS is not configured")

    target_model = model or settings.llm_model
    last_err: Optional[Exception] = None

    for key in keys:
        _limiter.acquire()
        try:
            client = OpenAI(
                api_key=key,
                base_url=settings.llm_base_url,
                timeout=timeout,
                max_retries=0,
            )
            resp = client.chat.completions.create(
                model=target_model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                max_tokens=max_tokens,
                temperature=temperature,
            )
            msg = resp.choices[0].message
            content = (msg.content or "").strip()
            if not content:
                # Reasoning models (e.g. DeepSeek-V4.1-Flash) may exhaust max_tokens in reasoning_content
                reasoning = (getattr(msg, "reasoning_content", None) or "").strip()
                raise RuntimeError(
                    f"Empty content (finish_reason={resp.choices[0].finish_reason}, reasoning_len={len(reasoning)})"
                )
            alerts.mark_upstream_ok("llm")
            return content
        except Exception as exc:
            last_err = exc
            err_s = str(exc)
            err_low = err_s.lower()
            tag = f"[{_mask_key(key)}] {err_s}"
            if "402" in err_s or "insufficient" in err_low or "balance" in err_low or "quota" in err_low:
                _mark_down(key, 600.0)
                alerts.notify_upstream_issue("llm", severity="quota_exhausted", detail=tag)
            elif "429" in err_s or "rate" in err_low:
                _mark_down(key, 45.0)
                alerts.notify_upstream_issue("llm", severity="rate_limited", detail=tag)
            elif "401" in err_s or "403" in err_s:
                _mark_down(key, 600.0)
                alerts.notify_upstream_issue("llm", severity="auth_error", detail=tag)
            elif "Empty content" not in err_s:
                _mark_down(key, 15.0)
            continue

    alerts.notify_upstream_issue("llm", severity="all_keys_failed", detail=str(last_err))
    raise RuntimeError(f"All LLM keys failed: {last_err}")


def chat_json(
    system: str,
    user: str,
    *,
    model: Optional[str] = None,
    max_tokens: int = 8000,
    temperature: float = 0.15,
    timeout: float = 120.0,
) -> dict[str, Any]:
    last_err: Optional[Exception] = None
    for attempt in range(2):
        try:
            eff_tokens = max_tokens if attempt == 0 else max(max_tokens, 14000)
            sys_prompt = (
                system
                if attempt == 0
                else system + " Keep reasoning minimal and output compact valid JSON immediately."
            )
            text = chat_text(
                sys_prompt,
                user,
                model=model,
                max_tokens=eff_tokens,
                temperature=temperature,
                timeout=timeout,
            )
            parsed = _extract_json_block(text)
            if parsed is not None:
                return parsed
            last_err = ValueError(f"LLM returned non-JSON payload: {text[:240]}")
        except Exception as exc:
            last_err = exc
    raise last_err or RuntimeError("chat_json failed")


def vision_transcribe_pdf_pages(images_b64: list[str], filename: str) -> str:
    """Use GLM-5.3-Flash vision model to transcribe scanned PDF pages into clean Markdown."""
    keys = _ordered_keys()
    if not keys or not images_b64:
        return ""

    content: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": (
                f"Transcribe the following {len(images_b64)} page(s) of scanned document '{filename}' "
                "into clean, faithful Markdown. Preserve headings, dates, numbers, tables, and entity names verbatim. "
                "Do not add commentary."
            ),
        }
    ]
    for b64 in images_b64[:5]:
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
            }
        )

    last_err: Optional[Exception] = None
    for key in keys:
        _limiter.acquire()
        try:
            client = OpenAI(
                api_key=key,
                base_url=settings.llm_base_url,
                timeout=120.0,
                max_retries=0,
            )
            resp = client.chat.completions.create(
                model=settings.llm_vision_model,
                messages=[{"role": "user", "content": content}],
                max_tokens=4000,
                temperature=0.1,
            )
            return (resp.choices[0].message.content or "").strip()
        except Exception as exc:
            last_err = exc
            _mark_down(key, 20.0)
            continue
    raise RuntimeError(f"Vision transcription failed: {last_err}")
