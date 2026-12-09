#!/usr/bin/env node
/**
 * HKEX Listed Company Filings & Earnings PDF Watcher (Powered by GattyAgent x402 API)
 *
 * Monitors Hong Kong listed stocks (0700 Tencent, 9988 Alibaba, 1810 Xiaomi, etc.)
 * via official HKEXnews ($0.005/stock) and optionally OCRs high-signal earnings/buyback
 * PDFs into clean Markdown ($0.015/PDF) — zero API keys, pay per call in Base USDC.
 */
import fs from "node:fs";
import path from "node:path";
import "dotenv/config";
import { x402Client, wrapFetchWithPayment } from "@x402/fetch";
import { registerExactEvmScheme } from "@x402/evm/exact/client";
import { privateKeyToAccount } from "viem/accounts";

const API_BASE = (process.env.GATTY_API_URL || "https://api.gattycheng.cloud").replace(/\/+$/, "");
const STOCKS = (process.env.WATCHLIST_STOCKS || "0700,9988,1810,3690")
  .split(/[,\s]+/)
  .map((s) => s.trim())
  .filter(Boolean);
const LOOKBACK_DAYS = Math.max(1, Math.min(365, Number(process.env.LOOKBACK_DAYS || "3")));
const FILING_LANG = process.env.FILING_LANG === "zh" ? "zh" : "en";
const AUTO_OCR_PDF = String(process.env.AUTO_OCR_PDF || "true").toLowerCase() === "true";
const MAX_OCR_PER_RUN = Math.max(0, Math.min(10, Number(process.env.MAX_OCR_PER_RUN || "2")));
const OCR_KEYWORDS = (
  process.env.AUTO_OCR_KEYWORDS ||
  "results,annual,interim,quarterly,buy-back,buyback,dividend,announcement,業績,业绩,回購,回购,派息"
)
  .split(",")
  .map((k) => k.trim().toLowerCase())
  .filter(Boolean);
const STATE_FILE = process.env.STATE_FILE || path.resolve("seen_filings.json");
const DRY_RUN = process.argv.includes("--dry-run");

function loadSeen() {
  try {
    const raw = JSON.parse(fs.readFileSync(STATE_FILE, "utf8"));
    return new Set(Array.isArray(raw.seen) ? raw.seen : []);
  } catch {
    return new Set();
  }
}

function saveSeen(seenSet) {
  const arr = [...seenSet].slice(-2000);
  fs.writeFileSync(STATE_FILE, JSON.stringify({ updated_at: new Date().toISOString(), seen: arr }, null, 2));
}

function buildPaidFetch() {
  const rawKey = (process.env.EVM_PRIVATE_KEY || "").trim();
  if (!rawKey) {
    throw new Error("EVM_PRIVATE_KEY is required (use a dedicated low-balance Base Mainnet USDC wallet).");
  }
  const normalized = rawKey.startsWith("0x") ? rawKey : `0x${rawKey}`;
  const signer = privateKeyToAccount(normalized);
  const client = new x402Client();
  registerExactEvmScheme(client, { signer });
  return { paidFetch: wrapFetchWithPayment(fetch, client), address: signer.address };
}

async function sendAlert(title, markdownBody) {
  const tgToken = (process.env.TELEGRAM_BOT_TOKEN || "").trim();
  const tgChat = (process.env.TELEGRAM_CHAT_ID || "").trim();
  const webhookUrl = (process.env.WEBHOOK_URL || "").trim();
  const pushplusToken = (process.env.PUSHPLUS_TOKEN || "").trim();

  if (tgToken && tgChat) {
    await fetch(`https://api.telegram.org/bot${tgToken}/sendMessage`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        chat_id: tgChat,
        text: `${title}\n\n${markdownBody}`.slice(0, 3900),
        disable_web_page_preview: true,
      }),
    });
  }

  if (webhookUrl) {
    // Compatible with Slack, Discord, Feishu/Lark text webhooks, and generic JSON endpoints
    const payload = webhookUrl.includes("discord.com")
      ? { content: `**${title}**\n${markdownBody}`.slice(0, 1900) }
      : webhookUrl.includes("feishu.cn") || webhookUrl.includes("larksuite.com")
        ? { msg_type: "text", content: { text: `${title}\n\n${markdownBody}`.slice(0, 3500) } }
        : { text: `*${title}*\n${markdownBody}`.slice(0, 3500), title, markdown: markdownBody };
    await fetch(webhookUrl, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  }

  if (pushplusToken) {
    await fetch("https://www.pushplus.plus/send", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        token: pushplusToken,
        title: title.slice(0, 80),
        content: markdownBody,
        template: "markdown",
      }),
    });
  }
}

async function runDryRun() {
  const health = await (await fetch(`${API_BASE}/v1/health`)).json();
  const perStock = Number((health.pricing_usdc?.["GET /v1/hkex/filings"] || "$0.005").replace("$", ""));
  const perOcr = Number((health.pricing_usdc?.["POST /v1/ocr/pdf"] || "$0.015").replace("$", ""));
  console.log("=== GattyAgent HKEX Filings Watcher (DRY RUN — $0.00 spent) ===");
  console.log(`API:        ${API_BASE} (v${health.version}, ${health.network_label})`);
  console.log(`Watchlist:  ${STOCKS.join(", ")} (${STOCKS.length} stocks, lookback ${LOOKBACK_DAYS}d, lang=${FILING_LANG})`);
  console.log(`Unit Cost:  $${perStock}/stock filing check + $${perOcr}/PDF OCR (max ${MAX_OCR_PER_RUN} PDFs/run)`);
  console.log(`Est. Run:   $${(STOCKS.length * perStock).toFixed(4)} base USDC (+ up to $${(MAX_OCR_PER_RUN * perOcr).toFixed(4)} if new earnings PDFs appear)`);
  console.log(`Status:     API healthy=${health.ok}, zero_charge_on_422=${health.zero_charge_on_422}`);
}

async function main() {
  if (DRY_RUN) {
    await runDryRun();
    return;
  }

  const { paidFetch, address } = buildPaidFetch();
  const seen = loadSeen();
  const isFirstRun = seen.size === 0;
  let ocrUsed = 0;
  const newAlerts = [];

  console.log(`[HKEX Watcher] Wallet ${address} | Checking ${STOCKS.length} stocks (${STOCKS.join(", ")})`);

  for (const stock of STOCKS) {
    const qs = new URLSearchParams({
      stock,
      days: String(LOOKBACK_DAYS),
      limit: "10",
      lang: FILING_LANG,
    });
    const res = await paidFetch(`${API_BASE}/v1/hkex/filings?${qs.toString()}`);
    if (!res.ok) {
      console.warn(`[WARN] ${stock} -> HTTP ${res.status} (zero USDC charged on 422/5xx):`, await res.text());
      continue;
    }
    const data = await res.json();
    const filings = Array.isArray(data.filings) ? data.filings : [];
    console.log(`[OK] ${data.stock_code} ${data.stock_name}: ${filings.length} recent filings (cached=${data.cached})`);

    for (const f of filings) {
      const key = f.pdf_url || `${data.stock_code}:${f.release_time}:${f.title}`;
      if (seen.has(key)) continue;
      seen.add(key);

      // On first bootstrap run, only alert on the newest 2 filings per stock to avoid initial flood
      if (isFirstRun && newAlerts.filter((a) => a.stock_code === data.stock_code).length >= 2) {
        continue;
      }

      let ocrSnippet = "";
      const titleLow = (f.title || "").toLowerCase();
      const shouldOcr =
        AUTO_OCR_PDF &&
        ocrUsed < MAX_OCR_PER_RUN &&
        f.pdf_url &&
        OCR_KEYWORDS.some((kw) => titleLow.includes(kw));

      if (shouldOcr) {
        console.log(`  -> OCRing high-signal PDF: ${f.title}`);
        const ocrRes = await paidFetch(`${API_BASE}/v1/ocr/pdf`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url: f.pdf_url, max_pages: 4, force_vision: false }),
        });
        if (ocrRes.ok) {
          const ocrData = await ocrRes.json();
          ocrUsed += 1;
          ocrSnippet = (ocrData.markdown || "").slice(0, 900).trim();
        }
      }

      newAlerts.push({
        stock_code: data.stock_code,
        stock_name: data.stock_name,
        title: f.title,
        release_time: f.release_time,
        category: f.category || "",
        pdf_url: f.pdf_url,
        ocrSnippet,
      });
    }
  }

  saveSeen(seen);

  if (newAlerts.length === 0) {
    console.log("[HKEX Watcher] No new filings since last run.");
    return;
  }

  const lines = newAlerts.map((a) => {
    const parts = [
      `### [${a.stock_code}.HK] ${a.stock_name}`,
      `- **Filing**: ${a.title}`,
      `- **Time**: ${a.release_time}${a.category ? ` · ${a.category}` : ""}`,
      `- **PDF**: ${a.pdf_url}`,
    ];
    if (a.ocrSnippet) {
      parts.push(`\n**PDF Markdown Excerpt:**\n\`\`\`\n${a.ocrSnippet}\n\`\`\``);
    }
    return parts.join("\n");
  });

  const digestTitle = `HKEX Alert: ${newAlerts.length} new filing(s) (${[...new Set(newAlerts.map((a) => a.stock_code))].join(", ")})`;
  const digestBody = lines.join("\n\n---\n\n");
  console.log(`\n${digestTitle}\n\n${digestBody}\n`);
  await sendAlert(digestTitle, digestBody);
}

main().catch((err) => {
  console.error("[HKEX Watcher] Fatal error:", err);
  process.exit(1);
});
