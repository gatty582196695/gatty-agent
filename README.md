# GattyAgent — Hong Kong Regulatory Feeds, WeChat Anti-Bot Scraper, Chinese PDF OCR & China News x402 API

[![x402 v2](https://img.shields.io/badge/x402-v2%20Base%20Mainnet%20USDC-22c55e)](https://api.gattycheng.cloud/.well-known/x402.json)
[![MCP Official Registry](https://img.shields.io/badge/MCP-Official%20Registry%20v1.1+-38bdf8)](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.gatty582196695%2Fgatty-agent/versions/latest)
[![Remote MCP](https://img.shields.io/badge/Remote%20MCP-Streamable%20HTTP-6366f1)](https://api.gattycheng.cloud/mcp)
[![A2A Agent Card](https://img.shields.io/badge/A2A-Agent%20Card-f59e0b)](https://api.gattycheng.cloud/.well-known/agent.json)
[![Glama MCP Server](https://glama.ai/mcp/servers/gatty582196695/gatty-agent/badges/score.svg)](https://glama.ai/mcp/servers/gatty582196695/gatty-agent)
[![Glama MCP Connector](https://glama.ai/mcp/connectors/io.github.gatty582196695/gatty-agent/badges/score.svg)](https://glama.ai/mcp/connectors/io.github.gatty582196695/gatty-agent)

**Live API Portal:** https://api.gattycheng.cloud  
**Remote MCP (Zero Install):** `https://api.gattycheng.cloud/mcp` (Streamable HTTP)  
**Stdio MCP (Auto-Paying x402 Bridge):** `npx -y @gattycheng/gatty-agent-mcp`  
**Glama Listing & Inspector:** https://glama.ai/mcp/servers/gatty582196695/gatty-agent  
**Machine Discovery:** `/.well-known/x402.json` · `/.well-known/agent.json` · `/.well-known/glama.json` · `/llms.txt` · `/openapi.json` · `/v1/samples` · `/v1/health`

---

## Why Autonomous Agents Call GattyAgent (Before vs. After)

Most global AI agents, crypto/equity bots, and generic web fetchers hit hard blind spots across Hong Kong and Greater China primary sources:

| Target Source | Standard `curl` / `WebFetch` / Plain PDF Parser | **GattyAgent (x402 Pay-Per-Call)** |
| --- | --- | --- |
| **Hong Kong Regulatory & Asian Crypto Feeds (HKMA / SFC / HKEX)** | Scattered XML/HTML portals across multiple agencies & languages | **Unified real-time EN/ZH JSON feed with keyword filtering** (`GET /v1/feeds/hk-reg` **$0.005**, 10-min cache) |
| **WeChat Official Account (`mp.weixin.qq.com`)** | Blocked by JS anti-bot shell, empty body, or stripped metadata (`0` usable article characters) | **Clean full text + exact title, official account name & publish date** (`POST /v1/wechat/raw` **$0.008**, <2s) |
| **China News, HKEX Stocks & Asian Policy Search** | English-only queries miss primary HK/mainland regulatory & market sources | **Fast scoped bilingual live search ready to chain into extract** (`POST /v1/search/cn` **$0.01**, 1–2s) |
| **Scanned HKMA / SFC / HKEX / CSRC / PBOC PDFs** | Image-only PDF returns `""` (empty text layer) | **PyMuPDF + Vision OCR fallback → structured English/Chinese facts, entities & implications** (`POST /v1/extract` **$0.03**) |
| **Greater China Regulatory Rumors & Breaking News** | English-only search misattributes HKMA vs SFC roles or misses Chinese filings | **Live bilingual EN/ZH multi-source cross-verification → strict `verified \| conflicting \| unverifiable` verdict + cited URLs** (`POST /v1/factcheck` **$0.10**) |

### Zero-Risk Settlement Guarantee: `HTTP 422` Failure = `$0.00` Charged

GattyAgent runs official `x402` v2 **post-handler settlement** (`PaymentMiddlewareASGI`). If an extraction URL is dead, blocked, private/SSRF, or yields insufficient content, the API returns **`HTTP 422 Unprocessable Entity`** and **never settles the buyer's EIP-3009 USDC authorization** — you literally pay **$0.00 USDC** on failed calls.

---

## Endpoints & Pricing (Base Mainnet USDC · `eip155:8453`)

No API keys, no signup, no subscriptions. Pay per call in USDC (`0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913`) via standard HTTP 402:

| Endpoint | Price (USDC) | Mode & Latency | Cache & Guarantee | Capability |
| --- | --- | --- | --- | --- |
| `GET /v1/feeds/hk-reg` | **$0.005** | Sync (`0.1–1s`) | 10-min cache · **422 = $0** | Live official HKMA press releases & banking/stablecoin circulars, SFC enforcement/VATP notices, and HKEX news releases (EN/ZH + keyword filter) |
| `POST /v1/wechat/raw` | **$0.008** | Sync (`0.5–2s`) | 10-min cache · **422 = $0** | Anti-bot bypass raw text & metadata scraper for `mp.weixin.qq.com`, China/HK news pages, and PDFs (zero LLM overhead) |
| `POST /v1/search/cn` | **$0.01** | Sync (`1–2.5s`) | 10-min cache · **422 = $0** | Fast Greater China / Hong Kong / Asian regulatory, HKEX finance & AI/tech live search (zero LLM; chain URLs into `/v1/wechat/raw` or `/v1/extract`) |
| `POST /v1/extract` | **$0.03** | Sync (`4–15s`) | 10-min cache · **422 = $0** | WeChat scraper + scanned/text Chinese & HK PDF Vision OCR → structured summary, key facts, entities, implications + clean text |
| `POST /v1/factcheck` | **$0.10** | Sync (`10–28s`) | Live bilingual sources | Multi-source EN/ZH fact-checking → `verified \| conflicting \| unverifiable`, confidence score, timeline, cited URLs |
| `POST /v1/research/deep` | **$0.50** | Async `202` + Free Poll (`45–180s`) | Hard cost guardrails | 4–6 angle bilingual institutional deep research dossier (`GET /v1/jobs/{id}` free polling) |

### Try Online on Glama MCP Directory

You can inspect GattyAgent's MCP server listing directly on **[Glama](https://glama.ai/mcp/servers/gatty582196695/gatty-agent)** before installing:
- browse all 8 MCP tools (`gatty_preview_samples`, `gatty_get_job_status`, `gatty_hk_regulatory_feed`, `gatty_raw_extract`, `gatty_search_cn`, `gatty_extract_article`, `gatty_factcheck`, `gatty_deep_research`) and check quality score
- test the live remote Streamable HTTP server online using [Glama MCP Inspector](https://glama.ai/mcp/inspector)

---

## Quickstart: Connect in 10 Seconds

### Option 1 — Remote Streamable HTTP MCP (Zero Install)

```bash
# Claude Code
claude mcp add --transport http gatty-agent https://api.gattycheng.cloud/mcp
```

Or add to `mcp.json` (Cursor / VS Code / Windsurf):

```json
{
  "mcpServers": {
    "gatty-agent-http": {
      "type": "http",
      "url": "https://api.gattycheng.cloud/mcp"
    }
  }
}
```

### Option 2 — Auto-Paying Local MCP Bridge (Claude Desktop / Cursor / OpenClaw)

Automatically handles HTTP 402 challenges and settles Base Mainnet USDC using a dedicated low-balance agent wallet:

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

### Option 3 — Direct HTTP x402 Client (`@x402/fetch` or `x402` Python)

```bash
# Inspect live HTTP 402 challenge + PAYMENT-REQUIRED header (free)
curl -i "https://api.gattycheng.cloud/v1/feeds/hk-reg?lang=en&limit=10"

curl -i -X POST https://api.gattycheng.cloud/v1/wechat/raw \
  -H "Content-Type: application/json" \
  -d '{"url":"https://mp.weixin.qq.com/s/example"}'
```

---

## Live SLA Telemetry & Free Inspection

- `GET https://api.gattycheng.cloud/v1/health` — Live network config + rolling SLA telemetry (success rate, P50/P95, cache stats)
- `GET https://api.gattycheng.cloud/v1/samples` — Full sample request/response schemas for all 6 paid endpoints
- `GET https://api.gattycheng.cloud/.well-known/x402.json` — Machine-readable x402 v2 manifest + live SLA
- `GET https://api.gattycheng.cloud/.well-known/agent.json` — Google A2A (Agent2Agent) Agent Card
- `GET https://api.gattycheng.cloud/llms.txt` — LLM-ready concise documentation

## Self-Hosting / Deployment (Docker)

```bash
cp .env.example .env
# Configure X402_PAY_TO, X402_NETWORK=eip155:8453, CDP_API_KEY_ID, CDP_API_KEY_SECRET, LLM/Tavily keys
docker compose up -d --build
```

## Distribution & Protocol Compliance

- [x] Official x402 v2 middleware + Coinbase CDP Facilitator (Base Mainnet `eip155:8453`, Bazaar discovery enabled)
- [x] Official MCP Registry (`io.github.gatty582196695/gatty-agent`) & npm (`@gattycheng/gatty-agent-mcp`)
- [x] Remote Streamable HTTP MCP (`https://api.gattycheng.cloud/mcp`) & [Glama Directory](https://glama.ai/mcp/servers/gatty582196695/gatty-agent) (`glama.json`)
- [x] Google A2A Agent Card (`/.well-known/agent.json` & `/.well-known/agent-card.json`)
- [x] Open Plugins / Agent Plugins 1.0 layout (`plugin.json`, `.mcp.json`, `skills/gatty-agent/SKILL.md`)
- [x] Full crawler & protocol discovery (`/.well-known/x402.json`, `/.well-known/x402-payto.json`, `/.well-known/glama.json`, `/robots.txt`, `/llms.txt`, `/openapi.json`)
