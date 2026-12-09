# Hong Kong SFC Crypto Compliance Monitor + LangChain / Python x402 Toolkit

Two ready-to-use integrations powered by **[GattyAgent x402 API](https://api.gattycheng.cloud)** (Base Mainnet USDC, zero API keys, `HTTP 422 = $0`):

1. **`monitor.mjs` + GitHub Actions Cron (`$0.008`/run → `~$0.24/month`)**:
   - Continuously diffs all 5 official **Hong Kong SFC Virtual Asset Trading Platform (VATP)** registries (`$0.005`) — instantly alerting Telegram / Slack / Discord / WeChat whenever a new exchange receives an SFC license or gets flagged on the **Suspicious VATP Blacklist**.
   - Simultaneously monitors official **HKMA press/circulars & SFC announcements** (`$0.003`) for stablecoin, VATP, and AML policy updates.
2. **`langchain_gatty_tools.py` (Python / LangChain / OpenAI Agents SDK / CrewAI)**:
   - Drop-in Python toolkit wrapping 6 GattyAgent endpoints (`hk_sfc_crypto_check`, `hkex_filings`, `hk_regulatory_feed`, `wechat_raw_scrape`, `ocr_chinese_pdf`, `search_china_bilingual`) with automatic x402 USDC payment handling.

## Quick Start — Compliance Cron Monitor (Node.js)

```bash
cd examples/hk-crypto-compliance-monitor
npm install
cp .env.example .env

# Free dry-run ($0.00 spent)
npm run dry-run

# Live run ($0.008 USDC on Base Mainnet)
npm start
```

## Quick Start — Python / LangChain Agent Integration

```bash
pip install -r requirements.txt

# Free health & live pricing preview ($0.00)
python3 langchain_gatty_tools.py --demo-free

# Live x402 compliance lookup ($0.005 USDC)
EVM_PRIVATE_KEY=0xYOUR_BASE_AGENT_KEY python3 langchain_gatty_tools.py --sfc Hyperliquid
```

```python
from langchain_gatty_tools import GattyX402Toolkit

toolkit = GattyX402Toolkit(private_key="0xYOUR_BASE_AGENT_KEY")
tools = toolkit.as_langchain_tools()  # Plug straight into LangGraph / LangChain / CrewAI
```
