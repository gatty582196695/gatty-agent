from __future__ import annotations

import base64
import json
from typing import Any

import httpx
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from .config import settings
from .jobs import job_store
from .samples import SAMPLES
from .telemetry import sla_metrics

SUPPORTED_PROTOCOL_VERSIONS = (
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)
DEFAULT_PROTOCOL_VERSION = "2025-03-26"
MCP_SERVER_VERSION = "1.2.0"

router = APIRouter(tags=["Remote MCP (Streamable HTTP)"])


def _tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "gatty_preview_samples",
            "title": "Preview Health, Live SLA & Free Output Samples",
            "description": (
                "FREE tool (no USDC required). Returns live GattyAgent network config, "
                "real-time SLA telemetry (success rate, P50/P95 latency, cache stats), "
                "USDC pricing for all 6 paid endpoints ($0.005-$0.50), and exact JSON sample payloads."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": True,
                "openWorldHint": False,
            },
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
            "annotations": {
                "readOnlyHint": True,
                "openWorldHint": False,
            },
        },
        {
            "name": "gatty_hk_regulatory_feed",
            "title": "Live Hong Kong Regulatory Feed: HKMA, SFC & HKEX ($0.005 USDC)",
            "description": (
                f"PAID (${settings.price_hk_reg_usd} USDC via x402 on Base Mainnet; 10-min cache, HTTP 422 = $0). "
                "Ultra-low-cost real-time Hong Kong financial & Asian crypto policy feed aggregating official "
                "HKMA press releases & banking/stablecoin circulars, SFC enforcement & VATP notices, and HKEX news releases "
                "in English or Chinese. Ideal for daily cron monitoring by crypto, equity, and compliance AI agents."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "sources": {
                        "type": "string",
                        "default": "all",
                        "description": "Comma-separated subset of: all, hkma, hkma_circulars, sfc, hkex.",
                    },
                    "lang": {
                        "type": "string",
                        "enum": ["en", "zh"],
                        "default": "en",
                        "description": "Feed language ('en' or 'zh').",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 50,
                        "default": 20,
                        "description": "Maximum number of announcements to return (1-50).",
                    },
                    "keyword": {
                        "type": "string",
                        "default": "",
                        "description": "Optional case-insensitive filter (e.g. stablecoin, RMB, AML, ETF, crypto, gold).",
                    },
                },
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": True,
                "openWorldHint": True,
            },
        },
        {
            "name": "gatty_raw_extract",
            "title": "WeChat & Chinese Web Anti-Bot Raw Text Scraper ($0.008 USDC)",
            "description": (
                f"PAID (${settings.price_raw_usd} USDC via x402 on Base Mainnet; HTTP 422 failure = zero charge). "
                "Ultra-fast (<2s) anti-bot bypass scraper for WeChat Official Account articles (mp.weixin.qq.com), "
                "China news pages, HKEX/HKMA links, and PDFs. Returns clean text + title/publisher/date (zero LLM, 10-min cache)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "Public HTTP(S) URL: mp.weixin.qq.com article, PDF link, or Chinese/HK web page.",
                    }
                },
                "required": ["url"],
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": True,
                "openWorldHint": True,
            },
        },
        {
            "name": "gatty_search_cn",
            "title": "Greater China, Hong Kong & Asian Policy Live Search ($0.01 USDC)",
            "description": (
                f"PAID (${settings.price_search_cn_usd} USDC via x402 on Base Mainnet; 10-min cache, HTTP 422 = $0). "
                "Fast bilingual live search for China news, Hong Kong stocks (HKEX), HKMA/SFC/CSRC/PBOC regulatory updates, "
                "Asian crypto policy, DeepSeek/Alibaba/Tencent tech & earnings. Zero LLM latency (1-2s); chain URLs into gatty_raw_extract."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "English or Chinese search query (e.g. 'HKMA stablecoin licensing' or 'DeepSeek release').",
                    },
                    "scope": {
                        "type": "string",
                        "enum": ["all", "regulatory", "finance", "tech"],
                        "default": "all",
                        "description": "Optional domain boost ('all', 'regulatory', 'finance', 'tech').",
                    },
                    "time_range": {
                        "type": "string",
                        "enum": ["", "day", "week", "month", "year"],
                        "default": "",
                        "description": "Optional recency filter.",
                    },
                    "max_results": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 10,
                        "default": 8,
                    },
                },
                "required": ["query"],
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": True,
                "openWorldHint": True,
            },
        },
        {
            "name": "gatty_extract_article",
            "title": "Structured WeChat & Scanned Chinese PDF Vision OCR Extractor ($0.03 USDC)",
            "description": (
                f"PAID (${settings.price_extract_usd} USDC via x402 on Base Mainnet; HTTP 422 failure = zero charge). "
                "Extracts WeChat Official Account articles (mp.weixin.qq.com), scanned/image Chinese & HK regulatory PDFs "
                "(PyMuPDF + Vision OCR fallback), and China/HK web pages into structured summary, key facts, entities, and market implications."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "Public URL (mp.weixin.qq.com article, PDF link, or web page).",
                    },
                    "lang": {
                        "type": "string",
                        "enum": ["en", "zh", "bilingual"],
                        "default": "en",
                        "description": "Output language for summary, key facts, and implications.",
                    },
                    "include_markdown": {
                        "type": "boolean",
                        "default": True,
                        "description": "Whether to include cleaned full text (up to 12,000 chars).",
                    },
                },
                "required": ["url"],
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": True,
                "openWorldHint": True,
            },
        },
        {
            "name": "gatty_factcheck",
            "title": "Bilingual EN/ZH Multi-Source Regulatory & News Fact-Checker ($0.10 USDC)",
            "description": (
                f"PAID (${settings.price_factcheck_usd} USDC via x402 on Base Mainnet). "
                "Verifies claims, HKMA/SFC/HKEX/CSRC/PBOC regulatory disclosures, Asian crypto policy rumors, or Greater China corporate news "
                "across live English & Chinese sources. Returns strict verified/conflicting/unverifiable verdict, confidence, timeline, and cited URLs."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "claim": {"type": "string", "description": "Claim or headline to verify (min 6 chars)."},
                    "context": {"type": "string", "default": "", "description": "Optional disambiguation context."},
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
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": True,
                "openWorldHint": True,
            },
        },
        {
            "name": "gatty_deep_research",
            "title": "Async Multi-Angle Institutional Deep Research Dossier ($0.50 USDC)",
            "description": (
                f"PAID (${settings.price_deep_research_usd} USDC via x402 on Base Mainnet). "
                "Launches an autonomous 4-6 angle bilingual EN/ZH institutional research job (WeChat, PDFs, regulatory filings, HKEX/China news). "
                "Returns 202 with job_id and read_token; poll with free gatty_get_job_status until completed (45-180s)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "Research topic (min 6 chars)."},
                    "focus": {"type": "string", "default": "", "description": "Optional focus angles or sub-questions."},
                    "lang": {
                        "type": "string",
                        "enum": ["en", "zh", "bilingual"],
                        "default": "en",
                    },
                },
                "required": ["topic"],
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": True,
                "openWorldHint": True,
            },
        },
    ]


_PAID_TOOL_ROUTE_MAP: dict[str, tuple[str, str]] = {
    "gatty_hk_regulatory_feed": ("GET", "/v1/feeds/hk-reg"),
    "gatty_raw_extract": ("POST", "/v1/wechat/raw"),
    "gatty_search_cn": ("POST", "/v1/search/cn"),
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
            encoded = base64.b64encode(
                json.dumps(x402_pay, separators=(",", ":")).encode("utf-8")
            ).decode("ascii")
            return encoded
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
            "POST /v1/wechat/raw": f"${settings.price_raw_usd}",
            "POST /v1/search/cn": f"${settings.price_search_cn_usd}",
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
                "capabilities": {
                    "tools": {"listChanged": False},
                },
                "serverInfo": {
                    "name": "gatty-agent-mcp",
                    "version": MCP_SERVER_VERSION,
                },
                "instructions": (
                    "GattyAgent provides live Hong Kong regulatory feeds (HKMA/SFC/HKEX, $0.005), "
                    "WeChat Official Account (mp.weixin.qq.com) anti-bot scraping ($0.008), "
                    "Greater China/HK bilingual live search ($0.01), scanned Chinese/HK PDF Vision OCR ($0.03), "
                    "and bilingual EN/ZH fact-checking ($0.10) & deep research ($0.50). "
                    "Call gatty_preview_samples for free first. Paid tools settle per call in Base Mainnet USDC via x402 v2 "
                    "(HTTP 422 failures never settle / zero charge)."
                ),
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": _tool_definitions()},
        }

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
            combined = {
                "health": _build_health_snapshot(),
                "samples": SAMPLES,
            }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(combined, indent=2, ensure_ascii=False),
                        }
                    ],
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
                        "content": [
                            {"type": "text", "text": "Both job_id and read_token are required."}
                        ],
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
                    "content": [
                        {"type": "text", "text": json.dumps(job, indent=2, ensure_ascii=False)}
                    ],
                    "isError": False,
                },
            }

        if tool_name in _PAID_TOOL_ROUTE_MAP:
            tool_result = await _dispatch_paid_tool(request, tool_name, arguments, params)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": tool_result,
            }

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
        return Response(
            status_code=405,
            headers={"Allow": "POST, DELETE, OPTIONS"},
        )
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
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(
            status_code=400,
            content={
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Parse error: invalid JSON body"},
            },
        )

    proto_ver = request.headers.get("mcp-protocol-version")
    if proto_ver not in SUPPORTED_PROTOCOL_VERSIONS:
        proto_ver = DEFAULT_PROTOCOL_VERSION

    if isinstance(body, list):
        if not body:
            return JSONResponse(
                status_code=400,
                content={
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32600, "message": "Empty JSON-RPC batch"},
                },
            )
        responses = []
        for item in body:
            res = await _handle_jsonrpc_message(request, item)
            if res is not None:
                responses.append(res)
        if not responses:
            return Response(
                status_code=202,
                headers={"MCP-Protocol-Version": proto_ver},
            )
        return JSONResponse(
            content=responses,
            headers={"MCP-Protocol-Version": proto_ver},
        )

    res = await _handle_jsonrpc_message(request, body)
    if res is None:
        return Response(
            status_code=202,
            headers={"MCP-Protocol-Version": proto_ver},
        )
    if (
        isinstance(res.get("result"), dict)
        and isinstance(res["result"].get("protocolVersion"), str)
    ):
        proto_ver = res["result"]["protocolVersion"]
    return JSONResponse(
        content=res,
        headers={"MCP-Protocol-Version": proto_ver},
    )
