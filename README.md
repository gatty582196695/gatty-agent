# GattyAgent — Hong Kong Crypto Compliance, HKEX Filings, WeChat Scraper & Scanned PDF OCR x402 API

[![x402 v2](https://img.shields.io/badge/x402-v2%20Base%20Mainnet%20USDC-22c55e)](https://api.gattycheng.cloud/.well-known/x402.json)
[![vet402 Verified](https://vet402.com/api/badge/host/api.gattycheng.cloud.svg)](https://vet402.com/sellers/api.gattycheng.cloud)
[![MCP Official Registry](https://img.shields.io/badge/MCP-Official%20Registry%20v1.3.0-38bdf8)](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.gatty582196695%2Fgatty-agent/versions/latest)
[![Remote MCP](https://img.shields.io/badge/Remote%20MCP-Streamable%20HTTP%20(11%20Tools)-6366f1)](https://api.gattycheng.cloud/mcp)
[![A2A Agent Card](https://img.shields.io/badge/A2A-Agent%20Card-f59e0b)](https://api.gattycheng.cloud/.well-known/agent.json)
[![Glama MCP Server](https://glama.ai/mcp/servers/gatty582196695/gatty-agent/badges/score.svg)](https://glama.ai/mcp/servers/gatty582196695/gatty-agent)
[![Glama MCP Connector](https://glama.ai/mcp/connectors/io.github.gatty582196695/gatty-agent/badges/score.svg)](https://glama.ai/mcp/connectors/io.github.gatty582196695/gatty-agent)
[![Apify PDF Vision OCR](https://img.shields.io/badge/Apify%20Store%20(USD)-Chinese%20PDF%20Vision%20OCR-00d4aa)](https://apify.com/gattycheng/chinese-pdf-vision-ocr)
[![Apify WeChat OCR](https://img.shields.io/badge/Apify%20Store%20(USD)-WeChat%20%2B%20Image%20OCR-07c160)](https://apify.com/gattycheng/wechat-article-ocr-scraper)

**Live API Portal:** https://api.gattycheng.cloud  
**Remote MCP (Glama Grade A · Zero Install):** `https://api.gattycheng.cloud/mcp` (Streamable HTTP)  
**Stdio MCP (Auto-Paying x402 Bridge):** `npx -y @gattycheng/gatty-agent-mcp`  
**Machine Discovery:** `/.well-known/x402.json` · `/.well-known/agent.json` · `/.well-known/glama.json` · `/llms.txt` · `/openapi.json` · `/v1/samples` · `/v1/health`

> [!TIP]
> **No crypto wallet? Prefer Credit Card (USD), n8n / Make, or Apify MCP?**  
> Run our flagship OCR & WeChat engines directly on **Apify Store** (standard USD card billing, free trial included, failed URLs = `$0`):
> - **[Chinese & Scanned PDF / Image Vision OCR to Markdown & JSON](https://apify.com/gattycheng/chinese-pdf-vision-ocr)** — `$0.015/page` · Batch up to 50 PDFs/images, Markdown tables & custom JSON fields
> - **[WeChat Official Account Article & Image OCR Scraper (公众号)](https://apify.com/gattycheng/wechat-article-ocr-scraper)** — `$0.008/article` · Direct URLs or keyword auto-discovery + embedded chart/screenshot Vision OCR

---

## Why Autonomous Agents Call GattyAgent (High-Scarcity Primary Data)

Most global AI agents, crypto/equity bots, and compliance pipelines hit hard blind spots across Hong Kong and Greater China primary sources:

| Target Primary Source | Standard `curl` / `WebFetch` / Plain PDF Parser | **GattyAgent (x402 Pay-Per-Call · SHA-256 Provenance)** |
| --- | --- | --- |
| **Hong Kong SFC Crypto Compliance & Blacklist** | Scattered HTML tables across SFC VATP & 3,200+ Alert List entries | **Instant licensed / applicant / closing-down / Suspicious VATP blacklist verdict** (`GET /v1/hk/sfc-crypto` **$0.005**) |
| **HKEXnews (披露易) Listed Company Filings** | Complex internal `stockId` lookups & Chinese filing PDFs | **Direct ticker/name lookup across 17,000+ HK stocks → earnings, buybacks & direct PDF links** (`GET /v1/hkex/filings` **$0.005**) |
| **HKMA / SFC / HKEX Live Regulatory Feed** | Multiple agencies, languages & XML/HTML feeds | **Unified EN/ZH real-time JSON stream with keyword filtering** (`GET /v1/feeds/hk-reg` **$0.003**) |
| **WeChat Official Accounts (`mp.weixin.qq.com`)** | Blocked by JS anti-bot shell; embedded chart screenshots unreadable | **Clean full text + metadata + optional embedded image Vision OCR (`ocr_images: true`)** (`POST /v1/wechat/raw` **$0.008** · `vet402 ALLOW`) |
| **Scanned HKMA / SFC / HKEX / CSRC PDFs** | Image-only PDF returns `""` (empty text layer) | **Pure scanned/table PDF → clean Markdown OCR without LLM summary markup** (`POST /v1/ocr/pdf` **$0.015**) |

### Zero-Risk Settlement Guarantee: `HTTP 422` Failure = `$0.00` Charged

GattyAgent runs official `x402` v2 **post-handler settlement** (`PaymentMiddlewareASGI`). Any invalid query, dead/blocked URL, or failed extraction returns **`HTTP 422`** and **never settles the buyer's EIP-3009 USDC authorization**. Every data response includes **`fetched_at_utc` + `content_sha256`** provenance.

---

## All 9 Paid Endpoints (Base Mainnet USDC · `eip155:8453`)

No API keys, no signup, no subscriptions. Pay per call in USDC (`0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913`):

| Endpoint | Price (USDC) | Latency & Cache | Capability |
| --- | --- | --- | --- |
| `GET /v1/feeds/hk-reg` | **$0.003** | `0.1–1s` · 10m cache | Live HKMA press & banking/stablecoin circulars, SFC notices & HKEX releases (EN/ZH + keyword filter) |
| `GET /v1/hk/sfc-crypto` | **$0.005** | `0.1–1.5s` · cached | Official HK SFC licensed VATPs, applicants, closing-down operators & Suspicious VATP blacklist (`?query=OSL\|Hyperliquid`) |
| `GET /v1/hkex/filings` | **$0.005** | `0.3–1.5s` · 10m cache | Official HKEXnews filings across 17,000+ Hong Kong stocks (`?stock=0700` Tencent, `9988` Alibaba) + direct PDF URLs |
| `POST /v1/wechat/raw` | **$0.008** | `0.5–2s` · 10m cache | Anti-bot `mp.weixin.qq.com` & CN/HK raw scraper + optional `ocr_images: true` embedded WeChat image OCR (**`vet402 ALLOW`**) |
| `POST/GET /v1/search/cn` | **$0.01** | `1–2.5s` · 10m cache | True bilingual EN+ZH Greater China/HK live search with automatic Chinese financial/regulatory term expansion |
| `POST /v1/ocr/pdf` | **$0.015** | `1.5–8s` · 10m cache | Pure scanned Chinese/English/table PDF → clean Markdown OCR (no LLM summary markup; ideal to chain with HKEX PDFs) |
| `POST /v1/extract` | **$0.03** | `4–15s` · 10m cache | WeChat + scanned Chinese/HK PDF Vision OCR → structured summary, key facts, entities & implications JSON |
| `POST /v1/factcheck` | **$0.05** | `10–28s` · live | Multi-source bilingual EN/ZH fact-checking → strict `verified \| conflicting \| unverifiable` verdict + cited URLs |
| `POST /v1/research/deep` | **$0.15** | Async `202` + Free Poll | 4–6 angle institutional bilingual deep research dossier (`GET /v1/jobs/{id}` free polling) |

---

## Ready-to-Run Automation Templates (Free GitHub Actions + LangChain)

Want to put GattyAgent to work 24/7 in 3 minutes? Fork and run our drop-in automation bots (no servers, no subscriptions):

1. **[`examples/hkex-filings-watcher/`](examples/hkex-filings-watcher/)** — **HKEX Stock Filings & Earnings PDF Watcher** (`$0.005`/stock · `~$0.88/mo` for 4 stocks)  
   Watches your Hong Kong stock watchlist (`0700`, `9988`, `1810`, `3690`, etc.) via GitHub Actions cron, automatically OCRs matching earnings/buyback PDFs (`$0.015`) into Markdown, and pushes alerts to Telegram / Slack / Discord / Feishu / WeChat.
2. **[`examples/hk-crypto-compliance-monitor/`](examples/hk-crypto-compliance-monitor/)** — **HK SFC Crypto Blacklist & HKMA Regulatory Monitor + Python/LangChain Toolkit** (`$0.008`/patrol · `~$0.24/mo`)  
   Diffs all 5 official Hong Kong SFC VATP registries + HKMA/SFC stablecoin circulars on a cron schedule, and includes **`langchain_gatty_tools.py`** for 1-line LangChain / LangGraph / CrewAI / OpenAI Agents SDK integration.

### Try Online on Glama MCP Directory (Grade A Connector)

Inspect GattyAgent directly on **[Glama Server](https://glama.ai/mcp/servers/gatty582196695/gatty-agent)** and **[Glama Connector](https://glama.ai/mcp/connectors/io.github.gatty582196695/gatty-agent)** before installing:
- browse all 11 MCP tools and verified **Grade A** tool definition quality score
- test the live remote Streamable HTTP server online using [Glama MCP Inspector](https://glama.ai/mcp/inspector)

---

## Quickstart

### Option 1 — Remote Streamable HTTP MCP (Zero Install)
```bash
claude mcp add --transport http gatty-agent https://api.gattycheng.cloud/mcp
```

### Option 2 — Auto-Paying Local MCP Bridge (Claude Desktop / Cursor / OpenClaw)
```json
{
  "mcpServers": {
    "gatty-agent": {
      "command": "npx",
      "args": ["-y", "@gattycheng/gatty-agent-mcp"],
      "env": {
        "GATTY_API_URL": "https://api.gattycheng.cloud",
        "EVM_PRIVATE_KEY": "0xYOUR_DEDICATED_AGENT_WALLET_KEY"
      }
    }
  }
}
```

### Option 3 — Direct HTTP x402 Client
```bash
curl -i "https://api.gattycheng.cloud/v1/hk/sfc-crypto?query=Hyperliquid"
curl -i "https://api.gattycheng.cloud/v1/hkex/filings?stock=0700&limit=5"
```
