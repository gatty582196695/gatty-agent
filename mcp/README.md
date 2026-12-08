# `@gatty582196695/gatty-agent-mcp`

Model Context Protocol (MCP) server with built-in **x402 v2 USDC micropayments** for **GattyAgent** (`https://api.gattycheng.cloud`).

Solves the 3 hardest blind spots for autonomous AI agents:
1. **`gatty_extract_article` ($0.03 USDC)** — Direct extraction for WeChat Official Accounts (`mp.weixin.qq.com`), scanned/text Chinese & HK regulatory PDFs (Vision OCR fallback), and mainland/HK web pages.
2. **`gatty_factcheck` ($0.10 USDC)** — Live bilingual EN/ZH multi-source fact-checking (HKMA, SFC, HKEX, CSRC, PBOC, Greater China & global news) returning strict `verified | conflicting | unverifiable` verdicts with inline URL citations.
3. **`gatty_deep_research` ($0.50 USDC)** — Autonomous 4–6 angle bilingual institutional deep research dossier (async submit + auto-poll).
4. **`gatty_preview_samples` (FREE)** — Inspect live health, network, pricing, and exact JSON schemas before spending any USDC.

## Quick Setup (Claude Desktop / Cursor / OpenClaw)

```json
{
  "mcpServers": {
    "gatty-agent": {
      "command": "npx",
      "args": ["-y", "@gatty582196695/gatty-agent-mcp"],
      "env": {
        "GATTY_API_URL": "https://api.gattycheng.cloud",
        "EVM_PRIVATE_KEY": "0xYOUR_DEDICATED_AGENT_WALLET_PRIVATE_KEY"
      }
    }
  }
}
```

> **Security Tip:** Always use a dedicated low-balance agent wallet holding only small Base USDC funds (e.g. $5–$20), never your main personal wallet.

## Local Testing & Verification

```bash
npm install
npm run test:402          # Free: verify HTTP 402 payment challenges
npm run buyer:wallet      # Generate a fresh Base Sepolia test buyer wallet
# Fund buyer address with free Base Sepolia USDC at https://faucet.circle.com/
npm run test:extract      # End-to-end paid $0.03 extraction test
npm run test:factcheck    # End-to-end paid $0.10 fact-check test
npm run test:deep         # End-to-end paid $0.50 async deep research test
```
