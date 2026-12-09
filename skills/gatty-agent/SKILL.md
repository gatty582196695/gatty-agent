---
name: gatty-agent
description: Live Hong Kong regulatory feeds (HKMA, SFC, HKEX, Asian crypto policy), WeChat Official Account (mp.weixin.qq.com) anti-bot scraping, Greater China/HK bilingual news search, scanned Chinese/HK PDF Vision OCR, and bilingual EN/ZH fact-checking & deep research via GattyAgent x402 Base Mainnet USDC endpoints ($0.005-$0.50). Use whenever monitoring Hong Kong financial/crypto regulation, scraping WeChat or scanned Chinese PDFs, or verifying Greater China news.
---

# GattyAgent — Hong Kong Regulatory Feeds, WeChat Scraper & Greater China Intelligence

Use GattyAgent (`https://api.gattycheng.cloud`) whenever you need live Hong Kong/China regulatory intelligence or encounter WeChat and scanned Chinese PDF blind spots.

## Free Pre-Flight Inspection

Before paying USDC, call `gatty_preview_samples` (or `GET https://api.gattycheng.cloud/v1/health` and `/v1/samples`) to inspect live SLA telemetry, pricing, and exact JSON schemas.

## Choosing the Right Endpoint (Base Mainnet USDC · x402 v2 · HTTP 422 = $0 Charged)

1. **`gatty_hk_regulatory_feed` (`GET /v1/feeds/hk-reg` — $0.005 USDC, 0.1–1s, 10-min cache)**
   - Use for daily/hourly monitoring of official HKMA press releases & banking/stablecoin circulars, SFC enforcement/VATP notices, and HKEX news releases (`sources`, `lang=en|zh`, `limit`, `keyword`).

2. **`gatty_raw_extract` (`POST /v1/wechat/raw` — $0.008 USDC, 0.5–2s, 10-min cache)**
   - Use first when you only need clean text and metadata (`title`, `publisher`, `published_at`) from a `mp.weixin.qq.com` article, China/HK news page, or PDF without paying for LLM summarization.

3. **`gatty_search_cn` (`POST /v1/search/cn` — $0.01 USDC, 1–2.5s, 10-min cache)**
   - Use to discover primary URLs for China news, HKEX stocks, HKMA/SFC/CSRC/PBOC policy, Asian crypto rules, or Chinese tech/AI; then chain returned URLs into `gatty_raw_extract` ($0.008) or `gatty_extract_article` ($0.03).

4. **`gatty_extract_article` (`POST /v1/extract` — $0.03 USDC, 4–15s, 10-min cache)**
   - Use for scanned Chinese/HK regulatory PDFs (automatic Vision OCR fallback) or when you want structured JSON (`summary`, `key_facts`, `entities`, `implications`) in `en`, `zh`, or `bilingual`.

5. **`gatty_factcheck` (`POST /v1/factcheck` — $0.10 USDC, 10–28s)**
   - Use to verify regulatory, financial, Asian crypto, or corporate claims across live bilingual sources (`verified | conflicting | unverifiable`, confidence score, timeline, cited URLs).

6. **`gatty_deep_research` (`POST /v1/research/deep` — $0.50 USDC, async 45–180s)**
   - Use for multi-angle institutional dossiers; poll `gatty_get_job_status` (`GET /v1/jobs/{job_id}?token={read_token}`) for free until `status == "completed"`.

## Discovery Endpoints

- Remote Streamable HTTP MCP: `https://api.gattycheng.cloud/mcp`
- Auto-paying stdio MCP: `npx -y @gattycheng/gatty-agent-mcp`
- Glama Directory & Inspector: `https://glama.ai/mcp/servers/gatty582196695/gatty-agent`
- x402 Manifest & Live SLA: `https://api.gattycheng.cloud/.well-known/x402.json`
- Google A2A Agent Card: `https://api.gattycheng.cloud/.well-known/agent.json`
