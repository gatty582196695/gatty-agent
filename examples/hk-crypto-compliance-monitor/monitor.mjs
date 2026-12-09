#!/usr/bin/env node
/**
 * Hong Kong SFC Crypto Compliance & HKMA Regulatory Monitor (Powered by GattyAgent x402 API)
 *
 * Full daily compliance patrol costs just $0.008 USDC on Base Mainnet:
 *   - GET /v1/hk/sfc-crypto ($0.005): diffs all 5 official SFC VATP registries (licensed, applicants,
 *     closing-down, removed, and Suspicious VATP blacklist) and flags any newly added exchanges/alerts.
 *   - GET /v1/feeds/hk-reg ($0.003): pulls live HKMA press/circulars + SFC announcements filtered by
 *     crypto/stablecoin/VATP/AML keywords.
 */
import fs from "node:fs";
import path from "node:path";
import "dotenv/config";
import { x402Client, wrapFetchWithPayment } from "@x402/fetch";
import { registerExactEvmScheme } from "@x402/evm/exact/client";
import { privateKeyToAccount } from "viem/accounts";

const API_BASE = (process.env.GATTY_API_URL || "https://api.gattycheng.cloud").replace(/\/+$/, "");
const FEED_KEYWORD = (process.env.FEED_KEYWORD || "").trim();
const FEED_LANG = process.env.FEED_LANG === "zh" ? "zh" : "en";
const CRYPTO_TERMS = (
  process.env.CRYPTO_FILTER_TERMS ||
  "stablecoin,virtual asset,vatp,crypto,digital asset,tokenisation,tokenization,aml,etf,稳定币,虛擬資產,虚拟资产"
)
  .split(",")
  .map((s) => s.trim().toLowerCase())
  .filter(Boolean);
const STATE_FILE = process.env.STATE_FILE || path.resolve("sfc_compliance_state.json");
const DRY_RUN = process.argv.includes("--dry-run");

function loadState() {
  try {
    return JSON.parse(fs.readFileSync(STATE_FILE, "utf8"));
  } catch {
    return { licensed: [], applicants: [], suspicious: [], feed_urls: [] };
  }
}

function saveState(state) {
  fs.writeFileSync(STATE_FILE, JSON.stringify({ updated_at: new Date().toISOString(), ...state }, null, 2));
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
    const payload = webhookUrl.includes("discord.com")
      ? { content: `**${title}**\n${markdownBody}`.slice(0, 1900) }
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

function itemKey(entry) {
  return String(entry.platform_name || entry.name || entry.operator || JSON.stringify(entry)).trim();
}

async function runDryRun() {
  const health = await (await fetch(`${API_BASE}/v1/health`)).json();
  const pSfc = Number((health.pricing_usdc?.["GET /v1/hk/sfc-crypto"] || "$0.005").replace("$", ""));
  const pFeed = Number((health.pricing_usdc?.["GET /v1/feeds/hk-reg"] || "$0.003").replace("$", ""));
  console.log("=== HK SFC Crypto Compliance & HKMA Monitor (DRY RUN — $0.00 spent) ===");
  console.log(`API:      ${API_BASE} (v${health.version}, ${health.network_label})`);
  console.log(`Per Run:  $${pSfc} (SFC 5 registries diff) + $${pFeed} (HKMA/SFC/HKEX feed) = $${(pSfc + pFeed).toFixed(4)} USDC`);
  console.log(`Monthly:  ~$${((pSfc + pFeed) * 30).toFixed(2)} USDC / month for daily automated compliance checks`);
  console.log(`Status:   API healthy=${health.ok}, sha256_provenance=${health.sha256_provenance}`);
}

async function main() {
  if (DRY_RUN) {
    await runDryRun();
    return;
  }

  const { paidFetch, address } = buildPaidFetch();
  const prev = loadState();
  const isBootstrap = !prev.updated_at;
  const sections = [];

  console.log(`[HK Crypto Compliance Monitor] Wallet ${address}`);

  // 1. Official SFC 5 VATP registries + Suspicious Blacklist ($0.005)
  const sfcRes = await paidFetch(`${API_BASE}/v1/hk/sfc-crypto?category=all`);
  if (!sfcRes.ok) {
    throw new Error(`SFC endpoint failed HTTP ${sfcRes.status}: ${await sfcRes.text()}`);
  }
  const sfc = await sfcRes.json();
  const regs = sfc.registries || {};
  const curLicensed = (regs.licensed || []).map(itemKey);
  const curApplicants = (regs.applicants || []).map(itemKey);
  const curSuspicious = (regs.suspicious || []).map(itemKey);

  const prevLicSet = new Set(prev.licensed || []);
  const prevAppSet = new Set(prev.applicants || []);
  const prevSusSet = new Set(prev.suspicious || []);

  const newLicensed = curLicensed.filter((k) => !prevLicSet.has(k));
  const newApplicants = curApplicants.filter((k) => !prevAppSet.has(k));
  const newSuspicious = curSuspicious.filter((k) => !prevSusSet.has(k));

  console.log(
    `[SFC] Licensed=${curLicensed.length} (+${newLicensed.length}) | Applicants=${curApplicants.length} (+${newApplicants.length}) | Suspicious=${curSuspicious.length} (+${newSuspicious.length})`
  );

  if (isBootstrap) {
    sections.push(
      `### SFC VATP Baseline Snapshot (${sfc.fetched_at_utc})\n` +
        `- Licensed exchanges: **${curLicensed.length}** (${curLicensed.slice(0, 6).join(", ")}${curLicensed.length > 6 ? "..." : ""})\n` +
        `- Active applicants: **${curApplicants.length}**\n` +
        `- Suspicious VATP blacklist alerts: **${curSuspicious.length}**\n` +
        `- SHA-256 provenance: \`${(sfc.content_sha256 || "").slice(0, 16)}\``
    );
  } else {
    if (newLicensed.length) {
      sections.push(`### NEW SFC Licensed Crypto Exchange(s)\n${newLicensed.map((x) => `- ✅ **${x}**`).join("\n")}`);
    }
    if (newSuspicious.length) {
      sections.push(`### NEW SFC Suspicious VATP Blacklist Alert(s)\n${newSuspicious.map((x) => `- 🚨 **${x}**`).join("\n")}`);
    }
    if (newApplicants.length) {
      sections.push(`### NEW SFC VATP Applicant(s)\n${newApplicants.map((x) => `- 📝 ${x}`).join("\n")}`);
    }
  }

  // 2. Live HKMA / SFC / HKEX Regulatory Feed ($0.003)
  const qs = new URLSearchParams({ sources: "hkma,hkma_circulars,sfc", lang: FEED_LANG, limit: "30" });
  if (FEED_KEYWORD) qs.set("keyword", FEED_KEYWORD);
  const feedRes = await paidFetch(`${API_BASE}/v1/feeds/hk-reg?${qs.toString()}`);
  const seenUrls = new Set(prev.feed_urls || []);
  const newFeedHits = [];

  if (feedRes.ok) {
    const feed = await feedRes.json();
    for (const item of feed.items || []) {
      const u = item.url || item.link || item.title;
      if (!u || seenUrls.has(u)) continue;
      seenUrls.add(u);
      const hay = `${item.title || ""} ${item.summary || ""}`.toLowerCase();
      if (FEED_KEYWORD || CRYPTO_TERMS.some((t) => hay.includes(t))) {
        newFeedHits.push(item);
      }
    }
    if (newFeedHits.length) {
      const top = newFeedHits.slice(0, isBootstrap ? 5 : 15);
      sections.push(
        `### HKMA / SFC Regulatory Updates (${newFeedHits.length} matched)\n` +
          top.map((it) => `- [${it.source?.toUpperCase() || "REG"}] **${it.title}** (${it.published_at || ""})\n  ${it.url || ""}`).join("\n")
      );
    }
  }

  saveState({
    licensed: curLicensed,
    applicants: curApplicants,
    suspicious: curSuspicious,
    feed_urls: [...seenUrls].slice(-1000),
  });

  if (sections.length === 0) {
    console.log("[HK Crypto Compliance Monitor] No registry or regulatory changes detected.");
    return;
  }

  const title = isBootstrap
    ? `HK Crypto Compliance Monitor Initialized (${curLicensed.length} licensed, ${curSuspicious.length} suspicious)`
    : `HK Crypto Compliance Alert: ${newSuspicious.length} blacklist, ${newLicensed.length} licensed, ${newFeedHits.length} reg updates`;
  const body = sections.join("\n\n---\n\n");
  console.log(`\n${title}\n\n${body}\n`);
  await sendAlert(title, body);
}

main().catch((err) => {
  console.error("[HK Crypto Compliance Monitor] Fatal error:", err);
  process.exit(1);
});
