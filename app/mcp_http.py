from __future__ import annotations

import base64
import json
from typing import Any

import httpx
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from .alerts import extract_request_meta
from .config import settings
from .jobs import job_store
from .samples import SAMPLES
from .security import abuse_guard
from .telemetry import sla_metrics

SUPPORTED_PROTOCOL_VERSIONS = (
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)
DEFAULT_PROTOCOL_VERSION = "2025-03-26"
MCP_SERVER_VERSION = "1.3.0"

router = APIRouter(tags=["Remote MCP (Streamable HTTP)"])


def _tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "gatty_preview_samples",
            "title": "Preview Health, Live SLA & Free Output Samples",
            "description": (
                "FREE tool (no USDC required). Returns live GattyAgent network config, "
                "real-time SLA telemetry, USDC pricing for all 9 paid endpoints ($0.003-$0.15), and exact JSON sample payloads."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": False},
        },
        {
            "name": "gatty_get_job_status",
            "title": "Poll Async Deep Research Job (Free)",
            "description": (
                "FREE tool. Poll an async POST /v1/research/deep job until status == 'completed' "
                "using the job_id and read_token returned upon submission."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string", "description": "Job ID returned by gatty_deep_research"},
                    "read_token": {"type": "string", "description": "Read token returned by gatty_deep_research"},
                },
                "required": ["job_id", "read_token"],
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": False},
        },
        {
            "name": "gatty_hk_regulatory_feed",
            "title": f"Live Hong Kong Regulatory Feed: HKMA, SFC & HKEX (${settings.price_hk_reg_usd} USDC)",
            "description": (
                f"PAID (${settings.price_hk_reg_usd} USDC via x402 on Base Mainnet; 10-min cache, HTTP 422 = $0). "
                "Live official Hong Kong financial & Asian crypto policy feed: HKMA press releases & banking/stablecoin circulars, "
                "SFC enforcement/VATP notices, and HKEX news releases in EN or ZH with SHA-256 provenance."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "sources": {"type": "string", "default": "all", "description": "all or comma-separated: hkma, hkma_circulars, sfc, hkex."},
                    "lang": {"type": "string", "enum": ["en", "zh"], "default": "en"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
                    "keyword": {"type": "string", "default": "", "description": "Optional filter (e.g. stablecoin, RMB, AML, crypto, ETF)."},
                },
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": True},
        },
        {
            "name": "gatty_sfc_crypto_compliance",
            "title": f"Hong Kong SFC Licensed & Suspicious Crypto Exchanges Check (${settings.price_sfc_crypto_usd} USDC)",
            "description": (
                f"PAID (${settings.price_sfc_crypto_usd} USDC via x402 on Base Mainnet; cached, HTTP 422 = $0). "
                "Query official Hong Kong SFC Virtual Asset Trading Platform (VATP) compliance registries: "
                "licensed crypto exchanges, active applicants, closing-down platforms, removed applicants, and the official "
                "Suspicious Virtual Asset Trading Platforms alert blacklist. Instant compliance verdict + SHA-256 provenance."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "default": "",
                        "description": "Optional exchange/company/domain lookup (e.g. 'OSL', 'HashKey', 'Hyperliquid', 'BTCC'). Leave empty to list registries.",
                    },
                    "category": {
                        "type": "string",
                        "enum": ["all", "licensed", "applicants", "closing_down", "removed", "suspicious"],
                        "default": "all",
                    },
                },
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": True},
        },
        {
            "name": "gatty_raw_extract",
            "title": f"WeChat & Chinese Web Anti-Bot Raw Scraper + Optional Image OCR (${settings.price_raw_usd} USDC)",
            "description": (
                f"PAID (${settings.price_raw_usd} USDC via x402 on Base Mainnet; HTTP 422 = $0). "
                "Ultra-fast (<2s) anti-bot bypass scraper for WeChat Official Account articles (mp.weixin.qq.com), "
                "China/HK news pages, and PDFs. Set ocr_images=true to also Vision-OCR embedded WeChat screenshots/tables."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Public URL: mp.weixin.qq.com article, PDF link, or China/HK web page."},
                    "ocr_images": {
                        "type": "boolean",
                        "default": False,
                        "description": "When true on WeChat articles, also Vision-OCR up to 3 embedded content images/charts/tables.",
                    },
                },
                "required": ["url"],
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": True},
        },
        {
            "name": "gatty_hkex_filings",
            "title": f"HKEXnews Listed Company Filings & Direct PDFs (${settings.price_hkex_filings_usd} USDC)",
            "description": (
                f"PAID (${settings.price_hkex_filings_usd} USDC via x402 on Base Mainnet; 10-min cache, HTTP 422 = $0). "
                "Official HKEXnews (披露易) Hong Kong listed company filings search across 17,000+ active SEHK securities "
                "(e.g. '0700' Tencent, '9988' Alibaba, '1810' Xiaomi, '3690' Meituan). Returns earnings, buybacks, and direct PDF URLs ready for gatty_ocr_pdf."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "stock": {"type": "string", "description": "HKEX stock code (e.g. '0700', '9988', '00700.HK') or English company name (e.g. 'TENCENT')."},
                    "days": {"type": "integer", "minimum": 1, "maximum": 365, "default": 90, "description": "Lookback window in days (1-365)."},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 15, "description": "Max filings (1-50)."},
                    "keyword": {"type": "string", "default": "", "description": "Optional title filter (e.g. results, annual, interim, buy-back)."},
                    "lang": {"type": "string", "enum": ["en", "zh"], "default": "en"},
                },
                "required": ["stock"],
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": True},
        },
        {
            "name": "gatty_search_cn",
            "title": "True Bilingual EN+ZH Greater China & HK Live Search ($0.01 USDC)",
            "description": (
                f"PAID (${settings.price_search_cn_usd} USDC via x402 on Base Mainnet; 10-min cache, HTTP 422 = $0). "
                "Bilingual live search with automatic EN->ZH financial/regulatory term expansion for China news, HKEX stocks, "
                "HKMA/SFC/CSRC/PBOC policy, Asian crypto rules, and Chinese tech (DeepSeek, Alibaba, Tencent)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "English or Chinese search query."},
                    "scope": {"type": "string", "enum": ["all", "regulatory", "finance", "tech"], "default": "all"},
                    "time_range": {"type": "string", "enum": ["", "day", "week", "month", "year"], "default": ""},
                    "max_results": {"type": "integer", "minimum": 1, "maximum": 10, "default": 8},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": True},
        },
        {
            "name": "gatty_ocr_pdf",
            "title": "Pure Scanned Chinese/English PDF Vision OCR to Markdown ($0.015 USDC)",
            "description": (
                f"PAID (${settings.price_ocr_pdf_usd} USDC via x402 on Base Mainnet; 10-min cache, HTTP 422 = $0). "
                "Dedicated pure PDF -> clean Markdown/table OCR (PyMuPDF + Vision OCR fallback or force_vision=true) without extra LLM summary markup. "
                "Ideal for scanned HKEX filings, HKMA/SFC/CSRC circulars, financial reports, and Chinese contracts."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Direct public PDF URL (e.g. HKEXnews filing PDF or regulatory circular)."},
                    "max_pages": {"type": "integer", "minimum": 1, "maximum": 15, "default": 8, "description": "Max pages to extract (vision OCR capped at 6 pages)."},
                    "force_vision": {"type": "boolean", "default": False, "description": "Force Vision OCR even if text layer exists (useful for complex tables/stamps)."},
                },
                "required": ["url"],
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": True},
        },
        {
            "name": "gatty_extract_article",
            "title": "Structured WeChat & Scanned Chinese PDF Intelligence JSON ($0.03 USDC)",
            "description": (
                f"PAID (${settings.price_extract_usd} USDC via x402 on Base Mainnet; HTTP 422 = $0). "
                "Extracts WeChat articles (mp.weixin.qq.com), scanned/text Chinese & HK regulatory PDFs (Vision OCR), "
                "and web pages into structured summary, key facts, entities, and market implications."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Public URL (mp.weixin.qq.com article, PDF link, or web page)."},
                    "lang": {"type": "string", "enum": ["en", "zh", "bilingual"], "default": "en"},
                    "include_markdown": {"type": "boolean", "default": True},
                },
                "required": ["url"],
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": True},
        },
        {
            "name": "gatty_factcheck",
            "title": f"Bilingual EN/ZH Multi-Source Fact-Checker (${settings.price_factcheck_usd} USDC)",
            "description": (
                f"PAID (${settings.price_factcheck_usd} USDC via x402 on Base Mainnet). "
                "Verifies claims, HKMA/SFC/HKEX/CSRC/PBOC disclosures, Asian crypto rumors, or Greater China corporate news "
                "across live English & Chinese sources with strict verdict, confidence, timeline, and cited URLs."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "claim": {"type": "string", "description": "Claim or headline to verify (min 6 chars)."},
                    "context": {"type": "string", "default": ""},
                    "lang": {"type": "string", "enum": ["en", "zh", "bilingual"], "default": "en"},
                    "time_range": {"type": "string", "enum": ["", "day", "week", "month", "year"], "default": ""},
                },
                "required": ["claim"],
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": True},
        },
        {
            "name": "gatty_deep_research",
            "title": f"Async Multi-Angle Institutional Deep Research Dossier (${settings.price_deep_research_usd} USDC)",
            "description": (
                f"PAID (${settings.price_deep_research_usd} USDC via x402 on Base Mainnet). "
                "Launches an autonomous 4-6 angle bilingual EN/ZH institutional research job; returns 202 with job_id and read_token for free polling."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "Research topic (min 6 chars)."},
                    "focus": {"type": "string", "default": ""},
                    "lang": {"type": "string", "enum": ["en", "zh", "bilingual"], "default": "en"},
                },
                "required": ["topic"],
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": True},
        },
    ]


_PAID_TOOL_ROUTE_MAP: dict[str, tuple[str, str]] = {
    "gatty_hk_regulatory_feed": ("GET", "/v1/feeds/hk-reg"),
    "gatty_sfc_crypto_compliance": ("GET", "/v1/hk/sfc-crypto"),
    "gatty_raw_extract": ("POST", "/v1/wechat/raw"),
    "gatty_hkex_filings": ("GET", "/v1/hkex/filings"),
    "gatty_search_cn": ("POST", "/v1/search/cn"),
    "gatty_ocr_pdf": ("POST", "/v1/ocr/pdf"),
    "gatty_extract_article": ("POST", "/v1/extract"),
    "gatty_factcheck": ("POST", "/v1/factcheck"),
    "gatty_deep_research": ("POST", "/v1/research/deep"),
}


def _decode_b64_json(raw: str | None) -> Any:
    if not raw:
        return None
    try:
        padded = raw + "=" * (-len(raw) % 4)
        return json.loads(base64.b64decode(padded).decode("utf-8"))
    except Exception:
        return raw


def _extract_payment_header(request: Request, params: dict[str, Any]) -> str | None:
    hdr = request.headers.get("payment-signature") or request.headers.get("x-payment")
    if hdr:
        return hdr
    meta = params.get("_meta")
    if isinstance(meta, dict):
        x402_pay = meta.get("x402/payment") or meta.get("payment_signature")
        if isinstance(x402_pay, str) and x402_pay.strip():
            return x402_pay.strip()
        if isinstance(x402_pay, dict):
            return base64.b64encode(
                json.dumps(x402_pay, separators=(",", ":")).encode("utf-8")
            ).decode("ascii")
    return None


def _build_health_snapshot() -> dict[str, Any]:
    return {
        "ok": True,
        "service": settings.service_name,
        "version": MCP_SERVER_VERSION,
        "network": settings.x402_network,
        "network_label": settings.network_label,
        "asset": "USDC",
        "usdc_contract": settings.usdc_contract,
        "pay_to": settings.x402_pay_to,
        "zero_charge_on_422": True,
        "pricing_usdc": {
            "GET /v1/feeds/hk-reg": f"${settings.price_hk_reg_usd}",
            "GET /v1/hk/sfc-crypto": f"${settings.price_sfc_crypto_usd}",
            "POST /v1/wechat/raw": f"${settings.price_raw_usd}",
            "GET /v1/hkex/filings": f"${settings.price_hkex_filings_usd}",
            "POST /v1/search/cn": f"${settings.price_search_cn_usd}",
            "POST /v1/ocr/pdf": f"${settings.price_ocr_pdf_usd}",
            "POST /v1/extract": f"${settings.price_extract_usd}",
            "POST /v1/factcheck": f"${settings.price_factcheck_usd}",
            "POST /v1/research/deep": f"${settings.price_deep_research_usd}",
        },
        "sla": sla_metrics.snapshot(),
    }


async def _dispatch_paid_tool(
    request: Request,
    tool_name: str,
    arguments: dict[str, Any],
    params: dict[str, Any],
) -> dict[str, Any]:
    method, route_path = _PAID_TOOL_ROUTE_MAP[tool_name]
    headers: dict[str, str] = {}
    for fwd_key in ("cf-connecting-ip", "cf-ipcountry", "x-forwarded-for", "user-agent"):
        val = request.headers.get(fwd_key)
        if val:
            headers[fwd_key] = val
    pay_header = _extract_payment_header(request, params)
    if pay_header:
        headers["PAYMENT-SIGNATURE"] = pay_header

    transport = httpx.ASGITransport(app=request.app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url=settings.public_base_url,
        timeout=180.0,
    ) as client:
        if method == "GET":
            clean_params = {k: v for k, v in arguments.items() if v is not None}
            resp = await client.get(route_path, params=clean_params, headers=headers)
        else:
            headers["Content-Type"] = "application/json"
            resp = await client.post(route_path, json=arguments, headers=headers)

    if resp.status_code == 402:
        decoded_req = _decode_b64_json(resp.headers.get("payment-required"))
        info = {
            "error": "x402_payment_required",
            "tool": tool_name,
            "endpoint": f"{method} {settings.public_base_url}{route_path}",
            "network": settings.x402_network,
            "asset": "USDC",
            "usdc_contract": settings.usdc_contract,
            "pay_to": settings.x402_pay_to,
            "zero_charge_on_422": True,
            "how_to_pay": [
                "Option A (x402 MCP client): Sign EIP-3009 payment and retry tools/call with _meta['x402/payment'] or HTTP header PAYMENT-SIGNATURE.",
                "Option B (Auto-paying stdio MCP bridge): npx -y @gattycheng/gatty-agent-mcp with EVM_PRIVATE_KEY set.",
                f"Option C (Direct HTTP x402 client): {method} {settings.public_base_url}{route_path} via @x402/fetch or x402 Python SDK.",
            ],
            "payment_required": decoded_req,
        }
        return {
            "content": [{"type": "text", "text": json.dumps(info, indent=2, ensure_ascii=False)}],
            "isError": True,
            "_meta": {"x402/payment-required": decoded_req},
        }

    try:
        payload = resp.json()
    except Exception:
        payload = {"raw": resp.text}

    if resp.status_code >= 400:
        err_obj = {
            "status_code": resp.status_code,
            "charged_usdc": "0 (HTTP >= 400 never settles under x402 post-handler settlement)",
            "detail": payload,
        }
        return {
            "content": [{"type": "text", "text": json.dumps(err_obj, indent=2, ensure_ascii=False)}],
            "isError": True,
        }

    out: dict[str, Any] = {
        "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
        "isError": False,
    }
    pay_resp = resp.headers.get("payment-response") or resp.headers.get("x-payment-response")
    if pay_resp:
        out["_meta"] = {"x402/payment-response": _decode_b64_json(pay_resp)}
    return out


async def _handle_jsonrpc_message(
    request: Request, msg: Any
) -> dict[str, Any] | None:
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
        req_id = msg.get("id") if isinstance(msg, dict) else None
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32600, "message": "Invalid JSON-RPC 2.0 request"},
        }

    req_id = msg.get("id")
    method = str(msg.get("method") or "")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

    if req_id is None:
        return None

    if method == "initialize":
        requested_ver = str(params.get("protocolVersion") or "")
        negotiated = (
            requested_ver
            if requested_ver in SUPPORTED_PROTOCOL_VERSIONS
            else DEFAULT_PROTOCOL_VERSION
        )
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": negotiated,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "gatty-agent-mcp", "version": MCP_SERVER_VERSION},
                "instructions": (
                    f"GattyAgent is the Greater China & Hong Kong financial/crypto compliance and Chinese OCR x402 API (${settings.price_hk_reg_usd}-${settings.price_deep_research_usd} Base Mainnet USDC): "
                    f"live HKMA/SFC/HKEX feeds (${settings.price_hk_reg_usd}), SFC licensed & suspicious crypto exchanges check (${settings.price_sfc_crypto_usd}), "
                    f"WeChat anti-bot scraping + image OCR (${settings.price_raw_usd}), HKEXnews listed company filings (${settings.price_hkex_filings_usd}), "
                    f"true bilingual EN+ZH China search (${settings.price_search_cn_usd}), pure scanned PDF Vision OCR to Markdown (${settings.price_ocr_pdf_usd}), "
                    f"and structured extraction/fact-check/deep research. Call gatty_preview_samples for free first; HTTP 422 = $0 charged."
                ),
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": _tool_definitions()}}

    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": []}}

    if method == "prompts/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"prompts": []}}

    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments")
        if not isinstance(arguments, dict):
            arguments = {}

        if tool_name == "gatty_preview_samples":
            combined = {"health": _build_health_snapshot(), "samples": SAMPLES}
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(combined, indent=2, ensure_ascii=False)}],
                    "isError": False,
                },
            }

        if tool_name == "gatty_get_job_status":
            job_id = str(arguments.get("job_id") or "").strip()
            read_token = str(arguments.get("read_token") or "").strip()
            if not job_id or not read_token:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": "Both job_id and read_token are required."}],
                        "isError": True,
                    },
                }
            job = job_store.get_job(job_id, read_token)
            if job is None:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": "Job not found or expired (48h retention)."}],
                        "isError": True,
                    },
                }
            if job.get("_unauthorized"):
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": "Invalid read_token for this job."}],
                        "isError": True,
                    },
                }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(job, indent=2, ensure_ascii=False)}],
                    "isError": False,
                },
            }

        if tool_name in _PAID_TOOL_ROUTE_MAP:
            tool_result = await _dispatch_paid_tool(request, tool_name, arguments, params)
            return {"jsonrpc": "2.0", "id": req_id, "result": tool_result}

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32602, "message": f"Unknown tool: {tool_name}"},
        }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


@router.get("/mcp")
async def mcp_get(request: Request):
    accept = (request.headers.get("accept") or "").lower()
    if "text/event-stream" in accept:
        return Response(status_code=405, headers={"Allow": "POST, DELETE, OPTIONS"})
    return JSONResponse(
        content={
            "name": "gatty-agent-mcp",
            "version": MCP_SERVER_VERSION,
            "transport": "streamable-http",
            "endpoint": f"{settings.public_base_url}/mcp",
            "protocolVersions": list(SUPPORTED_PROTOCOL_VERSIONS),
            "tools": [t["name"] for t in _tool_definitions()],
            "stdio_bridge": "npx -y @gattycheng/gatty-agent-mcp",
            "glama_listing": "https://glama.ai/mcp/servers/gatty582196695/gatty-agent",
            "glama_connector": "https://glama.ai/mcp/connectors/io.github.gatty582196695/gatty-agent",
            "x402_manifest": f"{settings.public_base_url}/.well-known/x402.json",
            "agent_card": f"{settings.public_base_url}/.well-known/agent.json",
        },
        headers={"MCP-Protocol-Version": DEFAULT_PROTOCOL_VERSION},
    )


@router.delete("/mcp")
async def mcp_delete():
    return Response(status_code=200)


@router.post("/mcp")
async def mcp_post(request: Request):
    client_ip = extract_request_meta(request).get("client_ip", "unknown")
    if not abuse_guard.allow_mcp_request(client_ip):
        return JSONResponse(
            status_code=429,
            content={
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32000, "message": "Rate limit exceeded on /mcp; retry shortly."},
            },
            headers={"Retry-After": "10"},
        )

    try:
        body = await request.json()
    except Exception:
        return JSONResponse(
            status_code=400,
            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error: invalid JSON body"}},
        )

    proto_ver = request.headers.get("mcp-protocol-version")
    if proto_ver not in SUPPORTED_PROTOCOL_VERSIONS:
        proto_ver = DEFAULT_PROTOCOL_VERSION

    if isinstance(body, list):
        if not body:
            return JSONResponse(
                status_code=400,
                content={"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Empty JSON-RPC batch"}},
            )
        if len(body) > settings.mcp_max_batch_size:
            return JSONResponse(
                status_code=400,
                content={
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {
                        "code": -32600,
                        "message": f"JSON-RPC batch size exceeds maximum of {settings.mcp_max_batch_size} requests",
                    },
                },
            )
        responses = []
        for item in body:
            res = await _handle_jsonrpc_message(request, item)
            if res is not None:
                responses.append(res)
        if not responses:
            return Response(status_code=202, headers={"MCP-Protocol-Version": proto_ver})
        return JSONResponse(content=responses, headers={"MCP-Protocol-Version": proto_ver})

    res = await _handle_jsonrpc_message(request, body)
    if res is None:
        return Response(status_code=202, headers={"MCP-Protocol-Version": proto_ver})
    if isinstance(res.get("result"), dict) and isinstance(res["result"].get("protocolVersion"), str):
        proto_ver = res["result"]["protocolVersion"]
    return JSONResponse(content=res, headers={"MCP-Protocol-Version": proto_ver})
