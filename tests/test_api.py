"""Lightweight smoke & protocol verification for GattyAgent v1.2 x402 API, Crawler Manifests, A2A & Streamable HTTP MCP."""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "https://api.gattycheng.cloud"
HEADERS = {"User-Agent": "GattyAgent-SmokeTest/1.2"}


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


def main() -> None:
    # 1. Crawler discovery files (robots.txt, glama.json, x402-payto.json, favicon.ico)
    robots = _get_text("/robots.txt")
    assert "User-agent: *" in robots and "Allow: /" in robots
    fav = _get_text("/favicon.ico")
    assert "<svg" in fav
    glama = _get_json("/.well-known/glama.json")
    assert "gatty582196695" in (glama.get("maintainers") or [])
    payto = _get_json("/.well-known/x402-payto.json")
    assert payto.get("payTo", "").lower().startswith("0xe843") and payto.get("x402Version") == 2
    print("[PASS] /robots.txt, /favicon.ico, /.well-known/glama.json, /.well-known/x402-payto.json verified")

    # 2. /v1/health + live SLA telemetry
    health = _get_json("/v1/health")
    assert health.get("ok") is True, f"Unhealthy: {health}"
    assert health.get("bazaar_discovery_enabled") is True
    assert health.get("zero_charge_on_422") is True
    for ep in ("GET /v1/feeds/hk-reg", "POST /v1/wechat/raw", "POST /v1/search/cn", "POST /v1/extract", "POST /v1/factcheck", "POST /v1/research/deep"):
        assert ep in health.get("pricing_usdc", {}), f"Missing {ep} in pricing_usdc"
    assert isinstance(health.get("sla"), dict)
    print("[PASS] /v1/health:", health["version"], health["network"], len(health["pricing_usdc"]), "paid endpoints")

    # 3. /.well-known/x402.json + alias
    manifest = _get_json("/.well-known/x402.json")
    assert manifest.get("x402Version") == 2
    assert len(manifest.get("endpoints") or []) == 6
    alias = _get_json("/.well-known/x402")
    assert alias.get("x402Version") == 2
    print("[PASS] /.well-known/x402.json + alias: 6 endpoints")

    # 4. Google A2A Agent Card
    card = _get_json("/.well-known/agent.json")
    assert card.get("name") == "GattyAgent"
    assert len(card.get("skills") or []) == 6
    card_alias = _get_json("/.well-known/agent-card.json")
    assert card_alias.get("name") == "GattyAgent"
    print("[PASS] /.well-known/agent.json + agent-card.json (A2A): 6 skills")

    # 5. /v1/samples + /llms.txt
    samples = _get_json("/v1/samples")
    for k in (
        "GET /v1/feeds/hk-reg",
        "POST /v1/wechat/raw",
        "POST /v1/search/cn",
        "POST /v1/extract",
        "POST /v1/factcheck",
        "POST /v1/research/deep",
    ):
        assert k in samples["endpoints"], f"Missing sample for {k}"
    txt = _get_text("/llms.txt")
    assert "GattyAgent" in txt and "/v1/feeds/hk-reg" in txt and "/v1/search/cn" in txt
    print("[PASS] /v1/samples (6 endpoints) + /llms.txt verified")

    # 6. Remote Streamable HTTP MCP (/mcp)
    mcp_info = _get_json("/mcp")
    assert mcp_info.get("transport") == "streamable-http"
    st, _, init_res = _post_json(
        "/mcp",
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "smoke-test", "version": "1.2"},
            },
        },
    )
    assert st == 200 and init_res["result"]["serverInfo"]["name"] == "gatty-agent-mcp"
    st, _, _ = _post_json("/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert st == 202
    st, _, list_res = _post_json("/mcp", {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    tools = [t["name"] for t in list_res["result"]["tools"]]
    assert len(tools) == 8 and "gatty_hk_regulatory_feed" in tools and "gatty_search_cn" in tools
    st, _, free_call = _post_json(
        "/mcp",
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "gatty_preview_samples", "arguments": {}}},
    )
    assert st == 200 and free_call["result"]["isError"] is False
    # Test unpaid x402 challenge on both GET and POST MCP paid tools
    for rid, tname, args in (
        (4, "gatty_hk_regulatory_feed", {"limit": 5}),
        (5, "gatty_search_cn", {"query": "HKMA stablecoin"}),
    ):
        st, _, unpaid = _post_json(
            "/mcp",
            {"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": {"name": tname, "arguments": args}},
        )
        assert st == 200 and unpaid["result"]["isError"] is True
        assert unpaid["result"]["_meta"]["x402/payment-required"]["x402Version"] == 2
    print("[PASS] POST /mcp Streamable HTTP verified (8 tools, free preview, GET & POST x402 challenges)")

    # 7. Verify all 6 paid routes return HTTP 402 with PAYMENT-REQUIRED header
    # GET /v1/feeds/hk-reg
    req_get = urllib.request.Request(f"{BASE}/v1/feeds/hk-reg?lang=en&limit=5", headers=HEADERS, method="GET")
    try:
        urllib.request.urlopen(req_get, timeout=15)
        raise AssertionError("Expected HTTP 402 for GET /v1/feeds/hk-reg, got 200!")
    except urllib.error.HTTPError as err:
        assert err.code == 402, f"Expected 402 for GET /v1/feeds/hk-reg, got {err.code}"
        assert err.headers.get("PAYMENT-REQUIRED"), "Missing PAYMENT-REQUIRED header for GET /v1/feeds/hk-reg"
        print("[PASS] GET /v1/feeds/hk-reg -> HTTP 402 + PAYMENT-REQUIRED header")

    for path, body in (
        ("/v1/wechat/raw", {"url": "https://example.com"}),
        ("/v1/search/cn", {"query": "HKMA stablecoin"}),
        ("/v1/extract", {"url": "https://example.com"}),
        ("/v1/factcheck", {"claim": "Hong Kong Monetary Authority regulates banks"}),
        ("/v1/research/deep", {"topic": "Hong Kong stablecoin rules"}),
    ):
        req = urllib.request.Request(
            f"{BASE}{path}",
            data=json.dumps(body).encode("utf-8"),
            headers={**HEADERS, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=15)
            raise AssertionError(f"Expected HTTP 402 for {path}, got 200!")
        except urllib.error.HTTPError as err:
            assert err.code == 402, f"Expected 402 for {path}, got {err.code}"
            assert err.headers.get("PAYMENT-REQUIRED"), f"Missing PAYMENT-REQUIRED header for {path}"
            print(f"[PASS] POST {path} -> HTTP 402 + PAYMENT-REQUIRED header")

    print("\nALL v1.2 SMOKE TESTS PASSED!")


if __name__ == "__main__":
    main()
