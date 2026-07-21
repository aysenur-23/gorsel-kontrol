# -*- coding: utf-8 -*-
"""
Generic brand-site fallback scraper.

When Teknovasyon/Elektromarketim search yields no usable candidates,
this module tries the manufacturer's own website (config.BRAND_SITES[brand])
with common search paths and a generic product-image heuristic.

It returns candidates in the same shape as `image_finder._playwright_search`
so the existing verify/download pipeline in `find_and_download_images` can
consume them transparently.
"""

import re
import time
import warnings
from urllib.parse import quote

import requests

from image_finder import (
    _similarity,
    _short_name,
    _model_codes,
    _full_size_url,
    _pw_goto_retry,
    JS_TIMEOUT,
)

HTTP_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)

warnings.filterwarnings("ignore")

# ── constants ─────────────────────────────────────────────────────────────────

SEARCH_PATHS = [
    "/?s={q}",                # WordPress (most common: Bataryasan)
    "/arama?q={q}",
    "/search?q={q}",
    "/urun-ara?q={q}",
    "/products?search={q}",
]

PRODUCT_IMAGE_PATH_HINTS = (
    "/uploads/",
    "/wp-content/uploads",
    "/product",
    "/urun",
    "/Image/",
    "/images/",
    "/media/",
    "/img/products",
)

EXCLUDE_IMAGE_HINTS = (
    "/logo",
    "/icon",
    "/banner",
    "favicon",
    "placeholder",
)

MAX_PATHS_TO_TRY = 3
MAX_CANDIDATES = 8
MIN_IMG_WIDTH = 100
NAV_TIMEOUT_MS = 12000     # per-path navigation deadline (no retries)
MAX_NAV_FAILURES = 3       # abort fallback entirely after this many goto failures

# Sites without functional search: visit category listing pages instead.
# Each entry: brand_site → (category_paths, product_url_marker, http_mode).
# - product_url_marker: substring in <a href> that identifies a product page
# - http_mode: True → fetch category pages with requests (bypass JS bot-detect
#   that fires when Playwright loads the listing). Product page detail step
#   stays on Playwright via image_finder._playwright_product_page.
BRAND_CATEGORY_PATHS = {
    "cw-enerji.com": {
        "paths": [
            "/tr/urunler/gunes-paneli",
            "/tr/urunler/inverter",
            "/tr/urunler/enerji-depolama-sistemleri",
            "/tr/urunler/sarj-kontrol-cihazi",
            "/tr/urunler/solar-paket",
            "/tr/urunler/solar-ekipmanlar",
            "/tr/urunler/isi-pompasi",
            "/tr/urunler/elektrikli-arac-sarj-istasyonlari",
        ],
        "product_url_marker": "/tr/urun/",
        "http_mode": True,
    },
    "bataryasan.com": {
        # /shop/ tüm ürünleri tek sayfada listeliyor (~60 ürün). Marker
        # /product/ + brand-aware filter (slug "bataryasan") ile sadece
        # Bataryasan markalı ürünler kalır.
        "paths": ["/shop/"],
        "product_url_marker": "/product/",
        "http_mode": True,
    },
    "www.elektromarketim.com": {
        # HIMS marka sayfası — /b/hims tüm HIMS ürünlerini listeliyor.
        # URL pattern site içi: /hims-{slug} (örn /hims-hctk-22-g-tf-22kw-...).
        # Brand-aware filter "hims" zaten URL'de geçtiği için sıkıştırma yapar.
        "paths": ["/b/hims"],
        "product_url_marker": "/hims-",
        "http_mode": True,
    },
}

# Per-site image filter overrides for the product-page detail step.
# When image_finder visits a candidate on this site, it uses these hints
# instead of the generic ones to avoid category thumbnails / unrelated products.
BRAND_IMG_HINTS = {
    "cw-enerji.com": {
        "include": ("/images/product/",),
        "exclude": ("/images/kategory/", "cwenergy.png", "/logo", "favicon"),
        # Cw-enerji ürün sayfası 100+ related thumb içeriyor; ana ürünün img
        # URL'sinde ürün id ile başlıyor. URL pattern'den id çekip img URL'sinde
        # aynı prefix arıyoruz → sadece bu ürünün img'leri kalır.
        "id_from_url": r"-(\d+)\.html?$",
        "id_from_img": r"/images/product/(\d+)_",
    },
    # bataryasan.com uses generic /wp-content/uploads/ which the default already matches
}


def get_brand_img_hints(brand_site: str) -> tuple[tuple, tuple] | None:
    """Returns (include_hints, exclude_hints) for the site, or None if defaults apply."""
    cfg = BRAND_IMG_HINTS.get(brand_site)
    if not cfg:
        return None
    return cfg["include"], cfg["exclude"]


def get_brand_id_patterns(brand_site: str) -> tuple[str, str] | None:
    """Returns (url_id_regex, img_id_regex) for sites where the product id
    appears in both the product page URL and its image URLs."""
    cfg = BRAND_IMG_HINTS.get(brand_site)
    if not cfg:
        return None
    u = cfg.get("id_from_url")
    i = cfg.get("id_from_img")
    if not u or not i:
        return None
    return u, i


# ── helpers ───────────────────────────────────────────────────────────────────

def _build_queries(product_name: str, brand: str) -> list[str]:
    """Mirror image_finder's multi-strategy query set."""
    short4 = _short_name(product_name, brand, n=4)
    short2 = _short_name(product_name, brand, n=2)
    our_models = _model_codes(product_name)
    model_str = " ".join(sorted(our_models)[:2])

    raw = [
        f"{brand} {short4}",
        f"{brand} {short2}",
    ]
    if model_str:
        raw.append(f"{brand} {model_str}")
    raw.append(brand)
    if model_str:
        raw.append(model_str)

    seen = set()
    out = []
    for q in raw:
        q = q.strip()
        if q and q not in seen:
            seen.add(q)
            out.append(q)
    return out


def _scrape_page(page, product_name: str, brand: str) -> list[dict]:
    """Evaluate the current page and return raw candidate dicts."""
    items = page.evaluate(
        f"""
        () => {{
            const out = [];
            const hints = {list(PRODUCT_IMAGE_PATH_HINTS)};
            const excludes = {list(EXCLUDE_IMAGE_HINTS)};
            const minW = {MIN_IMG_WIDTH};
            document.querySelectorAll('a').forEach(a => {{
                const img = a.querySelector('img');
                if (!img) return;
                const src = img.currentSrc || img.src || '';
                if (!src || src.startsWith('data:')) return;
                if (excludes.some(h => src.toLowerCase().includes(h))) return;
                if (!hints.some(h => src.includes(h))) return;
                const w = img.naturalWidth || img.width || 0;
                if (w && w < minW) return;
                const href = a.href || '';
                const text = (a.textContent || '').trim().slice(0, 120);
                out.push({{
                    img: src,
                    alt: img.alt || '',
                    href: href,
                    title: text,
                }});
            }});
            return out;
        }}
        """
    ) or []

    seen_src = set()
    results: list[dict] = []
    for item in items:
        src = item.get("img", "")
        if not src or src in seen_src:
            continue
        seen_src.add(src)
        text = " ".join([item.get("alt", ""), item.get("title", ""), item.get("href", "")])
        score = _similarity(text, product_name + " " + brand)
        results.append({
            "img":   src,
            "full":  _full_size_url(src),
            "alt":   item.get("alt", ""),
            "href":  item.get("href", ""),
            "score": round(score, 3),
        })
    return results


def _try_path(page, base_url: str, path_tpl: str, query: str,
              product_name: str, brand: str) -> tuple[list[dict], bool]:
    """Returns (candidates, nav_ok). nav_ok=False means goto failed."""
    url = f"{base_url}{path_tpl.format(q=quote(query))}"
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
    except Exception as e:
        print(f"  [brand site nav fail] {str(e)[:80]}")
        return [], False
    try:
        page.wait_for_selector("a img", timeout=5000)
    except Exception:
        pass
    return _scrape_page(page, product_name, brand), True


def _scrape_category(page, product_url_marker: str,
                     product_name: str, brand: str) -> list[dict]:
    """Collect <a> product links from a category listing page.

    Filters to anchors whose href contains BOTH product_url_marker AND
    the brand slug (e.g. "tommatech") — distributor sites like cw-enerji
    list many brands per category, brand_slug filter keeps results focused.

    Image scoring is deferred to the product page visit done by image_finder.
    """
    brand_slug = brand.lower().replace(" ", "-")
    items = page.evaluate(
        f"""
        () => {{
            const out = [];
            const marker = {product_url_marker!r};
            const brandSlug = {brand_slug!r};
            document.querySelectorAll('a').forEach(a => {{
                const href = a.href || '';
                if (!href.includes(marker)) return;
                if (brandSlug && !href.toLowerCase().includes(brandSlug)) return;
                const text = (a.textContent || '').trim().slice(0, 200);
                const img = a.querySelector('img');
                const imgSrc = img ? (img.currentSrc || img.src || '') : '';
                out.push({{ href: href, text: text, img: imgSrc }});
            }});
            return out;
        }}
        """
    ) or []

    seen_href = set()
    results: list[dict] = []
    for item in items:
        href = item.get("href", "")
        if not href or href in seen_href:
            continue
        seen_href.add(href)
        # score = similarity of (anchor text + slug from URL) against product name
        slug_text = href.rstrip("/").split("/")[-1].replace(".html", "").replace("-", " ")
        text_for_score = " ".join([item.get("text", ""), slug_text])
        score = _similarity(text_for_score, product_name + " " + brand)
        results.append({
            "img":   item.get("img", ""),
            "full":  _full_size_url(item.get("img", "")) if item.get("img") else "",
            "alt":   item.get("text", ""),
            "href":  href,
            "score": round(score, 3),
        })
    results.sort(key=lambda x: x["score"], reverse=True)
    return results


# Module-level cache: kategorinin ham ürün havuzu — her ürün için yeniden HTTP isteği önler
# key: (base_url, category_path, brand_slug)
# value: list of {href, raw_text, slug_text}  (scoring öncesi ham)
_CATEGORY_RAW_CACHE: dict = {}


def _scrape_category_http(base_url: str, category_path: str, marker: str,
                          product_name: str, brand: str) -> tuple[list[dict], bool]:
    """Fetch a category listing via plain HTTP (requests) and extract product
    candidates from raw HTML. Used for sites whose JS bot-detect bounces
    Playwright sessions (e.g. cw-enerji).

    Optimization (Faz 8.5): ham aday havuzu module-level cache'lenir; aynı
    base_url + category + brand kombinasyonu sonraki çağrılarda HTTP yapmaz,
    sadece scoring yeniden hesaplanır. cw-enerji TommaTech için 80s → 0.1s.

    Returns (candidates, nav_ok). nav_ok=False on network error.
    """
    brand_slug = brand.lower().replace(" ", "-")
    cache_key = (base_url, category_path, brand_slug)

    if cache_key in _CATEGORY_RAW_CACHE:
        # Cache hit — sadece scoring yap, HTTP yok
        raw_cands = _CATEGORY_RAW_CACHE[cache_key]
        print(f"     [cache hit] {len(raw_cands)} ham aday")
    else:
        # Cache miss — HTTP + parse
        url = f"{base_url}{category_path}"
        try:
            r = requests.get(
                url,
                headers={
                    "User-Agent": HTTP_USER_AGENT,
                    "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                },
                timeout=15,
                allow_redirects=True,
            )
        except Exception as e:
            print(f"  [brand site http fail] {str(e)[:80]}")
            return [], False

        if r.status_code != 200:
            print(f"  [brand site http {r.status_code}] {url[:90]}")
            return [], True

        expected = category_path.rstrip("/").split("/")[-1]
        if expected not in (r.url or ""):
            print(f"  [brand site yönlendirildi (http)] {r.url[:90]}")
            return [], True

        html = r.text

        # Extract all <a href="...marker..."> with optional anchor text
        pat = re.compile(
            r'<a[^>]+href="([^"]*?' + re.escape(marker) + r'[^"]*?)"[^>]*>(.*?)</a>',
            re.IGNORECASE | re.DOTALL,
        )
        seen_href: set[str] = set()
        raw_cands: list[dict] = []
        for m in pat.finditer(html):
            href = m.group(1).strip()
            if not href:
                continue
            if href.startswith("//"):
                href = "https:" + href
            elif href.startswith("/"):
                href = base_url.split("//")[0] + "//" + base_url.split("//")[1].split("/")[0] + href
            if brand_slug and brand_slug not in href.lower():
                continue
            if href in seen_href:
                continue
            seen_href.add(href)
            raw_text = re.sub(r"<[^>]+>", " ", m.group(2) or "").strip()
            slug_text = href.rstrip("/").split("/")[-1].replace(".html", "").replace("-", " ")
            raw_cands.append({
                "href": href, "raw_text": raw_text, "slug_text": slug_text,
            })
        _CATEGORY_RAW_CACHE[cache_key] = raw_cands

    # Per-product scoring
    results: list[dict] = []
    for rc in raw_cands:
        text_for_score = " ".join([rc["raw_text"], rc["slug_text"]])[:200]
        score = _similarity(text_for_score, product_name + " " + brand)
        results.append({
            "img":   "",
            "full":  "",
            "alt":   rc["raw_text"][:120],
            "href":  rc["href"],
            "score": round(score, 3),
        })
    results.sort(key=lambda x: x["score"], reverse=True)
    return results, True


def _try_category(page, base_url: str, category_path: str, marker: str,
                  product_name: str, brand: str) -> tuple[list[dict], bool]:
    """Visit a category listing page and extract product link candidates.

    Uses wait_until='load' so any JS-driven redirect (cw-enerji sometimes
    bounces bot-suspected sessions to /index.html) completes before we read
    the DOM. If we land somewhere other than the requested category, retry
    once with networkidle and a fresh navigation.
    """
    url = f"{base_url}{category_path}"
    expected_marker = category_path.rstrip("/").split("/")[-1]

    def _did_land() -> bool:
        return expected_marker in (page.url or "")

    try:
        page.goto(url, wait_until="load", timeout=NAV_TIMEOUT_MS)
    except Exception as e:
        print(f"  [brand site nav fail] {str(e)[:80]}")
        return [], False

    if not _did_land():
        # second attempt with networkidle in case the first request was bounced
        try:
            page.goto(url, wait_until="networkidle", timeout=NAV_TIMEOUT_MS + 4000)
        except Exception:
            pass
        if not _did_land():
            print(f"  [brand site yönlendirildi] {page.url[:90]}")
            return [], True  # nav ok (no network error), just empty

    try:
        page.wait_for_selector(f'a[href*="{marker}"]', timeout=5000)
    except Exception:
        pass
    return _scrape_category(page, marker, product_name, brand), True


# ── main entry point ──────────────────────────────────────────────────────────

def search_brand_site(
    group_id: str,
    product_name: str,
    brand: str,
    brand_site: str,
    variants: list[dict],
    review: dict,
) -> list[dict]:
    """
    Try the manufacturer's website with common search paths and the home page.
    Returns a list of candidates compatible with `image_finder._playwright_search`.

    Side effects: populates review["brand_site_queries"],
    review["brand_site_candidates"] for the audit trail.
    """
    from playwright.sync_api import sync_playwright

    base_url = f"https://{brand_site}".rstrip("/")
    queries = _build_queries(product_name, brand)
    review.setdefault("brand_site_queries", []).extend(queries)
    review.setdefault("brand_site_paths_tried", [])

    aggregated: list[dict] = []
    seen_href: set[str] = set()
    seen_img: set[str] = set()

    # Anchors that point at the brand homepage / shop root, not at a real
    # product page, would otherwise leak through (e.g. logo link on a
    # "no results" search page). Reject them outright.
    homepage_hrefs = {
        f"https://{brand_site}",
        f"https://{brand_site}/",
        f"http://{brand_site}",
        f"http://{brand_site}/",
        f"{base_url}",
        f"{base_url}/",
    }

    def _absorb(cands: list[dict]):
        new = 0
        for c in cands:
            href = c.get("href", "")
            img = c.get("img", "")
            if not (href or img):
                continue
            if href and href in homepage_hrefs:
                continue
            if href and href in seen_href:
                continue
            # only dedupe on img when img is actually present — kategori-mode
            # adayları img=""; bunlar href ile zaten dedupe'lanır
            if img and img in seen_img:
                continue
            if href:
                seen_href.add(href)
            if img:
                seen_img.add(img)
            aggregated.append(c)
            new += 1
        return new

    nav_failures = 0
    aborted = False
    category_cfg = BRAND_CATEGORY_PATHS.get(brand_site)

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=True,
                args=["--disable-blink-features=AutomationControlled"],
            )
            page = browser.new_page(
                viewport={"width": 1280, "height": 800},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/126.0.0.0 Safari/537.36"
                ),
            )
            page.set_extra_http_headers({
                "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            })
            page.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', {get: () => false});"
            )

            if category_cfg:
                # Category-listing mode (e.g. cw-enerji): site search is broken, scrape
                # category pages and extract product links directly.
                # Important: tüm kategorileri tara; MAX_CANDIDATES limit'i sona
                # bırakıyoruz çünkü ürün ilk kategoride değil ileride olabilir
                # (panel sorgusu sonrası inverter sorgusu farklı kategoride).
                marker = category_cfg["product_url_marker"]
                use_http = category_cfg.get("http_mode", False)
                review["brand_site_mode"] = "category_http" if use_http else "category"
                for cat_path in category_cfg["paths"]:
                    if aborted:
                        break
                    print(f"  [brand site kategori] {cat_path}")
                    review["brand_site_paths_tried"].append(cat_path)
                    if use_http:
                        cands, nav_ok = _scrape_category_http(
                            base_url, cat_path, marker, product_name, brand,
                        )
                    else:
                        cands, nav_ok = _try_category(
                            page, base_url, cat_path, marker, product_name, brand,
                        )
                    if not nav_ok:
                        nav_failures += 1
                        if nav_failures >= MAX_NAV_FAILURES:
                            print(f"  [brand site abort] {nav_failures} ardışık nav hatası")
                            review["brand_site_nav_aborted"] = True
                            aborted = True
                            break
                        continue
                    # only keep candidates with non-trivial relevance to the product name
                    cands = [c for c in cands if c["score"] >= 0.15]
                    added = _absorb(cands)
                    print(f"     {added} yeni aday (toplam {len(aggregated)})")
            else:
                # Generic search-path mode (e.g. bataryasan WordPress /?s=)
                review["brand_site_mode"] = "search"
                for q in queries:
                    if aborted or len(aggregated) >= MAX_CANDIDATES:
                        break
                    for path_tpl in SEARCH_PATHS[:MAX_PATHS_TO_TRY]:
                        print(f"  [brand site] '{q}' path={path_tpl}")
                        review["brand_site_paths_tried"].append(f"{q} {path_tpl}")
                        cands, nav_ok = _try_path(page, base_url, path_tpl, q, product_name, brand)
                        if not nav_ok:
                            nav_failures += 1
                            if nav_failures >= MAX_NAV_FAILURES:
                                print(f"  [brand site abort] {nav_failures} ardışık nav hatası — site erişilemez")
                                review["brand_site_nav_aborted"] = True
                                aborted = True
                                break
                            continue
                        added = _absorb(cands)
                        print(f"     {added} yeni aday (toplam {len(aggregated)})")
                        if added > 0:
                            break
                    if aborted or len(aggregated) >= MAX_CANDIDATES:
                        break

                # Last resort: home page scrape
                if not aggregated and not aborted:
                    print(f"  [brand site] ana sayfa deneniyor: {base_url}/")
                    try:
                        page.goto(base_url + "/", wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
                        try:
                            page.wait_for_selector("a img", timeout=5000)
                        except Exception:
                            pass
                        _absorb(_scrape_page(page, product_name, brand))
                    except Exception as e:
                        print(f"  [brand site ana sayfa hatası] {str(e)[:80]}")

            browser.close()
    except Exception as e:
        print(f"  [brand site hatası] {str(e)[:120]}")

    aggregated.sort(key=lambda x: x["score"], reverse=True)
    review["brand_site_candidates"] = len(aggregated)
    return aggregated[:MAX_CANDIDATES]
