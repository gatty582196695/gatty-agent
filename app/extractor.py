from __future__ import annotations

import base64
import ipaddress
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from html import unescape
from typing import Any

import pymupdf as fitz  # PyMuPDF
import requests

from .alerts import alerts
from .config import settings
from .llm import vision_transcribe_pdf_pages

FETCH_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MAX_HTML_BYTES = 2_500_000
MAX_PDF_BYTES = 20 * 1024 * 1024
MAX_ARTICLE_CHARS = 24_000


def validate_public_url(url: str) -> str:
    """SSRF guard: reject non-http(s) schemes and private/loopback/link-local hosts."""
    raw = (url or "").strip()
    if not raw:
        return "URL must not be empty"
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https"):
        return f"Unsupported scheme: {parsed.scheme}"
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return "Missing hostname"
    if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith(
        (".local", ".internal", ".localhost")
    ):
        return f"Blocked internal host: {host}"
    try:
        infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return f"DNS resolution failed for host: {host}"
    for info in infos:
        ip_str = info[4][0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            return f"Blocked non-public IP address ({ip_str})"
    return ""


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        bad = validate_public_url(newurl)
        if bad:
            raise urllib.error.HTTPError(newurl, code, bad, headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_SAFE_OPENER = urllib.request.build_opener(_SafeRedirect)


def _decode_html(raw: bytes, ctype: str = "") -> str:
    m = re.search(rb'charset=["\']?([\w-]+)', raw[:4096], re.I)
    ct_m = re.search(r"charset=([\w-]+)", ctype or "", re.I)
    for enc in (
        m.group(1).decode("ascii", "ignore") if m else "",
        ct_m.group(1) if ct_m else "",
    ):
        enc = enc.strip().lower()
        if enc:
            try:
                return raw.decode(enc)
            except (LookupError, UnicodeDecodeError):
                pass
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


def _html_to_text(fragment: str) -> str:
    frag = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", "", fragment)
    frag = re.sub(r"(?s)<!--.*?-->", "", frag)
    frag = re.sub(r"(?i)<br\s*/?>", "\n", frag)
    frag = re.sub(r"(?i)</(p|div|section|li|h[1-6]|blockquote|tr|table)>", "\n", frag)
    frag = re.sub(r"(?s)<[^>]+>", "", frag)
    frag = unescape(frag)
    lines = [re.sub(r"[ \t\u3000]+", " ", ln).strip() for ln in frag.splitlines()]
    out: list[str] = []
    blank = 0
    for ln in lines:
        if ln:
            out.append(ln)
            blank = 0
        elif out and blank == 0:
            out.append("")
            blank = 1
    return "\n".join(out).strip()


def _div_block_at(html: str, pos: int) -> str:
    start = html.rfind("<div", 0, pos)
    if start < 0:
        return ""
    depth = 0
    for t in re.finditer(r"(?is)<(/?)div\b[^>]*>", html[start:]):
        depth += -1 if t.group(1) else 1
        if depth == 0:
            return html[start : start + t.end()]
    return ""


def _strip_nav_noise(html: str) -> str:
    return re.sub(r"(?is)<(nav|header|footer|aside|form)\b[^>]*>.*?</\1>", "", html)


def _pick_title(site: str, *cands: str) -> str:
    for c in cands:
        t = re.sub(r"\s+", " ", unescape(c or "")).strip()
        if len(t) < 4 or t.lower() == (site or "").lower():
            continue
        for sep in (" - ", " | ", " ｜ ", " – ", " — "):
            if site and t.lower().startswith(site.lower() + sep.lower()):
                t = t[len(site) + len(sep) :].strip()
            if site and t.lower().endswith(sep.lower() + site.lower()):
                t = t[: -(len(site) + len(sep))].strip()
        t = re.sub(r"^\s*[|｜:：–—-]+\s*|\s*[|｜:：–—-]+\s*$", "", t).strip()
        if len(t) >= 4:
            return t
    return ""


def _extract_pdf_bytes(raw: bytes, filename: str) -> tuple[str, str]:
    """Extract PDF text via PyMuPDF; fallback to GLM-5.3-Flash vision for scanned PDFs."""
    doc = fitz.open(stream=raw, filetype="pdf")
    try:
        pages_text: list[str] = []
        for idx, page in enumerate(doc):
            if idx >= 20:
                break
            txt = (page.get_text("text") or "").strip()
            if txt:
                pages_text.append(txt)
        joined = "\n\n".join(pages_text).strip()
        if len(joined) >= 180:
            return joined[:MAX_ARTICLE_CHARS], "pymupdf_text"

        # Scanned PDF fallback: render first up to 5 pages as JPEG and transcribe via GLM-5.3-Flash
        images_b64: list[str] = []
        for idx in range(min(5, len(doc))):
            pix = doc[idx].get_pixmap(dpi=150)
            img_bytes = pix.tobytes("jpeg")
            images_b64.append(base64.b64encode(img_bytes).decode("ascii"))
        if images_b64:
            vision_text = vision_transcribe_pdf_pages(images_b64, filename)
            if vision_text:
                return vision_text[:MAX_ARTICLE_CHARS], "glm_vision_pdf"
        return joined[:MAX_ARTICLE_CHARS], "pymupdf_sparse"
    finally:
        doc.close()


def _jina_fallback(url: str, timeout: int = 25) -> dict[str, Any]:
    headers = {
        "Accept": "application/json",
        "X-Return-Format": "markdown",
    }
    if settings.jina_api_key:
        headers["Authorization"] = f"Bearer {settings.jina_api_key}"
    try:
        r = requests.get(
            f"https://r.jina.ai/{url}", headers=headers, timeout=timeout
        )
        if r.status_code != 200:
            if r.status_code in (401, 402, 403, 429):
                sev = "quota_exhausted" if r.status_code == 402 else ("rate_limited" if r.status_code == 429 else "auth_error")
                alerts.notify_upstream_issue("jina", severity=sev, detail=f"Jina HTTP {r.status_code}")
            return {"ok": False, "error": f"Jina HTTP {r.status_code}"}
        alerts.mark_upstream_ok("jina")
        if "application/json" in (r.headers.get("Content-Type") or ""):
            payload = r.json()
            data = payload.get("data") or payload
            text = (data.get("content") or "").strip()
            title = (data.get("title") or "").strip()
        else:
            text = r.text.strip()
            title = ""
        if len(text) < 80:
            return {"ok": False, "error": "Jina returned insufficient content"}
        host = urllib.parse.urlparse(url).netloc.replace("www.", "")
        return {
            "ok": True,
            "url": url,
            "title": title[:160],
            "publisher": host,
            "published_at": "",
            "source_type": "web",
            "text": text[:MAX_ARTICLE_CHARS],
            "method": "jina_reader",
        }
    except Exception as exc:
        return {"ok": False, "error": f"Jina error: {exc}"}


def _extract_wechat_image_urls(content_html: str, limit: int = 3) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    for m in re.finditer(r'(?:data-src|src)\s*=\s*"(https?://mmbiz\.qpic\.cn/[^"]+)"', content_html or "", re.I):
        u = unescape(m.group(1)).strip()
        if u and u not in seen:
            seen.add(u)
            urls.append(u)
            if len(urls) >= limit:
                break
    return urls


def _ocr_image_urls(img_urls: list[str], context_label: str) -> tuple[str, int]:
    """Safely fetch up to 3 content images (SSRF-validated, <=4MB each) and transcribe via Vision model."""
    images_b64: list[str] = []
    for u in img_urls[:3]:
        if validate_public_url(u):
            continue
        try:
            req = urllib.request.Request(
                u,
                headers={
                    "User-Agent": FETCH_UA,
                    "Referer": "https://mp.weixin.qq.com/",
                },
            )
            with _SAFE_OPENER.open(req, timeout=12) as resp:
                raw = resp.read(4 * 1024 * 1024 + 1)
                if len(raw) > 4 * 1024 * 1024 or len(raw) < 2048:
                    continue
                images_b64.append(base64.b64encode(raw).decode("ascii"))
        except Exception:
            continue
    if not images_b64:
        return "", 0
    txt = vision_transcribe_pdf_pages(images_b64, context_label)
    return (txt or "").strip()[:12000], len(images_b64)


def extract_pdf_markdown(
    url: str,
    *,
    max_pages: int = 8,
    force_vision: bool = False,
) -> dict[str, Any]:
    """Dedicated pure PDF -> Markdown/Table OCR extractor (PyMuPDF text layer + GLM-5.3-Flash Vision OCR)."""
    bad = validate_public_url(url)
    if bad:
        raise ValueError(bad)

    clamped_pages = max(1, min(int(max_pages or 8), 15))
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": FETCH_UA,
            "Accept": "application/pdf,*/*;q=0.8",
        },
    )
    try:
        with _SAFE_OPENER.open(req, timeout=25) as r:
            final_url = r.url
            ctype = r.headers.get("Content-Type", "")
            head = r.read(1024)
            low_path = urllib.parse.urlparse(final_url).path.lower()
            is_pdf = (
                "application/pdf" in ctype.lower()
                or low_path.endswith(".pdf")
                or head[:4] == b"%PDF"
            )
            if not is_pdf:
                raise ValueError(f"Target URL is not a PDF (Content-Type: {ctype or 'unknown'})")
            raw = head + r.read(max(0, MAX_PDF_BYTES - len(head)) + 1)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Failed to download PDF: {exc}")

    if len(raw) > MAX_PDF_BYTES:
        raise ValueError("PDF exceeds 20MB limit")

    fname = os.path.basename(urllib.parse.urlparse(final_url).path) or "document.pdf"
    doc = fitz.open(stream=raw, filetype="pdf")
    try:
        total_pages = len(doc)
        pages_to_read = min(total_pages, clamped_pages)
        if not force_vision:
            pages_text: list[str] = []
            for idx in range(pages_to_read):
                txt = (doc[idx].get_text("text") or "").strip()
                if txt:
                    pages_text.append(f"## Page {idx + 1}\n\n{txt}")
            joined = "\n\n".join(pages_text).strip()
            if len(joined) >= 180:
                return {
                    "url": final_url,
                    "filename": fname,
                    "page_count": total_pages,
                    "pages_processed": pages_to_read,
                    "extraction_method": "pymupdf_text",
                    "markdown": joined[:MAX_ARTICLE_CHARS],
                }

        # Vision OCR path (scanned PDF or force_vision=True for complex tables/stamps)
        vision_pages = min(total_pages, min(clamped_pages, 6))
        images_b64: list[str] = []
        for idx in range(vision_pages):
            pix = doc[idx].get_pixmap(dpi=150)
            images_b64.append(base64.b64encode(pix.tobytes("jpeg")).decode("ascii"))
        if not images_b64:
            raise ValueError("PDF contains zero renderable pages")
        vision_md = vision_transcribe_pdf_pages(images_b64, fname)
        if not vision_md or len(vision_md.strip()) < 30:
            raise ValueError("Vision OCR could not transcribe readable text from PDF")
        return {
            "url": final_url,
            "filename": fname,
            "page_count": total_pages,
            "pages_processed": vision_pages,
            "extraction_method": "glm_vision_ocr",
            "markdown": vision_md.strip()[:MAX_ARTICLE_CHARS],
        }
    finally:
        doc.close()


def extract_url(
    url: str,
    allow_jina_fallback: bool = True,
    ocr_images: bool = False,
) -> dict[str, Any]:
    """Fetch & parse WeChat Official Account articles, PDFs (text + scanned vision), or web pages."""
    bad = validate_public_url(url)
    if bad:
        return {"ok": False, "url": url, "error": bad}

    direct_err = ""
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": FETCH_UA,
                "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            },
        )
        with _SAFE_OPENER.open(req, timeout=25) as r:
            final_url = r.url
            ctype = r.headers.get("Content-Type", "")
            head = r.read(1024)
            low_path = urllib.parse.urlparse(final_url).path.lower()
            is_pdf = (
                "application/pdf" in ctype.lower()
                or low_path.endswith(".pdf")
                or head[:4] == b"%PDF"
            )
            cap = MAX_PDF_BYTES if is_pdf else MAX_HTML_BYTES
            raw = head + r.read(max(0, cap - len(head)) + 1)

        if is_pdf:
            if len(raw) > MAX_PDF_BYTES:
                return {"ok": False, "url": final_url, "error": "PDF exceeds 20MB limit"}
            fname = os.path.basename(low_path) or "document.pdf"
            text, method = _extract_pdf_bytes(raw, fname)
            if len(text) < 40:
                return {
                    "ok": False,
                    "url": final_url,
                    "error": "Could not extract text from PDF",
                }
            host = urllib.parse.urlparse(final_url).netloc.replace("www.", "")
            return {
                "ok": True,
                "url": final_url,
                "title": fname,
                "publisher": host,
                "published_at": "",
                "source_type": "pdf",
                "text": text,
                "method": method,
            }

        html = _decode_html(raw, ctype)
        og: dict[str, str] = {}
        for m in re.finditer(r"(?is)<meta\b([^>]*)>", html):
            attrs = dict(re.findall(r'([\w:-]+)\s*=\s*"([^"]*)"', m.group(1)))
            k = attrs.get("property") or attrs.get("name")
            v = attrs.get("content")
            if k and v:
                og[k.lower()] = v

        host = urllib.parse.urlparse(final_url).netloc.replace("www.", "")
        site = og.get("og:site_name", "") or host
        published_at = (
            og.get("article:published_time", "")
            or og.get("pubdate", "")
            or ""
        )[:10]

        if "mp.weixin.qq.com" in final_url:
            tm = re.search(r'id="activity-name"[^>]*>\s*([^<]+?)\s*<', html)
            pm = re.search(r'id="js_name"[^>]*>\s*([^<]+?)\s*<', html)
            dm = re.search(r'var\s+create_time\s*=\s*"(\d+)"', html)
            if dm and not published_at:
                try:
                    import datetime as _dt

                    published_at = _dt.datetime.fromtimestamp(
                        int(dm.group(1)), tz=_dt.timezone.utc
                    ).strftime("%Y-%m-%d")
                except Exception:
                    pass
            title = (
                re.sub(r"\s+", " ", unescape(tm.group(1))).strip()
                if tm
                else _pick_title(site, og.get("og:title", ""))
            )
            publisher = (
                re.sub(r"\s+", " ", unescape(pm.group(1))).strip()
                if pm
                else "WeChat Official Account"
            )
            cm = re.search(r'class="[^"]*rich_media_content', html)
            content_block = _div_block_at(html, cm.start()) if cm else ""
            text = _html_to_text(content_block)
            image_ocr_text = ""
            images_processed = 0
            if ocr_images and content_block:
                img_urls = _extract_wechat_image_urls(content_block, limit=3)
                if img_urls:
                    try:
                        image_ocr_text, images_processed = _ocr_image_urls(
                            img_urls, title[:80] or "wechat-article-images"
                        )
                    except Exception:
                        image_ocr_text, images_processed = "", 0
            if len(text) >= 80 or len(image_ocr_text) >= 80:
                out_wx: dict[str, Any] = {
                    "ok": True,
                    "url": final_url,
                    "title": title[:160],
                    "publisher": publisher[:80],
                    "published_at": published_at,
                    "source_type": "wechat",
                    "text": text[:MAX_ARTICLE_CHARS],
                    "method": "direct_wechat_plus_image_ocr" if images_processed else "direct_wechat",
                }
                if ocr_images:
                    out_wx["image_ocr_text"] = image_ocr_text
                    out_wx["images_processed"] = images_processed
                return out_wx
            direct_err = "WeChat body too short or verification gated"
        else:
            t_tag = re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
            h1_tag = re.search(r"(?is)<h1[^>]*>(.*?)</h1>", html)
            title = _pick_title(
                site,
                og.get("og:title", ""),
                re.sub(r"<[^>]+>", "", h1_tag.group(1)) if h1_tag else "",
                t_tag.group(1) if t_tag else "",
            )
            art_m = re.search(r"(?is)<article\b[^>]*>(.*?)</article>", html)
            main_m = re.search(r"(?is)<main\b[^>]*>(.*?)</main>", html)
            body_html = (
                art_m.group(1)
                if art_m
                else (main_m.group(1) if main_m else _strip_nav_noise(html))
            )
            text = _html_to_text(body_html)
            if len(text) >= 160:
                return {
                    "ok": True,
                    "url": final_url,
                    "title": title[:160] or host,
                    "publisher": site[:80],
                    "published_at": published_at,
                    "source_type": "web",
                    "text": text[:MAX_ARTICLE_CHARS],
                    "method": "direct_html",
                }
            direct_err = "Direct HTML extraction yielded insufficient text"
    except Exception as exc:
        direct_err = f"Direct fetch failed: {exc}"

    if allow_jina_fallback:
        jres = _jina_fallback(url)
        if jres.get("ok"):
            return jres
        return {
            "ok": False,
            "url": url,
            "error": f"{direct_err}; Jina fallback also failed ({jres.get('error')})",
        }
    return {"ok": False, "url": url, "error": direct_err}
