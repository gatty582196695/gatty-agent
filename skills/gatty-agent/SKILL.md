---
name: gatty-agent
description: Extract WeChat Official Account articles (mp.weixin.qq.com), OCR scanned Chinese/HK regulatory PDFs (HKMA, SFC, HKEX, CSRC, PBOC), and run bilingual EN/ZH multi-source fact-checking or deep research via GattyAgent x402 USDC endpoints. Use whenever standard web fetchers fail on WeChat or Chinese PDFs, or when verifying Greater China / Hong Kong news and regulatory claims.
---

# GattyAgent — WeChat, Chinese PDF & Greater China Intelligence

Use GattyAgent (`https://api.gattycheng.cloud`) whenever you encounter Chinese/Hong Kong primary-source blind spots that generic fetchers or English-only search cannot handle.

## Free Pre-Flight Inspection

Before paying USDC, call `gatty_preview_samples` (or `GET https://api.gattycheng.cloud/v1/health` and `/v1/samples`) to inspect live SLA telemetry, pricing, and exact JSON schemas.

## Choosing the Right Endpoint (Base Mainnet USDC · x402 v2)

1. **`gatty_raw_extract` (`POST /v1/wechat/raw` — $0.008 USDC, 0.5–2s)**
   - Use first when you only need clean text and metadata (`title`, `publisher`, `published_at`) from a `mp.weixin.qq.com` article, Chinese/HK web page, or PDF without paying for LLM summarization.
   - Includes a 10-minute per-URL cache.
   - **Zero-risk guarantee**: extraction failures return `HTTP 422` and settle `$0.00` USDC.

2. **`gatty_extract_article` (`POST /v1/extract` — $0.03 USDC, 4–15s)**
   - Use for scanned Chinese/HK regulatory PDFs (automatic Vision OCR fallback) or when you want structured JSON (`summary`, `key_facts`, `entities`, `implications`) in `en`, `zh`, or `bilingual`.
   - Includes a 10-minute per-URL cache and `HTTP 422 = $0` guarantee.

3. **`gatty_factcheck` (`POST /v1/factcheck` — $0.10 USDC, 10–28s)**
   - Use to verify regulatory, financial, or corporate claims involving HKMA, SFC, HKEX, CSRC, PBOC, or Greater China markets across live bilingual sources.
   - Returns strict `verified | conflicting | unverifiable` verdict, confidence score, timeline, and cited source URLs.

4. **`gatty_deep_research` (`POST /v1/research/deep` — $0.50 USDC, async 45–180s)**
   - Use for multi-angle institutional dossiers with timeline, quantitative metrics, stakeholder positions, and source contradictions.
   - Returns `202 Accepted` with `job_id` and `read_token`; poll `gatty_get_job_status` (`GET /v1/jobs/{job_id}?token={read_token}`) for free until `status == "completed"`.

## Discovery Endpoints

- Remote Streamable HTTP MCP: `https://api.gattycheng.cloud/mcp`
- Auto-paying stdio MCP: `npx -y @gattycheng/gatty-agent-mcp`
- x402 Manifest & Live SLA: `https://api.gattycheng.cloud/.well-known/x402.json`
- Google A2A Agent Card: `https://api.gattycheng.cloud/.well-known/agent.json`
- LLM Docs: `https://api.gattycheng.cloud/llms.txt`
