from __future__ import annotations

import re
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .config import settings
from .extractor import extract_pdf_markdown, extract_url
from .hk_data import sha256_payload, utc_now_iso
from .jobs import job_store
from .llm import chat_json
from .search import multi_source_gather, tavily_search
from .telemetry import normalize_url_for_cache, url_cache

# Zero-latency EN -> ZH financial, regulatory, crypto & tech bilingual expansion dictionary
_EN_ZH_TERMS: tuple[tuple[str, str], ...] = (
    ("hkma", "香港金管局"),
    ("sfc", "香港证监会"),
    ("hkex", "港交所"),
    ("csrc", "中国证监会"),
    ("pboc", "中国人民银行"),
    ("stablecoin", "稳定币"),
    ("vatp", "虚拟资产交易平台"),
    ("crypto", "虚拟资产 加密货币"),
    ("bitcoin", "比特币"),
    ("etf", "ETF 交易所买卖基金"),
    ("tencent", "腾讯"),
    ("alibaba", "阿里巴巴"),
    ("meituan", "美团"),
    ("xiaomi", "小米"),
    ("byd", "比亚迪"),
    ("baidu", "百度"),
    ("jd.com", "京东"),
    ("pinduoduo", "拼多多"),
    ("huawei", "华为"),
    ("smic", "中芯国际"),
    ("catl", "宁德时代"),
    ("deepseek", "DeepSeek 深度求索"),
    ("wechat", "微信公众号"),
    ("hsbc", "汇丰"),
    ("earnings", "财报 业绩"),
    ("results", "业绩 公告"),
    ("dividend", "派息 分红"),
    ("buyback", "回购"),
    ("ipo", "上市 招股"),
    ("rate cut", "降息"),
    ("stimulus", "刺激政策"),
    ("tariff", "关税"),
    ("rmb", "人民币"),
    ("cnh", "离岸人民币"),
    ("aml", "反洗钱"),
    ("sanctions", "制裁"),
    ("licensing", "牌照 发牌"),
    ("regulation", "监管 政策"),
    ("semiconductor", "半导体 芯片"),
)


def _build_bilingual_zh_query(clean_q: str) -> str:
    """If the query is ASCII/English and matches Greater China finance/tech terms, build a complementary ZH search query."""
    if any("\u4e00" <= ch <= "\u9fff" for ch in clean_q):
        return ""
    low = clean_q.lower()
    zh_hits: list[str] = []
    for en_term, zh_term in _EN_ZH_TERMS:
        if re.search(rf"(?<![a-z0-9]){re.escape(en_term)}(?![a-z0-9])", low):
            if zh_term not in zh_hits:
                zh_hits.append(zh_term)
        if len(zh_hits) >= 4:
            break
    if not zh_hits:
        return ""
    return f"{clean_q} {' '.join(zh_hits)}"

DISCLAIMER = (
    "Informational and research intelligence only; not licensed financial, legal, "
    "or investment advice. Verify primary regulatory filings before acting."
)


def _lang_instruction(lang: str) -> str:
    code = (lang or "en").strip().lower()
    if code.startswith("zh"):
        return "Write all summary, facts, findings, and analysis fields in clear Chinese (Simplified or Traditional matching the input)."
    if code == "bilingual":
        return "Write primary fields in concise English with key Chinese proper nouns/terms preserved in parentheses."
    return "Write all summary, facts, findings, and analysis fields in crisp, institutional English (preserve original Chinese entity names in parentheses where helpful)."


def _format_evidence_pack(items: list[dict[str, Any]], max_chars: int = 18000) -> str:
    blocks: list[str] = []
    total = 0
    for idx, it in enumerate(items, 1):
        body = (it.get("full_text") or it.get("content") or "").strip()
        block = (
            f"[{idx}] Title: {it.get('title') or 'Untitled'}\n"
            f"URL: {it.get('url')}\n"
            f"Domain: {it.get('domain') or ''} | Date: {it.get('published_date') or 'unknown'}\n"
            f"Excerpt:\n{body[:2800]}\n"
        )
        if total + len(block) > max_chars and blocks:
            break
        blocks.append(block)
        total += len(block)
    return "\n---\n".join(blocks)


def run_raw_extract(url: str, *, ocr_images: bool = False) -> dict[str, Any]:
    """$0.008 endpoint: Pure ultra-fast WeChat (mp.weixin.qq.com), China/HK web, and PDF clean text + metadata (optional embedded image Vision OCR, 10-min cache)."""
    t0 = time.time()
    norm = normalize_url_for_cache(url)
    cache_key = ("raw", norm, bool(ocr_images))
    cached_hit = url_cache.get(cache_key)
    if cached_hit is not None:
        cached_hit["cached"] = True
        cached_hit["elapsed_seconds"] = round(time.time() - t0, 3)
        return cached_hit

    raw = extract_url(url, allow_jina_fallback=True, ocr_images=bool(ocr_images))
    if not raw.get("ok"):
        raise ValueError(raw.get("error") or "Extraction failed")

    article_text = raw["text"]
    out: dict[str, Any] = {
        "url": raw.get("url"),
        "primary_source_url": raw.get("url"),
        "source_type": raw.get("source_type"),
        "extraction_method": raw.get("method"),
        "title": raw.get("title") or "",
        "publisher": raw.get("publisher") or "",
        "published_at": raw.get("published_at") or "",
        "clean_text": article_text,
        "char_count": len(article_text),
        "fetched_at_utc": utc_now_iso(),
        "content_sha256": sha256_payload({"url": raw.get("url"), "text": article_text, "image_ocr_text": raw.get("image_ocr_text", "")}),
        "cached": False,
        "elapsed_seconds": round(time.time() - t0, 2),
    }
    if ocr_images:
        out["image_ocr_text"] = raw.get("image_ocr_text") or ""
        out["images_processed"] = int(raw.get("images_processed") or 0)
    url_cache.set(cache_key, out)
    return out


def run_ocr_pdf(
    url: str,
    *,
    max_pages: int = 8,
    force_vision: bool = False,
) -> dict[str, Any]:
    """$0.015 endpoint: Pure high-accuracy Scanned Chinese/English/Table PDF -> Clean Markdown OCR (no LLM summary markup, 10-min cache, 422 = $0)."""
    t0 = time.time()
    norm = normalize_url_for_cache(url)
    clamped_pages = max(1, min(int(max_pages or 8), 15))
    cache_key = ("ocr_pdf", norm, clamped_pages, bool(force_vision))
    cached_hit = url_cache.get(cache_key)
    if cached_hit is not None:
        cached_hit["cached"] = True
        cached_hit["elapsed_seconds"] = round(time.time() - t0, 3)
        return cached_hit

    res = extract_pdf_markdown(url, max_pages=clamped_pages, force_vision=bool(force_vision))
    md = res["markdown"]
    out: dict[str, Any] = {
        "url": res["url"],
        "primary_source_url": res["url"],
        "filename": res["filename"],
        "page_count": res["page_count"],
        "pages_processed": res["pages_processed"],
        "extraction_method": res["extraction_method"],
        "markdown": md,
        "char_count": len(md),
        "fetched_at_utc": utc_now_iso(),
        "content_sha256": sha256_payload({"url": res["url"], "markdown": md}),
        "cached": False,
        "cache_ttl_seconds": url_cache.ttl_seconds,
        "elapsed_seconds": round(time.time() - t0, 2),
    }
    url_cache.set(cache_key, out)
    return out


def run_search_cn(
    query: str,
    *,
    scope: str = "all",
    time_range: str = "",
    max_results: int = 8,
) -> dict[str, Any]:
    """$0.01 endpoint: True bilingual EN+ZH Greater China / Hong Kong / Asian regulatory & finance live search (zero LLM, 10-min cache)."""
    t0 = time.time()
    clean_q = (query or "").strip()
    if len(clean_q) < 2:
        raise ValueError("Query must be at least 2 characters")
    norm_scope = (scope or "all").strip().lower()
    if norm_scope not in ("all", "regulatory", "finance", "tech"):
        norm_scope = "all"
    norm_tr = time_range if time_range in ("day", "week", "month", "year") else ""
    clamped_max = max(1, min(int(max_results or 8), 10))

    cache_key = ("search_cn", clean_q.lower(), norm_scope, norm_tr, clamped_max)
    cached_hit = url_cache.get(cache_key)
    if cached_hit is not None:
        cached_hit["cached"] = True
        cached_hit["elapsed_seconds"] = round(time.time() - t0, 3)
        return cached_hit

    low = clean_q.lower()
    effective_query = clean_q
    if norm_scope == "regulatory":
        if not any(k in low for k in ("hkma", "sfc", "hkex", "csrc", "pboc", "regulat", "监管", "证监会", "金管局")):
            effective_query = f"{clean_q} (HKMA OR SFC OR HKEX OR CSRC OR PBOC OR Hong Kong OR China regulation)"
    elif norm_scope == "finance":
        if not any(k in low for k in ("hkex", "china", "hong kong", "港股", "a股", "finance", "earnings")):
            effective_query = f"{clean_q} (Hong Kong OR China finance OR HKEX OR earnings OR market)"
    elif norm_scope == "tech":
        if not any(k in low for k in ("china", "wechat", "deepseek", "alibaba", "tencent", "ai")):
            effective_query = f"{clean_q} (China AI OR tech OR WeChat OR DeepSeek OR Alibaba OR Tencent)"

    zh_boost_query = _build_bilingual_zh_query(clean_q)
    queries_executed = [effective_query]
    raw_items: list[dict[str, Any]] = []

    if zh_boost_query:
        queries_executed.append(zh_boost_query)
        with ThreadPoolExecutor(max_workers=2) as ex:
            f_en = ex.submit(tavily_search, effective_query, max_results=clamped_max, time_range=norm_tr)
            f_zh = ex.submit(tavily_search, zh_boost_query, max_results=max(4, clamped_max // 2), time_range=norm_tr)
            for fut in (f_en, f_zh):
                try:
                    raw_items.extend(fut.result())
                except Exception:
                    continue
    else:
        raw_items = tavily_search(
            effective_query,
            max_results=clamped_max,
            time_range=norm_tr,
        )

    if not raw_items:
        raise ValueError("No live search results returned for this query")

    # Deduplicate by URL, preserve highest score while maintaining bilingual mix
    seen_u: set[str] = set()
    deduped: list[dict[str, Any]] = []
    raw_items.sort(key=lambda x: float(x.get("score") or 0.0), reverse=True)
    for it in raw_items:
        u = (it.get("url") or "").strip()
        if not u or u in seen_u:
            continue
        seen_u.add(u)
        deduped.append(it)
        if len(deduped) >= clamped_max:
            break

    results: list[dict[str, Any]] = []
    for idx, it in enumerate(deduped, 1):
        u = it.get("url") or ""
        host = urllib.parse.urlparse(u).netloc.lower().replace("www.", "") if u else ""
        results.append(
            {
                "rank": idx,
                "title": it.get("title") or "",
                "url": u,
                "domain": host,
                "published_date": it.get("published_date") or "",
                "snippet": (it.get("content") or "")[:600],
                "score": round(float(it.get("score") or 0.0), 4),
            }
        )

    out: dict[str, Any] = {
        "query": clean_q,
        "queries_executed": queries_executed,
        "bilingual_expanded": bool(zh_boost_query),
        "scope": norm_scope,
        "time_range": norm_tr,
        "count": len(results),
        "results": results,
        "fetched_at_utc": utc_now_iso(),
        "content_sha256": sha256_payload(results),
        "cached": False,
        "cache_ttl_seconds": url_cache.ttl_seconds,
        "next_step_hint": (
            "Pass any result url to POST /v1/wechat/raw ($0.008) for raw full text, "
            "POST /v1/ocr/pdf ($0.015) for scanned PDF Markdown OCR, or POST /v1/extract ($0.03) for structured intelligence."
        ),
        "elapsed_seconds": round(time.time() - t0, 2),
    }
    url_cache.set(cache_key, out)
    return out


def run_extract(
    url: str,
    *,
    lang: str = "en",
    include_markdown: bool = True,
) -> dict[str, Any]:
    """$0.03 endpoint: Direct WeChat / Chinese PDF (text + vision OCR) / HK & CN web extraction + structured intelligence (10-min cache)."""
    t0 = time.time()
    norm = normalize_url_for_cache(url)
    cache_key = ("extract", norm, (lang or "en").strip().lower(), bool(include_markdown))
    cached_hit = url_cache.get(cache_key)
    if cached_hit is not None:
        cached_hit["cached"] = True
        cached_hit["elapsed_seconds"] = round(time.time() - t0, 3)
        return cached_hit

    raw_cache_key = ("raw", norm, False)
    cached_raw = url_cache.get(raw_cache_key)
    if cached_raw is not None:
        raw = {
            "ok": True,
            "url": cached_raw.get("url"),
            "source_type": cached_raw.get("source_type"),
            "method": cached_raw.get("extraction_method"),
            "title": cached_raw.get("title"),
            "publisher": cached_raw.get("publisher"),
            "published_at": cached_raw.get("published_at"),
            "text": cached_raw.get("clean_text") or "",
        }
    else:
        raw = extract_url(url, allow_jina_fallback=True)
        if not raw.get("ok"):
            raise ValueError(raw.get("error") or "Extraction failed")
        url_cache.set(
            raw_cache_key,
            {
                "url": raw.get("url"),
                "primary_source_url": raw.get("url"),
                "source_type": raw.get("source_type"),
                "extraction_method": raw.get("method"),
                "title": raw.get("title") or "",
                "publisher": raw.get("publisher") or "",
                "published_at": raw.get("published_at") or "",
                "clean_text": raw["text"],
                "char_count": len(raw["text"]),
                "fetched_at_utc": utc_now_iso(),
                "content_sha256": sha256_payload({"url": raw.get("url"), "text": raw["text"], "image_ocr_text": ""}),
                "cached": False,
                "elapsed_seconds": round(time.time() - t0, 2),
            },
        )

    article_text = raw["text"]
    system = (
        "You are an institutional Greater China & Hong Kong financial, regulatory, and news intelligence extractor. "
        "Return ONLY valid JSON with keys: "
        "title (string), publisher (string), published_at (YYYY-MM-DD or empty string), "
        "category (one of: regulatory, banking_finance, markets_earnings, tech_ai, macro_policy, general), "
        "summary (string, 2-4 dense sentences), "
        "key_facts (array of 3-7 crisp verifiable factual bullets with numbers/dates), "
        "entities (array of strings: organizations, regulators, tickers, people), "
        "regulatory_or_market_implications (string, 1-2 sentences). "
        + _lang_instruction(lang)
    )
    user = (
        f"Source URL: {raw.get('url')}\n"
        f"Source Type: {raw.get('source_type')}\n"
        f"Detected Title: {raw.get('title')}\n"
        f"Detected Publisher: {raw.get('publisher')}\n"
        f"Detected Date: {raw.get('published_at')}\n\n"
        f"Full Extracted Text:\n{article_text[:14000]}"
    )
    structured = chat_json(system, user, max_tokens=8000)

    out: dict[str, Any] = {
        "url": raw.get("url"),
        "primary_source_url": raw.get("url"),
        "source_type": raw.get("source_type"),
        "extraction_method": raw.get("method"),
        "title": structured.get("title") or raw.get("title") or "",
        "publisher": structured.get("publisher") or raw.get("publisher") or "",
        "published_at": structured.get("published_at") or raw.get("published_at") or "",
        "category": structured.get("category") or "general",
        "summary": structured.get("summary") or "",
        "key_facts": structured.get("key_facts") or [],
        "entities": structured.get("entities") or [],
        "implications": structured.get("regulatory_or_market_implications") or "",
        "char_count": len(article_text),
        "fetched_at_utc": utc_now_iso(),
        "content_sha256": sha256_payload({"url": raw.get("url"), "summary": structured.get("summary") or "", "key_facts": structured.get("key_facts") or []}),
        "cached": False,
        "elapsed_seconds": round(time.time() - t0, 2),
        "disclaimer": DISCLAIMER,
    }
    if include_markdown:
        out["clean_text"] = article_text[:12000]
    url_cache.set(cache_key, out)
    return out


def run_factcheck(
    claim: str,
    *,
    context: str = "",
    lang: str = "en",
    time_range: str = "",
) -> dict[str, Any]:
    """$0.10 endpoint: Multi-source live bilingual fact-checking & regulatory/event verification."""
    t0 = time.time()
    # 1. Plan 2-4 sharp queries (bilingual when Greater China/HK entities appear)
    plan_sys = (
        "You are a precision OSINT & financial fact-checking query planner. "
        "Given a claim to verify, return ONLY valid JSON: {\"queries\": [string, ...]} "
        "with 2 to 4 concise search queries (under 80 chars each). "
        "Include both English and Chinese official-source queries when the claim involves Hong Kong, China, HKMA, SFC, HKEX, CSRC, PBOC, or Chinese companies."
    )
    plan_user = f"Claim: {claim}\nAdditional context: {context or 'None'}"
    try:
        planned = chat_json(plan_sys, plan_user, max_tokens=3000)
        queries = [str(q).strip() for q in (planned.get("queries") or []) if str(q).strip()][:4]
    except Exception:
        queries = [claim[:120]]
    if not queries:
        queries = [claim[:120]]

    # 2. Gather multi-source evidence (bounded: max 4 Tavily calls, max 5 full-text pages)
    sources, metrics = multi_source_gather(
        queries,
        max_queries=4,
        per_query_results=5,
        max_pages_to_read=5,
        time_range=time_range,
    )
    if not sources:
        return {
            "claim": claim,
            "verdict": "unverifiable",
            "confidence": 0.1,
            "summary": "No corroborating live public sources were returned for this claim.",
            "supporting_evidence": [],
            "conflicting_evidence": [],
            "timeline": [],
            "sources": [],
            "queries_used": queries,
            "metrics": {**metrics, "elapsed_seconds": round(time.time() - t0, 2)},
            "disclaimer": DISCLAIMER,
        }

    # 3. Cross-source verification LLM pass
    verify_sys = (
        "You are an impartial, rigorous fact-checker specializing in Greater China/Hong Kong finance, regulation, and breaking news. "
        "Evaluate the claim strictly against the provided live evidence pack. Never fabricate facts or URLs. "
        "Return ONLY valid JSON with keys: "
        "verdict (strictly one of: 'verified', 'conflicting', 'unverifiable'), "
        "confidence (number between 0.0 and 1.0), "
        "summary (string, 2-4 sentences stating clearly what is confirmed vs unconfirmed), "
        "supporting_evidence (array of objects: {fact, date, source_index}), "
        "conflicting_evidence (array of objects: {fact, date, source_index}), "
        "timeline (array of objects: {date, event, source_index}). "
        + _lang_instruction(lang)
    )
    evidence_text = _format_evidence_pack(sources, max_chars=16000)
    verify_user = (
        f"Claim to verify: {claim}\n"
        f"Context: {context or 'None'}\n\n"
        f"Evidence Pack:\n{evidence_text}"
    )
    res = chat_json(verify_sys, verify_user, max_tokens=8000)

    verdict = str(res.get("verdict") or "unverifiable").lower()
    if verdict not in ("verified", "conflicting", "unverifiable"):
        verdict = "unverifiable"

    clean_sources = [
        {
            "index": idx,
            "title": s.get("title") or "",
            "url": s.get("url") or "",
            "domain": s.get("domain") or "",
            "published_date": s.get("published_date") or "",
            "full_text_read": bool(s.get("full_text")),
        }
        for idx, s in enumerate(sources, 1)
    ]

    return {
        "claim": claim,
        "verdict": verdict,
        "confidence": float(res.get("confidence") or 0.5),
        "summary": res.get("summary") or "",
        "supporting_evidence": res.get("supporting_evidence") or [],
        "conflicting_evidence": res.get("conflicting_evidence") or [],
        "timeline": res.get("timeline") or [],
        "sources": clean_sources,
        "queries_used": queries,
        "metrics": {**metrics, "elapsed_seconds": round(time.time() - t0, 2)},
        "disclaimer": DISCLAIMER,
    }


def _run_deep_research_worker(job_id: str, topic: str, focus: str, lang: str) -> None:
    """Cost-capped autonomous multi-angle research worker (completely isolated from CP/DeerFlow)."""
    t0 = time.time()
    try:
        job_store.update_stage(job_id, "running", "planning_angles")

        # Stage 1: Decompose topic into 4-6 distinct investigative angles (bilingual EN + ZH where relevant)
        plan_sys = (
            "You are a senior institutional research director specializing in Greater China/Hong Kong finance, "
            "regulatory policy, capital markets, and technology. "
            "Decompose the research topic into 4 to 6 distinct, non-overlapping search angles "
            "(include official regulatory / primary-source queries in both English and Chinese when relevant). "
            "Return ONLY valid JSON: {\"angles\": [{\"name\": string, \"queries\": [string, string]}]} "
            "(at most 6 angles, 1-2 short queries per angle)."
        )
        plan_user = f"Research topic: {topic}\nSpecific focus/questions: {focus or 'Comprehensive institutional brief'}"
        plan = chat_json(plan_sys, plan_user, max_tokens=4000)

        queries: list[str] = []
        angles_summary: list[str] = []
        for ang in (plan.get("angles") or [])[:6]:
            if isinstance(ang, dict):
                if ang.get("name"):
                    angles_summary.append(str(ang["name"]))
                for q in ang.get("queries") or []:
                    qs = str(q).strip()
                    if qs:
                        queries.append(qs)
        if not queries:
            queries = [topic[:120]]

        # Hard cost cap on Tavily calls & full-text pages so $0.50 NEVER runs at a loss
        capped_queries = queries[: settings.deep_max_tavily_calls]

        job_store.update_stage(job_id, "running", "gathering_and_reading_sources")
        sources, metrics = multi_source_gather(
            capped_queries,
            max_queries=settings.deep_max_tavily_calls,
            per_query_results=5,
            max_pages_to_read=settings.deep_max_pages,
        )

        if not sources:
            job_store.fail_job(job_id, "No live public sources returned for this topic.")
            return

        job_store.update_stage(job_id, "running", "synthesizing_dossier")
        evidence_text = _format_evidence_pack(sources, max_chars=22000)

        synth_sys = (
            "You are a principal institutional analyst producing a paid research dossier for AI agents and human analysts. "
            "Base every claim strictly on the supplied multi-source evidence pack and cite source_index numbers accurately. "
            "Highlight discrepancies between sources rather than smoothing them over. Keep reasoning concise and output valid JSON. "
            "Return ONLY valid JSON with keys: "
            "title (string), "
            "executive_summary (string, 4-6 dense sentences), "
            "key_findings (array of objects: {headline, detail, source_indices: [int]}), "
            "chronological_timeline (array of objects: {date, event, source_index}), "
            "quantitative_data_points (array of objects: {metric, value, context, source_index}), "
            "stakeholder_positions (array of objects: {actor, stance, source_index}), "
            "contradictions_and_gaps (array of strings), "
            "actionable_implications (array of strings). "
            + _lang_instruction(lang)
        )
        synth_user = (
            f"Topic: {topic}\n"
            f"Focus: {focus or 'Full multi-angle briefing'}\n"
            f"Planned Angles: {', '.join(angles_summary)}\n\n"
            f"Evidence Pack ({len(sources)} unique sources):\n{evidence_text}"
        )
        dossier = chat_json(synth_sys, synth_user, max_tokens=12000, timeout=150.0)

        clean_sources = [
            {
                "index": idx,
                "title": s.get("title") or "",
                "url": s.get("url") or "",
                "domain": s.get("domain") or "",
                "published_date": s.get("published_date") or "",
                "full_text_read": bool(s.get("full_text")),
                "extraction_method": s.get("extraction_method") or "tavily_snippet",
            }
            for idx, s in enumerate(sources, 1)
        ]

        final_metrics = {
            **metrics,
            "angles_explored": len(angles_summary),
            "queries_executed": len(capped_queries),
            "elapsed_seconds": round(time.time() - t0, 2),
        }
        result = {
            "topic": topic,
            "focus": focus,
            "title": dossier.get("title") or topic,
            "executive_summary": dossier.get("executive_summary") or "",
            "key_findings": dossier.get("key_findings") or [],
            "chronological_timeline": dossier.get("chronological_timeline") or [],
            "quantitative_data_points": dossier.get("quantitative_data_points") or [],
            "stakeholder_positions": dossier.get("stakeholder_positions") or [],
            "contradictions_and_gaps": dossier.get("contradictions_and_gaps") or [],
            "actionable_implications": dossier.get("actionable_implications") or [],
            "sources": clean_sources,
            "disclaimer": DISCLAIMER,
        }
        job_store.complete_job(job_id, result, final_metrics)
    except Exception as exc:
        job_store.fail_job(job_id, f"{type(exc).__name__}: {exc}")


def prepare_deep_research(
    topic: str, *, focus: str = "", lang: str = "en"
) -> tuple[dict[str, Any], Any, Any]:
    """Queue an async $0.50 deep research job WITHOUT starting worker threads until x402 settlement succeeds."""
    runner = lambda jid: _run_deep_research_worker(jid, topic, focus, lang)
    meta = job_store.create_job(
        topic=topic,
        focus=focus,
        lang=lang,
        runner=runner,
        auto_start=False,
    )
    job_id = meta["job_id"]
    poll_path = f"/v1/jobs/{job_id}?token={meta['read_token']}"
    payload = {
        "job_id": job_id,
        "read_token": meta["read_token"],
        "status": meta["status"],
        "poll_url": f"{settings.public_base_url}{poll_path}",
        "poll_path": poll_path,
        "estimated_seconds": "45-180",
        "note": "Poll GET poll_url every 5-10 seconds (free, no extra x402 payment) until status == 'completed'.",
    }
    start_fn = lambda: job_store.start_job(job_id, runner)
    abort_fn = lambda: job_store.delete_job(job_id)
    return payload, start_fn, abort_fn


def submit_deep_research(topic: str, *, focus: str = "", lang: str = "en") -> dict[str, Any]:
    """Enqueue and immediately start an async $0.50 deep research job (direct helper)."""
    payload, start_fn, _ = prepare_deep_research(topic, focus=focus, lang=lang)
    start_fn()
    return payload
