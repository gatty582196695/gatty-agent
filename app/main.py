from __future__ import annotations

import os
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
from .engine import run_extract, run_factcheck, submit_deep_research
from .jobs import job_store
from .samples import SAMPLES

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

app = FastAPI(
    title="GattyAgent — WeChat, Chinese PDF & Greater China Financial Intelligence x402 API",
    version="1.0.0",
    description=(
        "Pay-per-call x402 intelligence API built specifically for autonomous AI agents that hit blind spots "
        "on WeChat Official Accounts (mp.weixin.qq.com), scanned Chinese/HK regulatory PDFs (HKMA, SFC, HKEX, CSRC, PBOC), "
        "and bilingual English/Chinese multi-source fact-checking. No API keys or accounts required — pay per request in Base USDC."
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["PAYMENT-REQUIRED", "PAYMENT-RESPONSE", "X-PAYMENT-RESPONSE"],
)


# ------------------------------------------------------------------ Request Models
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

PRICE_EXTRACT = f"${settings.price_extract_usd}"
PRICE_FACTCHECK = f"${settings.price_factcheck_usd}"
PRICE_DEEP = f"${settings.price_deep_research_usd}"

X402_ROUTES: dict[str, RouteConfig] = {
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
            "(mp.weixin.qq.com), scanned/text Chinese & HK regulatory PDFs (vision OCR fallback), and mainland/HK web pages."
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
    return {
        "ok": True,
        "service": settings.service_name,
        "version": "1.0.0",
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
        "upstream_ready": {
            "llm_configured": bool(settings.llm_api_keys),
            "tavily_configured": bool(settings.tavily_api_keys),
            "jina_configured": bool(settings.jina_api_key),
        },
        "pricing_usdc": {
            "POST /v1/extract": PRICE_EXTRACT,
            "POST /v1/factcheck": PRICE_FACTCHECK,
            "POST /v1/research/deep": PRICE_DEEP,
        },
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
        "tagline": "WeChat, Scanned Chinese PDF & Greater China Financial Fact-Check API for AI Agents",
        "homepage": base,
        "openapi": f"{base}/openapi.json",
        "llms_txt": f"{base}/llms.txt",
        "samples": f"{base}/v1/samples",
        "repository": f"{settings.github_repo}/gatty-agent",
        "payment": {
            "network": settings.x402_network,
            "asset": "USDC",
            "asset_contract": settings.usdc_contract,
            "pay_to": settings.x402_pay_to,
            "scheme": "exact",
        },
        "capabilities": [
            "wechat-mp-extraction",
            "chinese-scanned-pdf-vision-ocr",
            "greater-china-hk-regulatory-factcheck",
            "bilingual-en-zh-deep-research",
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
        ],
        "endpoints": [
            {
                "method": "POST",
                "path": "/v1/extract",
                "url": f"{base}/v1/extract",
                "price": PRICE_EXTRACT,
                "mode": "sync",
                "typical_latency_seconds": "4-15",
                "when_to_use": "Use whenever standard fetch/scrapers fail on mp.weixin.qq.com articles, scanned Chinese/HK financial PDFs, or Chinese news sites and you need clean text + structured facts/entities.",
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


@app.get("/llms.txt", response_class=PlainTextResponse, tags=["Discovery (Free)"])
def llms_txt() -> str:
    base = settings.public_base_url
    return f"""# GattyAgent — x402 Intelligence API for Autonomous AI Agents

> Specialized pay-per-call API solving the 3 hardest blind spots for global AI agents:
> 1. Extracting WeChat Official Account (`mp.weixin.qq.com`) articles & scanned Chinese/HK PDFs (Vision OCR)
> 2. Bilingual EN/ZH multi-source fact-checking (HKMA, SFC, HKEX, CSRC, PBOC, Greater China markets)
> 3. Async multi-angle institutional deep research dossiers with citations

No API keys, no signup, no subscriptions. Pay per call in USDC via standard HTTP 402 (x402 v2).

## Payment Details
- Protocol: x402 v2 (exact EVM scheme, EIP-3009)
- Network: `{settings.x402_network}` ({settings.network_label})
- Asset: USDC (`{settings.usdc_contract}`)
- PayTo: `{settings.x402_pay_to}`

## Endpoints

### 1. POST {base}/v1/extract — {PRICE_EXTRACT} USDC (Sync, 4-15s)
Use when generic scrapers fail on `mp.weixin.qq.com`, scanned PDFs, or Chinese/HK news sites.
Input JSON: `{{"url": "https://...", "lang": "en|zh|bilingual", "include_markdown": true}}`
Output JSON: `title, publisher, published_at, category, summary, key_facts[], entities[], implications, clean_text`

### 2. POST {base}/v1/factcheck — {PRICE_FACTCHECK} USDC (Sync, 10-28s)
Use to verify regulatory, financial, or breaking Greater China / global claims across live bilingual sources.
Input JSON: `{{"claim": "...", "context": "", "lang": "en|zh|bilingual", "time_range": "|day|week|month|year"}}`
Output JSON: `verdict (verified|conflicting|unverifiable), confidence, summary, supporting_evidence[], conflicting_evidence[], timeline[], sources[]`

### 3. POST {base}/v1/research/deep — {PRICE_DEEP} USDC (Async 202 + Free Poll, 45-180s)
Use for comprehensive 4-6 angle institutional research dossiers with timeline, metrics, and contradictions.
Input JSON: `{{"topic": "...", "focus": "", "lang": "en|zh|bilingual"}}`
Returns `202 Accepted` with `job_id`, `read_token`, and `poll_url`. Poll `GET /v1/jobs/{{job_id}}?token={{read_token}}` for free until `status == "completed"`.

## Free Endpoints (Inspect Before Paying)
- Health & live config: `GET {base}/v1/health`
- Free output samples: `GET {base}/v1/samples`
- x402 manifest: `GET {base}/.well-known/x402.json`
- OpenAPI 3.1 schema: `GET {base}/openapi.json`
- Open-source MCP Server: `npx -y @gattycheng/gatty-agent-mcp` ({settings.github_repo}/gatty-agent)
"""


# ------------------------------------------------------------------ Paid x402 Endpoints
@app.post("/v1/extract", tags=["Paid x402 Endpoints"])
def extract_endpoint(req: ExtractRequest) -> dict[str, Any]:
    """$0.03 USDC — Extract WeChat articles, scanned/text PDFs, or Chinese/HK web pages into structured JSON."""
    try:
        return run_extract(
            req.url,
            lang=req.lang,
            include_markdown=req.include_markdown,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Extraction upstream error: {exc}",
        )


@app.post("/v1/factcheck", tags=["Paid x402 Endpoints"])
def factcheck_endpoint(req: FactCheckRequest) -> dict[str, Any]:
    """$0.10 USDC — Multi-source bilingual fact-checking with strict verdict and cited URLs."""
    try:
        return run_factcheck(
            req.claim,
            context=req.context,
            lang=req.lang,
            time_range=req.time_range,
        )
    except Exception as exc:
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
    try:
        data = submit_deep_research(req.topic, focus=req.focus, lang=req.lang)
        return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=data)
    except Exception as exc:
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
