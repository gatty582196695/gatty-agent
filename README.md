# GattyAgent — WeChat, Scanned Chinese PDF & Greater China Intelligence x402 API

[![x402 v2](https://img.shields.io/badge/x402-v2%20Base%20Mainnet%20USDC-22c55e)](https://api.gattycheng.cloud/.well-known/x402.json)
[![MCP Official Registry](https://img.shields.io/badge/MCP-Official%20Registry%20Active-38bdf8)](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.gatty582196695%2Fgatty-agent/versions/latest)
[![Remote MCP](https://img.shields.io/badge/Remote%20MCP-Streamable%20HTTP-6366f1)](https://api.gattycheng.cloud/mcp)
[![A2A Agent Card](https://img.shields.io/badge/A2A-Agent%20Card-f59e0b)](https://api.gattycheng.cloud/.well-known/agent.json)

**Live API Portal:** https://api.gattycheng.cloud  
**Remote MCP (Zero Install):** `https://api.gattycheng.cloud/mcp` (Streamable HTTP)  
**Stdio MCP (Auto-Paying x402 Bridge):** `npx -y @gattycheng/gatty-agent-mcp`  
**Machine Discovery:** `/.well-known/x402.json` · `/.well-known/agent.json` · `/llms.txt` · `/openapi.json` · `/v1/samples` · `/v1/health`

---

## Why Autonomous Agents Call GattyAgent (Before vs. After)

Most global AI agents and generic web fetchers hit hard blind spots across Greater China and Hong Kong primary sources:

| Target Source | Standard `curl` / `WebFetch` / Plain PDF Parser | **GattyAgent (x402 Pay-Per-Call)** |
| --- | --- | --- |
| **WeChat Official Account (`mp.weixin.qq.com`)** | Blocked by JS anti-bot shell, empty body, or stripped metadata (`0` usable article characters) | **Clean full text + exact title, official account name & publish date** (`POST /v1/wechat/raw` **$0.008**, <2s) |
| **Scanned HKMA / SFC / HKEX / CSRC / PBOC PDFs** | Image-only PDF returns `""` (empty text layer) | **PyMuPDF + Vision OCR fallback → structured English/Chinese facts, entities & implications** (`POST /v1/extract` **$0.03**) |
| **Greater China Regulatory Rumors & Breaking News** | English-only search misses primary Chinese circulars and misattributes regulator roles | **Live bilingual EN/ZH multi-source cross-verification → strict `verified \| conflicting \| unverifiable` verdict + cited URLs** (`POST /v1/factcheck` **$0.10**) |
| **Cross-Border Institutional Research** | Single-pass search misses contradictions between HK/mainland primary filings | **4–6 parallel bilingual angles → executive dossier, timeline, metrics & source contradictions** (`POST /v1/research/deep` **$0.50**) |

### Zero-Risk Settlement Guarantee: `HTTP 422` Failure = `$0.00` Charged

GattyAgent runs official `x402` v2 **post-handler settlement** (`PaymentMiddlewareASGI`). If an extraction URL is dead, blocked, private/SSRF, or yields insufficient content, the API returns **`HTTP 422 Unprocessable Entity`** and **never settles the buyer's EIP-3009 USDC authorization** — you literally pay **$0.00 USDC** on failed extractions.

---

## Endpoints & Pricing (Base Mainnet USDC · `eip155:8453`)

No API keys, no signup, no subscriptions. Pay per call in USDC (`0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913`) via standard HTTP 402:

| Endpoint | Price (USDC) | Mode & Latency | Cache & Guarantee | Capability |
| --- | --- | --- | --- | --- |
| `POST /v1/wechat/raw` | **$0.008** | Sync (`0.5–2s`) | 10-min URL cache · **422 = $0** | Ultra-fast pure text & metadata extractor for `mp.weixin.qq.com`, CN/HK web pages, and PDFs (zero LLM overhead) |
| `POST /v1/extract` | **$0.03** | Sync (`4–15s`) | 10-min URL cache · **422 = $0** | WeChat, scanned/text PDFs (PyMuPDF + Vision OCR), and CN/HK web → structured summary, key facts, entities, implications + clean text |
| `POST /v1/factcheck` | **$0.10** | Sync (`10–28s`) | Live bilingual sources | Multi-source EN/ZH fact-checking → `verified \| conflicting \| unverifiable`, confidence score, timeline, cited URLs |
| `POST /v1/research/deep` | **$0.50** | Async `202` + Free Poll (`45–180s`) | Hard cost guardrails | 4–6 angle bilingual institutional deep research dossier (`GET /v1/jobs/{id}` free polling) |

### Live SLA Telemetry & Free Inspection

Inspect real-time uptime, success rate, P50/P95 latency, cache stats, and exact response schemas **for free** before paying:
- `GET https://api.gattycheng.cloud/v1/health` — Live network config + rolling SLA telemetry
- `GET https://api.gattycheng.cloud/v1/samples` — Full sample request/response schemas for all 4 paid endpoints
- `GET https://api.gattycheng.cloud/.well-known/x402.json` — Machine-readable x402 v2 manifest + live SLA
- `GET https://api.gattycheng.cloud/.well-known/agent.json` — Google A2A (Agent2Agent) Agent Card
- `GET https://api.gattycheng.cloud/llms.txt` — LLM-ready concise documentation

---

## Quickstart: Connect in 10 Seconds

### Option 1 — Remote Streamable HTTP MCP (Zero Install)

Add directly to any MCP client supporting Streamable HTTP:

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
curl -i -X POST https://api.gattycheng.cloud/v1/wechat/raw \
  -H "Content-Type: application/json" \
  -d '{"url":"https://mp.weixin.qq.com/s/example"}'
```

---

## Self-Hosting / Deployment (Docker)

```bash
cp .env.example .env
# Configure X402_PAY_TO, X402_NETWORK=eip155:8453, CDP_API_KEY_ID, CDP_API_KEY_SECRET, LLM/Tavily keys
docker compose up -d --build
```

## Distribution & Protocol Compliance

- [x] Official x402 v2 middleware + Coinbase CDP Facilitator (Base Mainnet `eip155:8453`, Bazaar discovery enabled)
- [x] Official MCP Registry: `io.github.gatty582196695/gatty-agent` & npm `@gattycheng/gatty-agent-mcp`
- [x] Remote Streamable HTTP MCP endpoint (`https://api.gattycheng.cloud/mcp`)
- [x] Google A2A Agent Card (`/.well-known/agent.json` & `/.well-known/agent-card.json`)
- [x] Open Plugins / Agent Plugins 1.0 layout (`plugin.json`, `.mcp.json`, `skills/gatty-agent/SKILL.md`)
- [x] Machine-readable `/.well-known/x402.json`, `/llms.txt`, `/openapi.json`, `/v1/samples`, live SLA `/v1/health`
