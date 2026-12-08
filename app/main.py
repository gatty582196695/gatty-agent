from __future__ import annotations

import os
import time
from typing import Any, Literal, Optional

from fastapi import FastAPI, Header, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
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

from .config import settings
from .engine import run_extract, run_factcheck, run_raw_extract, submit_deep_research
from .jobs import job_store
from .mcp_http import router as mcp_router
from .samples import SAMPLES
from .telemetry import sla_metrics

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
SERVICE_VERSION = "1.1.0"

app = FastAPI(
    title="GattyAgent — WeChat, Chinese PDF & Greater China Financial Intelligence x402 API",
    version=SERVICE_VERSION,
    description=(
        "Pay-per-call x402 intelligence API built specifically for autonomous AI agents that hit blind spots "
        "on WeChat Official Accounts (mp.weixin.qq.com), scanned Chinese/HK regulatory PDFs (HKMA, SFC, HKEX, CSRC, PBOC), "
        "and bilingual English/Chinese multi-source fact-checking. No API keys or accounts required — pay per request in Base USDC. "
        "Extraction failures return HTTP 422 with zero USDC settled."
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
        description="Public HTTP(S) URL: WeChat Official Account article (mp.weixin.qq.com), Chinese/HK news page, or direct PDF link.",
        examples=["https://mp.weixin.qq.com/s/example"],
    )


class ExtractRequest(BaseModel):
    url: str = Field(
        ...,
        description="Public HTTP(S) URL: WeChat Official Account article (mp.weixin.qq.com), Chinese/HK news page, or direct PDF link (supports scanned PDFs via vision OCR).",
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
        description="Claim, breaking headline, regulatory rumor, or corporate disclosure to verify across live English & Chinese sources.",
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
        description="Investigative research topic (ideal for Greater China/HK finance, regulatory policy, HKEX/A-share companies, or cross-border tech).",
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

PRICE_RAW = f"${settings.price_raw_usd}"
PRICE_EXTRACT = f"${settings.price_extract_usd}"
PRICE_FACTCHECK = f"${settings.price_factcheck_usd}"
PRICE_DEEP = f"${settings.price_deep_research_usd}"

X402_ROUTES: dict[str, RouteConfig] = {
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
            "Ultra-fast (<2s) pure text & metadata extractor for WeChat Official Account articles "
            "(mp.weixin.qq.com), Chinese/HK news pages, and PDFs. Zero LLM overhead, 10-minute URL cache, "
            "HTTP 422 failure = zero USDC charged."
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
                            "description": "Public URL: WeChat article (mp.weixin.qq.com), Chinese/HK web page, or PDF link.",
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
            "Extract clean Markdown and structured intelligence JSON from WeChat Official Account articles "
            "(mp.weixin.qq.com), scanned/text Chinese & HK regulatory PDFs (vision OCR fallback), and mainland/HK web pages. "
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
            "Multi-source live bilingual (EN/ZH) fact-checking and event verification for Hong Kong / Greater China "
            "regulatory announcements (HKMA, SFC, HKEX, CSRC, PBOC), corporate news, and financial claims. "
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
            "Async multi-angle bilingual institutional deep research dossier (4-6 parallel investigative angles, "
            "live bilingual search, full-text WeChat/PDF/web reading, cross-source synthesis). "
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


# ------------------------------------------------------------------ Free Discovery & Docs Endpoints
@app.get("/", include_in_schema=False)
def landing_page():
    return FileResponse(
        os.path.join(STATIC_DIR, "index.html"),
        headers={"Cache-Control": "no-cache"},
    )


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
        "upstream_ready": {
            "llm_configured": bool(settings.llm_api_keys),
            "tavily_configured": bool(settings.tavily_api_keys),
            "jina_configured": bool(settings.jina_api_key),
        },
        "pricing_usdc": {
            "POST /v1/wechat/raw": PRICE_RAW,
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
        "tagline": "WeChat, Scanned Chinese PDF & Greater China Financial Fact-Check API for AI Agents",
        "homepage": base,
        "openapi": f"{base}/openapi.json",
        "llms_txt": f"{base}/llms.txt",
        "samples": f"{base}/v1/samples",
        "mcp_endpoint": f"{base}/mcp",
        "agent_card": f"{base}/.well-known/agent.json",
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
            "wechat-mp-raw-extraction",
            "wechat-mp-structured-extraction",
            "chinese-scanned-pdf-vision-ocr",
            "greater-china-hk-regulatory-factcheck",
            "bilingual-en-zh-deep-research",
            "streamable-http-mcp",
            "a2a-agent-card",
        ],
        "keywords": [
            "wechat",
            "mp.weixin.qq.com",
            "chinese-pdf",
            "ocr",
            "hong-kong",
            "hkma",
            "sfc",
            "hkex",
            "csrc",
            "pboc",
            "fact-check",
            "deep-research",
            "bilingual",
            "x402",
            "mcp",
            "a2a",
        ],
        "endpoints": [
            {
                "method": "POST",
                "path": "/v1/wechat/raw",
                "url": f"{base}/v1/wechat/raw",
                "price": PRICE_RAW,
                "mode": "sync",
                "typical_latency_seconds": "0.5-2",
                "cache_ttl_seconds": settings.cache_ttl_seconds,
                "zero_charge_on_422": True,
                "when_to_use": "Cheapest ($0.008) high-frequency endpoint: use whenever you only need clean Markdown/text + title/publisher/date from mp.weixin.qq.com articles, Chinese/HK news sites, or PDFs without paying for LLM summarization.",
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
                "when_to_use": "Use whenever standard fetch/scrapers fail on mp.weixin.qq.com articles, scanned Chinese/HK financial PDFs (Vision OCR), or Chinese news sites and you need clean text + structured facts, entities, and implications.",
            },
            {
                "method": "POST",
                "path": "/v1/factcheck",
                "url": f"{base}/v1/factcheck",
                "price": PRICE_FACTCHECK,
                "mode": "sync",
                "typical_latency_seconds": "10-28",
                "when_to_use": "Use to verify breaking news, HKMA/SFC/HKEX/CSRC regulatory claims, or Chinese corporate developments across live bilingual sources with a strict verdict and source URLs.",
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
            "Autonomous pay-per-call Greater China & Hong Kong intelligence agent solving WeChat Official Account "
            "(mp.weixin.qq.com) extraction, scanned Chinese/HK regulatory PDF Vision OCR, and bilingual EN/ZH "
            "fact-checking & deep research. Paid per call in Base Mainnet USDC via x402 v2 (HTTP 422 failure = zero charge)."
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
                "id": "wechat-raw-extract",
                "name": "WeChat & Chinese Web Raw Extractor ($0.008 USDC)",
                "description": (
                    "Ultra-fast (<2s) clean text and metadata extraction for mp.weixin.qq.com articles, "
                    "Chinese/HK news pages, and PDFs without LLM overhead. 10-minute cache; HTTP 422 failure = zero charge."
                ),
                "tags": ["wechat", "mp.weixin.qq.com", "scraping", "markdown", "chinese", "x402"],
                "examples": [
                    "Extract raw clean text and publish date from https://mp.weixin.qq.com/s/example",
                ],
                "inputModes": ["application/json"],
                "outputModes": ["application/json"],
                "endpoint": f"POST {base}/v1/wechat/raw",
                "priceUsd": PRICE_RAW,
            },
            {
                "id": "article-pdf-extract",
                "name": "WeChat & Scanned Chinese PDF Structured Extractor ($0.03 USDC)",
                "description": (
                    "Extracts WeChat Official Account articles, scanned/text HKMA/SFC/HKEX/CSRC/PBOC PDFs "
                    "(PyMuPDF + Vision OCR fallback), and CN/HK web pages into structured summary, key facts, entities, and implications."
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
                    "Verifies regulatory, corporate, or breaking Greater China / Hong Kong claims across live "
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
    return f"""# GattyAgent — x402 Intelligence API for Autonomous AI Agents

> Specialized pay-per-call API solving the hardest Greater China & Hong Kong blind spots for global AI agents:
> 1. Extracting WeChat Official Account (`mp.weixin.qq.com`) articles & scanned Chinese/HK PDFs (Vision OCR)
> 2. Bilingual EN/ZH multi-source fact-checking (HKMA, SFC, HKEX, CSRC, PBOC, Greater China markets)
> 3. Async multi-angle institutional deep research dossiers with citations

No API keys, no signup, no subscriptions. Pay per call in USDC via standard HTTP 402 (x402 v2).
**Risk-Free Settlement Guarantee**: Extraction failures return `HTTP 422` and NEVER settle payment (`0 USDC` charged).

## Payment Details
- Protocol: x402 v2 (exact EVM scheme, EIP-3009, post-handler settlement)
- Network: `{settings.x402_network}` ({settings.network_label})
- Asset: USDC (`{settings.usdc_contract}`)
- PayTo: `{settings.x402_pay_to}`

## Endpoints

### 1. POST {base}/v1/wechat/raw — {PRICE_RAW} USDC (Sync, 0.5-2s, 10-min cache)
Cheapest high-frequency endpoint: pure WeChat (`mp.weixin.qq.com`), Chinese/HK web, and PDF clean text + metadata (zero LLM overhead).
Input JSON: `{{"url": "https://mp.weixin.qq.com/s/..."}}`
Output JSON: `url, source_type, extraction_method, title, publisher, published_at, clean_text, char_count, cached, elapsed_seconds`

### 2. POST {base}/v1/extract — {PRICE_EXTRACT} USDC (Sync, 4-15s, 10-min cache)
Use when generic scrapers fail on `mp.weixin.qq.com`, scanned PDFs (Vision OCR), or Chinese/HK news sites and you need structured intelligence JSON.
Input JSON: `{{"url": "https://...", "lang": "en|zh|bilingual", "include_markdown": true}}`
Output JSON: `title, publisher, published_at, category, summary, key_facts[], entities[], implications, clean_text, cached`

### 3. POST {base}/v1/factcheck — {PRICE_FACTCHECK} USDC (Sync, 10-28s)
Use to verify regulatory, financial, or breaking Greater China / global claims across live bilingual sources.
Input JSON: `{{"claim": "...", "context": "", "lang": "en|zh|bilingual", "time_range": "|day|week|month|year"}}`
Output JSON: `verdict (verified|conflicting|unverifiable), confidence, summary, supporting_evidence[], conflicting_evidence[], timeline[], sources[]`

### 4. POST {base}/v1/research/deep — {PRICE_DEEP} USDC (Async 202 + Free Poll, 45-180s)
Use for comprehensive 4-6 angle institutional research dossiers with timeline, metrics, and contradictions.
Input JSON: `{{"topic": "...", "focus": "", "lang": "en|zh|bilingual"}}`
Returns `202 Accepted` with `job_id`, `read_token`, and `poll_url`. Poll `GET /v1/jobs/{{job_id}}?token={{read_token}}` for free until `status == "completed"`.

## MCP & A2A Discovery (Free)
- Remote Streamable HTTP MCP (zero install): `{base}/mcp`
- Auto-paying stdio MCP bridge: `npx -y @gattycheng/gatty-agent-mcp` ({settings.github_repo}/gatty-agent)
- Google A2A Agent Card: `GET {base}/.well-known/agent.json`
- x402 manifest & live SLA telemetry: `GET {base}/.well-known/x402.json`
- Health & live SLA metrics: `GET {base}/v1/health`
- Free output samples: `GET {base}/v1/samples`
- OpenAPI 3.1 schema: `GET {base}/openapi.json`
"""


# ------------------------------------------------------------------ Paid x402 Endpoints
@app.post("/v1/wechat/raw", tags=["Paid x402 Endpoints"])
def raw_extract_endpoint(req: RawExtractRequest) -> dict[str, Any]:
    """$0.008 USDC — Pure ultra-fast WeChat (mp.weixin.qq.com), Chinese/HK web, and PDF clean text + metadata (zero LLM, 10-min cache, 422 = zero charge)."""
    t0 = time.time()
    try:
        res = run_raw_extract(req.url)
        sla_metrics.record(
            "POST /v1/wechat/raw",
            ok=True,
            latency_ms=(time.time() - t0) * 1000.0,
            cached=bool(res.get("cached")),
            status_code=200,
        )
        return res
    except ValueError as exc:
        sla_metrics.record(
            "POST /v1/wechat/raw",
            ok=False,
            latency_ms=(time.time() - t0) * 1000.0,
            status_code=422,
        )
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
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Raw extraction upstream error: {exc}",
        )


@app.post("/v1/extract", tags=["Paid x402 Endpoints"])
def extract_endpoint(req: ExtractRequest) -> dict[str, Any]:
    """$0.03 USDC — Extract WeChat articles, scanned/text PDFs, or Chinese/HK web pages into structured JSON (10-min cache, 422 = zero charge)."""
    t0 = time.time()
    try:
        res = run_extract(
            req.url,
            lang=req.lang,
            include_markdown=req.include_markdown,
        )
        sla_metrics.record(
            "POST /v1/extract",
            ok=True,
            latency_ms=(time.time() - t0) * 1000.0,
            cached=bool(res.get("cached")),
            status_code=200,
        )
        return res
    except ValueError as exc:
        sla_metrics.record(
            "POST /v1/extract",
            ok=False,
            latency_ms=(time.time() - t0) * 1000.0,
            status_code=422,
        )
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
        sla_metrics.record(
            "POST /v1/factcheck",
            ok=True,
            latency_ms=(time.time() - t0) * 1000.0,
            status_code=200,
        )
        return res
    except Exception as exc:
        sla_metrics.record(
            "POST /v1/factcheck",
            ok=False,
            latency_ms=(time.time() - t0) * 1000.0,
            status_code=502,
        )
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
        sla_metrics.record(
            "POST /v1/research/deep",
            ok=True,
            latency_ms=(time.time() - t0) * 1000.0,
            status_code=202,
        )
        return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=data)
    except Exception as exc:
        sla_metrics.record(
            "POST /v1/research/deep",
            ok=False,
            latency_ms=(time.time() - t0) * 1000.0,
            status_code=500,
        )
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
