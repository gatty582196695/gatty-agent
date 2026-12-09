from __future__ import annotations

SAMPLES = {
    "description": "Free real-schema preview payloads for all 9 GattyAgent x402 endpoints ($0.003-$0.15 Base Mainnet USDC) so AI agents can inspect exact output contracts before paying. Failures return HTTP 422 with $0.00 settled.",
    "endpoints": {
        "GET /v1/feeds/hk-reg": {
            "price_usd": "$0.003",
            "sample_request": {
                "query_params": "sources=all&lang=en&limit=10&keyword=",
            },
            "sample_response": {
                "sources": ["hkma", "hkma_circulars", "sfc", "hkex"],
                "lang": "en",
                "keyword": "",
                "count": 2,
                "items": [
                    {
                        "regulator": "HKMA",
                        "feed_type": "circular",
                        "source_key": "hkma_circulars",
                        "title": "Circular on Offshore RMB 7-day Liquidity Tender Facility",
                        "url": "https://brdr.hkma.gov.hk/eng/doc-ldg/current/20261202-2-EN",
                        "published_at": "2026-12-07T00:00:00+08:00",
                        "summary": "HKMA operational circular detailing offshore RMB liquidity tender rules.",
                    },
                    {
                        "regulator": "HKEX",
                        "feed_type": "news_release",
                        "source_key": "hkex",
                        "title": "HKEX to Launch RMB Gold Futures with Shanghai Gold Exchange",
                        "url": "https://www.hkex.com.hk/News/News-Release/2026/261207news?sc_lang=en",
                        "published_at": "2026-12-07T15:44:00+08:00",
                        "summary": "HKEX announces launch of physically settled RMB gold futures.",
                    },
                ],
                "fetched_at_utc": "2026-12-09T03:00:00+00:00",
                "content_sha256": "example-sha256-digest",
                "cached": False,
                "cache_ttl_seconds": 600,
                "elapsed_seconds": 0.48,
            },
        },
        "GET /v1/hk/sfc-crypto": {
            "price_usd": "$0.005",
            "sample_request": {
                "query_params": "query=OSL&category=all",
            },
            "sample_response": {
                "mode": "lookup",
                "query": "OSL",
                "verdict": "licensed",
                "total_matches": 1,
                "matches": {
                    "licensed": [
                        {
                            "ce_reference": "BPJ213",
                            "operator_en": "OSL Digital Securities Limited",
                            "operator_zh": "OSL數字證券有限公司",
                            "platform_name": "OSL Exchange",
                            "licence_date": "15/12/2020",
                            "status": "licensed",
                        }
                    ],
                    "applicants": [],
                    "closing_down": [],
                    "removed_applicants": [],
                    "suspicious_platforms": [],
                },
                "jurisdiction": "Hong Kong (SFC)",
                "fetched_at_utc": "2026-12-09T03:00:00+00:00",
                "content_sha256": "example-sha256-digest",
                "cached": False,
            },
        },
        "POST /v1/wechat/raw": {
            "price_usd": "$0.008",
            "sample_request": {
                "url": "https://mp.weixin.qq.com/s/example-hkma-circular",
                "ocr_images": False,
            },
            "sample_response": {
                "url": "https://mp.weixin.qq.com/s/example-hkma-circular",
                "source_type": "wechat",
                "extraction_method": "direct_wechat",
                "title": "HKMA Updates AML Transaction Monitoring Guidance for Authorized Institutions",
                "publisher": "HK Financial Regulatory Brief (WeChat)",
                "published_at": "2026-11-06",
                "clean_text": "The Hong Kong Monetary Authority expanded thematic AML reviews across 12 authorized institutions...",
                "char_count": 3840,
                "fetched_at_utc": "2026-12-09T03:00:00+00:00",
                "content_sha256": "example-sha256-digest",
                "cached": False,
                "elapsed_seconds": 0.92,
            },
        },
        "GET /v1/hkex/filings": {
            "price_usd": "$0.005",
            "sample_request": {
                "query_params": "stock=0700&days=90&limit=10&lang=en",
            },
            "sample_response": {
                "stock_code": "00700",
                "ticker_hk": "0700.HK",
                "stock_name": "TENCENT",
                "hkex_stock_id": 7609,
                "lang": "en",
                "window_days": 90,
                "count": 2,
                "filings": [
                    {
                        "published_at": "18/11/2026 16:30",
                        "title": "ANNOUNCEMENT OF THE RESULTS FOR THE THREE AND NINE MONTHS ENDED 30 SEPTEMBER 2026",
                        "file_type": "PDF",
                        "file_size": "520KB",
                        "pdf_url": "https://www1.hkexnews.hk/listedco/listconews/sehk/2026/1118/2026111800448.pdf",
                    }
                ],
                "fetched_at_utc": "2026-12-09T03:00:00+00:00",
                "content_sha256": "example-sha256-digest",
                "next_step_hint": "Pass any filing pdf_url to POST /v1/ocr/pdf ($0.015) for clean Markdown/table OCR or POST /v1/extract ($0.03) for structured financial intelligence JSON.",
            },
        },
        "POST /v1/search/cn": {
            "price_usd": "$0.01",
            "sample_request": {
                "query": "HKMA stablecoin issuer licensing rules",
                "scope": "regulatory",
                "time_range": "month",
                "max_results": 6,
            },
            "sample_response": {
                "query": "HKMA stablecoin issuer licensing rules",
                "queries_executed": [
                    "HKMA stablecoin issuer licensing rules",
                    "HKMA stablecoin issuer licensing rules 香港金管局 稳定币 牌照 发牌",
                ],
                "bilingual_expanded": True,
                "scope": "regulatory",
                "time_range": "month",
                "count": 2,
                "results": [
                    {
                        "rank": 1,
                        "title": "HKMA Regulatory Regime for Stablecoin Issuers",
                        "url": "https://www.hkma.gov.hk/eng/key-functions/international-financial-centre/stablecoin-issuers/",
                        "domain": "hkma.gov.hk",
                        "published_date": "2026-11-18",
                        "snippet": "Overview of Hong Kong's statutory licensing regime for fiat-referenced stablecoin issuers...",
                        "score": 0.9412,
                    }
                ],
                "fetched_at_utc": "2026-12-09T03:00:00+00:00",
                "content_sha256": "example-sha256-digest",
                "cached": False,
                "elapsed_seconds": 1.18,
            },
        },
        "POST /v1/ocr/pdf": {
            "price_usd": "$0.015",
            "sample_request": {
                "url": "https://www1.hkexnews.hk/listedco/listconews/sehk/2026/1118/2026111800448.pdf",
                "max_pages": 6,
                "force_vision": False,
            },
            "sample_response": {
                "url": "https://www1.hkexnews.hk/listedco/listconews/sehk/2026/1118/2026111800448.pdf",
                "filename": "2026111800448.pdf",
                "page_count": 32,
                "pages_processed": 6,
                "extraction_method": "glm_vision_ocr",
                "markdown": "## Page 1\n\nTencent Holdings Limited — Third Quarter Results Announcement...",
                "char_count": 9420,
                "fetched_at_utc": "2026-12-09T03:00:00+00:00",
                "content_sha256": "example-sha256-digest",
                "cached": False,
                "elapsed_seconds": 3.45,
            },
        },
        "POST /v1/extract": {
            "price_usd": "$0.03",
            "sample_request": {
                "url": "https://mp.weixin.qq.com/s/example-hkma-circular",
                "lang": "en",
                "include_markdown": True,
            },
            "sample_response": {
                "url": "https://mp.weixin.qq.com/s/example-hkma-circular",
                "source_type": "wechat",
                "extraction_method": "direct_wechat",
                "title": "HKMA Updates AML Transaction Monitoring Guidance for Authorized Institutions",
                "publisher": "HK Financial Regulatory Brief (WeChat)",
                "published_at": "2026-11-06",
                "category": "regulatory",
                "summary": "The Hong Kong Monetary Authority expanded thematic AML reviews across 12 authorized institutions and tightened Suspicious Transaction Report (STR) filing timelines from 7 to 5 business days.",
                "key_facts": [
                    "Thematic AML inspection scope expanded to 12 licensed banks in Hong Kong.",
                    "Transaction monitoring models require quarterly back-testing and audit retention.",
                    "STR submission window tightened from 7 business days to 5 business days.",
                ],
                "entities": ["HKMA", "Hong Kong Association of Banks"],
                "implications": "Licensed institutions face immediate compliance system upgrades and tighter reporting SLAs.",
                "char_count": 3840,
                "cached": False,
                "elapsed_seconds": 4.2,
                "clean_text": "# HKMA Updates AML Transaction Monitoring Guidance...",
            },
        },
        "POST /v1/factcheck": {
            "price_usd": "$0.05",
            "sample_request": {
                "claim": "Hong Kong SFC granted new licensed stablecoin issuer approvals in Q4 2026",
                "lang": "en",
                "time_range": "month",
            },
            "sample_response": {
                "claim": "Hong Kong SFC granted new licensed stablecoin issuer approvals in Q4 2026",
                "verdict": "conflicting",
                "confidence": 0.86,
                "summary": "Fiat-referenced stablecoin issuer licensing in Hong Kong is regulated by the HKMA (not the SFC), while the SFC oversees virtual asset trading platforms (VATPs).",
                "supporting_evidence": [
                    {
                        "fact": "Hong Kong progressed its fiat-referenced stablecoin issuer sandbox and licensing framework in 2026.",
                        "date": "2026-10-29",
                        "source_index": 1,
                    }
                ],
                "conflicting_evidence": [
                    {
                        "fact": "The licensing authority for stablecoin issuers is the HKMA under the Stablecoins Ordinance, whereas SFC licenses VATPs.",
                        "date": "2026-10-29",
                        "source_index": 2,
                    }
                ],
                "timeline": [
                    {
                        "date": "2026-10-29",
                        "event": "HKMA published updated reserve attestation rules for stablecoin issuers.",
                        "source_index": 1,
                    }
                ],
                "sources": [
                    {
                        "index": 1,
                        "title": "HKMA Stablecoin Reserve Transparency Circular",
                        "url": "https://www.hkma.gov.hk/eng/news-and-media/",
                        "domain": "hkma.gov.hk",
                        "published_date": "2026-10-29",
                        "full_text_read": True,
                    }
                ],
            },
        },
        "POST /v1/research/deep": {
            "price_usd": "$0.15",
            "sample_request": {
                "topic": "Hong Kong Stablecoin Licensing & Institutional Adoption Landscape 2026",
                "focus": "Licensed applicants, HKMA reserve rules, and cross-border bank pilots",
                "lang": "en",
            },
            "sample_submit_response_202": {
                "job_id": "job_a1b2c3d4e5f67890",
                "read_token": "example-secret-read-token",
                "status": "queued",
                "poll_url": "https://api.gattycheng.cloud/v1/jobs/job_a1b2c3d4e5f67890?token=example-secret-read-token",
                "estimated_seconds": "45-180",
            },
            "sample_completed_job_result": {
                "title": "Hong Kong Stablecoin Licensing & Institutional Adoption Dossier (2026)",
                "executive_summary": "Institutional synthesis covering 10+ primary regulatory circulars, Chinese/HK financial press, and bank pilot disclosures...",
                "key_findings": [
                    {
                        "headline": "Reserve Attestation Rules Tightened",
                        "detail": "Monthly reserve reports require independent third-party countersignature and full high-quality liquid asset backing.",
                        "source_indices": [1, 3],
                    }
                ],
                "chronological_timeline": [],
                "quantitative_data_points": [],
                "stakeholder_positions": [],
                "contradictions_and_gaps": [],
                "actionable_implications": [],
                "sources": [],
            },
        },
    },
}
