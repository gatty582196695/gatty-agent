from __future__ import annotations

import os
import re
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


def _parse_pool(raw: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"[,\s]+", raw or ""):
        k = part.strip()
        if k and k not in seen:
            out.append(k)
            seen.add(k)
    return out


@dataclass(frozen=True)
class Settings:
    # Public identity
    service_name: str = os.getenv("SERVICE_NAME", "GattyAgent")
    public_base_url: str = os.getenv(
        "PUBLIC_BASE_URL", "https://api.gattycheng.cloud"
    ).rstrip("/")
    github_repo: str = os.getenv(
        "GITHUB_REPO", "https://github.com/gatty582196695"
    )
    port: int = int(os.getenv("PORT", "8910"))

    # x402 payment configuration
    x402_pay_to: str = os.getenv(
        "X402_PAY_TO", "0xE843241557c545B2a8993b91bB87248f849aF71B"
    ).strip()
    x402_network: str = os.getenv("X402_NETWORK", "eip155:84532").strip()
    x402_facilitator_url: str = os.getenv(
        "X402_FACILITATOR_URL", "https://x402.org/facilitator"
    ).strip()
    cdp_api_key_id: str = os.getenv("CDP_API_KEY_ID", "").strip()
    cdp_api_key_secret: str = os.getenv("CDP_API_KEY_SECRET", "").strip()

    # Pricing (USD / USDC)
    price_hk_reg_usd: str = os.getenv("PRICE_HK_REG_USD", "0.003").strip()
    price_raw_usd: str = os.getenv("PRICE_RAW_USD", "0.008").strip()
    price_sfc_crypto_usd: str = os.getenv("PRICE_SFC_CRYPTO_USD", "0.005").strip()
    price_search_cn_usd: str = os.getenv("PRICE_SEARCH_CN_USD", "0.01").strip()
    price_hkex_filings_usd: str = os.getenv("PRICE_HKEX_FILINGS_USD", "0.005").strip()
    price_ocr_pdf_usd: str = os.getenv("PRICE_OCR_PDF_USD", "0.015").strip()
    price_extract_usd: str = os.getenv("PRICE_EXTRACT_USD", "0.03").strip()
    price_factcheck_usd: str = os.getenv("PRICE_FACTCHECK_USD", "0.05").strip()
    price_deep_research_usd: str = os.getenv("PRICE_DEEP_RESEARCH_USD", "0.15").strip()

    # Caching
    cache_ttl_seconds: int = int(os.getenv("CACHE_TTL_SECONDS", "600"))

    # Alerting (PushPlus WeChat notifications)
    pushplus_token: str = os.getenv("PUSHPLUS_TOKEN", "").strip()
    alert_dedup_seconds: int = int(os.getenv("ALERT_DEDUP_SECONDS", "900"))
    alert_on_revenue: bool = os.getenv("ALERT_ON_REVENUE", "true").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    test_buyer_addresses: str = os.getenv(
        "TEST_BUYER_ADDRESSES",
        "0xd8Ae9fdb488DAae1D772C163f78686c07c8d28C8",
    ).strip()

    @property
    def test_buyer_set(self) -> set[str]:
        return {a.lower() for a in _parse_pool(self.test_buyer_addresses)}

    # Upstream LLM (strictly rate-limited so shared accounts never impact external services)
    llm_base_url: str = os.getenv("LLM_BASE_URL", "https://aiping.cn/api/v1").strip()
    llm_model: str = os.getenv("LLM_MODEL", "DeepSeek-V4.1-Flash-1017").strip()
    llm_vision_model: str = os.getenv("LLM_VISION_MODEL", "GLM-5.3-Flash").strip()
    llm_max_rpm: int = int(os.getenv("LLM_MAX_RPM", "15"))

    # Cost & security guardrails
    deep_max_tavily_calls: int = int(os.getenv("DEEP_MAX_TAVILY_CALLS", "12"))
    deep_max_pages: int = int(os.getenv("DEEP_MAX_PAGES", "12"))
    deep_max_concurrent_jobs: int = int(os.getenv("DEEP_MAX_CONCURRENT_JOBS", "2"))
    max_concurrent_per_wallet: int = int(os.getenv("MAX_CONCURRENT_PER_WALLET", "1"))
    max_422_per_window: int = int(os.getenv("MAX_422_PER_WINDOW", "8"))
    mcp_max_batch_size: int = int(os.getenv("MCP_MAX_BATCH_SIZE", "10"))
    mcp_max_rpm_per_ip: int = int(os.getenv("MCP_MAX_RPM_PER_IP", "60"))

    # Storage
    data_dir: str = os.getenv("DATA_DIR", "/app/data")

    @property
    def is_mainnet(self) -> bool:
        return self.x402_network in ("eip155:8453", "base")

    @property
    def usdc_contract(self) -> str:
        if self.is_mainnet:
            return "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
        return "0x036CbD53842c5426634e7929541eC2318f3dCF7e"

    @property
    def network_label(self) -> str:
        return "Base Mainnet" if self.is_mainnet else "Base Sepolia Testnet"

    @property
    def llm_api_keys(self) -> list[str]:
        return _parse_pool(
            os.getenv("LLM_API_KEYS") or os.getenv("LLM_API_KEY") or ""
        )

    @property
    def tavily_api_keys(self) -> list[str]:
        return _parse_pool(
            os.getenv("TAVILY_API_KEYS") or os.getenv("TAVILY_API_KEY") or ""
        )

    @property
    def jina_api_key(self) -> str:
        return (os.getenv("JINA_API_KEY") or "").strip()


settings = Settings()
