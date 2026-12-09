"""Smoke & protocol verification for GattyAgent v1.3 (9 paid endpoints, dual GET/POST search, 11 MCP tools, 9 A2A skills)."""
from __future__ import annotations

import base64
import json
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "https://api.gattycheng.cloud"
HEADERS = {"User-Agent": "GattyAgent-SmokeTest/1.3"}


def _get_json(path: str) -> dict:
    req = urllib.request.Request(f"{BASE}{path}", headers=HEADERS)
    with urllib.request.urlopen(req, timeout=15) as r:
        assert r.status == 200, f"Expected 200 for {path}, got {r.status}"
        return json.loads(r.read().decode("utf-8"))


def _get_text(path: str) -> str:
    req = urllib.request.Request(f"{BASE}{path}", headers=HEADERS)
    with urllib.request.urlopen(req, timeout=15) as r:
        assert r.status == 200, f"Expected 200 for {path}, got {r.status}"
        return r.read().decode("utf-8")


def _post_json(path: str, payload: dict) -> tuple[int, dict, dict]:
    req = urllib.request.Request(
        f"{BASE}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={**HEADERS, "Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        raw = r.read().decode("utf-8")
        return r.status, dict(r.headers), (json.loads(raw) if raw.strip() else {})


def _expect_402(method: str, path: str, body: dict | None = None, check_bazaar_meta: bool = True) -> None:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = {**HEADERS, "Origin": "https://agentic.market", **({"Content-Type": "application/json"} if body is not None else {})}
    req = urllib.request.Request(f"{BASE}{path}", data=data, headers=hdrs, method=method)
    try:
        urllib.request.urlopen(req, timeout=15)
        raise AssertionError(f"Expected HTTP 402 for {method} {path}, got 200!")
    except urllib.error.HTTPError as err:
        assert err.code == 402, f"Expected 402 for {method} {path}, got {err.code}"
        raw_pr = err.headers.get("PAYMENT-REQUIRED")
        assert raw_pr, f"Missing PAYMENT-REQUIRED header for {method} {path}"
        assert err.headers.get("Access-Control-Allow-Origin") == "*", f"Missing CORS header on 402 for {method} {path}"
        if check_bazaar_meta:
            padded = raw_pr + "=" * (-len(raw_pr) % 4)
            decoded = json.loads(base64.b64decode(padded).decode("utf-8"))
            res = decoded.get("resource") or {}
            assert res.get("serviceName") == "GattyAgent", f"Missing serviceName on {method} {path}: {res}"
            tags = res.get("tags") or []
            assert 1 <= len(tags) <= 5, f"Expected 1..5 Bazaar tags on {method} {path}, got {tags}"
            assert str(res.get("iconUrl") or "").startswith("https://"), f"Missing iconUrl on {method} {path}: {res}"
        print(f"[PASS] {method} {path} -> HTTP 402 + CORS + Bazaar metadata (GattyAgent, tags={tags if check_bazaar_meta else 'skip'})")


def main() -> None:
    # 1. Crawler & discovery files
    robots = _get_text("/robots.txt")
    assert "User-agent: *" in robots and "Allow: /" in robots
    assert "<svg" in _get_text("/favicon.ico")
    glama = _get_json("/.well-known/glama.json")
    assert "gatty582196695" in (glama.get("maintainers") or [])
    payto = _get_json("/.well-known/x402-payto.json")
    assert payto.get("payTo", "").lower().startswith("0xe843") and payto.get("x402Version") == 2
    print("[PASS] /robots.txt, /favicon.ico, /.well-known/glama.json, /.well-known/x402-payto.json")

    # 2. /v1/health
    health = _get_json("/v1/health")
    assert health.get("ok") is True and health.get("version") == "1.3.0"
    assert health.get("sha256_provenance") is True and health.get("zero_charge_on_422") is True
    for ep in (
        "GET /v1/feeds/hk-reg",
        "GET /v1/hk/sfc-crypto",
        "POST /v1/wechat/raw",
        "GET /v1/hkex/filings",
        "POST /v1/search/cn",
        "GET /v1/search/cn",
        "POST /v1/ocr/pdf",
        "POST /v1/extract",
        "POST /v1/factcheck",
        "POST /v1/research/deep",
    ):
        assert ep in health.get("pricing_usdc", {}), f"Missing {ep} in pricing_usdc"
    print("[PASS] /v1/health:", health["version"], health["network"], "alerts=", health["upstream_ready"]["alerts_configured"])

    # 3. /.well-known/x402.json + alias
    manifest = _get_json("/.well-known/x402.json")
    assert manifest.get("x402Version") == 2 and len(manifest.get("endpoints") or []) == 9
    assert _get_json("/.well-known/x402").get("x402Version") == 2
    print("[PASS] /.well-known/x402.json + alias: 9 endpoints")

    # 4. A2A Agent Card
    card = _get_json("/.well-known/agent.json")
    assert card.get("name") == "GattyAgent" and len(card.get("skills") or []) == 9
    assert _get_json("/.well-known/agent-card.json").get("name") == "GattyAgent"
    print("[PASS] /.well-known/agent.json + agent-card.json (A2A): 9 skills")

    # 5. Samples + llms.txt
    samples = _get_json("/v1/samples")
    assert len(samples.get("endpoints") or {}) == 9
    txt = _get_text("/llms.txt")
    assert "/v1/hk/sfc-crypto" in txt and "/v1/hkex/filings" in txt and "/v1/ocr/pdf" in txt
    print("[PASS] /v1/samples (9 endpoints) + /llms.txt")

    # 6. Remote Streamable HTTP MCP (/mcp)
    assert _get_json("/mcp").get("transport") == "streamable-http"
    st, _, init_res = _post_json(
        "/mcp",
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "1.3"}}},
    )
    assert st == 200 and init_res["result"]["serverInfo"]["version"] == "1.3.0"
    st, _, _ = _post_json("/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert st == 202
    st, _, list_res = _post_json("/mcp", {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    tools = [t["name"] for t in list_res["result"]["tools"]]
    assert len(tools) == 11 and "gatty_sfc_crypto_compliance" in tools and "gatty_hkex_filings" in tools and "gatty_ocr_pdf" in tools
    for rid, tname, args in (
        (3, "gatty_sfc_crypto_compliance", {"query": "OSL"}),
        (4, "gatty_hkex_filings", {"stock": "0700"}),
        (5, "gatty_ocr_pdf", {"url": "https://example.com/test.pdf"}),
    ):
        st, _, unpaid = _post_json("/mcp", {"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": {"name": tname, "arguments": args}})
        assert st == 200 and unpaid["result"]["isError"] is True
        assert unpaid["result"]["_meta"]["x402/payment-required"]["x402Version"] == 2
    print("[PASS] POST /mcp Streamable HTTP (11 tools + x402 challenges for SFC, HKEX, OCR)")

    # 7. Verify ALL paid routes (including GET /v1/search/cn) return HTTP 402 + Bazaar tags/serviceName
    _expect_402("GET", "/v1/feeds/hk-reg?lang=en&limit=5")
    _expect_402("GET", "/v1/hk/sfc-crypto?query=OSL")
    _expect_402("GET", "/v1/hkex/filings?stock=0700&limit=5")
    _expect_402("GET", "/v1/search/cn?query=HKMA+stablecoin")
    _expect_402("POST", "/v1/wechat/raw", {"url": "https://example.com"})
    _expect_402("POST", "/v1/search/cn", {"query": "HKMA stablecoin"})
    _expect_402("POST", "/v1/ocr/pdf", {"url": "https://example.com/a.pdf"})
    _expect_402("POST", "/v1/extract", {"url": "https://example.com"})
    _expect_402("POST", "/v1/factcheck", {"claim": "Hong Kong Monetary Authority regulates banks"})
    _expect_402("POST", "/v1/research/deep", {"topic": "Hong Kong stablecoin rules"})

    # 8. Security hardening checks: path-bypass guards + /mcp batch cap
    _expect_402("GET", "/v1/feeds/hk-reg/", check_bazaar_meta=False)
    _expect_402("GET", "//v1/feeds/hk-reg", check_bazaar_meta=False)
    _expect_402("POST", "/v1/wechat/%72aw", {"url": "https://example.com"}, check_bazaar_meta=False)
    oversized_batch = [{"jsonrpc": "2.0", "id": i, "method": "ping"} for i in range(15)]
    req = urllib.request.Request(
        f"{BASE}/mcp",
        data=json.dumps(oversized_batch).encode("utf-8"),
        headers={**HEADERS, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=15)
        raise AssertionError("Expected HTTP 400 for oversized /mcp batch!")
    except urllib.error.HTTPError as err:
        assert err.code == 400, f"Expected 400 for oversized /mcp batch, got {err.code}"
        print("[PASS] POST /mcp batch cap (>10) -> HTTP 400 rejected")

    print("\nALL v1.3 SECURITY + BAZAAR SMOKE TESTS PASSED!")


if __name__ == "__main__":
    main()
