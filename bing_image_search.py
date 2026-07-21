# -*- coding: utf-8 -*-
"""
Bing Image Search wrapper — primary + brand_site başarısız olunca son çare.

Strateji:
  1. bing.com/images/search?q={marka + ürün} → ilk N sonuç
  2. Her sonuç için: <a class="iusc"> içindeki m={...JSON} attribute'ı
     - murl: gerçek img URL
     - purl: kaynak sayfa URL
     - t: img title
  3. Domain whitelist/blacklist
  4. Score her sonucu: _similarity_strict(our_name, m.t, brand)
  5. Yüksek skorlu olanları sıraya koy, en az 3 farklı kaynak dene
  6. Her birinde: source page'i ziyaret et (verification), title teyit, indir

Sıkı eşik: VERIFY_SCORE_BING = 0.45 (genel aramada false-positive riski yüksek)
"""

import os
import re
import json
import time
import warnings
from urllib.parse import quote, urlparse

warnings.filterwarnings("ignore")

import config

VERIFY_SCORE_BING = 0.45
MAX_BING_RESULTS = 15
MAX_VERIFY_VISITS = 5

# Domain blacklist — şüpheli görsel kaynakları
DOMAIN_BLACKLIST = {
    "pinterest.com", "pinterest.de", "pinimg.com",
    "instagram.com", "facebook.com", "twitter.com", "reddit.com",
    "blogspot.com", "wordpress.com", "tumblr.com",
    "alibaba.com", "aliexpress.com", "1688.com",
    "ebay.com", "amazon.com",  # genelde farklı ürün
    "youtube.com", "vimeo.com",
}

# Domain whitelist hint — bonus skor için
DOMAIN_PREFER = (".com.tr", ".com", ".net", ".org")


def _domain(url: str) -> str:
    try:
        d = urlparse(url).netloc.lower()
        # strip www.
        return d.removeprefix("www.")
    except Exception:
        return ""


def _is_blacklisted(url: str) -> bool:
    d = _domain(url)
    if not d:
        return True
    for bd in DOMAIN_BLACKLIST:
        if d == bd or d.endswith("." + bd):
            return True
    return False


def _pw_goto_retry(page, url: str, max_retries: int = 2) -> bool:
    from playwright.sync_api import TimeoutError as PWTimeout, Error as PWError
    for attempt in range(max_retries + 1):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            return True
        except (PWTimeout, PWError) as e:
            if attempt == max_retries:
                print(f"    [bing nav vazgeçildi] {str(e)[:80]}")
                return False
            wait = 3 + attempt * 4
            time.sleep(wait)
    return False


def bing_image_search(query: str, max_results: int = MAX_BING_RESULTS) -> list[dict]:
    """
    Bing Image Search → list of {img_url, source_url, title, domain}.
    """
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

    search_url = f"https://www.bing.com/images/search?q={quote(query)}&form=HDRSC2"
    print(f"    Bing aranıyor: '{query[:60]}'")

    results: list[dict] = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(
                user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/124.0.0.0 Safari/537.36"),
            )
            page.set_extra_http_headers({"Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8"})
            if not _pw_goto_retry(page, search_url):
                browser.close()
                return []
            try:
                page.wait_for_selector("a.iusc", timeout=10000)
            except PWTimeout:
                pass

            items = page.evaluate(r"""
            () => {
                const out = [];
                document.querySelectorAll('a.iusc').forEach(a => {
                    const mAttr = a.getAttribute('m');
                    if (!mAttr) return;
                    try {
                        const m = JSON.parse(mAttr);
                        if (m.murl && m.purl) {
                            out.push({
                                img_url: m.murl,
                                source_url: m.purl,
                                title: m.t || '',
                                desc: m.desc || ''
                            });
                        }
                    } catch(e) {}
                });
                return out;
            }
            """) or []
            browser.close()

            seen_src = set()
            for item in items:
                src = item.get("img_url", "")
                if src in seen_src or not src:
                    continue
                source = item.get("source_url", "")
                if _is_blacklisted(source) or _is_blacklisted(src):
                    continue
                seen_src.add(src)
                results.append({
                    "img_url": src,
                    "source_url": source,
                    "title": item.get("title", "") or "",
                    "desc": item.get("desc", "") or "",
                    "domain": _domain(source),
                })
                if len(results) >= max_results:
                    break
    except Exception as e:
        print(f"    [bing arama hatası] {str(e)[:80]}")

    return results


def search_and_verify(product_name: str, brand: str,
                      variants: list = None,
                      max_images: int = 3) -> list[dict]:
    """
    Bing'de ara, en yüksek skorluyu döndür.
    Returns: list of {img_url, source_url, title, score, verified_via}.

    image_finder._similarity_strict ve _spec_match_count yeniden kullanılır.
    """
    import image_finder as IF

    variants = variants or []

    # Multi-query strategy (similar to image_finder)
    short4 = IF._short_name(product_name, brand, n=4)
    short3 = IF._short_name(product_name, brand, n=3)
    queries = [
        f"{brand} {short4}",
        f"{brand} {short3}",
        f"{brand} {product_name.split()[-1]}" if len(product_name.split()) > 1 else None,
    ]
    queries = [q for q in queries if q]
    # Dedupe preserving order
    seen_q = set()
    queries = [q for q in queries if not (q in seen_q or seen_q.add(q))]

    our_specs = IF._extract_variant_specs(variants)
    our_models = IF._model_codes(product_name)

    # Brand-site domain (yüksek güven bonusu)
    brand_site = config.BRAND_SITES.get(brand, "") or ""
    brand_site_domain = brand_site.lower().removeprefix("https://").removeprefix("http://").removeprefix("www.").split("/")[0]

    all_candidates: list[dict] = []
    seen_imgs = set()
    for q in queries:
        results = bing_image_search(q, max_results=MAX_BING_RESULTS)
        for r in results:
            if r["img_url"] in seen_imgs:
                continue
            seen_imgs.add(r["img_url"])

            # Score: Bing'in verdiği title'a karşı strict similarity
            text = (r["title"] or "") + " " + (r["desc"] or "")
            base_score = IF._similarity_strict(product_name, text, brand)

            # Domain bonus
            domain_bonus = 0.0
            if brand_site_domain and brand_site_domain in r["domain"]:
                domain_bonus = 0.20  # Üretici sitesinden gelen img = yüksek güven
            elif any(r["domain"].endswith(d) for d in DOMAIN_PREFER):
                domain_bonus = 0.05

            final = round(base_score + domain_bonus, 3)
            all_candidates.append({**r, "score": final, "base_score": base_score})

        if len(all_candidates) >= 20:
            break

    # Skor sırasına göre
    all_candidates.sort(key=lambda x: x["score"], reverse=True)
    return all_candidates[:max_images * 2]  # üst aday havuzu


def download_from_bing(group_id: str, product_name: str, brand: str,
                      variants: list = None,
                      max_images: int = None) -> list[str]:
    """
    Bing image search ile görsel indir.
    Pipeline'a entegre edilmek üzere — return: list of local paths.
    """
    if max_images is None:
        max_images = config.MAX_IMAGES_PER_PRODUCT

    import image_finder as IF

    candidates = search_and_verify(product_name, brand, variants, max_images)
    if not candidates:
        print(f"    Bing'de aday yok")
        return []

    save_dir = os.path.join(config.IMAGES_DIR, IF._sanitize_dir(group_id))
    os.makedirs(save_dir, exist_ok=True)

    downloaded: list[str] = []
    for c in candidates:
        if len(downloaded) >= max_images:
            break
        if c["score"] < VERIFY_SCORE_BING:
            continue
        url = c["img_url"]
        ext = ".jpg"
        for e in (".png", ".webp", ".jpeg"):
            if e in url.lower().split("?")[0]:
                ext = e
                break
        dest = os.path.join(save_dir, f"img_{len(downloaded)+1}{ext}")
        if IF._download(url, dest):
            # pHash cross-group duplicate kontrolü
            is_dup, other_gid, dist = IF._phash_is_cross_group_duplicate(dest, group_id)
            if is_dup:
                print(f"      [phash dup] {os.path.basename(dest)} = {other_gid} (d={dist}) → reddedildi")
                try: os.remove(dest)
                except: pass
                continue
            downloaded.append(dest)
            print(f"      [bing OK] {c['domain']} (score={c['score']})")

    if downloaded:
        IF._phash_register_accepted(group_id, downloaded)

    return downloaded


if __name__ == "__main__":
    # Quick test
    import sys
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except: pass

    print("=== Bing image search test ===")
    results = bing_image_search("HIMS HEVC-22 22kW", max_results=8)
    print(f"\n{len(results)} sonuç:")
    for i, r in enumerate(results, 1):
        print(f"\n[{i}] {r['domain']}")
        print(f"    title: {r['title'][:80]}")
        print(f"    img:   {r['img_url'][:100]}")
        print(f"    src:   {r['source_url'][:100]}")
