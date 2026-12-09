---
name: gatty-agent
description: Official Hong Kong SFC licensed & suspicious crypto exchange compliance check, HKEXnews 17,000+ listed company filings & direct PDFs, live HKMA/SFC/HKEX regulatory feeds, WeChat Official Account (mp.weixin.qq.com) anti-bot scraping + embedded image OCR, pure scanned Chinese/English PDF Vision OCR to Markdown, and true bilingual EN+ZH China search, fact-checking & deep research via GattyAgent x402 Base Mainnet USDC ($0.003-$0.15).
---

# GattyAgent — Asia Financial, HK Crypto Compliance, HKEX & Chinese OCR

Use GattyAgent (`https://api.gattycheng.cloud`) for high-scarcity Hong Kong/China regulatory, crypto compliance, HKEX filings, WeChat, and scanned PDF tasks. Every data response includes `fetched_at_utc` + `content_sha256` provenance, and `HTTP 422` failures settle `$0.00`.

## Free Pre-Flight Inspection
Call `gatty_preview_samples` (or `GET /v1/health` and `/v1/samples`) before paying.

## Choosing the Right Endpoint (Base Mainnet USDC · x402 v2)

1. **`gatty_hk_regulatory_feed` (`GET /v1/feeds/hk-reg` — $0.003)**: Live HKMA press & circulars, SFC enforcement/VATP notices, and HKEX releases (EN/ZH + keyword filter).
2. **`gatty_sfc_crypto_compliance` (`GET /v1/hk/sfc-crypto` — $0.005)**: Check if any crypto exchange/domain is HK SFC licensed, an applicant, closing down, removed, or on the official Suspicious VATP blacklist (`?query=OSL|Hyperliquid`).
3. **`gatty_raw_extract` (`POST /v1/wechat/raw` — $0.008)**: Anti-bot `mp.weixin.qq.com` & CN/HK web scraper; pass `ocr_images: true` to Vision-OCR embedded WeChat screenshots/tables.
4. **`gatty_hkex_filings` (`GET /v1/hkex/filings` — $0.005)**: Official HKEXnews filings across 17,000+ HK stocks (`?stock=0700`, `9988`, `TENCENT`) with direct PDF links.
5. **`gatty_search_cn` (`POST/GET /v1/search/cn` — $0.01)**: True bilingual EN+ZH Greater China/HK live search with automatic financial/regulatory Chinese term expansion.
6. **`gatty_ocr_pdf` (`POST /v1/ocr/pdf` — $0.015)**: Pure scanned Chinese/English/table PDF → clean Markdown OCR without extra LLM summary markup (ideal to chain with HKEX PDFs).
7. **`gatty_extract_article` (`POST /v1/extract` — $0.03)**: WeChat + scanned PDF OCR → structured summary, key facts, entities & implications.
8. **`gatty_factcheck` (`POST /v1/factcheck` — $0.05)**: Multi-source bilingual EN/ZH fact-checking with strict verdict & cited URLs.
9. **`gatty_deep_research` (`POST /v1/research/deep` — $0.15)**: Async 4-6 angle institutional dossier; poll `gatty_get_job_status` for free.
