"""
Drop-in Python x402 Toolkit for LangChain, OpenAI Agents SDK, CrewAI & Custom AI Agents.

Gives any Python agent zero-subscription, pay-per-call Base Mainnet USDC access to GattyAgent:
  - hk_sfc_crypto_check($0.005): Official HK SFC licensed & suspicious crypto exchange compliance check
  - hkex_filings($0.005):        Official HKEXnews listed company filings across 17,000+ HK stocks
  - hk_regulatory_feed($0.003):  Live HKMA press/circulars + SFC + HKEX regulatory announcements
  - wechat_raw_scrape($0.008):   Anti-bot mp.weixin.qq.com scraper + optional embedded image Vision OCR
  - ocr_chinese_pdf($0.015):     Pure scanned Chinese/English PDF -> Markdown/tables Vision OCR
  - search_china_bilingual($0.01): True bilingual EN+ZH Greater China & Hong Kong live search

Usage:
  pip install x402 httpx eth-account
  python3 langchain_gatty_tools.py --demo-free
  EVM_PRIVATE_KEY=0x... python3 langchain_gatty_tools.py --sfc Hyperliquid
"""
from __future__ import annotations

import argparse
import json
import os
from typing import Any

import httpx

API_BASE = os.getenv("GATTY_API_URL", "https://api.gattycheng.cloud").rstrip("/")


class GattyX402Toolkit:
    """Thin x402 v2 client wrapping GattyAgent endpoints for Python AI agents."""

    def __init__(self, private_key: str | None = None, base_url: str = API_BASE) -> None:
        self.base_url = base_url.rstrip("/")
        self._private_key = (private_key or os.getenv("EVM_PRIVATE_KEY") or "").strip()
        self._paid_client: Any = None

    def _get_paid_client(self) -> httpx.Client:
        if self._paid_client is not None:
            return self._paid_client
        if not self._private_key:
            raise RuntimeError(
                "EVM_PRIVATE_KEY is required for paid x402 calls. "
                "Use a dedicated low-balance Base Mainnet USDC wallet."
            )
        from eth_account import Account
        from x402 import x402ClientSync
        from x402.http.clients import x402HttpxClient
        from x402.mechanisms.evm import EthAccountSigner
        from x402.mechanisms.evm.exact.register import register_exact_evm_client

        account = Account.from_key(self._private_key)
        client = x402ClientSync()
        register_exact_evm_client(client, EthAccountSigner(account))
        self._paid_client = x402HttpxClient(client, timeout=60.0)
        return self._paid_client

    def preview_free_health(self) -> dict[str, Any]:
        """FREE ($0.00): Inspect live pricing, SLA telemetry, and available endpoints."""
        with httpx.Client(timeout=15.0) as c:
            r = c.get(f"{self.base_url}/v1/health")
            r.raise_for_status()
            return r.json()

    def hk_sfc_crypto_check(self, query: str = "", category: str = "all") -> dict[str, Any]:
        """$0.005 USDC: Verify whether a crypto exchange/domain is HK SFC licensed or on the Suspicious VATP blacklist."""
        r = self._get_paid_client().get(
            f"{self.base_url}/v1/hk/sfc-crypto",
            params={"query": query, "category": category},
        )
        r.raise_for_status()
        return r.json()

    def hkex_filings(self, stock: str, days: int = 90, limit: int = 10, lang: str = "en") -> dict[str, Any]:
        """$0.005 USDC: Fetch official HKEXnews listed company filings & direct PDF links (e.g. stock='0700')."""
        r = self._get_paid_client().get(
            f"{self.base_url}/v1/hkex/filings",
            params={"stock": stock, "days": days, "limit": limit, "lang": lang},
        )
        r.raise_for_status()
        return r.json()

    def hk_regulatory_feed(self, sources: str = "all", keyword: str = "", lang: str = "en", limit: int = 20) -> dict[str, Any]:
        """$0.003 USDC: Live official HKMA press/circulars, SFC notices, and HKEX announcements."""
        r = self._get_paid_client().get(
            f"{self.base_url}/v1/feeds/hk-reg",
            params={"sources": sources, "keyword": keyword, "lang": lang, "limit": limit},
        )
        r.raise_for_status()
        return r.json()

    def wechat_raw_scrape(self, url: str, ocr_images: bool = False) -> dict[str, Any]:
        """$0.008 USDC: Anti-bot WeChat (mp.weixin.qq.com) scraper + optional embedded chart/table Vision OCR."""
        r = self._get_paid_client().post(
            f"{self.base_url}/v1/wechat/raw",
            json={"url": url, "ocr_images": ocr_images},
        )
        r.raise_for_status()
        return r.json()

    def ocr_chinese_pdf(self, url: str, max_pages: int = 6, force_vision: bool = False) -> dict[str, Any]:
        """$0.015 USDC: Pure scanned Chinese/English/table PDF -> clean Markdown OCR."""
        r = self._get_paid_client().post(
            f"{self.base_url}/v1/ocr/pdf",
            json={"url": url, "max_pages": max_pages, "force_vision": force_vision},
        )
        r.raise_for_status()
        return r.json()

    def search_china_bilingual(self, query: str, scope: str = "all", max_results: int = 8) -> dict[str, Any]:
        """$0.01 USDC: True bilingual EN+ZH Greater China & Hong Kong live search."""
        r = self._get_paid_client().post(
            f"{self.base_url}/v1/search/cn",
            json={"query": query, "scope": scope, "max_results": max_results},
        )
        r.raise_for_status()
        return r.json()

    def as_langchain_tools(self) -> list[Any]:
        """Export all 6 paid tools as LangChain @tool objects (requires langchain-core)."""
        from langchain_core.tools import StructuredTool

        return [
            StructuredTool.from_function(self.hk_sfc_crypto_check, name="gatty_sfc_crypto_check", description=self.hk_sfc_crypto_check.__doc__),
            StructuredTool.from_function(self.hkex_filings, name="gatty_hkex_filings", description=self.hkex_filings.__doc__),
            StructuredTool.from_function(self.hk_regulatory_feed, name="gatty_hk_reg_feed", description=self.hk_regulatory_feed.__doc__),
            StructuredTool.from_function(self.wechat_raw_scrape, name="gatty_wechat_raw", description=self.wechat_raw_scrape.__doc__),
            StructuredTool.from_function(self.ocr_chinese_pdf, name="gatty_ocr_pdf", description=self.ocr_chinese_pdf.__doc__),
            StructuredTool.from_function(self.search_china_bilingual, name="gatty_search_cn", description=self.search_china_bilingual.__doc__),
        ]


def main() -> None:
    parser = argparse.ArgumentParser(description="GattyAgent x402 Python / LangChain Toolkit")
    parser.add_argument("--demo-free", action="store_true", help="Free health & pricing check ($0.00)")
    parser.add_argument("--sfc", type=str, default="", help="Check an exchange on HK SFC registries ($0.005)")
    parser.add_argument("--hkex", type=str, default="", help="Fetch HKEX filings for stock code ($0.005)")
    args = parser.parse_args()

    kit = GattyX402Toolkit()
    if args.demo_free or (not args.sfc and not args.hkex):
        print(json.dumps(kit.preview_free_health(), indent=2, ensure_ascii=False))
        return
    if args.sfc:
        print(json.dumps(kit.hk_sfc_crypto_check(query=args.sfc), indent=2, ensure_ascii=False))
    if args.hkex:
        print(json.dumps(kit.hkex_filings(stock=args.hkex), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
