# GattyAgent — WeChat, Chinese PDF & Greater China Financial Intelligence x402 API

Live Portal & Docs: **https://api.gattycheng.cloud**  
Machine Manifests: `/.well-known/x402.json` · `/llms.txt` · `/openapi.json` · `/v1/samples` · `/v1/health`

## What Makes GattyAgent Valuable to Autonomous AI Agents

Most global AI agents and generic web scrapers fail on three concrete blind spots:
1. **WeChat Official Accounts (`mp.weixin.qq.com`)** — blocked or stripped by standard fetchers.
2. **Scanned Chinese & Hong Kong Regulatory PDFs** (HKMA, SFC, HKEX, CSRC, PBOC) — zero text layer for plain PDF parsers.
3. **Bilingual EN/ZH Primary-Source Fact-Checking** — English-only search misses primary Chinese disclosures and regulatory circulars.

GattyAgent solves all three via standard **HTTP 402 (x402 v2)** pay-per-call USDC micropayments — zero API keys, zero accounts, zero subscriptions.

## Endpoints & Pricing (USDC on Base)

| Endpoint | Price | Mode | Capability |
| --- | --- | --- | --- |
| `POST /v1/extract` | **$0.03** | Sync (4–15s) | WeChat (`mp.weixin.qq.com`), scanned/text PDFs (PyMuPDF + Vision OCR), and CN/HK web pages → structured JSON + clean text |
| `POST /v1/factcheck` | **$0.10** | Sync (10–28s) | Live bilingual EN/ZH multi-source fact-checking → `verified \| conflicting \| unverifiable`, confidence, timeline, source URLs |
| `POST /v1/research/deep` | **$0.50** | Async `202` + Free Poll | 4–6 angle institutional deep research dossier with hard cost guardrails (`GET /v1/jobs/{id}` free polling) |

## Deployment (Mac mini Docker · Port 8910)

Completely isolated from `CP` / `gatty.cn`:
- Host: `guoweimac-mini` (`100.103.74.70:8910`)
- Path: `~/CP/gatty-agent`
- Public Route: Cloudflare Tunnel `api.gattycheng.cloud` → `http://100.103.74.70:8910`

```bash
cd ~/CP/gatty-agent
docker compose up -d --build
```

## Switching from Base Sepolia Testnet to Base Mainnet (Real USDC)

Once Base Sepolia testing passes:
1. Obtain a free Coinbase Developer Platform (CDP) API Key (`CDP_API_KEY_ID` + `CDP_API_KEY_SECRET`).
2. Update `.env`:
   ```env
   X402_NETWORK=eip155:8453
   CDP_API_KEY_ID=<your-cdp-key-id>
   CDP_API_KEY_SECRET=<your-cdp-key-secret>
   ```
3. Run `docker compose up -d --force-recreate` and execute 1 live paid call so Coinbase CDP Bazaar automatically indexes all 3 endpoints!

## Distribution Checklist

- [x] Standard x402 v2 middleware + Bazaar `declare_discovery_extension` metadata
- [x] Machine-readable `/.well-known/x402.json`, `/llms.txt`, `/openapi.json`, `/v1/samples`
- [x] Open-source MCP server in [`mcp/`](./mcp) (`@gattycheng/gatty-agent-mcp`)
- [x] Published to GitHub (`https://github.com/gatty582196695/gatty-agent`) & npm (`npx -y @gattycheng/gatty-agent-mcp`)
- [ ] Submit to Smithery / x402scan / 402radar community directories
