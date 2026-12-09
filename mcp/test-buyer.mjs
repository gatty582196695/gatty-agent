import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import dotenv from "dotenv";
import { x402Client, wrapFetchWithPayment } from "@x402/fetch";
import { registerExactEvmScheme } from "@x402/evm/exact/client";
import { generatePrivateKey, privateKeyToAccount } from "viem/accounts";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const buyerEnvPath = path.join(__dirname, ".buyer.env");
dotenv.config({ path: buyerEnvPath });

const API_BASE = (
  process.env.GATTY_API_URL || "https://api.gattycheng.cloud"
).replace(/\/+$/, "");

function argValue(flag, fallback = "") {
  const idx = process.argv.indexOf(flag);
  return idx >= 0 && process.argv[idx + 1] ? process.argv[idx + 1] : fallback;
}

if (process.argv.includes("--wallet-new")) {
  if (fs.existsSync(buyerEnvPath) && !process.argv.includes("--force")) {
    const existingKey = (process.env.EVM_PRIVATE_KEY || "").trim();
    if (existingKey) {
      const acct = privateKeyToAccount(existingKey);
      console.log("Existing test buyer wallet in mcp/.buyer.env (not overwritten):");
      console.log("Buyer Address:", acct.address);
      process.exit(0);
    }
  }
  const pk = generatePrivateKey();
  const acct = privateKeyToAccount(pk);
  fs.writeFileSync(
    buyerEnvPath,
    `GATTY_API_URL=${API_BASE}\nEVM_PRIVATE_KEY=${pk}\n`,
    { mode: 0o600 }
  );
  fs.chmodSync(buyerEnvPath, 0o600);
  console.log("Generated dedicated Base Sepolia test buyer wallet (saved to mcp/.buyer.env, chmod 600).");
  console.log("Buyer Public Address:", acct.address);
  console.log("Fund with free Base Sepolia USDC at: https://faucet.circle.com/");
  process.exit(0);
}

const mode = argValue("--mode", "402");

async function test402Challenge() {
  console.log(`Testing unauthenticated x402 challenges against ${API_BASE} ...\n`);
  const checks = [
    ["GET /v1/feeds/hk-reg", "GET", "/v1/feeds/hk-reg?lang=en&limit=5", null],
    ["POST /v1/wechat/raw", "POST", "/v1/wechat/raw", { url: "https://example.com" }],
    ["POST /v1/search/cn", "POST", "/v1/search/cn", { query: "HKMA stablecoin" }],
    ["POST /v1/extract", "POST", "/v1/extract", { url: "https://example.com" }],
    ["POST /v1/factcheck", "POST", "/v1/factcheck", { claim: "Bitcoin exists since 2009" }],
    ["POST /v1/research/deep", "POST", "/v1/research/deep", { topic: "Hong Kong stablecoin rules" }],
  ];
  for (const [label, method, p, body] of checks) {
    const opts = method === "GET"
      ? { method: "GET" }
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
    const res = await fetch(`${API_BASE}${p}`, opts);
    const reqHeader = res.headers.get("payment-required");
    let decoded = null;
    if (reqHeader) {
      try {
        decoded = JSON.parse(Buffer.from(reqHeader, "base64").toString("utf8"));
      } catch {
        decoded = reqHeader.slice(0, 120);
      }
    }
    console.log(label, "=> HTTP", res.status, "| has PAYMENT-REQUIRED:", Boolean(reqHeader));
    if (decoded && decoded.accepts) {
      const a = decoded.accepts[0];
      console.log(
        "  x402Version:",
        decoded.x402Version,
        "| network:",
        a.network,
        "| amount(units):",
        a.amount,
        "| payTo:",
        a.payTo
      );
    }
  }
}

async function runPaidCall() {
  const pk = (process.env.EVM_PRIVATE_KEY || "").trim();
  if (!pk) {
    console.error("Missing EVM_PRIVATE_KEY in mcp/.buyer.env. Run: npm run buyer:wallet");
    process.exit(1);
  }
  const signer = privateKeyToAccount(pk);
  const client = new x402Client();
  registerExactEvmScheme(client, { signer });
  const fetchWithPayment = wrapFetchWithPayment(fetch, client);

  console.log(`Buyer wallet: ${signer.address}`);
  console.log(`Target API:   ${API_BASE}`);

  let method = "POST";
  let url = "";
  let body = {};
  if (mode === "hkreg") {
    method = "GET";
    url = `${API_BASE}/v1/feeds/hk-reg?lang=en&limit=10`;
  } else if (mode === "sfc") {
    method = "GET";
    url = `${API_BASE}/v1/hk/sfc-crypto?query=${encodeURIComponent(argValue("--query", "OSL"))}`;
  } else if (mode === "hkex") {
    method = "GET";
    url = `${API_BASE}/v1/hkex/filings?stock=${encodeURIComponent(argValue("--stock", "0700"))}&limit=5`;
  } else if (mode === "ocr") {
    url = `${API_BASE}/v1/ocr/pdf`;
    body = {
      url: argValue("--url", "https://www1.hkexnews.hk/listedco/listconews/sehk/2026/1204/2026120401692.pdf"),
      max_pages: 3,
      force_vision: false,
    };
  } else if (mode === "raw") {
    url = `${API_BASE}/v1/wechat/raw`;
    body = {
      url: argValue("--url", "https://www.hkma.gov.hk/eng/news-and-media/press-releases/"),
    };
  } else if (mode === "search") {
    url = `${API_BASE}/v1/search/cn`;
    body = {
      query: argValue("--query", "HKMA stablecoin issuer licensing"),
      scope: "regulatory",
      max_results: 6,
    };
  } else if (mode === "extract") {
    url = `${API_BASE}/v1/extract`;
    body = {
      url: argValue("--url", "https://www.hkma.gov.hk/eng/news-and-media/press-releases/"),
      lang: "en",
      include_markdown: false,
    };
  } else if (mode === "factcheck") {
    url = `${API_BASE}/v1/factcheck`;
    body = {
      claim: argValue(
        "--claim",
        "Hong Kong Monetary Authority regulates fiat-referenced stablecoin issuers in Hong Kong"
      ),
      lang: "en",
    };
  } else if (mode === "deep") {
    url = `${API_BASE}/v1/research/deep`;
    body = {
      topic: argValue(
        "--topic",
        "Hong Kong fiat-referenced stablecoin licensing framework and bank pilots"
      ),
      lang: "en",
    };
  } else {
    console.error("Unknown --mode. Use: 402 | hkreg | raw | search | extract | factcheck | deep");
    process.exit(1);
  }

  console.log(`\nSending paid x402 ${method} ${url} ...`);
  const fetchOpts = method === "GET"
    ? { method: "GET" }
    : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const res = await fetchWithPayment(url, fetchOpts);
  const payResp =
    res.headers.get("payment-response") || res.headers.get("x-payment-response");
  console.log("HTTP Status:", res.status);
  if (payResp) {
    try {
      const parsed = JSON.parse(Buffer.from(payResp, "base64").toString("utf8"));
      console.log("x402 Settlement Receipt:", JSON.stringify(parsed, null, 2));
    } catch {
      console.log("x402 Payment Response Header:", payResp);
    }
  }
  const data = await res.json();
  console.log("\nResponse JSON:\n", JSON.stringify(data, null, 2));

  if (mode === "deep" && res.status === 202 && data.poll_path) {
    console.log("\nPolling async job until completion...");
    const pollUrl = `${API_BASE}${data.poll_path}`;
    for (let i = 0; i < 45; i++) {
      await new Promise((r) => setTimeout(r, 5000));
      const pRes = await fetch(pollUrl);
      const job = await pRes.json();
      console.log(`  [${i + 1}] status=${job.status} stage=${job.stage}`);
      if (job.status === "completed" || job.status === "failed") {
        console.log("\nFinal Job Result:\n", JSON.stringify(job, null, 2));
        break;
      }
    }
  }
}

if (mode === "402") {
  await test402Challenge();
} else {
  await runPaidCall();
}
