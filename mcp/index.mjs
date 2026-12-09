#!/usr/bin/env node
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { x402Client, wrapFetchWithPayment } from "@x402/fetch";
import { registerExactEvmScheme } from "@x402/evm/exact/client";
import { privateKeyToAccount } from "viem/accounts";
import { z } from "zod";

const API_BASE = (
  process.env.GATTY_API_URL || "https://api.gattycheng.cloud"
).replace(/\/+$/, "");

function buildPaidFetch() {
  const rawKey = (process.env.EVM_PRIVATE_KEY || "").trim();
  if (!rawKey) {
    return null;
  }
  const normalized = rawKey.startsWith("0x") ? rawKey : `0x${rawKey}`;
  const signer = privateKeyToAccount(normalized);
  const client = new x402Client();
  registerExactEvmScheme(client, { signer });
  return wrapFetchWithPayment(fetch, client);
}

const paidFetch = buildPaidFetch();

function requirePaidFetch() {
  if (!paidFetch) {
    throw new Error(
      "EVM_PRIVATE_KEY is required to auto-pay x402 USDC endpoints. Set EVM_PRIVATE_KEY to a dedicated low-balance Base wallet."
    );
  }
  return paidFetch;
}

const server = new McpServer({
  name: "gatty-agent-mcp",
  version: "1.3.0",
});

server.tool(
  "gatty_preview_samples",
  "FREE tool. Check GattyAgent live x402 health, live SLA telemetry, network, pricing ($0.003-$0.15), and sample JSON outputs before making any paid USDC call.",
  {},
  async () => {
    const [healthRes, samplesRes] = await Promise.all([
      fetch(`${API_BASE}/v1/health`),
      fetch(`${API_BASE}/v1/samples`),
    ]);
    const health = await healthRes.json();
    const samples = await samplesRes.json();
    return {
      content: [
        {
          type: "text",
          text: JSON.stringify({ health, samples }, null, 2),
        },
      ],
    };
  }
);

server.tool(
  "gatty_hk_regulatory_feed",
  "PAID ($0.003 USDC via x402; 10-min cache, HTTP 422 = $0). Live Hong Kong regulatory & Asian crypto policy feed: official HKMA press releases & banking/stablecoin circulars, SFC enforcement/VATP notices, and HKEX news releases in EN or ZH.",
  {
    sources: z.string().default("all").describe("all or comma-separated: hkma, hkma_circulars, sfc, hkex"),
    lang: z.enum(["en", "zh"]).default("en").describe("Feed language"),
    limit: z.number().int().min(1).max(50).default(20).describe("Max announcements (1-50)"),
    keyword: z.string().default("").describe("Optional case-insensitive filter (e.g. stablecoin, RMB, AML, crypto)"),
  },
  async ({ sources, lang, limit, keyword }) => {
    const fn = requirePaidFetch();
    const qs = new URLSearchParams({
      sources,
      lang,
      limit: String(limit),
      keyword,
    });
    const res = await fn(`${API_BASE}/v1/feeds/hk-reg?${qs.toString()}`, {
      method: "GET",
    });
    const body = await res.json();
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}: ${JSON.stringify(body)}`);
    }
    return {
      content: [{ type: "text", text: JSON.stringify(body, null, 2) }],
    };
  }
);

server.tool(
  "gatty_sfc_crypto_compliance",
  "PAID ($0.005 USDC via x402; cached, HTTP 422 = $0). Query official Hong Kong SFC Virtual Asset Trading Platform (VATP) registries: licensed crypto exchanges, applicants, closing-down list & Suspicious VATP blacklist.",
  {
    query: z.string().default("").describe("Optional exchange/company/domain lookup (e.g. OSL, HashKey, Hyperliquid, BTCC)"),
    category: z.enum(["all", "licensed", "applicants", "closing_down", "removed", "suspicious"]).default("all"),
  },
  async ({ query, category }) => {
    const fn = requirePaidFetch();
    const qs = new URLSearchParams({ query, category });
    const res = await fn(`${API_BASE}/v1/hk/sfc-crypto?${qs.toString()}`, { method: "GET" });
    const body = await res.json();
    if (!res.ok) throw new Error(`HTTP ${res.status}: ${JSON.stringify(body)}`);
    return { content: [{ type: "text", text: JSON.stringify(body, null, 2) }] };
  }
);

server.tool(
  "gatty_raw_extract",
  "PAID ($0.008 USDC via x402; HTTP 422 failure = $0 charged). Ultra-fast (<2s) anti-bot raw text & metadata scraper for WeChat Official Account articles (mp.weixin.qq.com), China/HK news pages, and PDFs. Pass ocr_images=true to Vision-OCR embedded WeChat screenshots/tables.",
  {
    url: z.string().url().describe("Public URL (mp.weixin.qq.com article, China/HK web page, or PDF link)"),
    ocr_images: z.boolean().default(false).describe("Also Vision-OCR up to 3 embedded WeChat images/charts"),
  },
  async ({ url, ocr_images }) => {
    const fn = requirePaidFetch();
    const res = await fn(`${API_BASE}/v1/wechat/raw`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, ocr_images }),
    });
    const body = await res.json();
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}: ${JSON.stringify(body)}`);
    }
    return {
      content: [{ type: "text", text: JSON.stringify(body, null, 2) }],
    };
  }
);

server.tool(
  "gatty_hkex_filings",
  "PAID ($0.005 USDC via x402; 10-min cache, HTTP 422 = $0). Official HKEXnews listed company filings lookup across 17,000+ Hong Kong stocks (e.g. 0700 Tencent, 9988 Alibaba) returning earnings, buybacks & direct PDF URLs.",
  {
    stock: z.string().min(1).describe("HKEX stock code (0700, 9988, 00700.HK) or English company name (TENCENT)"),
    days: z.number().int().min(1).max(365).default(90),
    limit: z.number().int().min(1).max(50).default(15),
    keyword: z.string().default(""),
    lang: z.enum(["en", "zh"]).default("en"),
  },
  async ({ stock, days, limit, keyword, lang }) => {
    const fn = requirePaidFetch();
    const qs = new URLSearchParams({ stock, days: String(days), limit: String(limit), keyword, lang });
    const res = await fn(`${API_BASE}/v1/hkex/filings?${qs.toString()}`, { method: "GET" });
    const body = await res.json();
    if (!res.ok) throw new Error(`HTTP ${res.status}: ${JSON.stringify(body)}`);
    return { content: [{ type: "text", text: JSON.stringify(body, null, 2) }] };
  }
);

server.tool(
  "gatty_ocr_pdf",
  "PAID ($0.015 USDC via x402; 10-min cache, HTTP 422 = $0). Pure scanned Chinese/English/table PDF -> clean Markdown OCR without extra LLM summary markup.",
  {
    url: z.string().url().describe("Direct public PDF URL (e.g. HKEXnews filing PDF or regulatory circular)"),
    max_pages: z.number().int().min(1).max(15).default(8),
    force_vision: z.boolean().default(false),
  },
  async ({ url, max_pages, force_vision }) => {
    const fn = requirePaidFetch();
    const res = await fn(`${API_BASE}/v1/ocr/pdf`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, max_pages, force_vision }),
    });
    const body = await res.json();
    if (!res.ok) throw new Error(`HTTP ${res.status}: ${JSON.stringify(body)}`);
    return { content: [{ type: "text", text: JSON.stringify(body, null, 2) }] };
  }
);

server.tool(
  "gatty_search_cn",
  "PAID ($0.01 USDC via x402; 10-min cache, HTTP 422 = $0). Fast bilingual live search for China news, HKEX stocks, HKMA/SFC/CSRC/PBOC policy, Asian crypto rules, DeepSeek/Alibaba/Tencent tech (zero LLM, 1-2s).",
  {
    query: z.string().min(2).describe("English or Chinese search query"),
    scope: z.enum(["all", "regulatory", "finance", "tech"]).default("all").describe("Domain focus"),
    time_range: z.enum(["", "day", "week", "month", "year"]).default("").describe("Optional recency window"),
    max_results: z.number().int().min(1).max(10).default(8).describe("Max results (1-10)"),
  },
  async ({ query, scope, time_range, max_results }) => {
    const fn = requirePaidFetch();
    const res = await fn(`${API_BASE}/v1/search/cn`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query, scope, time_range, max_results }),
    });
    const body = await res.json();
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}: ${JSON.stringify(body)}`);
    }
    return {
      content: [{ type: "text", text: JSON.stringify(body, null, 2) }],
    };
  }
);

server.tool(
  "gatty_extract_article",
  "PAID ($0.03 USDC via x402). Extract clean text & structured intelligence JSON from WeChat Official Account articles (mp.weixin.qq.com), scanned or text Chinese/HK PDFs (vision OCR fallback), and mainland/HK news sites where generic scrapers fail.",
  {
    url: z.string().url().describe("Public URL (mp.weixin.qq.com article, PDF link, or web page)"),
    lang: z.enum(["en", "zh", "bilingual"]).default("en").describe("Output language"),
    include_markdown: z.boolean().default(true).describe("Include cleaned full text"),
  },
  async ({ url, lang, include_markdown }) => {
    const fn = requirePaidFetch();
    const res = await fn(`${API_BASE}/v1/extract`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, lang, include_markdown }),
    });
    const body = await res.json();
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}: ${JSON.stringify(body)}`);
    }
    return {
      content: [{ type: "text", text: JSON.stringify(body, null, 2) }],
    };
  }
);

server.tool(
  "gatty_factcheck",
  "PAID ($0.05 USDC via x402). Verify claims, HKMA/SFC/HKEX/CSRC/PBOC regulatory news, or breaking Greater China / global events across live bilingual EN/ZH sources. Returns strict verified/conflicting/unverifiable verdict, confidence score, timeline, and source URLs.",
  {
    claim: z.string().min(6).describe("Claim or headline to verify"),
    context: z.string().default("").describe("Optional entity/context hint"),
    lang: z.enum(["en", "zh", "bilingual"]).default("en").describe("Output language"),
    time_range: z.enum(["", "day", "week", "month", "year"]).default("").describe("Optional recency window"),
  },
  async ({ claim, context, lang, time_range }) => {
    const fn = requirePaidFetch();
    const res = await fn(`${API_BASE}/v1/factcheck`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ claim, context, lang, time_range }),
    });
    const body = await res.json();
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}: ${JSON.stringify(body)}`);
    }
    return {
      content: [{ type: "text", text: JSON.stringify(body, null, 2) }],
    };
  }
);

server.tool(
  "gatty_deep_research",
  "PAID ($0.15 USDC via x402). Run an autonomous 4-6 angle bilingual institutional deep research dossier across English and Chinese sources (WeChat, PDFs, regulatory filings, news). Automatically polls the async job until complete (45-180s).",
  {
    topic: z.string().min(6).describe("Research topic"),
    focus: z.string().default("").describe("Optional sub-questions or focus angles"),
    lang: z.enum(["en", "zh", "bilingual"]).default("en").describe("Output language"),
  },
  async ({ topic, focus, lang }) => {
    const fn = requirePaidFetch();
    const submitRes = await fn(`${API_BASE}/v1/research/deep`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ topic, focus, lang }),
    });
    const submitBody = await submitRes.json();
    if (!submitRes.ok) {
      throw new Error(`HTTP ${submitRes.status}: ${JSON.stringify(submitBody)}`);
    }

    const pollUrl = `${API_BASE}${submitBody.poll_path}`;
    const deadline = Date.now() + 240_000;
    while (Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 5000));
      const pollRes = await fetch(pollUrl);
      const job = await pollRes.json();
      if (job.status === "completed") {
        return {
          content: [{ type: "text", text: JSON.stringify(job, null, 2) }],
        };
      }
      if (job.status === "failed") {
        throw new Error(`Deep research job failed: ${job.error || "unknown"}`);
      }
    }
    return {
      content: [
        {
          type: "text",
          text: JSON.stringify(
            {
              status: "still_running",
              poll_url: submitBody.poll_url,
              note: "Job is still finalizing. Poll poll_url directly (free).",
            },
            null,
            2
          ),
        },
      ],
    };
  }
);

const transport = new StdioServerTransport();
await server.connect(transport);
