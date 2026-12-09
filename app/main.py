from __future__ import annotations

import os
import time
from typing import Any, Literal, Optional

from fastapi import FastAPI, Header, HTTPException, Query, status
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

from .alerts import alerts
from .config import settings
from .engine import (
    run_extract,
    run_factcheck,
    run_raw_extract,
    run_search_cn,
    submit_deep_research,
)
from .feeds import run_hk_reg_feed
from .jobs import job_store
from .mcp_http import router as mcp_router
from .samples import SAMPLES
from .telemetry import sla_metrics

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
SERVICE_VERSION = "1.2.0"

app = FastAPI(
    title="GattyAgent — Hong Kong Regulatory Feeds, WeChat Scraper, Chinese PDF OCR & China News x402 API",
    version=SERVICE_VERSION,
    description=(
        "Pay-per-call x402 intelligence API ($0.005-$0.50 Base Mainnet USDC) built for autonomous AI agents covering "
        "Hong Kong regulatory feeds (HKMA, SFC, HKEX, Asian crypto & stablecoin policy), WeChat Official Account "
        "(mp.weixin.qq.com) anti-bot scraping, Greater China/HK live news & finance search, scanned Chinese/HK PDF Vision OCR, "
        "and bilingual EN/ZH multi-source fact-checking & deep research. Zero API keys; HTTP 422 failures settle $0.00."
    ),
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

app.include_router(mcp_router)


# ------------------------------------------------------------------ Request Models
class RawExtractRequest(BaseModel):
    url: str = Field(
        ...,
        description="Public HTTP(S) URL: WeChat Official Account article (mp.weixin.qq.com), China/HK news page, HKMA/SFC/HKEX notice, or direct PDF link.",
        examples=["https://mp.weixin.qq.com/s/example"],
    )


class SearchCnRequest(BaseModel):
    query: str = Field(
        ...,
        min_length=2,
        max_length=300,
        description="English or Chinese search query for China news, Hong Kong stocks (HKEX), HKMA/SFC/CSRC/PBOC policy, Asian crypto rules, or Chinese tech (DeepSeek, Alibaba, Tencent).",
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
PRICE_RAW = f"${settings.price_raw_usd}"
PRICE_SEARCH_CN = f"${settings.price_search_cn_usd}"
PRICE_EXTRACT = f"${settings.price_extract_usd}"
PRICE_FACTCHECK = f"${settings.price_factcheck_usd}"
PRICE_DEEP = f"${settings.price_deep_research_usd}"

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
        description=(
            "Live Hong Kong regulatory & Asian crypto policy feed ($0.005): official HKMA press releases & banking/stablecoin circulars, "
            "SFC enforcement & VATP announcements, and HKEX news releases in EN or ZH. 10-minute cache; HTTP 422 = $0 charged."
        ),
        mime_type="application/json",
        extensions={
            **declare_discovery_extension(
                input={
                    "sources": "all",
                    "lang": "en",
                    "limit": 20,
                    "keyword": "",
                },
                input_schema={
                    "type": "object",
                    "properties": {
                        "sources": {
                            "type": "string",
                            "default": "all",
                            "description": "all or comma-separated subset of hkma, hkma_circulars, sfc, hkex",
                        },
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
                            "lang": {"type": "string"},
                            "count": {"type": "integer"},
                            "items": {"type": "array"},
                            "cached": {"type": "boolean"},
                        },
                        "required": ["sources", "count", "items"],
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
        description=(
            "Ultra-fast (<2s) anti-bot bypass scraper & raw text extractor ($0.008) for WeChat Official Account articles "
            "(mp.weixin.qq.com), China news, Hong Kong regulatory links, and PDFs. Zero LLM overhead, 10-min cache, HTTP 422 = $0 charged."
        ),
        mime_type="application/json",
        extensions={
            **declare_discovery_extension(
                input={
                    "url": "https://mp.weixin.qq.com/s/example",
                },
                input_schema={
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "Public URL: WeChat article (mp.weixin.qq.com), China/HK web page, or PDF link.",
                        },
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
                            "source_type": {"type": "string"},
                            "extraction_method": {"type": "string"},
                            "title": {"type": "string"},
                            "publisher": {"type": "string"},
                            "published_at": {"type": "string"},
                            "clean_text": {"type": "string"},
                            "char_count": {"type": "integer"},
                            "cached": {"type": "boolean"},
                            "elapsed_seconds": {"type": "number"},
                        },
                        "required": ["url", "title", "clean_text", "char_count"],
                    },
                ),
            )
        },
    ),
    "POST /v1/search/cn": RouteConfig(
        accepts=[
            PaymentOption(
                scheme="exact",
                pay_to=settings.x402_pay_to,
                price=PRICE_SEARCH_CN,
                network=settings.x402_network,
            )
        ],
        description=(
            "Fast live Greater China & Hong Kong search ($0.01) for China news, HKEX stocks, HKMA/SFC/CSRC/PBOC regulatory updates, "
            "Asian crypto policy, and Chinese tech/AI (DeepSeek, Alibaba, Tencent). Zero LLM latency, 10-min cache, HTTP 422 = $0."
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
                            "scope": {"type": "string"},
                            "count": {"type": "integer"},
                            "results": {"type": "array"},
                            "cached": {"type": "boolean"},
                        },
                        "required": ["query", "count", "results"],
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
        description=(
            "Extract clean Markdown and structured intelligence JSON ($0.03) from WeChat Official Account articles "
            "(mp.weixin.qq.com), scanned/text Chinese & HK regulatory PDFs (Vision OCR fallback), and China/HK news pages. "
            "Includes 10-minute URL cache; HTTP 422 failure = zero USDC charged."
        ),
        mime_type="application/json",
        extensions={
            **declare_discovery_extension(
                input={
                    "url": "https://mp.weixin.qq.com/s/example",
                    "lang": "en",
                    "include_markdown": True,
                },
                input_schema={
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "Public URL: WeChat article (mp.weixin.qq.com), PDF link, or Chinese/HK/global web page.",
                        },
                        "lang": {
                            "type": "string",
                            "enum": ["en", "zh", "bilingual"],
                            "default": "en",
                        },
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
                            "source_type": {"type": "string"},
                            "title": {"type": "string"},
                            "publisher": {"type": "string"},
                            "published_at": {"type": "string"},
                            "summary": {"type": "string"},
                            "key_facts": {"type": "array", "items": {"type": "string"}},
                            "entities": {"type": "array", "items": {"type": "string"}},
                            "implications": {"type": "string"},
                            "cached": {"type": "boolean"},
                            "clean_text": {"type": "string"},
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
        description=(
            "Multi-source live bilingual (EN/ZH) fact-checking ($0.10) for Hong Kong / Greater China regulatory announcements "
            "(HKMA, SFC, HKEX, CSRC, PBOC), Asian crypto policy, corporate news, and financial claims. "
            "Returns strict verified/conflicting/unverifiable verdict, confidence score, timeline, and cited source URLs."
        ),
        mime_type="application/json",
        extensions={
            **declare_discovery_extension(
                input={
                    "claim": "HKMA tightened AML transaction monitoring rules for licensed Hong Kong banks",
                    "lang": "en",
                    "time_range": "month",
                },
                input_schema={
                    "type": "object",
                    "properties": {
                        "claim": {
                            "type": "string",
                            "description": "Claim or news headline to verify across multiple live sources.",
                        },
                        "context": {"type": "string", "default": ""},
                        "lang": {
                            "type": "string",
                            "enum": ["en", "zh", "bilingual"],
                            "default": "en",
                        },
                        "time_range": {
                            "type": "string",
                            "enum": ["", "day", "week", "month", "year"],
                            "default": "",
                        },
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
                            "verdict": {
                                "type": "string",
                                "enum": ["verified", "conflicting", "unverifiable"],
                            },
                            "confidence": {"type": "number"},
                            "summary": {"type": "string"},
                            "supporting_evidence": {"type": "array"},
                            "conflicting_evidence": {"type": "array"},
                            "timeline": {"type": "array"},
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
        description=(
            "Async multi-angle bilingual institutional deep research dossier ($0.50): 4-6 parallel investigative angles, "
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
                        "topic": {
                            "type": "string",
                            "description": "Research topic to investigate across multiple English and Chinese primary sources.",
                        },
                        "focus": {"type": "string", "default": ""},
                        "lang": {
                            "type": "string",
                            "enum": ["en", "zh", "bilingual"],
                            "default": "en",
                        },
                    },
                    "required": ["topic"],
                },
                body_type="json",
                output=OutputConfig(
                    example=SAMPLES["endpoints"]["POST /v1/research/deep"][
                        "sample_submit_response_202"
                    ],
                    schema={
                        "type": "object",
                        "properties": {
                            "job_id": {"type": "string"},
                            "read_token": {"type": "string"},
                            "status": {"type": "string"},
                            "poll_url": {"type": "string"},
                            "estimated_seconds": {"type": "string"},
                        },
                        "required": ["job_id", "read_token", "status", "poll_url"],
                    },
                ),
            )
        },
    ),
}

app.add_middleware(
    PaymentMiddlewareASGI,
    routes=X402_ROUTES,
    server=resource_server,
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
        "mcp_endpoint": f"{base}/mcp",
        "agent_card": f"{base}/.well-known/agent.json",
        "glama_listing": "https://glama.ai/mcp/servers/gatty582196695/gatty-agent",
        "upstream_ready": {
            "llm_configured": bool(settings.llm_api_keys),
            "tavily_configured": bool(settings.tavily_api_keys),
            "jina_configured": bool(settings.jina_api_key),
            "alerts_configured": bool(settings.pushplus_token),
        },
        "upstream_status": alerts.upstream_snapshot(),
        "pricing_usdc": {
            "GET /v1/feeds/hk-reg": PRICE_HK_REG,
            "POST /v1/wechat/raw": PRICE_RAW,
            "POST /v1/search/cn": PRICE_SEARCH_CN,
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
        "tagline": "Hong Kong Regulatory Feeds, WeChat Anti-Bot Scraper, Chinese PDF Vision OCR & China News x402 API",
        "homepage": base,
        "openapi": f"{base}/openapi.json",
        "llms_txt": f"{base}/llms.txt",
        "samples": f"{base}/v1/samples",
        "mcp_endpoint": f"{base}/mcp",
        "agent_card": f"{base}/.well-known/agent.json",
        "glama": "https://glama.ai/mcp/servers/gatty582196695/gatty-agent",
        "repository": f"{settings.github_repo}/gatty-agent",
        "zero_charge_on_422": True,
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
            "wechat-mp-anti-bot-raw-extraction",
            "greater-china-hk-bilingual-search",
            "wechat-mp-structured-extraction",
            "chinese-scanned-pdf-vision-ocr",
            "greater-china-hk-regulatory-factcheck",
            "bilingual-en-zh-deep-research",
            "streamable-http-mcp",
            "a2a-agent-card",
        ],
        "keywords": [
            "wechat",
            "wechat-scraper",
            "mp.weixin.qq.com",
            "anti-bot-bypass",
            "china-news",
            "hong-kong-regulatory",
            "asian-crypto-policy",
            "stablecoin",
            "hkma",
            "sfc",
            "hkex",
            "csrc",
            "pboc",
            "chinese-pdf",
            "pdf-ocr",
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
                "when_to_use": "Cheapest ($0.005) high-frequency cron feed: live official HKMA press releases & banking/stablecoin circulars, SFC enforcement & VATP notices, and HKEX news releases in EN or ZH.",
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
                "when_to_use": "Ultra-low-cost ($0.008) anti-bot bypass scraper: clean Markdown/text + title/publisher/date from mp.weixin.qq.com articles, China/HK news sites, or PDFs without paying for LLM summarization.",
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
                "when_to_use": "Fast ($0.01) bilingual live search for China news, HKEX stocks, HKMA/SFC/CSRC/PBOC policy, Asian crypto rules, and Chinese tech/AI; chain returned URLs into /v1/wechat/raw or /v1/extract.",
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
                "when_to_use": "Use whenever standard fetch/scrapers fail on mp.weixin.qq.com articles, scanned Chinese/HK financial PDFs (Vision OCR), or China/HK news sites and you need structured facts, entities, and implications.",
            },
            {
                "method": "POST",
                "path": "/v1/factcheck",
                "url": f"{base}/v1/factcheck",
                "price": PRICE_FACTCHECK,
                "mode": "sync",
                "typical_latency_seconds": "10-28",
                "when_to_use": "Use to verify breaking news, HKMA/SFC/HKEX/CSRC regulatory claims, Asian crypto rumors, or Chinese corporate developments across live bilingual sources with a strict verdict and source URLs.",
            },
            {
                "method": "POST",
                "path": "/v1/research/deep",
                "url": f"{base}/v1/research/deep",
                "price": PRICE_DEEP,
                "mode": "async_poll",
                "typical_latency_seconds": "45-180",
                "when_to_use": "Use when you need a full multi-angle institutional research dossier with timeline, quantitative data points, stakeholder positions, and contradictions across English and Chinese sources.",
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
            "Autonomous pay-per-call Greater China & Hong Kong intelligence agent ($0.005-$0.50 Base Mainnet USDC via x402 v2): "
            "live HKMA/SFC/HKEX regulatory feeds, WeChat Official Account (mp.weixin.qq.com) anti-bot scraping, "
            "China/HK bilingual live search, scanned Chinese/HK PDF Vision OCR, and bilingual fact-checking & deep research. "
            "HTTP 422 failures never settle ($0.00 charged)."
        ),
        "url": base,
        "provider": {
            "organization": "GattyAgent",
            "url": base,
        },
        "version": SERVICE_VERSION,
        "documentationUrl": f"{base}/docs",
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "stateTransitionHistory": True,
        },
        "defaultInputModes": ["application/json"],
        "defaultOutputModes": ["application/json"],
        "authentication": {
            "schemes": ["x402"],
            "credentials": None,
        },
        "extensions": {
            "x402": {
                "version": 2,
                "network": settings.x402_network,
                "asset": "USDC",
                "assetContract": settings.usdc_contract,
                "payTo": settings.x402_pay_to,
                "scheme": "exact",
                "zeroChargeOn422": True,
                "manifestUrl": f"{base}/.well-known/x402.json",
            },
            "mcp": {
                "streamableHttpUrl": f"{base}/mcp",
                "stdioPackage": "@gattycheng/gatty-agent-mcp",
                "officialRegistryId": "io.github.gatty582196695/gatty-agent",
                "glamaListing": "https://glama.ai/mcp/servers/gatty582196695/gatty-agent",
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
                "name": "Hong Kong Regulatory & Crypto Policy Live Feed ($0.005 USDC)",
                "description": (
                    "Real-time structured RSS/feed aggregator across HKMA press releases & banking/stablecoin circulars, "
                    "SFC enforcement & VATP notices, and HKEX news releases in EN or ZH. 10-minute cache."
                ),
                "tags": ["hkma", "sfc", "hkex", "hong-kong-regulatory", "asian-crypto-policy", "stablecoin", "x402"],
                "examples": [
                    "Fetch the latest 20 Hong Kong HKMA circulars, SFC notices, and HKEX releases filtered by 'stablecoin'",
                ],
                "inputModes": ["application/json"],
                "outputModes": ["application/json"],
                "endpoint": f"GET {base}/v1/feeds/hk-reg",
                "priceUsd": PRICE_HK_REG,
            },
            {
                "id": "wechat-raw-extract",
                "name": "WeChat & Chinese Web Anti-Bot Raw Scraper ($0.008 USDC)",
                "description": (
                    "Ultra-fast (<2s) clean text and metadata extraction for mp.weixin.qq.com articles, "
                    "China/HK news pages, and PDFs without LLM overhead. 10-minute cache; HTTP 422 failure = zero charge."
                ),
                "tags": ["wechat", "wechat-scraper", "mp.weixin.qq.com", "anti-bot-bypass", "markdown", "chinese", "x402"],
                "examples": [
                    "Extract raw clean text and publish date from https://mp.weixin.qq.com/s/example",
                ],
                "inputModes": ["application/json"],
                "outputModes": ["application/json"],
                "endpoint": f"POST {base}/v1/wechat/raw",
                "priceUsd": PRICE_RAW,
            },
            {
                "id": "china-hk-live-search",
                "name": "Greater China & Hong Kong Live Search ($0.01 USDC)",
                "description": (
                    "Fast bilingual search for China news, HKEX stocks, HKMA/SFC/CSRC/PBOC policy, Asian crypto regulation, "
                    "and Chinese tech (DeepSeek, Alibaba, Tencent) with zero LLM overhead and 10-minute cache."
                ),
                "tags": ["china-news", "search", "hong-kong-regulatory", "hkex", "asian-crypto-policy", "deepseek", "x402"],
                "examples": [
                    "Search latest regulatory developments on HKMA stablecoin licensing in the past month",
                ],
                "inputModes": ["application/json"],
                "outputModes": ["application/json"],
                "endpoint": f"POST {base}/v1/search/cn",
                "priceUsd": PRICE_SEARCH_CN,
            },
            {
                "id": "article-pdf-extract",
                "name": "WeChat & Scanned Chinese PDF Vision OCR Extractor ($0.03 USDC)",
                "description": (
                    "Extracts WeChat Official Account articles, scanned/text HKMA/SFC/HKEX/CSRC/PBOC PDFs "
                    "(PyMuPDF + Vision OCR fallback), and China/HK web pages into structured summary, key facts, entities, and implications."
                ),
                "tags": ["wechat", "pdf-ocr", "vision-ocr", "hkma", "sfc", "hkex", "csrc", "chinese"],
                "examples": [
                    "Extract and summarize a scanned Hong Kong SFC regulatory circular PDF into English key facts",
                ],
                "inputModes": ["application/json"],
                "outputModes": ["application/json"],
                "endpoint": f"POST {base}/v1/extract",
                "priceUsd": PRICE_EXTRACT,
            },
            {
                "id": "bilingual-factcheck",
                "name": "Bilingual EN/ZH Multi-Source Fact-Check ($0.10 USDC)",
                "description": (
                    "Verifies regulatory, corporate, Asian crypto, or breaking Greater China / Hong Kong claims across live "
                    "English and Chinese primary sources with strict verified/conflicting/unverifiable verdict and cited URLs."
                ),
                "tags": ["fact-check", "bilingual", "regulatory", "greater-china", "hong-kong", "verification"],
                "examples": [
                    "Verify whether HKMA updated stablecoin reserve attestation rules for licensed issuers",
                ],
                "inputModes": ["application/json"],
                "outputModes": ["application/json"],
                "endpoint": f"POST {base}/v1/factcheck",
                "priceUsd": PRICE_FACTCHECK,
            },
            {
                "id": "bilingual-deep-research",
                "name": "Async Multi-Angle Institutional Deep Research ($0.50 USDC)",
                "description": (
                    "Runs a 4-6 angle bilingual EN/ZH investigation across regulatory filings, WeChat, PDFs, and press; "
                    "returns 202 with free poll_url delivering timeline, quantitative metrics, stakeholder stances, and contradictions."
                ),
                "tags": ["deep-research", "dossier", "bilingual", "finance", "policy", "async"],
                "examples": [
                    "Produce an institutional dossier on Hong Kong fiat-referenced stablecoin licensing and bank pilots",
                ],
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
    return f"""# GattyAgent — x402 Greater China & Hong Kong Intelligence API for Autonomous AI Agents

> Specialized pay-per-call API ($0.005-$0.50 USDC on Base Mainnet) solving Greater China, Hong Kong & Asian crypto/regulatory blind spots:
> 1. Live Hong Kong Regulatory Feeds: HKMA press & circulars, SFC enforcement/VATP, HKEX releases ($0.005)
> 2. WeChat Official Account (`mp.weixin.qq.com`) anti-bot scraper & raw text extraction ($0.008)
> 3. Fast Greater China / Hong Kong / Asian policy live search ($0.01)
> 4. Scanned Chinese/HK PDF Vision OCR & structured intelligence JSON ($0.03)
> 5. Bilingual EN/ZH multi-source fact-checking ($0.10) & async institutional deep research ($0.50)

No API keys, no signup, no subscriptions. Pay per call in USDC via standard HTTP 402 (x402 v2).
**Risk-Free Settlement Guarantee**: Extraction/feed/search failures return `HTTP 422` and NEVER settle payment (`0 USDC` charged).

## Payment Details
- Protocol: x402 v2 (exact EVM scheme, EIP-3009, post-handler settlement)
- Network: `{settings.x402_network}` ({settings.network_label})
- Asset: USDC (`{settings.usdc_contract}`)
- PayTo: `{settings.x402_pay_to}`

## Endpoints

### 1. GET {base}/v1/feeds/hk-reg — {PRICE_HK_REG} USDC (Sync, 0.1-1s, 10-min cache)
Live official Hong Kong regulatory feed: HKMA press releases & circulars, SFC press/VATP notices, and HKEX news releases (EN or ZH).
Query params: `?sources=all|hkma,hkma_circulars,sfc,hkex&lang=en|zh&limit=20&keyword=`
Output JSON: `sources[], lang, count, items[{{regulator, feed_type, title, url, published_at, summary}}], cached, next_step_hint`

### 2. POST {base}/v1/wechat/raw — {PRICE_RAW} USDC (Sync, 0.5-2s, 10-min cache)
Anti-bot bypass raw text & metadata scraper for WeChat (`mp.weixin.qq.com`), China/HK news pages, and PDFs (zero LLM overhead).
Input JSON: `{{"url": "https://mp.weixin.qq.com/s/..."}}`
Output JSON: `url, source_type, extraction_method, title, publisher, published_at, clean_text, char_count, cached, elapsed_seconds`

### 3. POST {base}/v1/search/cn — {PRICE_SEARCH_CN} USDC (Sync, 1-2.5s, 10-min cache)
Fast live search for China news, HKEX stocks, HKMA/SFC/CSRC/PBOC policy, Asian crypto rules, DeepSeek/Alibaba/Tencent (zero LLM).
Input JSON: `{{"query": "...", "scope": "all|regulatory|finance|tech", "time_range": "|day|week|month|year", "max_results": 8}}`
Output JSON: `query, scope, count, results[{{rank, title, url, domain, published_date, snippet, score}}], cached, next_step_hint`

### 4. POST {base}/v1/extract — {PRICE_EXTRACT} USDC (Sync, 4-15s, 10-min cache)
WeChat scraper + scanned Chinese/HK regulatory PDF Vision OCR -> structured intelligence JSON.
Input JSON: `{{"url": "https://...", "lang": "en|zh|bilingual", "include_markdown": true}}`
Output JSON: `title, publisher, published_at, category, summary, key_facts[], entities[], implications, clean_text, cached`

### 5. POST {base}/v1/factcheck — {PRICE_FACTCHECK} USDC (Sync, 10-28s)
Live bilingual EN/ZH multi-source fact-checking across official regulatory & financial disclosures.
Input JSON: `{{"claim": "...", "context": "", "lang": "en|zh|bilingual", "time_range": "|day|week|month|year"}}`
Output JSON: `verdict (verified|conflicting|unverifiable), confidence, summary, supporting_evidence[], conflicting_evidence[], timeline[], sources[]`

### 6. POST {base}/v1/research/deep — {PRICE_DEEP} USDC (Async 202 + Free Poll, 45-180s)
4-6 angle institutional bilingual deep research dossier with timeline, metrics, and contradictions.
Input JSON: `{{"topic": "...", "focus": "", "lang": "en|zh|bilingual"}}`
Returns `202 Accepted` with `job_id`, `read_token`, and `poll_url`. Poll `GET /v1/jobs/{{job_id}}?token={{read_token}}` for free until `status == "completed"`.

## MCP, A2A & Directory Discovery (Free)
- Remote Streamable HTTP MCP (zero install): `{base}/mcp`
- Auto-paying stdio MCP bridge: `npx -y @gattycheng/gatty-agent-mcp` ({settings.github_repo}/gatty-agent)
- Glama MCP Server Listing & Online Inspector: https://glama.ai/mcp/servers/gatty582196695/gatty-agent
- Google A2A Agent Card: `GET {base}/.well-known/agent.json`
- x402 manifest & live SLA telemetry: `GET {base}/.well-known/x402.json`
- Health & live SLA metrics: `GET {base}/v1/health`
- Free output samples: `GET {base}/v1/samples`
- OpenAPI 3.1 schema: `GET {base}/openapi.json`
"""


# ------------------------------------------------------------------ Paid x402 Endpoints
@app.get("/v1/feeds/hk-reg", tags=["Paid x402 Endpoints"])
def hk_reg_feed_endpoint(
    sources: str = Query(
        default="all",
        description="all or comma-separated subset of: hkma, hkma_circulars, sfc, hkex",
    ),
    lang: Literal["en", "zh"] = Query(
        default="en",
        description="Feed language ('en' or 'zh')",
    ),
    limit: int = Query(
        default=20,
        ge=1,
        le=50,
        description="Maximum number of announcements (1-50)",
    ),
    keyword: str = Query(
        default="",
        max_length=100,
        description="Optional case-insensitive filter (e.g. stablecoin, RMB, AML, ETF, crypto)",
    ),
) -> dict[str, Any]:
    """$0.005 USDC — Live Hong Kong regulatory feed (HKMA press & circulars, SFC, HKEX) in EN/ZH with 10-min cache (422 = zero charge)."""
    t0 = time.time()
    try:
        res = run_hk_reg_feed(
            sources=sources,
            lang=lang,
            limit=limit,
            keyword=keyword,
        )
        elapsed = time.time() - t0
        sla_metrics.record(
            "GET /v1/feeds/hk-reg",
            ok=True,
            latency_ms=elapsed * 1000.0,
            cached=bool(res.get("cached")),
            status_code=200,
        )
        alerts.notify_revenue(
            "GET /v1/feeds/hk-reg",
            price_usd=PRICE_HK_REG,
            elapsed_seconds=elapsed,
            cached=bool(res.get("cached")),
        )
        return res
    except ValueError as exc:
        sla_metrics.record(
            "GET /v1/feeds/hk-reg",
            ok=False,
            latency_ms=(time.time() - t0) * 1000.0,
            status_code=422,
        )
        alerts.notify_endpoint_error("GET /v1/feeds/hk-reg", status_code=422, detail=str(exc))
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        )
    except Exception as exc:
        sla_metrics.record(
            "GET /v1/feeds/hk-reg",
            ok=False,
            latency_ms=(time.time() - t0) * 1000.0,
            status_code=502,
        )
        alerts.notify_endpoint_error("GET /v1/feeds/hk-reg", status_code=502, detail=str(exc))
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Hong Kong regulatory feed upstream error: {exc}",
        )


@app.post("/v1/wechat/raw", tags=["Paid x402 Endpoints"])
def raw_extract_endpoint(req: RawExtractRequest) -> dict[str, Any]:
    """$0.008 USDC — Pure ultra-fast WeChat (mp.weixin.qq.com), China/HK web, and PDF clean text + metadata (zero LLM, 10-min cache, 422 = zero charge)."""
    t0 = time.time()
    try:
        res = run_raw_extract(req.url)
        elapsed = time.time() - t0
        sla_metrics.record(
            "POST /v1/wechat/raw",
            ok=True,
            latency_ms=elapsed * 1000.0,
            cached=bool(res.get("cached")),
            status_code=200,
        )
        alerts.notify_revenue(
            "POST /v1/wechat/raw",
            price_usd=PRICE_RAW,
            elapsed_seconds=elapsed,
            cached=bool(res.get("cached")),
        )
        return res
    except ValueError as exc:
        sla_metrics.record(
            "POST /v1/wechat/raw",
            ok=False,
            latency_ms=(time.time() - t0) * 1000.0,
            status_code=422,
        )
        alerts.notify_endpoint_error("POST /v1/wechat/raw", status_code=422, detail=str(exc))
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        )
    except Exception as exc:
        sla_metrics.record(
            "POST /v1/wechat/raw",
            ok=False,
            latency_ms=(time.time() - t0) * 1000.0,
            status_code=502,
        )
        alerts.notify_endpoint_error("POST /v1/wechat/raw", status_code=502, detail=str(exc))
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Raw extraction upstream error: {exc}",
        )


@app.post("/v1/search/cn", tags=["Paid x402 Endpoints"])
def search_cn_endpoint(req: SearchCnRequest) -> dict[str, Any]:
    """$0.01 USDC — Fast Greater China / Hong Kong / Asian regulatory & finance live search (zero LLM, 10-min cache, 422 = zero charge)."""
    t0 = time.time()
    try:
        res = run_search_cn(
            req.query,
            scope=req.scope,
            time_range=req.time_range,
            max_results=req.max_results,
        )
        elapsed = time.time() - t0
        sla_metrics.record(
            "POST /v1/search/cn",
            ok=True,
            latency_ms=elapsed * 1000.0,
            cached=bool(res.get("cached")),
            status_code=200,
        )
        alerts.notify_revenue(
            "POST /v1/search/cn",
            price_usd=PRICE_SEARCH_CN,
            elapsed_seconds=elapsed,
            cached=bool(res.get("cached")),
        )
        return res
    except ValueError as exc:
        sla_metrics.record(
            "POST /v1/search/cn",
            ok=False,
            latency_ms=(time.time() - t0) * 1000.0,
            status_code=422,
        )
        alerts.notify_endpoint_error("POST /v1/search/cn", status_code=422, detail=str(exc))
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        )
    except Exception as exc:
        sla_metrics.record(
            "POST /v1/search/cn",
            ok=False,
            latency_ms=(time.time() - t0) * 1000.0,
            status_code=502,
        )
        alerts.notify_endpoint_error("POST /v1/search/cn", status_code=502, detail=str(exc))
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Search upstream error: {exc}",
        )


@app.post("/v1/extract", tags=["Paid x402 Endpoints"])
def extract_endpoint(req: ExtractRequest) -> dict[str, Any]:
    """$0.03 USDC — Extract WeChat articles, scanned/text PDFs (Vision OCR), or China/HK web pages into structured JSON (10-min cache, 422 = zero charge)."""
    t0 = time.time()
    try:
        res = run_extract(
            req.url,
            lang=req.lang,
            include_markdown=req.include_markdown,
        )
        elapsed = time.time() - t0
        sla_metrics.record(
            "POST /v1/extract",
            ok=True,
            latency_ms=elapsed * 1000.0,
            cached=bool(res.get("cached")),
            status_code=200,
        )
        alerts.notify_revenue(
            "POST /v1/extract",
            price_usd=PRICE_EXTRACT,
            elapsed_seconds=elapsed,
            cached=bool(res.get("cached")),
        )
        return res
    except ValueError as exc:
        sla_metrics.record(
            "POST /v1/extract",
            ok=False,
            latency_ms=(time.time() - t0) * 1000.0,
            status_code=422,
        )
        alerts.notify_endpoint_error("POST /v1/extract", status_code=422, detail=str(exc))
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        )
    except Exception as exc:
        sla_metrics.record(
            "POST /v1/extract",
            ok=False,
            latency_ms=(time.time() - t0) * 1000.0,
            status_code=502,
        )
        alerts.notify_endpoint_error("POST /v1/extract", status_code=502, detail=str(exc))
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Extraction upstream error: {exc}",
        )


@app.post("/v1/factcheck", tags=["Paid x402 Endpoints"])
def factcheck_endpoint(req: FactCheckRequest) -> dict[str, Any]:
    """$0.10 USDC — Multi-source bilingual fact-checking with strict verdict and cited URLs."""
    t0 = time.time()
    try:
        res = run_factcheck(
            req.claim,
            context=req.context,
            lang=req.lang,
            time_range=req.time_range,
        )
        elapsed = time.time() - t0
        sla_metrics.record(
            "POST /v1/factcheck",
            ok=True,
            latency_ms=elapsed * 1000.0,
            status_code=200,
        )
        alerts.notify_revenue(
            "POST /v1/factcheck",
            price_usd=PRICE_FACTCHECK,
            elapsed_seconds=elapsed,
            cached=False,
        )
        return res
    except Exception as exc:
        sla_metrics.record(
            "POST /v1/factcheck",
            ok=False,
            latency_ms=(time.time() - t0) * 1000.0,
            status_code=502,
        )
        alerts.notify_endpoint_error("POST /v1/factcheck", status_code=502, detail=str(exc))
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Fact-check upstream error: {exc}",
        )


@app.post(
    "/v1/research/deep",
    status_code=status.HTTP_202_ACCEPTED,
    tags=["Paid x402 Endpoints"],
)
def deep_research_endpoint(req: DeepResearchRequest):
    """$0.50 USDC — Launch async multi-angle deep research dossier; poll /v1/jobs/{job_id} for free."""
    t0 = time.time()
    try:
        data = submit_deep_research(req.topic, focus=req.focus, lang=req.lang)
        elapsed = time.time() - t0
        sla_metrics.record(
            "POST /v1/research/deep",
            ok=True,
            latency_ms=elapsed * 1000.0,
            status_code=202,
        )
        alerts.notify_revenue(
            "POST /v1/research/deep",
            price_usd=PRICE_DEEP,
            elapsed_seconds=elapsed,
            cached=False,
        )
        return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=data)
    except Exception as exc:
        sla_metrics.record(
            "POST /v1/research/deep",
            ok=False,
            latency_ms=(time.time() - t0) * 1000.0,
            status_code=500,
        )
        alerts.notify_endpoint_error("POST /v1/research/deep", status_code=500, detail=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to enqueue deep research job: {exc}",
        )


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
