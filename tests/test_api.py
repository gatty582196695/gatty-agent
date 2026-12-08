"""Lightweight smoke & unit verification for GattyAgent x402 API."""
from __future__ import annotations

import sys
import urllib.request
import json

BASE = sys.argv[1] if len(sys.argv) > 1 else "https://api.gattycheng.cloud"


HEADERS = {"User-Agent": "GattyAgent-SmokeTest/1.0"}


def _get_json(path: str) -> dict:
    req = urllib.request.Request(f"{BASE}{path}", headers=HEADERS)
    with urllib.request.urlopen(req, timeout=15) as r:
        assert r.status == 200, f"Expected 200 for {path}, got {r.status}"
        return json.loads(r.read().decode("utf-8"))


def main() -> None:
    health = _get_json("/v1/health")
    assert health.get("ok") is True, f"Unhealthy: {health}"
    assert health.get("bazaar_discovery_enabled") is True
    assert health["upstream_ready"]["llm_configured"] is True
    assert health["upstream_ready"]["tavily_configured"] is True
    print("[PASS] /v1/health:", health["network"], health["pricing_usdc"])

    manifest = _get_json("/.well-known/x402.json")
    assert manifest.get("x402Version") == 2
    assert len(manifest.get("endpoints") or []) == 3
    print("[PASS] /.well-known/x402.json:", len(manifest["endpoints"]), "endpoints")

    samples = _get_json("/v1/samples")
    assert "POST /v1/extract" in samples["endpoints"]
    assert "POST /v1/factcheck" in samples["endpoints"]
    assert "POST /v1/research/deep" in samples["endpoints"]
    print("[PASS] /v1/samples verified")

    req_txt = urllib.request.Request(f"{BASE}/llms.txt", headers=HEADERS)
    with urllib.request.urlopen(req_txt, timeout=15) as r:
        txt = r.read().decode("utf-8")
        assert "GattyAgent" in txt and "/v1/extract" in txt
    print("[PASS] /llms.txt verified")

    # Verify all 3 paid routes return HTTP 402 with PAYMENT-REQUIRED header
    for path, body in (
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
