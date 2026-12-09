from __future__ import annotations

import os
import time
from typing import Any, Literal, Optional

from fastapi import FastAPI, Header, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from x402.extensions.bazaar import (
    OutputConfig,
    bazaar_resource_server_extension,
    declare_discovery_extension,
)
from x402.http import FacilitatorConfig, HTTPFacilitatorClient, PaymentOption
from x402.http.middleware.fastapi import PaymentMiddlewareASGI
from x402.http.types import RouteConfig
from x402.mechanisms.evm.exact import ExactEvmServerScheme
from x402.server import x402ResourceServer

from .alerts import alerts, extract_request_meta
from .config import settings
from .engine import (
    prepare_deep_research,
    run_extract,
    run_factcheck,
    run_ocr_pdf,
    run_raw_extract,
    run_search_cn,
)
from .feeds import run_hk_reg_feed
from .hk_data import run_hkex_filings, run_sfc_crypto
from .jobs import job_store
from .mcp_http import router as mcp_router
from .samples import SAMPLES
from .security import PaidSettlementGuardMiddleware
from .telemetry import sla_metrics

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
SERVICE_VERSION = "1.3.0"

app = FastAPI(
    title="GattyAgent — Hong Kong Crypto/SFC Compliance, HKEX Filings, WeChat Scraper & Scanned PDF OCR x402 API",
    version=SERVICE_VERSION,
    description=(
        "Pay-per-call x402 v2 intelligence infrastructure ($0.003-$0.15 Base Mainnet USDC) for autonomous AI agents: "
        "Hong Kong SFC licensed & suspicious crypto exchange compliance check, HKEXnews listed company filings & PDFs, "
        "live HKMA/SFC/HKEX regulatory feeds, WeChat Official Account (mp.weixin.qq.com) anti-bot scraping + embedded image OCR, "
        "pure scanned Chinese/English PDF Vision OCR to Markdown, true bilingual EN+ZH China search, and fact-checking & deep research. "
        "Zero API keys; SHA-256 provenance; HTTP 422 failures settle $0.00."
    ),
)

app.include_router(mcp_router)


# ------------------------------------------------------------------ Request Models
class RawExtractRequest(BaseModel):
    url: str = Field(
        ...,
        description="Public HTTP(S) URL: WeChat Official Account article (mp.weixin.qq.com), China/HK news page, HKMA/SFC/HKEX notice, or direct PDF link.",
        examples=["https://mp.weixin.qq.com/s/example"],
    )
    ocr_images: bool = Field(
        default=False,
        description="When true on WeChat articles, also Vision-OCR up to 3 embedded content images/charts/tables.",
    )


class OcrPdfRequest(BaseModel):
    url: str = Field(
        ...,
        description="Direct public PDF URL (e.g. HKEXnews filing PDF, HKMA/SFC/CSRC regulatory circular, or scanned Chinese contract).",
        examples=["https://www1.hkexnews.hk/listedco/listconews/sehk/2026/1118/2026111800448.pdf"],
    )
    max_pages: int = Field(
        default=8,
        ge=1,
        le=15,
        description="Max pages to process (text extraction up to 15 pages; Vision OCR up to 6 pages).",
    )
    force_vision: bool = Field(
        default=False,
        description="Force Vision OCR even when a text layer exists (useful for complex tables, charts, or stamps).",
    )


class SearchCnRequest(BaseModel):
    query: str = Field(
        ...,
        min_length=2,
        max_length=300,
        description="English or Chinese search query (auto-expands EN financial/regulatory terms into bilingual ZH queries).",
        examples=["HKMA stablecoin issuer licensing rules"],
    )
    scope: Literal["all", "regulatory", "finance", "tech"] = Field(
        default="all",
        description="Optional domain focus ('all', 'regulatory', 'finance', 'tech').",
    )
    time_range: Literal["", "day", "week", "month", "year"] = Field(
        default="",
        description="Optional recency filter ('', 'day', 'week', 'month', 'year').",
    )
    max_results: int = Field(
        default=8,
        ge=1,
        le=10,
        description="Number of live search results to return (1-10).",
    )


class ExtractRequest(BaseModel):
    url: str = Field(
        ...,
        description="Public HTTP(S) URL: WeChat Official Account article (mp.weixin.qq.com), Chinese/HK news page, or direct PDF link (supports scanned PDFs via Vision OCR).",
        examples=["https://mp.weixin.qq.com/s/example"],
    )
    lang: Literal["en", "zh", "bilingual"] = Field(
        default="en",
        description="Output language for summary, key facts, and implications ('en', 'zh', or 'bilingual').",
    )
    include_markdown: bool = Field(
        default=True,
        description="Whether to include the cleaned full extracted text (up to 12,000 chars) alongside structured JSON fields.",
    )


class FactCheckRequest(BaseModel):
    claim: str = Field(
        ...,
        min_length=6,
        max_length=1000,
        description="Claim, breaking headline, Asian crypto/regulatory rumor, or corporate disclosure to verify across live English & Chinese sources.",
        examples=["HKMA updated AML transaction monitoring guidance for licensed Hong Kong banks"],
    )
    context: str = Field(
        default="",
        max_length=1500,
        description="Optional background context, entity name, or time window to sharpen search disambiguation.",
    )
    lang: Literal["en", "zh", "bilingual"] = Field(
        default="en",
        description="Output language for verdict summary and evidence entries.",
    )
    time_range: Literal["", "day", "week", "month", "year"] = Field(
        default="",
        description="Optional recency filter for live web search ('', 'day', 'week', 'month', 'year').",
    )


class DeepResearchRequest(BaseModel):
    topic: str = Field(
        ...,
        min_length=6,
        max_length=600,
        description="Investigative research topic (ideal for Greater China/HK finance, Asian crypto regulation, HKEX/A-share companies, or cross-border tech).",
        examples=["Hong Kong fiat-referenced stablecoin issuer licensing and bank pilots in 2026"],
    )
    focus: str = Field(
        default="",
        max_length=1200,
        description="Optional specific sub-questions, entities, or comparison dimensions to prioritize.",
    )
    lang: Literal["en", "zh", "bilingual"] = Field(
        default="en",
        description="Output language for the final institutional dossier.",
    )


# ------------------------------------------------------------------ x402 v2 Server & Bazaar Discovery
def _build_facilitator_client() -> HTTPFacilitatorClient:
    if settings.cdp_api_key_id and settings.cdp_api_key_secret:
        from cdp.x402 import create_facilitator_config  # type: ignore

        return HTTPFacilitatorClient(
            create_facilitator_config(
                api_key_id=settings.cdp_api_key_id,
                api_key_secret=settings.cdp_api_key_secret,
            )
        )
    if settings.is_mainnet and "x402.org" in settings.x402_facilitator_url:
        raise RuntimeError(
            "Base Mainnet (eip155:8453) requires CDP_API_KEY_ID and CDP_API_KEY_SECRET "
            "(or a mainnet-capable X402_FACILITATOR_URL)."
        )
    return HTTPFacilitatorClient(
        FacilitatorConfig(url=settings.x402_facilitator_url)
    )


facilitator_client = _build_facilitator_client()
resource_server = x402ResourceServer(facilitator_client)
resource_server.register(settings.x402_network, ExactEvmServerScheme())
resource_server.register_extension(bazaar_resource_server_extension)

PRICE_HK_REG = f"${settings.price_hk_reg_usd}"
PRICE_SFC_CRYPTO = f"${settings.price_sfc_crypto_usd}"
PRICE_RAW = f"${settings.price_raw_usd}"
PRICE_HKEX = f"${settings.price_hkex_filings_usd}"
PRICE_SEARCH_CN = f"${settings.price_search_cn_usd}"
PRICE_OCR_PDF = f"${settings.price_ocr_pdf_usd}"
PRICE_EXTRACT = f"${settings.price_extract_usd}"
PRICE_FACTCHECK = f"${settings.price_factcheck_usd}"
PRICE_DEEP = f"${settings.price_deep_research_usd}"

# Bazaar indexer metadata limits: service_name <= 32 chars, <= 5 tags (each <= 32 chars), absolute https icon_url
BAZAAR_SERVICE_NAME = settings.service_name[:32]
BAZAAR_ICON_URL = f"{settings.public_base_url}/favicon.svg"

_SEARCH_CN_ROUTE_CONFIG = RouteConfig(
    accepts=[
        PaymentOption(
            scheme="exact",
            pay_to=settings.x402_pay_to,
            price=PRICE_SEARCH_CN,
            network=settings.x402_network,
        )
    ],
    service_name=BAZAAR_SERVICE_NAME,
    tags=["china", "hong-kong", "search", "bilingual", "finance"],
    icon_url=BAZAAR_ICON_URL,
    description=(
        "True bilingual EN+ZH Greater China & Hong Kong live search ($0.01) with automatic financial/regulatory Chinese term expansion "
        "for China news, HKEX stocks, HKMA/SFC/CSRC/PBOC policy, Asian crypto rules, and Chinese tech/AI. 10-min cache, SHA-256 provenance, HTTP 422 = $0."
    ),
    mime_type="application/json",
    extensions={
        **declare_discovery_extension(
            input={
                "query": "HKMA stablecoin issuer licensing rules",
                "scope": "regulatory",
                "time_range": "month",
                "max_results": 8,
            },
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "English or Chinese search query."},
                    "scope": {
                        "type": "string",
                        "enum": ["all", "regulatory", "finance", "tech"],
                        "default": "all",
                    },
                    "time_range": {
                        "type": "string",
                        "enum": ["", "day", "week", "month", "year"],
                        "default": "",
                    },
                    "max_results": {"type": "integer", "minimum": 1, "maximum": 10, "default": 8},
                },
                "required": ["query"],
            },
            body_type="json",
            output=OutputConfig(
                example=SAMPLES["endpoints"]["POST /v1/search/cn"]["sample_response"],
                schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "bilingual_expanded": {"type": "boolean"},
                        "count": {"type": "integer"},
                        "results": {"type": "array"},
                        "content_sha256": {"type": "string"},
                    },
                    "required": ["query", "count", "results"],
                },
            ),
        )
    },
)

X402_ROUTES: dict[str, RouteConfig] = {
    "GET /v1/feeds/hk-reg": RouteConfig(
        accepts=[
            PaymentOption(
                scheme="exact",
                pay_to=settings.x402_pay_to,
                price=PRICE_HK_REG,
                network=settings.x402_network,
            )
        ],
        service_name=BAZAAR_SERVICE_NAME,
        tags=["hong-kong", "hkma", "sfc", "hkex", "regulatory"],
        icon_url=BAZAAR_ICON_URL,
        description=(
            f"Live Hong Kong regulatory & Asian crypto policy feed ({PRICE_HK_REG}): official HKMA press releases & banking/stablecoin circulars, "
            "SFC enforcement & VATP announcements, and HKEX news releases in EN or ZH. 10-min cache, SHA-256 provenance, HTTP 422 = $0."
        ),
        mime_type="application/json",
        extensions={
            **declare_discovery_extension(
                input={"sources": "all", "lang": "en", "limit": 20, "keyword": ""},
                input_schema={
                    "type": "object",
                    "properties": {
                        "sources": {"type": "string", "default": "all"},
                        "lang": {"type": "string", "enum": ["en", "zh"], "default": "en"},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
                        "keyword": {"type": "string", "default": ""},
                    },
                },
                output=OutputConfig(
                    example=SAMPLES["endpoints"]["GET /v1/feeds/hk-reg"]["sample_response"],
                    schema={
                        "type": "object",
                        "properties": {
                            "sources": {"type": "array", "items": {"type": "string"}},
                            "count": {"type": "integer"},
                            "items": {"type": "array"},
                            "content_sha256": {"type": "string"},
                        },
                        "required": ["sources", "count", "items"],
                    },
                ),
            )
        },
    ),
    "GET /v1/hk/sfc-crypto": RouteConfig(
        accepts=[
            PaymentOption(
                scheme="exact",
                pay_to=settings.x402_pay_to,
                price=PRICE_SFC_CRYPTO,
                network=settings.x402_network,
            )
        ],
        service_name=BAZAAR_SERVICE_NAME,
        tags=["hong-kong", "sfc", "crypto-compliance", "vatp", "blacklist"],
        icon_url=BAZAAR_ICON_URL,
        description=(
            f"Official Hong Kong SFC Virtual Asset Trading Platform (VATP) crypto compliance & suspicious blacklist check ({PRICE_SFC_CRYPTO}): "
            "licensed crypto exchanges, active applicants, closing-down operators, removed applicants, and official SFC Suspicious VATP alerts. "
            "Supports instant ?query=<exchange> verdict lookup. Cached, SHA-256 provenance, HTTP 422 = $0."
        ),
        mime_type="application/json",
        extensions={
            **declare_discovery_extension(
                input={"query": "OSL", "category": "all"},
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "default": "", "description": "Optional exchange/company/domain lookup (e.g. OSL, HashKey, Hyperliquid, BTCC)."},
                        "category": {
                            "type": "string",
                            "enum": ["all", "licensed", "applicants", "closing_down", "removed", "suspicious"],
                            "default": "all",
                        },
                    },
                },
                output=OutputConfig(
                    example=SAMPLES["endpoints"]["GET /v1/hk/sfc-crypto"]["sample_response"],
                    schema={
                        "type": "object",
                        "properties": {
                            "mode": {"type": "string"},
                            "verdict": {"type": "string"},
                            "jurisdiction": {"type": "string"},
                            "content_sha256": {"type": "string"},
                        },
                        "required": ["mode", "jurisdiction"],
                    },
                ),
            )
        },
    ),
    "POST /v1/wechat/raw": RouteConfig(
        accepts=[
            PaymentOption(
                scheme="exact",
                pay_to=settings.x402_pay_to,
                price=PRICE_RAW,
                network=settings.x402_network,
            )
        ],
        service_name=BAZAAR_SERVICE_NAME,
        tags=["wechat", "scraper", "china", "ocr", "anti-bot"],
        icon_url=BAZAAR_ICON_URL,
        description=(
            "Ultra-fast (<2s) anti-bot bypass scraper & raw text extractor ($0.008) for WeChat Official Account articles "
            "(mp.weixin.qq.com), China news, Hong Kong regulatory links, and PDFs. Optional ocr_images=true to Vision-OCR embedded WeChat charts/screenshots. "
            "10-min cache, SHA-256 provenance, HTTP 422 = $0."
        ),
        mime_type="application/json",
        extensions={
            **declare_discovery_extension(
                input={"url": "https://mp.weixin.qq.com/s/example", "ocr_images": False},
                input_schema={
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "Public URL: WeChat article (mp.weixin.qq.com), China/HK web page, or PDF link."},
                        "ocr_images": {"type": "boolean", "default": False, "description": "Vision-OCR up to 3 embedded WeChat images/tables."},
                    },
                    "required": ["url"],
                },
                body_type="json",
                output=OutputConfig(
                    example=SAMPLES["endpoints"]["POST /v1/wechat/raw"]["sample_response"],
                    schema={
                        "type": "object",
                        "properties": {
                            "url": {"type": "string"},
                            "title": {"type": "string"},
                            "clean_text": {"type": "string"},
                            "char_count": {"type": "integer"},
                            "content_sha256": {"type": "string"},
                        },
                        "required": ["url", "title", "clean_text", "char_count"],
                    },
                ),
            )
        },
    ),
    "GET /v1/hkex/filings": RouteConfig(
        accepts=[
            PaymentOption(
                scheme="exact",
                pay_to=settings.x402_pay_to,
                price=PRICE_HKEX,
                network=settings.x402_network,
            )
        ],
        service_name=BAZAAR_SERVICE_NAME,
        tags=["hkex", "hong-kong", "stocks", "filings", "earnings"],
        icon_url=BAZAAR_ICON_URL,
        description=(
            f"Official HKEXnews (披露易) Hong Kong listed company filings & direct PDF lookup ({PRICE_HKEX}) across 17,000+ active SEHK stocks "
            "(e.g. ?stock=0700 Tencent, ?stock=9988 Alibaba, ?stock=1810 Xiaomi). Returns earnings, buybacks, disclosures & PDF URLs ready for /v1/ocr/pdf. "
            "10-min cache, SHA-256 provenance, HTTP 422 = $0."
        ),
        mime_type="application/json",
        extensions={
            **declare_discovery_extension(
                input={"stock": "0700", "days": 90, "limit": 15, "keyword": "", "lang": "en"},
                input_schema={
                    "type": "object",
                    "properties": {
                        "stock": {"type": "string", "description": "HKEX stock code (e.g. 0700, 9988, 00700.HK) or company name (TENCENT)."},
                        "days": {"type": "integer", "minimum": 1, "maximum": 365, "default": 90},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 15},
                        "keyword": {"type": "string", "default": ""},
                        "lang": {"type": "string", "enum": ["en", "zh"], "default": "en"},
                    },
                    "required": ["stock"],
                },
                output=OutputConfig(
                    example=SAMPLES["endpoints"]["GET /v1/hkex/filings"]["sample_response"],
                    schema={
                        "type": "object",
                        "properties": {
                            "stock_code": {"type": "string"},
                            "stock_name": {"type": "string"},
                            "count": {"type": "integer"},
                            "filings": {"type": "array"},
                            "content_sha256": {"type": "string"},
                        },
                        "required": ["stock_code", "stock_name", "filings"],
                    },
                ),
            )
        },
    ),
    "POST /v1/search/cn": _SEARCH_CN_ROUTE_CONFIG,
    "GET /v1/search/cn": RouteConfig(
        accepts=[
            PaymentOption(
                scheme="exact",
                pay_to=settings.x402_pay_to,
                price=PRICE_SEARCH_CN,
                network=settings.x402_network,
            )
        ],
        service_name=BAZAAR_SERVICE_NAME,
        tags=["china", "hong-kong", "search", "bilingual", "finance"],
        icon_url=BAZAAR_ICON_URL,
        description=_SEARCH_CN_ROUTE_CONFIG.description,
        mime_type="application/json",
        extensions={
            **declare_discovery_extension(
                input={"query": "HKMA stablecoin issuer licensing rules", "scope": "regulatory", "time_range": "month", "max_results": 8},
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "scope": {"type": "string", "enum": ["all", "regulatory", "finance", "tech"], "default": "all"},
                        "time_range": {"type": "string", "enum": ["", "day", "week", "month", "year"], "default": ""},
                        "max_results": {"type": "integer", "minimum": 1, "maximum": 10, "default": 8},
                    },
                    "required": ["query"],
                },
                output=OutputConfig(
                    example=SAMPLES["endpoints"]["POST /v1/search/cn"]["sample_response"],
                    schema={
                        "type": "object",
                        "properties": {
                            "query": {"type": "string"},
                            "count": {"type": "integer"},
                            "results": {"type": "array"},
                        },
                        "required": ["query", "count", "results"],
                    },
                ),
            )
        },
    ),
    "POST /v1/ocr/pdf": RouteConfig(
        accepts=[
            PaymentOption(
                scheme="exact",
                pay_to=settings.x402_pay_to,
                price=PRICE_OCR_PDF,
                network=settings.x402_network,
            )
        ],
        service_name=BAZAAR_SERVICE_NAME,
        tags=["pdf-ocr", "vision-ocr", "chinese", "markdown", "hkex"],
        icon_url=BAZAAR_ICON_URL,
        description=(
            "Pure scanned Chinese/English/table PDF -> clean Markdown OCR ($0.015) without LLM summary markup. "
            "Uses PyMuPDF + Vision OCR fallback (or force_vision=true for complex tables/stamps). Ideal for HKEX filings, HKMA/SFC/CSRC circulars, and contracts. "
            "10-min cache, SHA-256 provenance, HTTP 422 = $0."
        ),
        mime_type="application/json",
        extensions={
            **declare_discovery_extension(
                input={"url": "https://www1.hkexnews.hk/listedco/listconews/sehk/2026/1118/2026111800448.pdf", "max_pages": 6, "force_vision": False},
                input_schema={
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "Direct public PDF URL."},
                        "max_pages": {"type": "integer", "minimum": 1, "maximum": 15, "default": 8},
                        "force_vision": {"type": "boolean", "default": False},
                    },
                    "required": ["url"],
                },
                body_type="json",
                output=OutputConfig(
                    example=SAMPLES["endpoints"]["POST /v1/ocr/pdf"]["sample_response"],
                    schema={
                        "type": "object",
                        "properties": {
                            "url": {"type": "string"},
                            "filename": {"type": "string"},
                            "extraction_method": {"type": "string"},
                            "markdown": {"type": "string"},
                            "char_count": {"type": "integer"},
                            "content_sha256": {"type": "string"},
                        },
                        "required": ["url", "markdown", "char_count"],
                    },
                ),
            )
        },
    ),
    "POST /v1/extract": RouteConfig(
        accepts=[
            PaymentOption(
                scheme="exact",
                pay_to=settings.x402_pay_to,
                price=PRICE_EXTRACT,
                network=settings.x402_network,
            )
        ],
        service_name=BAZAAR_SERVICE_NAME,
        tags=["wechat", "pdf-ocr", "extraction", "china", "finance"],
        icon_url=BAZAAR_ICON_URL,
        description=(
            "Extract clean Markdown and structured intelligence JSON ($0.03) from WeChat Official Account articles "
            "(mp.weixin.qq.com), scanned/text Chinese & HK regulatory PDFs (Vision OCR fallback), and China/HK news pages. "
            "Includes 10-minute URL cache, SHA-256 provenance; HTTP 422 failure = zero USDC charged."
        ),
        mime_type="application/json",
        extensions={
            **declare_discovery_extension(
                input={"url": "https://mp.weixin.qq.com/s/example", "lang": "en", "include_markdown": True},
                input_schema={
                    "type": "object",
                    "properties": {
                        "url": {"type": "string"},
                        "lang": {"type": "string", "enum": ["en", "zh", "bilingual"], "default": "en"},
                        "include_markdown": {"type": "boolean", "default": True},
                    },
                    "required": ["url"],
                },
                body_type="json",
                output=OutputConfig(
                    example=SAMPLES["endpoints"]["POST /v1/extract"]["sample_response"],
                    schema={
                        "type": "object",
                        "properties": {
                            "url": {"type": "string"},
                            "title": {"type": "string"},
                            "summary": {"type": "string"},
                            "key_facts": {"type": "array", "items": {"type": "string"}},
                            "content_sha256": {"type": "string"},
                        },
                        "required": ["url", "title", "summary", "key_facts"],
                    },
                ),
            )
        },
    ),
    "POST /v1/factcheck": RouteConfig(
        accepts=[
            PaymentOption(
                scheme="exact",
                pay_to=settings.x402_pay_to,
                price=PRICE_FACTCHECK,
                network=settings.x402_network,
            )
        ],
        service_name=BAZAAR_SERVICE_NAME,
        tags=["fact-check", "china", "hong-kong", "regulatory", "research"],
        icon_url=BAZAAR_ICON_URL,
        description=(
            f"Multi-source live bilingual (EN/ZH) fact-checking ({PRICE_FACTCHECK}) for Hong Kong / Greater China regulatory announcements "
            "(HKMA, SFC, HKEX, CSRC, PBOC), Asian crypto policy, corporate news, and financial claims. "
            "Returns strict verified/conflicting/unverifiable verdict, confidence score, timeline, and cited source URLs."
        ),
        mime_type="application/json",
        extensions={
            **declare_discovery_extension(
                input={"claim": "HKMA tightened AML transaction monitoring rules for licensed Hong Kong banks", "lang": "en", "time_range": "month"},
                input_schema={
                    "type": "object",
                    "properties": {
                        "claim": {"type": "string"},
                        "context": {"type": "string", "default": ""},
                        "lang": {"type": "string", "enum": ["en", "zh", "bilingual"], "default": "en"},
                        "time_range": {"type": "string", "enum": ["", "day", "week", "month", "year"], "default": ""},
                    },
                    "required": ["claim"],
                },
                body_type="json",
                output=OutputConfig(
                    example=SAMPLES["endpoints"]["POST /v1/factcheck"]["sample_response"],
                    schema={
                        "type": "object",
                        "properties": {
                            "claim": {"type": "string"},
                            "verdict": {"type": "string", "enum": ["verified", "conflicting", "unverifiable"]},
                            "confidence": {"type": "number"},
                            "summary": {"type": "string"},
                            "sources": {"type": "array"},
                        },
                        "required": ["claim", "verdict", "confidence", "summary", "sources"],
                    },
                ),
            )
        },
    ),
    "POST /v1/research/deep": RouteConfig(
        accepts=[
            PaymentOption(
                scheme="exact",
                pay_to=settings.x402_pay_to,
                price=PRICE_DEEP,
                network=settings.x402_network,
            )
        ],
        service_name=BAZAAR_SERVICE_NAME,
        tags=["deep-research", "china", "hong-kong", "finance", "bilingual"],
        icon_url=BAZAAR_ICON_URL,
        description=(
            f"Async multi-angle bilingual institutional deep research dossier ({PRICE_DEEP}): 4-6 parallel investigative angles, "
            "live bilingual search, full-text WeChat/PDF/web reading, cross-source synthesis. "
            "Returns 202 Accepted with job_id and free poll_url; completes in 45-180 seconds."
        ),
        mime_type="application/json",
        extensions={
            **declare_discovery_extension(
                input={
                    "topic": "Hong Kong fiat-referenced stablecoin issuer licensing and bank pilots",
                    "focus": "HKMA reserve rules, licensed applicants, institutional settlement use cases",
                    "lang": "en",
                },
                input_schema={
                    "type": "object",
                    "properties": {
                        "topic": {"type": "string"},
                        "focus": {"type": "string", "default": ""},
                        "lang": {"type": "string", "enum": ["en", "zh", "bilingual"], "default": "en"},
                    },
                    "required": ["topic"],
                },
                body_type="json",
                output=OutputConfig(
                    example=SAMPLES["endpoints"]["POST /v1/research/deep"]["sample_submit_response_202"],
                    schema={
                        "type": "object",
                        "properties": {
                            "job_id": {"type": "string"},
                            "read_token": {"type": "string"},
                            "status": {"type": "string"},
                            "poll_url": {"type": "string"},
                        },
                        "required": ["job_id", "read_token", "status", "poll_url"],
                    },
                ),
            )
        },
    ),
}

# Middleware stack order in Starlette (last added runs FIRST on ingress, LAST on egress):
# 1. CORSMiddleware (outermost — guarantees CORS headers even on 402/429)
# 2. PaidSettlementGuardMiddleware (wraps PaymentMiddlewareASGI: wallet concurrency lock,
#    422 anti-burn limiter, deferred deep-research start & settlement-verified WeChat alerts)
# 3. PaymentMiddlewareASGI (innermost — verifies x402 signature, runs handler, settles on-chain)
app.add_middleware(
    PaymentMiddlewareASGI,
    routes=X402_ROUTES,
    server=resource_server,
)
app.add_middleware(
    PaidSettlementGuardMiddleware,
    paid_route_keys=list(X402_ROUTES.keys()),
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        "PAYMENT-REQUIRED",
        "PAYMENT-RESPONSE",
        "X-PAYMENT-RESPONSE",
        "MCP-Protocol-Version",
        "Mcp-Session-Id",
    ],
)


# ------------------------------------------------------------------ Free Discovery, Crawler & Docs Endpoints
_FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<rect width="64" height="64" rx="14" fill="#080c14"/>'
    '<rect x="3" y="3" width="58" height="58" rx="12" fill="none" stroke="#38bdf8" stroke-width="3"/>'
    '<text x="32" y="43" text-anchor="middle" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" '
    'font-size="34" font-weight="800" fill="#38bdf8">G</text>'
    '</svg>'
)


@app.get("/", include_in_schema=False)
def landing_page():
    return FileResponse(
        os.path.join(STATIC_DIR, "index.html"),
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/favicon.ico", include_in_schema=False)
@app.get("/favicon.svg", include_in_schema=False)
def favicon():
    return Response(
        content=_FAVICON_SVG,
        media_type="image/svg+xml",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/robots.txt", response_class=PlainTextResponse, include_in_schema=False)
def robots_txt() -> str:
    base = settings.public_base_url
    return (
        "User-agent: *\n"
        "Allow: /\n\n"
        f"# AI Agent & Protocol Discovery\n"
        f"# x402 Manifest: {base}/.well-known/x402.json\n"
        f"# Google A2A Agent Card: {base}/.well-known/agent.json\n"
        f"# Remote Streamable HTTP MCP: {base}/mcp\n"
        f"# OpenAPI 3.1: {base}/openapi.json\n"
        f"# LLM Docs: {base}/llms.txt\n"
    )


@app.get("/.well-known/glama.json", include_in_schema=False)
def well_known_glama() -> dict[str, Any]:
    return {
        "$schema": "https://glama.ai/mcp/schemas/server.json",
        "maintainers": ["gatty582196695"],
    }


@app.get("/.well-known/x402-payto.json", include_in_schema=False)
def well_known_x402_payto() -> dict[str, Any]:
    base = settings.public_base_url
    return {
        "x402Version": 2,
        "name": settings.service_name,
        "domain": base.replace("https://", "").replace("http://", ""),
        "payTo": settings.x402_pay_to,
        "network": settings.x402_network,
        "asset": "USDC",
        "assetContract": settings.usdc_contract,
        "scheme": "exact",
        "manifest": f"{base}/.well-known/x402.json",
    }


@app.get("/v1/health", tags=["Discovery (Free)"])
def health() -> dict[str, Any]:
    base = settings.public_base_url
    return {
        "ok": True,
        "service": settings.service_name,
        "version": SERVICE_VERSION,
        "network": settings.x402_network,
        "network_label": settings.network_label,
        "asset": "USDC",
        "usdc_contract": settings.usdc_contract,
        "pay_to": settings.x402_pay_to,
        "facilitator": (
            "coinbase-cdp"
            if (settings.cdp_api_key_id and settings.cdp_api_key_secret)
            else settings.x402_facilitator_url
        ),
        "bazaar_discovery_enabled": True,
        "zero_charge_on_422": True,
        "sha256_provenance": True,
        "mcp_endpoint": f"{base}/mcp",
        "agent_card": f"{base}/.well-known/agent.json",
        "glama_listing": "https://glama.ai/mcp/servers/gatty582196695/gatty-agent",
        "glama_connector": "https://glama.ai/mcp/connectors/io.github.gatty582196695/gatty-agent",
        "upstream_ready": {
            "llm_configured": bool(settings.llm_api_keys),
            "tavily_configured": bool(settings.tavily_api_keys),
            "jina_configured": bool(settings.jina_api_key),
            "alerts_configured": bool(settings.pushplus_token),
        },
        "upstream_status": alerts.upstream_snapshot(),
        "pricing_usdc": {
            "GET /v1/feeds/hk-reg": PRICE_HK_REG,
            "GET /v1/hk/sfc-crypto": PRICE_SFC_CRYPTO,
            "POST /v1/wechat/raw": PRICE_RAW,
            "GET /v1/hkex/filings": PRICE_HKEX,
            "POST /v1/search/cn": PRICE_SEARCH_CN,
            "GET /v1/search/cn": PRICE_SEARCH_CN,
            "POST /v1/ocr/pdf": PRICE_OCR_PDF,
            "POST /v1/extract": PRICE_EXTRACT,
            "POST /v1/factcheck": PRICE_FACTCHECK,
            "POST /v1/research/deep": PRICE_DEEP,
        },
        "sla": sla_metrics.snapshot(),
    }


@app.get("/v1/samples", tags=["Discovery (Free)"])
def get_samples() -> dict[str, Any]:
    return SAMPLES


@app.get("/.well-known/x402.json", tags=["Discovery (Free)"])
@app.get("/.well-known/x402", include_in_schema=False)
def well_known_x402() -> dict[str, Any]:
    base = settings.public_base_url
    return {
        "x402Version": 2,
        "name": settings.service_name,
        "version": SERVICE_VERSION,
        "tagline": "Hong Kong SFC Crypto Compliance, HKEXnews Filings, WeChat Anti-Bot Scraper & Scanned Chinese PDF OCR x402 API",
        "homepage": base,
        "openapi": f"{base}/openapi.json",
        "llms_txt": f"{base}/llms.txt",
        "samples": f"{base}/v1/samples",
        "mcp_endpoint": f"{base}/mcp",
        "agent_card": f"{base}/.well-known/agent.json",
        "glama": "https://glama.ai/mcp/servers/gatty582196695/gatty-agent",
        "glama_connector": "https://glama.ai/mcp/connectors/io.github.gatty582196695/gatty-agent",
        "repository": f"{settings.github_repo}/gatty-agent",
        "zero_charge_on_422": True,
        "sha256_provenance": True,
        "payment": {
            "network": settings.x402_network,
            "asset": "USDC",
            "asset_contract": settings.usdc_contract,
            "pay_to": settings.x402_pay_to,
            "scheme": "exact",
        },
        "sla": sla_metrics.snapshot(),
        "capabilities": [
            "hong-kong-regulatory-feed-hkma-sfc-hkex",
            "hong-kong-sfc-crypto-vatp-compliance-blacklist",
            "hkexnews-listed-company-filings-pdf",
            "wechat-mp-anti-bot-raw-extraction-and-image-ocr",
            "bilingual-en-zh-china-search",
            "pure-scanned-pdf-vision-ocr-markdown",
            "wechat-mp-structured-extraction",
            "greater-china-hk-regulatory-factcheck",
            "bilingual-en-zh-deep-research",
            "streamable-http-mcp",
            "a2a-agent-card",
        ],
        "keywords": [
            "hkma",
            "sfc",
            "vatp",
            "crypto-compliance",
            "suspicious-crypto-platforms",
            "hkex",
            "hkexnews",
            "hong-kong-stocks",
            "hong-kong-regulatory",
            "asian-crypto-policy",
            "stablecoin",
            "wechat",
            "wechat-scraper",
            "mp.weixin.qq.com",
            "anti-bot-bypass",
            "china-news",
            "chinese-pdf",
            "pdf-ocr",
            "vision-ocr",
            "fact-check",
            "deep-research",
            "bilingual",
            "x402",
            "mcp",
            "a2a",
        ],
        "endpoints": [
            {
                "method": "GET",
                "path": "/v1/feeds/hk-reg",
                "url": f"{base}/v1/feeds/hk-reg",
                "price": PRICE_HK_REG,
                "mode": "sync",
                "typical_latency_seconds": "0.1-1",
                "cache_ttl_seconds": settings.cache_ttl_seconds,
                "zero_charge_on_422": True,
                "when_to_use": f"Cheapest ({PRICE_HK_REG}) cron feed: live official HKMA press releases & banking/stablecoin circulars, SFC enforcement/VATP notices, and HKEX news releases.",
            },
            {
                "method": "GET",
                "path": "/v1/hk/sfc-crypto",
                "url": f"{base}/v1/hk/sfc-crypto",
                "price": PRICE_SFC_CRYPTO,
                "mode": "sync",
                "typical_latency_seconds": "0.1-1.5",
                "cache_ttl_seconds": settings.cache_ttl_seconds,
                "zero_charge_on_422": True,
                "when_to_use": f"Unique HK crypto compliance check ({PRICE_SFC_CRYPTO}): verify whether any exchange/domain is SFC licensed, an active applicant, closing down, removed, or on the official Suspicious VATP blacklist.",
            },
            {
                "method": "POST",
                "path": "/v1/wechat/raw",
                "url": f"{base}/v1/wechat/raw",
                "price": PRICE_RAW,
                "mode": "sync",
                "typical_latency_seconds": "0.5-2",
                "cache_ttl_seconds": settings.cache_ttl_seconds,
                "zero_charge_on_422": True,
                "when_to_use": f"Anti-bot raw scraper ({PRICE_RAW}) for mp.weixin.qq.com, China/HK web, and PDFs; pass ocr_images=true to also Vision-OCR embedded WeChat charts/screenshots.",
            },
            {
                "method": "GET",
                "path": "/v1/hkex/filings",
                "url": f"{base}/v1/hkex/filings",
                "price": PRICE_HKEX,
                "mode": "sync",
                "typical_latency_seconds": "0.3-1.5",
                "cache_ttl_seconds": settings.cache_ttl_seconds,
                "zero_charge_on_422": True,
                "when_to_use": f"Official HKEXnews (披露易) listed company filings lookup ({PRICE_HKEX}) across 17,000+ Hong Kong stocks (e.g. ?stock=0700 Tencent, ?stock=9988 Alibaba) returning direct filing PDF URLs.",
            },
            {
                "method": "POST",
                "path": "/v1/search/cn",
                "url": f"{base}/v1/search/cn",
                "price": PRICE_SEARCH_CN,
                "mode": "sync",
                "typical_latency_seconds": "1-2.5",
                "cache_ttl_seconds": settings.cache_ttl_seconds,
                "zero_charge_on_422": True,
                "when_to_use": "True bilingual EN+ZH Greater China/HK live search ($0.01, also supports GET /v1/search/cn?query=...) with automatic financial/regulatory Chinese term expansion.",
            },
            {
                "method": "POST",
                "path": "/v1/ocr/pdf",
                "url": f"{base}/v1/ocr/pdf",
                "price": PRICE_OCR_PDF,
                "mode": "sync",
                "typical_latency_seconds": "1.5-8",
                "cache_ttl_seconds": settings.cache_ttl_seconds,
                "zero_charge_on_422": True,
                "when_to_use": "Pure scanned Chinese/English/table PDF -> clean Markdown OCR ($0.015) without extra LLM summary markup; ideal for HKEX filings, HKMA/SFC circulars & contracts.",
            },
            {
                "method": "POST",
                "path": "/v1/extract",
                "url": f"{base}/v1/extract",
                "price": PRICE_EXTRACT,
                "mode": "sync",
                "typical_latency_seconds": "4-15",
                "cache_ttl_seconds": settings.cache_ttl_seconds,
                "zero_charge_on_422": True,
                "when_to_use": "WeChat scraper + scanned Chinese/HK PDF Vision OCR -> structured summary, key facts, entities & implications JSON.",
            },
            {
                "method": "POST",
                "path": "/v1/factcheck",
                "url": f"{base}/v1/factcheck",
                "price": PRICE_FACTCHECK,
                "mode": "sync",
                "typical_latency_seconds": "10-28",
                "when_to_use": "Live bilingual EN/ZH multi-source fact-checking with strict verified/conflicting/unverifiable verdict and cited URLs.",
            },
            {
                "method": "POST",
                "path": "/v1/research/deep",
                "url": f"{base}/v1/research/deep",
                "price": PRICE_DEEP,
                "mode": "async_poll",
                "typical_latency_seconds": "45-180",
                "when_to_use": "Full 4-6 angle institutional bilingual research dossier with timeline, metrics, stakeholder stances & contradictions.",
            },
        ],
    }


@app.get("/.well-known/agent.json", tags=["Discovery (Free)"])
@app.get("/.well-known/agent-card.json", include_in_schema=False)
def well_known_agent_card() -> dict[str, Any]:
    """Google A2A (Agent2Agent) Protocol Agent Card for autonomous agent discovery."""
    base = settings.public_base_url
    return {
        "name": settings.service_name,
        "description": (
            f"Greater China & Hong Kong financial/crypto compliance and Chinese OCR x402 agent ({PRICE_HK_REG}-{PRICE_DEEP} Base Mainnet USDC): "
            "SFC licensed & suspicious crypto exchange check, HKEXnews listed company filings, HKMA/SFC/HKEX live feeds, "
            "WeChat anti-bot scraping + image OCR, pure scanned PDF Vision OCR, and bilingual EN+ZH search/fact-check/deep research. "
            "SHA-256 provenance; HTTP 422 = $0 charged."
        ),
        "url": base,
        "provider": {"organization": "GattyAgent", "url": base},
        "version": SERVICE_VERSION,
        "documentationUrl": f"{base}/docs",
        "capabilities": {"streaming": False, "pushNotifications": False, "stateTransitionHistory": True},
        "defaultInputModes": ["application/json"],
        "defaultOutputModes": ["application/json"],
        "authentication": {"schemes": ["x402"], "credentials": None},
        "extensions": {
            "x402": {
                "version": 2,
                "network": settings.x402_network,
                "asset": "USDC",
                "assetContract": settings.usdc_contract,
                "payTo": settings.x402_pay_to,
                "scheme": "exact",
                "zeroChargeOn422": True,
                "sha256Provenance": True,
                "manifestUrl": f"{base}/.well-known/x402.json",
            },
            "mcp": {
                "streamableHttpUrl": f"{base}/mcp",
                "stdioPackage": "@gattycheng/gatty-agent-mcp",
                "officialRegistryId": "io.github.gatty582196695/gatty-agent",
                "glamaListing": "https://glama.ai/mcp/servers/gatty582196695/gatty-agent",
                "glamaConnector": "https://glama.ai/mcp/connectors/io.github.gatty582196695/gatty-agent",
            },
            "discovery": {
                "openapi": f"{base}/openapi.json",
                "llmsTxt": f"{base}/llms.txt",
                "samples": f"{base}/v1/samples",
                "health": f"{base}/v1/health",
            },
        },
        "skills": [
            {
                "id": "hk-regulatory-feed",
                "name": f"Hong Kong Regulatory & Crypto Policy Live Feed ({PRICE_HK_REG} USDC)",
                "description": "Live structured RSS/JSON feed across HKMA press & circulars, SFC notices, and HKEX releases (EN/ZH).",
                "tags": ["hkma", "sfc", "hkex", "hong-kong-regulatory", "asian-crypto-policy", "x402"],
                "examples": ["Fetch the latest 20 HKMA circulars, SFC notices, and HKEX releases filtered by 'stablecoin'"],
                "inputModes": ["application/json"],
                "outputModes": ["application/json"],
                "endpoint": f"GET {base}/v1/feeds/hk-reg",
                "priceUsd": PRICE_HK_REG,
            },
            {
                "id": "hk-sfc-crypto-compliance",
                "name": f"Hong Kong SFC Licensed & Suspicious Crypto Exchanges Check ({PRICE_SFC_CRYPTO} USDC)",
                "description": "Official SFC VATP licensed list, applicants, closing-down operators, and Suspicious Virtual Asset Trading Platforms blacklist with instant verdict lookup.",
                "tags": ["sfc", "vatp", "crypto-compliance", "blacklist", "hong-kong", "x402"],
                "examples": ["Check whether 'OSL' or 'Hyperliquid' is licensed or flagged suspicious by Hong Kong SFC"],
                "inputModes": ["application/json"],
                "outputModes": ["application/json"],
                "endpoint": f"GET {base}/v1/hk/sfc-crypto",
                "priceUsd": PRICE_SFC_CRYPTO,
            },
            {
                "id": "wechat-raw-extract",
                "name": f"WeChat & Chinese Web Anti-Bot Raw Scraper + Image OCR ({PRICE_RAW} USDC)",
                "description": "Anti-bot bypass text/metadata extraction for mp.weixin.qq.com & CN/HK web; optional ocr_images=true for embedded WeChat charts/screenshots.",
                "tags": ["wechat", "wechat-scraper", "mp.weixin.qq.com", "anti-bot-bypass", "image-ocr", "x402"],
                "examples": ["Extract clean text and Vision-OCR embedded charts from https://mp.weixin.qq.com/s/example"],
                "inputModes": ["application/json"],
                "outputModes": ["application/json"],
                "endpoint": f"POST {base}/v1/wechat/raw",
                "priceUsd": PRICE_RAW,
            },
            {
                "id": "hkex-filings",
                "name": f"HKEXnews Listed Company Filings & Direct PDFs ({PRICE_HKEX} USDC)",
                "description": "Official HKEXnews (披露易) filing lookup across 17,000+ active Hong Kong stocks returning earnings, buybacks, and direct PDF URLs.",
                "tags": ["hkex", "hkexnews", "hong-kong-stocks", "filings", "earnings", "x402"],
                "examples": ["Fetch Tencent (0700.HK) latest 90-day HKEXnews filings and earnings PDF links"],
                "inputModes": ["application/json"],
                "outputModes": ["application/json"],
                "endpoint": f"GET {base}/v1/hkex/filings",
                "priceUsd": PRICE_HKEX,
            },
            {
                "id": "china-hk-live-search",
                "name": "True Bilingual EN+ZH Greater China & HK Live Search ($0.01 USDC)",
                "description": "Bilingual search with automatic EN->ZH financial/regulatory term expansion (supports GET and POST).",
                "tags": ["china-news", "bilingual-search", "hkma", "sfc", "hkex", "deepseek", "x402"],
                "examples": ["Search latest HKMA stablecoin licensing news across English and Chinese primary sources"],
                "inputModes": ["application/json"],
                "outputModes": ["application/json"],
                "endpoint": f"POST {base}/v1/search/cn",
                "priceUsd": PRICE_SEARCH_CN,
            },
            {
                "id": "scanned-pdf-ocr",
                "name": "Pure Scanned Chinese/English PDF Vision OCR to Markdown ($0.015 USDC)",
                "description": "Dedicated scanned/table PDF -> clean Markdown OCR without LLM summary markup; ideal for HKEX filings & regulatory circulars.",
                "tags": ["pdf-ocr", "vision-ocr", "markdown", "chinese-pdf", "tables", "x402"],
                "examples": ["Convert a scanned HKMA or HKEXnews Chinese PDF into clean Markdown tables"],
                "inputModes": ["application/json"],
                "outputModes": ["application/json"],
                "endpoint": f"POST {base}/v1/ocr/pdf",
                "priceUsd": PRICE_OCR_PDF,
            },
            {
                "id": "article-pdf-extract",
                "name": "WeChat & Scanned Chinese PDF Structured Extractor ($0.03 USDC)",
                "description": "Extracts WeChat articles & scanned Chinese/HK PDFs into structured summary, key facts, entities & implications.",
                "tags": ["wechat", "pdf-ocr", "vision-ocr", "structured-json", "chinese"],
                "examples": ["Extract and summarize a scanned Hong Kong SFC circular PDF into English key facts"],
                "inputModes": ["application/json"],
                "outputModes": ["application/json"],
                "endpoint": f"POST {base}/v1/extract",
                "priceUsd": PRICE_EXTRACT,
            },
            {
                "id": "bilingual-factcheck",
                "name": f"Bilingual EN/ZH Multi-Source Fact-Check ({PRICE_FACTCHECK} USDC)",
                "description": "Verifies regulatory, corporate, or Asian crypto claims across live English & Chinese sources with strict verdict & cited URLs.",
                "tags": ["fact-check", "bilingual", "regulatory", "greater-china", "hong-kong"],
                "examples": ["Verify whether HKMA updated stablecoin reserve attestation rules for licensed issuers"],
                "inputModes": ["application/json"],
                "outputModes": ["application/json"],
                "endpoint": f"POST {base}/v1/factcheck",
                "priceUsd": PRICE_FACTCHECK,
            },
            {
                "id": "bilingual-deep-research",
                "name": f"Async Multi-Angle Institutional Deep Research ({PRICE_DEEP} USDC)",
                "description": "Runs a 4-6 angle bilingual EN/ZH investigation; returns 202 with free poll_url delivering timeline, metrics & contradictions.",
                "tags": ["deep-research", "dossier", "bilingual", "finance", "policy", "async"],
                "examples": ["Produce an institutional dossier on Hong Kong fiat-referenced stablecoin licensing"],
                "inputModes": ["application/json"],
                "outputModes": ["application/json"],
                "endpoint": f"POST {base}/v1/research/deep",
                "priceUsd": PRICE_DEEP,
            },
        ],
    }


@app.get("/llms.txt", response_class=PlainTextResponse, tags=["Discovery (Free)"])
def llms_txt() -> str:
    base = settings.public_base_url
    return f"""# GattyAgent v{SERVICE_VERSION} — Hong Kong Crypto Compliance, HKEX Filings, WeChat Scraper & Scanned PDF OCR x402 API

> Specialized pay-per-call x402 v2 infrastructure ({PRICE_HK_REG}-{PRICE_DEEP} Base Mainnet USDC) for autonomous AI agents:
> - Official Hong Kong SFC licensed & suspicious crypto exchange compliance check ({PRICE_SFC_CRYPTO})
> - Official HKEXnews (披露易) listed company filings & direct PDF links across 17,000+ HK stocks ({PRICE_HKEX})
> - Live HKMA press/circulars + SFC + HKEX regulatory feed ({PRICE_HK_REG})
> - WeChat Official Account (`mp.weixin.qq.com`) anti-bot scraper + optional embedded image OCR ({PRICE_RAW})
> - Pure scanned Chinese/English/table PDF Vision OCR to Markdown ({PRICE_OCR_PDF})
> - True bilingual EN+ZH China/HK live search ({PRICE_SEARCH_CN}), structured extraction ({PRICE_EXTRACT}), fact-check ({PRICE_FACTCHECK}), deep research ({PRICE_DEEP})

No API keys, no signup, no subscriptions. Pay per call in USDC via standard HTTP 402 (x402 v2).
**Risk-Free Guarantee**: Failures return `HTTP 422` and NEVER settle payment (`0 USDC` charged). All data responses carry `fetched_at_utc` + `content_sha256` provenance.

## Payment Details
- Protocol: x402 v2 (exact EVM scheme, EIP-3009, post-handler settlement)
- Network: `{settings.x402_network}` ({settings.network_label})
- Asset: USDC (`{settings.usdc_contract}`)
- PayTo: `{settings.x402_pay_to}`

## Paid Endpoints (9 Tiers)

1. `GET {base}/v1/feeds/hk-reg` — **{PRICE_HK_REG} USDC** (0.1-1s, 10-min cache)
   Params: `?sources=all|hkma,hkma_circulars,sfc,hkex&lang=en|zh&limit=20&keyword=`
2. `GET {base}/v1/hk/sfc-crypto` — **{PRICE_SFC_CRYPTO} USDC** (0.1-1.5s, cached)
   Params: `?query=<exchange_or_domain>&category=all|licensed|applicants|closing_down|removed|suspicious`
   Returns instant SFC compliance verdict (`licensed|applicant|closing_down|removed_applicant|suspicious_alert|not_listed`).
3. `POST {base}/v1/wechat/raw` — **{PRICE_RAW} USDC** (0.5-2s, 10-min cache)
   Body: `{{"url": "https://mp.weixin.qq.com/s/...", "ocr_images": false}}`
4. `GET {base}/v1/hkex/filings` — **{PRICE_HKEX} USDC** (0.3-1.5s, 10-min cache)
   Params: `?stock=0700&days=90&limit=15&keyword=&lang=en|zh` (supports ticker or company name)
5. `POST/GET {base}/v1/search/cn` — **{PRICE_SEARCH_CN} USDC** (1-2.5s, 10-min cache)
   True bilingual EN+ZH expansion search. Body or query params: `query, scope=all|regulatory|finance|tech, time_range, max_results`
6. `POST {base}/v1/ocr/pdf` — **{PRICE_OCR_PDF} USDC** (1.5-8s, 10-min cache)
   Pure scanned PDF -> Markdown/tables OCR. Body: `{{"url": "https://...pdf", "max_pages": 8, "force_vision": false}}`
7. `POST {base}/v1/extract` — **{PRICE_EXTRACT} USDC** (4-15s, 10-min cache)
   WeChat + scanned PDF OCR -> structured JSON (`summary, key_facts, entities, implications, clean_text`).
8. `POST {base}/v1/factcheck` — **{PRICE_FACTCHECK} USDC** (10-28s)
   Multi-source EN/ZH fact-checking (`verified|conflicting|unverifiable`, confidence, timeline, sources).
9. `POST {base}/v1/research/deep` — **{PRICE_DEEP} USDC** (Async 202 + Free Poll, 45-180s)
   4-6 angle institutional dossier; poll `GET /v1/jobs/{{job_id}}?token={{read_token}}` for free.

## MCP, A2A & Free Discovery
- Remote Streamable HTTP MCP (Glama A-rated, zero install): `{base}/mcp`
- Auto-paying stdio MCP bridge: `npx -y @gattycheng/gatty-agent-mcp`
- Glama Connector (Grade A): https://glama.ai/mcp/connectors/io.github.gatty582196695/gatty-agent
- Google A2A Agent Card: `GET {base}/.well-known/agent.json`
- x402 Manifest + Live SLA: `GET {base}/.well-known/x402.json`
- Health + Upstream Status: `GET {base}/v1/health`
- Free Samples: `GET {base}/v1/samples`
- OpenAPI 3.1: `GET {base}/openapi.json`
"""


# ------------------------------------------------------------------ Paid x402 Endpoints
def _queue_verified_revenue(
    request: Request,
    *,
    endpoint: str,
    price_usd: str,
    elapsed_seconds: float,
    cached: bool,
    req_meta: dict[str, str],
    params_summary: str,
) -> None:
    """Attach revenue metadata for PaidSettlementGuardMiddleware to record ONLY after PAYMENT-RESPONSE success=True."""
    request.state.revenue_context = {
        "endpoint": endpoint,
        "price_usd": price_usd,
        "elapsed_seconds": elapsed_seconds,
        "cached": cached,
        "req_meta": req_meta,
        "params_summary": params_summary,
    }


@app.get("/v1/feeds/hk-reg", tags=["Paid x402 Endpoints"])
def hk_reg_feed_endpoint(
    request: Request,
    sources: str = Query(default="all", description="all or comma-separated subset of: hkma, hkma_circulars, sfc, hkex"),
    lang: Literal["en", "zh"] = Query(default="en", description="Feed language ('en' or 'zh')"),
    limit: int = Query(default=20, ge=1, le=50, description="Maximum number of announcements (1-50)"),
    keyword: str = Query(default="", max_length=100, description="Optional case-insensitive filter"),
) -> dict[str, Any]:
    """$0.003 USDC — Live Hong Kong regulatory feed (HKMA press & circulars, SFC, HKEX) in EN/ZH with 10-min cache (422 = zero charge)."""
    t0 = time.time()
    meta = extract_request_meta(request)
    psummary = f"sources={sources}, lang={lang}, limit={limit}" + (f", kw={keyword}" if keyword else "")
    try:
        res = run_hk_reg_feed(sources=sources, lang=lang, limit=limit, keyword=keyword)
        _queue_verified_revenue(
            request,
            endpoint="GET /v1/feeds/hk-reg",
            price_usd=PRICE_HK_REG,
            elapsed_seconds=time.time() - t0,
            cached=bool(res.get("cached")),
            req_meta=meta,
            params_summary=psummary,
        )
        return res
    except ValueError as exc:
        sla_metrics.record("GET /v1/feeds/hk-reg", ok=False, latency_ms=(time.time() - t0) * 1000.0, status_code=422)
        alerts.notify_endpoint_error("GET /v1/feeds/hk-reg", status_code=422, detail=str(exc), req_meta=meta, params_summary=psummary)
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except Exception as exc:
        sla_metrics.record("GET /v1/feeds/hk-reg", ok=False, latency_ms=(time.time() - t0) * 1000.0, status_code=502)
        alerts.notify_endpoint_error("GET /v1/feeds/hk-reg", status_code=502, detail=str(exc), req_meta=meta, params_summary=psummary)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Hong Kong regulatory feed error: {exc}")


@app.get("/v1/hk/sfc-crypto", tags=["Paid x402 Endpoints"])
def sfc_crypto_endpoint(
    request: Request,
    query: str = Query(default="", max_length=120, description="Optional exchange/company/domain lookup (e.g. OSL, HashKey, Hyperliquid, BTCC)"),
    category: Literal["all", "licensed", "applicants", "closing_down", "removed", "suspicious"] = Query(
        default="all",
        description="Registry category when query is empty",
    ),
) -> dict[str, Any]:
    """$0.005 USDC — Official Hong Kong SFC Virtual Asset Trading Platform (VATP) compliance & suspicious blacklist check (422 = zero charge)."""
    t0 = time.time()
    meta = extract_request_meta(request)
    psummary = f"query={query or '(list)'}, category={category}"
    try:
        res = run_sfc_crypto(query=query, category=category)
        _queue_verified_revenue(
            request,
            endpoint="GET /v1/hk/sfc-crypto",
            price_usd=PRICE_SFC_CRYPTO,
            elapsed_seconds=time.time() - t0,
            cached=bool(res.get("cached")),
            req_meta=meta,
            params_summary=psummary,
        )
        return res
    except ValueError as exc:
        sla_metrics.record("GET /v1/hk/sfc-crypto", ok=False, latency_ms=(time.time() - t0) * 1000.0, status_code=422)
        alerts.notify_endpoint_error("GET /v1/hk/sfc-crypto", status_code=422, detail=str(exc), req_meta=meta, params_summary=psummary)
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except Exception as exc:
        sla_metrics.record("GET /v1/hk/sfc-crypto", ok=False, latency_ms=(time.time() - t0) * 1000.0, status_code=502)
        alerts.notify_endpoint_error("GET /v1/hk/sfc-crypto", status_code=502, detail=str(exc), req_meta=meta, params_summary=psummary)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"SFC crypto registry upstream error: {exc}")


@app.post("/v1/wechat/raw", tags=["Paid x402 Endpoints"])
def raw_extract_endpoint(req: RawExtractRequest, request: Request) -> dict[str, Any]:
    """$0.008 USDC — Anti-bot raw scraper for WeChat (mp.weixin.qq.com), China/HK web & PDFs + optional embedded WeChat image OCR (422 = zero charge)."""
    t0 = time.time()
    meta = extract_request_meta(request)
    psummary = f"url={req.url[:110]}, ocr_images={req.ocr_images}"
    try:
        res = run_raw_extract(req.url, ocr_images=req.ocr_images)
        _queue_verified_revenue(
            request,
            endpoint="POST /v1/wechat/raw",
            price_usd=PRICE_RAW,
            elapsed_seconds=time.time() - t0,
            cached=bool(res.get("cached")),
            req_meta=meta,
            params_summary=psummary,
        )
        return res
    except ValueError as exc:
        sla_metrics.record("POST /v1/wechat/raw", ok=False, latency_ms=(time.time() - t0) * 1000.0, status_code=422)
        alerts.notify_endpoint_error("POST /v1/wechat/raw", status_code=422, detail=str(exc), req_meta=meta, params_summary=psummary)
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except Exception as exc:
        sla_metrics.record("POST /v1/wechat/raw", ok=False, latency_ms=(time.time() - t0) * 1000.0, status_code=502)
        alerts.notify_endpoint_error("POST /v1/wechat/raw", status_code=502, detail=str(exc), req_meta=meta, params_summary=psummary)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Raw extraction upstream error: {exc}")


@app.get("/v1/hkex/filings", tags=["Paid x402 Endpoints"])
def hkex_filings_endpoint(
    request: Request,
    stock: str = Query(..., min_length=1, max_length=80, description="HKEX stock code (e.g. 0700, 9988, 00700.HK) or English company name (e.g. TENCENT)"),
    days: int = Query(default=90, ge=1, le=365, description="Lookback window in days (1-365)"),
    limit: int = Query(default=15, ge=1, le=50, description="Max filings to return (1-50)"),
    keyword: str = Query(default="", max_length=100, description="Optional title filter (e.g. results, annual, interim, buy-back)"),
    lang: Literal["en", "zh"] = Query(default="en", description="Filing language ('en' or 'zh')"),
) -> dict[str, Any]:
    """$0.005 USDC — Official HKEXnews (披露易) Hong Kong listed company filings & direct PDF links (10-min cache, 422 = zero charge)."""
    t0 = time.time()
    meta = extract_request_meta(request)
    psummary = f"stock={stock}, days={days}, lang={lang}" + (f", kw={keyword}" if keyword else "")
    try:
        res = run_hkex_filings(stock=stock, days=days, limit=limit, keyword=keyword, lang=lang)
        _queue_verified_revenue(
            request,
            endpoint="GET /v1/hkex/filings",
            price_usd=PRICE_HKEX,
            elapsed_seconds=time.time() - t0,
            cached=bool(res.get("cached")),
            req_meta=meta,
            params_summary=psummary,
        )
        return res
    except ValueError as exc:
        sla_metrics.record("GET /v1/hkex/filings", ok=False, latency_ms=(time.time() - t0) * 1000.0, status_code=422)
        alerts.notify_endpoint_error("GET /v1/hkex/filings", status_code=422, detail=str(exc), req_meta=meta, params_summary=psummary)
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except Exception as exc:
        sla_metrics.record("GET /v1/hkex/filings", ok=False, latency_ms=(time.time() - t0) * 1000.0, status_code=502)
        alerts.notify_endpoint_error("GET /v1/hkex/filings", status_code=502, detail=str(exc), req_meta=meta, params_summary=psummary)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"HKEXnews upstream error: {exc}")


@app.post("/v1/search/cn", tags=["Paid x402 Endpoints"])
def search_cn_endpoint(req: SearchCnRequest, request: Request) -> dict[str, Any]:
    """$0.01 USDC — True bilingual EN+ZH Greater China & Hong Kong live search (10-min cache, 422 = zero charge)."""
    t0 = time.time()
    meta = extract_request_meta(request)
    ep_label = f"{request.method} /v1/search/cn"
    psummary = f"query={req.query[:100]}, scope={req.scope}"
    try:
        res = run_search_cn(req.query, scope=req.scope, time_range=req.time_range, max_results=req.max_results)
        _queue_verified_revenue(
            request,
            endpoint=ep_label,
            price_usd=PRICE_SEARCH_CN,
            elapsed_seconds=time.time() - t0,
            cached=bool(res.get("cached")),
            req_meta=meta,
            params_summary=psummary,
        )
        return res
    except ValueError as exc:
        sla_metrics.record(ep_label, ok=False, latency_ms=(time.time() - t0) * 1000.0, status_code=422)
        alerts.notify_endpoint_error(ep_label, status_code=422, detail=str(exc), req_meta=meta, params_summary=psummary)
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except Exception as exc:
        sla_metrics.record(ep_label, ok=False, latency_ms=(time.time() - t0) * 1000.0, status_code=502)
        alerts.notify_endpoint_error(ep_label, status_code=502, detail=str(exc), req_meta=meta, params_summary=psummary)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Search upstream error: {exc}")


@app.get("/v1/search/cn", tags=["Paid x402 Endpoints"])
def search_cn_get_endpoint(
    request: Request,
    query: str = Query(..., min_length=2, max_length=300, description="English or Chinese search query"),
    scope: Literal["all", "regulatory", "finance", "tech"] = Query(default="all"),
    time_range: Literal["", "day", "week", "month", "year"] = Query(default=""),
    max_results: int = Query(default=8, ge=1, le=10),
) -> dict[str, Any]:
    """$0.01 USDC — GET alias for true bilingual EN+ZH Greater China & Hong Kong live search (422 = zero charge)."""
    return search_cn_endpoint(SearchCnRequest(query=query, scope=scope, time_range=time_range, max_results=max_results), request)


@app.post("/v1/ocr/pdf", tags=["Paid x402 Endpoints"])
def ocr_pdf_endpoint(req: OcrPdfRequest, request: Request) -> dict[str, Any]:
    """$0.015 USDC — Pure scanned Chinese/English/table PDF -> clean Markdown OCR (no LLM summary markup, 10-min cache, 422 = zero charge)."""
    t0 = time.time()
    meta = extract_request_meta(request)
    psummary = f"url={req.url[:100]}, pages={req.max_pages}, vision={req.force_vision}"
    try:
        res = run_ocr_pdf(req.url, max_pages=req.max_pages, force_vision=req.force_vision)
        _queue_verified_revenue(
            request,
            endpoint="POST /v1/ocr/pdf",
            price_usd=PRICE_OCR_PDF,
            elapsed_seconds=time.time() - t0,
            cached=bool(res.get("cached")),
            req_meta=meta,
            params_summary=psummary,
        )
        return res
    except ValueError as exc:
        sla_metrics.record("POST /v1/ocr/pdf", ok=False, latency_ms=(time.time() - t0) * 1000.0, status_code=422)
        alerts.notify_endpoint_error("POST /v1/ocr/pdf", status_code=422, detail=str(exc), req_meta=meta, params_summary=psummary)
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except Exception as exc:
        sla_metrics.record("POST /v1/ocr/pdf", ok=False, latency_ms=(time.time() - t0) * 1000.0, status_code=502)
        alerts.notify_endpoint_error("POST /v1/ocr/pdf", status_code=502, detail=str(exc), req_meta=meta, params_summary=psummary)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"PDF OCR upstream error: {exc}")


@app.post("/v1/extract", tags=["Paid x402 Endpoints"])
def extract_endpoint(req: ExtractRequest, request: Request) -> dict[str, Any]:
    """$0.03 USDC — Extract WeChat articles, scanned/text PDFs (Vision OCR), or China/HK web pages into structured JSON (10-min cache, 422 = zero charge)."""
    t0 = time.time()
    meta = extract_request_meta(request)
    psummary = f"url={req.url[:110]}, lang={req.lang}"
    try:
        res = run_extract(req.url, lang=req.lang, include_markdown=req.include_markdown)
        _queue_verified_revenue(
            request,
            endpoint="POST /v1/extract",
            price_usd=PRICE_EXTRACT,
            elapsed_seconds=time.time() - t0,
            cached=bool(res.get("cached")),
            req_meta=meta,
            params_summary=psummary,
        )
        return res
    except ValueError as exc:
        sla_metrics.record("POST /v1/extract", ok=False, latency_ms=(time.time() - t0) * 1000.0, status_code=422)
        alerts.notify_endpoint_error("POST /v1/extract", status_code=422, detail=str(exc), req_meta=meta, params_summary=psummary)
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except Exception as exc:
        sla_metrics.record("POST /v1/extract", ok=False, latency_ms=(time.time() - t0) * 1000.0, status_code=502)
        alerts.notify_endpoint_error("POST /v1/extract", status_code=502, detail=str(exc), req_meta=meta, params_summary=psummary)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Extraction upstream error: {exc}")


@app.post("/v1/factcheck", tags=["Paid x402 Endpoints"])
def factcheck_endpoint(req: FactCheckRequest, request: Request) -> dict[str, Any]:
    """$0.05 USDC — Multi-source bilingual fact-checking with strict verdict and cited URLs."""
    t0 = time.time()
    meta = extract_request_meta(request)
    psummary = f"claim={req.claim[:110]}, lang={req.lang}"
    try:
        res = run_factcheck(req.claim, context=req.context, lang=req.lang, time_range=req.time_range)
        _queue_verified_revenue(
            request,
            endpoint="POST /v1/factcheck",
            price_usd=PRICE_FACTCHECK,
            elapsed_seconds=time.time() - t0,
            cached=False,
            req_meta=meta,
            params_summary=psummary,
        )
        return res
    except Exception as exc:
        sla_metrics.record("POST /v1/factcheck", ok=False, latency_ms=(time.time() - t0) * 1000.0, status_code=502)
        alerts.notify_endpoint_error("POST /v1/factcheck", status_code=502, detail=str(exc), req_meta=meta, params_summary=psummary)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Fact-check upstream error: {exc}")


@app.post(
    "/v1/research/deep",
    status_code=status.HTTP_202_ACCEPTED,
    tags=["Paid x402 Endpoints"],
)
def deep_research_endpoint(req: DeepResearchRequest, request: Request):
    """$0.15 USDC — Launch async multi-angle deep research dossier; poll /v1/jobs/{job_id} for free."""
    t0 = time.time()
    meta = extract_request_meta(request)
    psummary = f"topic={req.topic[:110]}, lang={req.lang}"
    try:
        data, start_fn, abort_fn = prepare_deep_research(req.topic, focus=req.focus, lang=req.lang)
        request.state.post_settlement_start = start_fn
        request.state.post_settlement_abort = abort_fn
        _queue_verified_revenue(
            request,
            endpoint="POST /v1/research/deep",
            price_usd=PRICE_DEEP,
            elapsed_seconds=time.time() - t0,
            cached=False,
            req_meta=meta,
            params_summary=psummary,
        )
        return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=data)
    except Exception as exc:
        sla_metrics.record("POST /v1/research/deep", ok=False, latency_ms=(time.time() - t0) * 1000.0, status_code=500)
        alerts.notify_endpoint_error("POST /v1/research/deep", status_code=500, detail=str(exc), req_meta=meta, params_summary=psummary)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Failed to enqueue deep research job: {exc}")


@app.get("/v1/jobs/{job_id}", tags=["Async Job Polling (Free)"])
def get_job_status(
    job_id: str,
    token: str = Query(default="", description="Job read_token returned by POST /v1/research/deep"),
    x_job_token: Optional[str] = Header(default=None),
) -> dict[str, Any]:
    effective_token = token or (x_job_token or "")
    job = job_store.get_job(job_id, effective_token)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found or expired (48h retention)")
    if job.get("_unauthorized"):
        raise HTTPException(status_code=401, detail="Invalid or missing job read token")
    return job
