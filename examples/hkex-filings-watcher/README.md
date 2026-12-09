# HKEX Filings & Earnings PDF Watcher (Zero-Subscription Cron Bot)

Automatically monitor **17,000+ Hong Kong Stock Exchange (HKEXnews / 披露易)** listed companies for new earnings releases, share buybacks, dividends, and regulatory announcements — and automatically **Vision-OCR scanned Chinese/English PDFs into clean Markdown** delivered straight to **Telegram, Slack, Discord, Feishu/Lark, or WeChat**.

Powered by **[GattyAgent x402 API](https://api.gattycheng.cloud)** — **no Bloomberg/Wind terminal, no API keys, no monthly subscriptions**. Pay strictly per call in Base Mainnet USDC (`$0.005`/stock filing check, `$0.015`/PDF OCR, `HTTP 422 = $0` charged).

## Cost Breakdown

| Setup | Calls per Run | Cost per Run | Monthly Cost (2 runs/trading day) |
| :--- | :---: | :---: | :---: |
| 4 stocks (`0700, 9988, 1810, 3690`) | 4 × `GET /v1/hkex/filings` | **$0.02** | **~$0.88 / month** |
| + Auto-OCR a new earnings PDF | 1 × `POST /v1/ocr/pdf` | **+$0.015** | Only when new earnings drop |

## 3-Minute Quick Start (Local)

```bash
cd examples/hkex-filings-watcher
npm install
cp .env.example .env

# 1. Free dry-run check ($0.00 spent)
npm run dry-run

# 2. Add a dedicated Base wallet with $2 USDC to .env, then run live
npm start
```

## Run Free 24/7 on GitHub Actions

1. Fork this repository and copy `github-action-hkex-watcher.yml` into `.github/workflows/hkex-watcher.yml`.
2. In your repo **Settings → Secrets and variables → Actions**, add:
   - Secret `EVM_PRIVATE_KEY`: private key of a dedicated low-balance Base wallet (e.g., `$2` USDC).
   - Optional notification secret(s): `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`, `WEBHOOK_URL` (Slack/Discord/Feishu), or `PUSHPLUS_TOKEN`.
   - Optional Variable `WATCHLIST_STOCKS`: e.g., `0700,9988,1810,3690,0005`.
3. Trigger manually via **Actions → HKEX Filings & Earnings PDF Watcher → Run workflow**, or let the Mon–Fri cron run automatically.
