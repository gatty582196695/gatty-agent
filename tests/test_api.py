"""Lightweight smoke & protocol verification for GattyAgent x402 API, A2A Agent Card & Streamable HTTP MCP."""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "https://api.gattycheng.cloud"
HEADERS = {"User-Agent": "GattyAgent-SmokeTest/1.1"}


def _get_json(path: str) -> dict:
    req = urllib.request.Request(f"{BASE}{path}", headers=HEADERS)
    with urllib.request.urlopen(req, timeout=15) as r:
        assert r.status == 200, f"Expected 200 for {path}, got {r.status}"
        return json.loads(r.read().decode("utf-8"))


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
    # 1. /v1/health + live SLA telemetry
    health = _get_json("/v1/health")
    assert health.get("ok") is True, f"Unhealthy: {health}"
    assert health.get("bazaar_discovery_enabled") is True
    assert health.get("zero_charge_on_422") is True
    assert "POST /v1/wechat/raw" in health.get("pricing_usdc", {})
    assert isinstance(health.get("sla"), dict)
    assert "cache_ttl_seconds" in health["sla"]
    assert health["upstream_ready"]["llm_configured"] is True
    assert health["upstream_ready"]["tavily_configured"] is True
    print("[PASS] /v1/health:", health["network"], health["pricing_usdc"], "sla_total=", health["sla"]["total_requests"])

    # 2. /.well-known/x402.json + alias /.well-known/x402
    manifest = _get_json("/.well-known/x402.json")
    assert manifest.get("x402Version") == 2
    assert len(manifest.get("endpoints") or []) == 4
    assert manifest.get("mcp_endpoint") == f"{BASE}/mcp" or manifest.get("mcp_endpoint", "").endswith("/mcp")
    assert isinstance(manifest.get("sla"), dict)
    alias = _get_json("/.well-known/x402")
    assert alias.get("x402Version") == 2
    print("[PASS] /.well-known/x402.json + alias:", len(manifest["endpoints"]), "endpoints")

    # 3. Google A2A Agent Card (/.well-known/agent.json & /.well-known/agent-card.json)
    card = _get_json("/.well-known/agent.json")
    assert card.get("name") == "GattyAgent"
    assert len(card.get("skills") or []) == 4
    assert card["extensions"]["x402"]["zeroChargeOn422"] is True
    card_alias = _get_json("/.well-known/agent-card.json")
    assert card_alias.get("name") == "GattyAgent"
    print("[PASS] /.well-known/agent.json + agent-card.json (A2A):", len(card["skills"]), "skills")

    # 4. /v1/samples + /llms.txt
    samples = _get_json("/v1/samples")
    for k in ("POST /v1/wechat/raw", "POST /v1/extract", "POST /v1/factcheck", "POST /v1/research/deep"):
        assert k in samples["endpoints"], f"Missing sample for {k}"
    print("[PASS] /v1/samples verified (4 endpoints)")

    req_txt = urllib.request.Request(f"{BASE}/llms.txt", headers=HEADERS)
    with urllib.request.urlopen(req_txt, timeout=15) as r:
        txt = r.read().decode("utf-8")
        assert "GattyAgent" in txt and "/v1/wechat/raw" in txt and "/mcp" in txt and "agent.json" in txt
    print("[PASS] /llms.txt verified")

    # 5. Remote Streamable HTTP MCP (/mcp)
    mcp_info = _get_json("/mcp")
    assert mcp_info.get("transport") == "streamable-http"
    st, hdrs, init_res = _post_json(
        "/mcp",
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "smoke-test", "version": "1.0"},
            },
        },
    )
    assert st == 200 and init_res["result"]["serverInfo"]["name"] == "gatty-agent-mcp"
    st, _, notif_res = _post_json(
        "/mcp",
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert st == 202
    st, _, list_res = _post_json(
        "/mcp",
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    )
    tools = [t["name"] for t in list_res["result"]["tools"]]
    assert "gatty_preview_samples" in tools and "gatty_raw_extract" in tools and len(tools) == 6
    st, _, free_call = _post_json(
        "/mcp",
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "gatty_preview_samples", "arguments": {}},
        },
    )
    assert st == 200 and free_call["result"]["isError"] is False
    st, _, unpaid_call = _post_json(
        "/mcp",
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "gatty_raw_extract", "arguments": {"url": "https://example.com"}},
        },
    )
    assert st == 200 and unpaid_call["result"]["isError"] is True
    assert unpaid_call["result"]["_meta"]["x402/payment-required"]["x402Version"] == 2
    print("[PASS] POST /mcp Streamable HTTP verified (initialize, 202 notify, 6 tools, free call, x402 challenge)")

    # 6. Verify all 4 paid routes return HTTP 402 with PAYMENT-REQUIRED header
    for path, body in (
        ("/v1/wechat/raw", {"url": "https://example.com"}),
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

    print("\nALL SMOKE TESTS PASSED!")


if __name__ == "__main__":
    main()
