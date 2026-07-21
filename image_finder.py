# -*- coding: utf-8 -*-
"""
Image finder with strict verification.

Strategy per product:
  1. Multi-query search (brand+name, brand+model_codes, brand only, model only)
  2. Collect candidates from all queries (deduped by href)
  3. For each top candidate: visit product page, extract title+body+og:title+images
  4. Score = title-similarity (brand-stripped, distinctive-word penalty) + spec-match bonus
  5. Reject category/listing pages (>15 images)
  6. Accept first candidate whose final_score >= VERIFY_SCORE

Sources:
  - teknovasyonarge.com  (all brands except HIMS)
  - elektromarketim.com  (HIMS brand)

Outputs:
  - downloaded_images/{group_id}/img_N.{ext}
  - review/{group_id}.json  (decision trace for manual audit)
"""

import os
import re
import json
import time
import warnings
import requests
from urllib.parse import quote, urlparse
import config

warnings.filterwarnings("ignore")

# ── constants ─────────────────────────────────────────────────────────────────

TEKNO_BASE   = "https://www.teknovasyonarge.com"
ELEKTRO_BASE = "https://www.elektromarketim.com"

MIN_SCORE     = 0.10   # very permissive — let page verification do the work
VERIFY_SCORE  = 0.35   # min final score (title sim + spec bonus) to accept

# Img URL substring blacklist — spec sheets, datasheets, brochures, icons.
# Bunlar ana ürün görseli değil; ürün sayfasında DOM order'da sızabilirler.
SPEC_EXCLUDE_KEYWORDS = (
    "spec", "datasheet", "data-sheet", "brosur", "brochure",
    "katalog", "catalog", "teknik", "ozellik", "tablo",
    "manual", "kullanim", "kullanım", "kullanma",
    "garanti", "warranty", "certificate", "sertifika",
    "icon", "favicon", "placeholder", "default",
)
SPEC_BONUS    = 0.20   # bonus per matching tech spec
SPEC_BONUS_MAX = 0.40
JS_TIMEOUT    = 15000
MAX_PAGES_TO_VISIT = 6  # cap product-page visits per product to control runtime

ELEKTRO_BRANDS = {"HIMS", "Hims"}

# ── Brand-site skip patterns (Faz 8 öğrenme) ─────────────────────────────────
# Bu kalıplara uyan ürünler için brand_site fallback ATLANIR — direkt Bing'e geçilir.
# Sebep: Bu modeller brand_site'ta yok, gereksiz 6-8dk kategori taraması yapıyordu.
# Empirik: cw-enerji'de Trio Inova/Castor/Zen/Plus-K, LFP MRN, TT Mobil yok.
BRAND_SITE_SKIP_PATTERNS = {
    "TommaTech": [
        "trio inova", "trio castor", "trio zen", "trio plus",
        "lfp mrn", "tt mobil", "lityum power cable",
        "spi tt", "36tn10",
    ],
}


def _should_skip_brand_site(brand: str, product_name: str) -> bool:
    """Bu ürün için brand_site'ı atla mı?"""
    patterns = BRAND_SITE_SKIP_PATTERNS.get(brand, [])
    name_lower = (product_name or "").lower()
    return any(p in name_lower for p in patterns)

# ── ADIM 1.1: Cross-group pHash duplicate prevention ─────────────────────────
# Bir görselin başka bir gruba kabul edilmiş bir görselle yakın olup olmadığını
# anlık kontrol eder. Distance <= _PHASH_DUP_DISTANCE ise kabul edilmez ve
# pipeline bir sonraki adayı dener. Cache her kabulden sonra disk'e serialize
# edilir (interrupt-safe).

_PHASH_CACHE_FILE = os.path.join(config.PROJECT_DIR, "_accepted_phash_cache.json")
_PHASH_DUP_DISTANCE = 8     # 16-bit phash; 256 bit toplam → distance 8 ≈ %3 farkla aynı görsel
_ACCEPTED_PHASH_INDEX: dict = {}   # group_id → [imagehash.ImageHash, ...]
_PHASH_LOADED = False


def _phash_load_cache():
    """Disk'teki accepted-phash cache'ini bir kez yükler (idempotent)."""
    global _ACCEPTED_PHASH_INDEX, _PHASH_LOADED
    if _PHASH_LOADED:
        return
    _PHASH_LOADED = True
    if not os.path.exists(_PHASH_CACHE_FILE):
        return
    try:
        import imagehash
        with open(_PHASH_CACHE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        _ACCEPTED_PHASH_INDEX = {
            gid: [imagehash.hex_to_hash(h) for h in hashes]
            for gid, hashes in data.items()
        }
        print(f"  [phash cache] {sum(len(v) for v in _ACCEPTED_PHASH_INDEX.values())} hash / {len(_ACCEPTED_PHASH_INDEX)} grup yüklendi")
    except Exception as e:
        print(f"  [phash cache load hatası] {str(e)[:80]}")


def _phash_save_cache():
    try:
        serialized = {
            gid: [str(h) for h in hashes]
            for gid, hashes in _ACCEPTED_PHASH_INDEX.items()
        }
        tmp = _PHASH_CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(serialized, f, ensure_ascii=False, indent=2)
        os.replace(tmp, _PHASH_CACHE_FILE)
    except Exception as e:
        print(f"  [phash cache save hatası] {str(e)[:80]}")


def _phash_compute(path: str):
    try:
        from PIL import Image
        import imagehash
        with Image.open(path) as img:
            return imagehash.phash(img.convert("RGB"), hash_size=16)
    except Exception:
        return None


def _phash_is_cross_group_duplicate(new_path: str, current_group_id: str) -> tuple[bool, str, int]:
    """
    Returns (is_duplicate, other_group_id, distance).
    Yeni dosya, current_group_id DIŞINDA bir gruba kabul edilmiş herhangi bir
    görsele Hamming distance <= _PHASH_DUP_DISTANCE ise duplicate sayılır.
    """
    h = _phash_compute(new_path)
    if h is None:
        return False, "", -1
    for gid, hashes in _ACCEPTED_PHASH_INDEX.items():
        if gid == current_group_id:
            continue
        for ph in hashes:
            d = h - ph
            if d <= _PHASH_DUP_DISTANCE:
                return True, gid, d
    return False, "", -1


def _phash_register_accepted(group_id: str, image_paths: list):
    """Bir gruba kabul edilen görsellerin pHash'lerini cache'e ekler ve diske yazar."""
    new_hashes = []
    for p in image_paths:
        h = _phash_compute(p)
        if h is not None:
            new_hashes.append(h)
    if new_hashes:
        _ACCEPTED_PHASH_INDEX[group_id] = new_hashes
        _phash_save_cache()

# Generic words excluded from "distinctive" matching
_COMMON_WORDS = {
    'güneş', 'panel', 'paneli', 'akü', 'batarya', 'şarj', 'cihazı', 'cihaz',
    'inverter', 'solar', 'enerji', 'sistem', 'sistemi', 'tip', 'tipi', 'için',
    'ile', 'lifepo4', 'jel', 'kurşun', 'şarjı', 'kontrol', 'sürücü',
    'elektrik', 'araç', 'istasyon', 'istasyonu', 'kablo', 'aksesuar',
    'pompa', 'rüzgar', 'türbin', 'modül', 'mppt', 'pwm', 'and', 'için',
    # Varyant tipi/yapısal terimler — Excel ürün adında var ama site'de
    # genelde yok (varyant seçici olarak gösterilir, isim'de değil).
    'abs', 'kutu', 'kutulu', 'kasa', 'kasalı', 'metal', 'plastik',
    'bms', 'bluetooth', 'siyah', 'beyaz', 'mavi', 'kırmızı',
    'duvar', 'taşınabilir', 'sabit', 'mobil', 'hibrit', 'hibrid',
    'paket', 'paketi', 'set', 'seti', 'serisi', 'series',
}


# ── text helpers ─────────────────────────────────────────────────────────────

def _keywords(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r'[a-zA-ZğüşıöçĞÜŞİÖÇ0-9]+', text) if len(w) > 2}


def _model_codes(text: str) -> set[str]:
    """
    Extract model codes — alphanumeric tokens containing a digit, all-caps
    acronyms, and capitalized series names following known model prefixes.

    Examples captured:
      - "HEVC-22" → 'hevc-22'
      - "100Ah", "3kW", "LiFePO4-100" → '100ah', '3kw'
      - "TOPCON", "MPPT", "BMS" → 'topcon', 'mppt'
      - "Trio Inova", "Trio Castor" → 'inova', 'castor' (ADIM 1.3)
      - "Hybrid-K", "Hybrid-S", "Plus-K" → 'hybrid-k', 'hybrid-s', 'plus-k'
    """
    codes: set[str] = set()

    # 1. Alphanumeric with digits: HEVC-22, 100Ah, 3kW, LiFePO4-100
    for m in re.findall(r'[A-Za-z]*\d+[A-Za-z]*(?:-\d+[A-Za-z]*)?', text):
        if len(m) >= 2 and m.lower() not in _COMMON_WORDS:
            codes.add(m.lower())

    # 2. All-caps acronyms (3+ chars): TOPCON, MPPT, BMS, HEVC
    for m in re.findall(r'\b[A-ZÇĞİÖŞÜ]{3,}\b', text):
        if m.lower() not in _COMMON_WORDS:
            codes.add(m.lower())

    # 3. ADIM 1.3: Hyphenated series suffixes — Plus-K, Hybrid-S, EVI-K
    # Capture WORD-Letter pattern (model suffix discriminator)
    for m in re.findall(r'\b[A-Za-zÇĞİÖŞÜçğıöşü]{3,}[-\s]([A-Za-z])\b', text):
        # m is just the suffix letter; we need the full Word-Letter compound
        pass  # handled by next pattern with full capture

    # 3b. Compound: "Hybrid K", "Hybrid-S", "Plus K" → 'hybrid-k', 'hybrid-s', 'plus-k'
    for m in re.findall(
        r'\b([A-Za-zÇĞİÖŞÜçğıöşü]{3,})[-\s]+([A-Za-z])(?:[\s.,)]|$)',
        text,
    ):
        word, suffix = m
        if word.lower() not in _COMMON_WORDS:
            codes.add(f"{word.lower()}-{suffix.lower()}")

    # 4. ADIM 1.3: Capitalized series name after a known "family" prefix
    # Trio Inova → 'inova', Trio Castor → 'castor', Trio Zen → 'zen'
    # Series prefixes: words that appear in many product names of same brand
    SERIES_PREFIXES = ('trio', 'duo', 'mono', 'multi', 'phoenix', 'blue', 'smart')
    for prefix in SERIES_PREFIXES:
        pattern = rf'\b{prefix}\s+([A-ZÇĞİÖŞÜ][a-zA-Zçğıöşü]{{2,}})'
        for m in re.findall(pattern, text, flags=re.IGNORECASE):
            ml = m.lower()
            if ml not in _COMMON_WORDS and ml not in SERIES_PREFIXES:
                codes.add(ml)

    return codes


def _normalize_spec(s: str) -> str:
    return re.sub(r'\s+', '', s or '').lower()


def _extract_variant_specs(variants: list[dict]) -> set[str]:
    """Pull all spec values from variants that contain digits (e.g., '100 Ah', '3 kW')."""
    specs: set[str] = set()
    for v in variants or []:
        for k in ('deger1', 'deger2'):
            val = (v.get(k) or '').strip()
            if val and re.search(r'\d', val):
                specs.add(_normalize_spec(val))
    return specs


def _similarity(text_a: str, text_b: str) -> float:
    ka, kb = _keywords(text_a), _keywords(text_b)
    if not ka or not kb:
        return 0.0
    return len(ka & kb) / min(len(ka), len(kb))


def _model_code_mismatch_penalty(our_text: str, page_text: str) -> float:
    """
    ADIM 1.3: Aynı model ailesinden farklı suffix varsa ceza.

    Örnek: bizim 'hybrid-k' var, sayfa 'hybrid-s' içeriyor → aynı 'hybrid' ailesi
    ama farklı suffix → penalty 0.15 (×base, çok agresif).

    Returns: 1.0 (no mismatch) or 0.15 (mismatch detected).
    """
    def _families(codes: set[str]) -> dict[str, set[str]]:
        d: dict[str, set[str]] = {}
        for c in codes:
            if "-" in c and c.count("-") == 1:
                a, b = c.split("-")
                if len(a) >= 3 and len(b) >= 1:
                    d.setdefault(a, set()).add(b)
        return d

    our_f = _families(_model_codes(our_text))
    page_f = _families(_model_codes(page_text))
    common_fams = set(our_f) & set(page_f)
    penalty = 1.0
    for fam in common_fams:
        if our_f[fam] and page_f[fam] and not (our_f[fam] & page_f[fam]):
            # Aynı aile ama suffix farklı (örn. hybrid-k vs hybrid-s)
            penalty *= 0.15
    return penalty


def _similarity_strict(our_name: str, page_title: str, brand: str) -> float:
    """
    Brand-stripped similarity with two penalties:
      - distinctive-word penalty (ADIM 1.2): ayırt edici kelime eksikse skor düşer
      - model code family mismatch (ADIM 1.3): aynı ailenin farklı suffix'i = ceza
    """
    strip = lambda t: re.sub(re.escape(brand), '', t or '', flags=re.IGNORECASE).strip()
    co = strip(our_name)
    ct = strip(page_title)
    ko = _keywords(co)
    kt = _keywords(ct)
    if not ko or not kt:
        return 0.0
    base = len(ko & kt) / min(len(ko), len(kt))
    distinctive = ko - _COMMON_WORDS
    if distinctive:
        missing = len(distinctive - kt) / len(distinctive)
        # ADIM 1.2: sertleştirilmiş ceza
        # >= 0.4 (eskiden > 0.5) eksik kelime → çarpan (1 - missing) (eskiden 1 - missing*0.8)
        # Örnek: "Trio Inova" vs "Trio Hybrid S": distinctive={trio,inova},
        #        missing={inova}=0.5 → base * 0.5 = 0.5*0.5 = 0.25 (eski: 0.3)
        if missing >= 0.4:
            base = base * (1 - missing)

    # ADIM 1.3: model code family mismatch
    base *= _model_code_mismatch_penalty(our_name, page_title)

    return round(base, 3)


def _spec_match_count(our_specs: set[str], page_text: str) -> tuple[int, list[str]]:
    if not our_specs:
        return 0, []
    page_norm = _normalize_spec(page_text)
    matched = [s for s in our_specs if len(s) >= 2 and s in page_norm]
    return len(matched), matched


def _short_name(product_name: str, brand: str, n: int = 4) -> str:
    clean = re.sub(r'\s+', ' ', product_name).strip()
    if clean.lower().startswith(brand.lower()):
        clean = clean[len(brand):].strip()
    return " ".join(clean.split()[:n])


def _sanitize_dir(name: str) -> str:
    return re.sub(r'[\\/*?:"<>|]', "_", name)


def _full_size_url(url: str) -> str:
    url = re.sub(r'_min(\.\w+)(\?|$)', r'\1\2', url)
    url = re.sub(r'-K(\.\w+)(\?|$)', r'\1\2', url)
    return url


# ── downloader ────────────────────────────────────────────────────────────────

def _is_likely_product_image(path: str) -> tuple[bool, str]:
    """İndirilen dosyayı PIL ile aç + heuristic kontrol.
    Returns (uygun_mu, sebep)."""
    try:
        from PIL import Image
        img = Image.open(path)
        w, h = img.size
        sz = os.path.getsize(path)
        ar = w / max(h, 1)
        # Logo: kare + çok küçük dosya
        if 0.85 <= ar <= 1.18 and sz < 25_000:
            return False, f"logo_şüphesi (ar={ar:.2f}, {sz}B)"
        # Icon / placeholder
        if sz < 10_000:
            return False, f"icon/placeholder ({sz}B)"
        # Spec sheet: portrait + büyük dosya
        if (h / max(w, 1)) > 1.25 and sz > 40_000:
            return False, f"spec_sheet_şüphesi (h/w={h/w:.2f}, {sz}B)"
        # Çok yatay banner
        if ar > 2.5:
            return False, f"banner_şüphesi (ar={ar:.2f})"
        # Çok küçük boyut
        if w < 200 or h < 200:
            return False, f"çok_küçük ({w}x{h})"
        return True, "ok"
    except Exception as e:
        return True, f"kontrol_atlandı ({e})"  # PIL açamazsa kabul et (bozulma yok)


def _download(url: str, dest: str, min_bytes: int = 8_000,
              quality_check: bool = True) -> bool:
    try:
        referer = f"https://{urlparse(url).netloc}/"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0 Safari/537.36",
            "Referer": referer,
        }
        r = requests.get(url, headers=headers, timeout=15, stream=True)
        if r.status_code != 200:
            return False
        ctype = r.headers.get("Content-Type", "")
        if "image" not in ctype and not any(
            url.lower().split("?")[0].endswith(e) for e in (".jpg", ".jpeg", ".png", ".webp")
        ):
            return False
        with open(dest, "wb") as f:
            for chunk in r.iter_content(8192):
                f.write(chunk)
        if os.path.getsize(dest) < min_bytes:
            os.remove(dest)
            return False
        # Heuristic kalite kontrolü — logo/spec/banner yakalandığında reject
        if quality_check:
            ok, reason = _is_likely_product_image(dest)
            if not ok:
                print(f"  [qc reject] {url[-50:]} → {reason}")
                os.remove(dest)
                return False
        return True
    except Exception:
        pass
    if os.path.exists(dest):
        os.remove(dest)
    return False


# ── Playwright with retry ─────────────────────────────────────────────────────

def _pw_goto_retry(page, url: str, max_retries: int = 2) -> bool:
    from playwright.sync_api import TimeoutError as PWTimeout, Error as PWError
    for attempt in range(max_retries + 1):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            return True
        except (PWTimeout, PWError) as e:
            if attempt == max_retries:
                print(f"  [navigate vazgeçildi] {str(e)[:80]}")
                return False
            wait = 3 + attempt * 5
            print(f"  [navigate yeniden {wait}s] {str(e)[:60]}")
            time.sleep(wait)
    return False


def _playwright_search(search_url: str, product_name: str, brand: str,
                       max_results: int = 12) -> list[dict]:
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

    results = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page()
            page.set_extra_http_headers({"Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8"})
            if not _pw_goto_retry(page, search_url):
                browser.close()
                return []
            try:
                page.wait_for_selector(
                    "img[src*='myassets'], img[src*='-K.'], img[src*='ccdn']",
                    timeout=JS_TIMEOUT,
                )
            except PWTimeout:
                pass

            items = page.evaluate("""
            () => {
                const out = [];
                document.querySelectorAll('img').forEach(img => {
                    const src = img.currentSrc || img.src || '';
                    if (!src || src.includes('data:')) return;
                    const isTekno = src.includes('/myassets/products/');
                    const isElektro = (
                        (src.includes('ccdn.elektromarketim') && !src.includes('/content/')) ||
                        (src.includes('www.elektromarketim.com') && src.includes('-K.') &&
                         !src.includes('/Data/'))
                    ) && !src.includes('/logo');
                    if (!isTekno && !isElektro) return;
                    const link = img.closest('a');
                    const card = img.closest('li') || img.closest('article') ||
                                 img.parentElement?.parentElement;
                    const titleEl = card?.querySelector(
                        'h2,h3,h4,p[class*="title"],span[class*="name"],a[href*="urun"]'
                    );
                    out.push({
                        img:   src,
                        alt:   img.alt || '',
                        href:  link ? link.href : '',
                        title: titleEl ? titleEl.textContent.trim().slice(0, 120) : ''
                    });
                });
                return out;
            }
            """)
            browser.close()

            seen = set()
            for item in items:
                src = item["img"]
                if src in seen:
                    continue
                seen.add(src)
                text = item["alt"] + " " + item["title"] + " " + item["href"]
                score = _similarity(text, product_name + " " + brand)
                results.append({
                    "img":   src,
                    "full":  _full_size_url(src),
                    "alt":   item["alt"],
                    "href":  item["href"],
                    "score": round(score, 3),
                })
            results.sort(key=lambda x: x["score"], reverse=True)
    except Exception as e:
        print(f"  [arama hatası] {str(e)[:80]}")
    return results[:max_results]


def _playwright_product_page(
    product_url: str,
    img_path_hints: tuple | None = None,
    img_exclude_hints: tuple | None = None,
) -> tuple[str, str, list[str]]:
    """Returns (page_title, lowercase_combined_text, [image_urls]).

    Image priority:
      1. og:image (most reliable — site declares this as the social preview img)
      2. ld+json Product.image (Schema.org main product images)
      3. DOM order images that pass path/exclude filters and SPEC_EXCLUDE_KEYWORDS

    img_path_hints / img_exclude_hints: when provided, image filtering uses
    generic path containment (any-hint inclusion, any-exclude rejection).
    When None (default), the legacy Teknovasyon + Elektromarketim filter is used
    for backwards compatibility.
    """
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

    urls: list[str] = []
    page_title = ""
    page_text = ""

    use_generic = img_path_hints is not None
    hints_list = list(img_path_hints or [])
    excludes_list = [e.lower() for e in (img_exclude_hints or [])]

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page()
            if not _pw_goto_retry(page, product_url):
                browser.close()
                return "", "", []
            try:
                wait_sel = ("a img" if use_generic
                            else "img[src*='myassets'], img[src*='-K.'], img[src*='ccdn']")
                page.wait_for_selector(wait_sel, timeout=10000)
            except PWTimeout:
                pass

            # JS sadece ham veri çekiyor; filtreleme + öncelik Python'da.
            data = page.evaluate(r"""
            () => {
                const ogT = document.querySelector('meta[property="og:title"]');
                const ogIm = document.querySelector('meta[property="og:image"]') ||
                             document.querySelector('meta[name="og:image"]');
                const ld = document.querySelector('script[type="application/ld+json"]');
                let ldName = '';
                let ldImages = [];
                try {
                    if (ld) {
                        const j = JSON.parse(ld.textContent);
                        const items = Array.isArray(j) ? j : [j];
                        for (const it of items) {
                            if (it && it['@type'] === 'Product') {
                                if (it.name && !ldName) ldName = it.name;
                                if (it.image) {
                                    const im = Array.isArray(it.image) ? it.image : [it.image];
                                    for (const i of im) {
                                        if (typeof i === 'string') ldImages.push(i);
                                        else if (i && i.url) ldImages.push(i.url);
                                    }
                                }
                                break;
                            }
                        }
                    }
                } catch(e) {}
                // Title priority: og:title > ld+json Product.name > product-specific h1 >
                // generic h1 (skip placeholders) > document.title
                let titleStr = '';
                if (ogT && ogT.content) titleStr = ogT.content.trim();
                if (!titleStr && ldName) titleStr = ldName.trim();
                if (!titleStr) {
                    const h1s = document.querySelectorAll(
                        'h1.product_title, h1.entry-title, h1[itemprop="name"], ' +
                        '[itemprop="name"] h1, h1[class*="product"], h1[class*="title"]'
                    );
                    if (h1s.length) titleStr = h1s[0].textContent.trim();
                }
                if (!titleStr) {
                    // generic h1 fallback — skip placeholders
                    for (const h of document.querySelectorAll('h1')) {
                        const t = (h.textContent || '').trim();
                        if (t.length > 10 &&
                            !/^(mağaza|mığaza|ürün)\s*ürünü?$/i.test(t) &&
                            !/^(home|anasayfa)$/i.test(t)) {
                            titleStr = t;
                            break;
                        }
                    }
                }
                if (!titleStr) titleStr = (document.title || '').trim();
                const body = (document.body.innerText || '').slice(0, 8000);
                const domImgs = Array.from(document.querySelectorAll('img'))
                    .map(i => i.currentSrc || i.src || '')
                    .filter(s => s);
                return {
                    title: titleStr,
                    ogTitle: ogT ? ogT.content : '',
                    ogImage: ogIm ? (ogIm.content || ogIm.getAttribute('content') || '') : '',
                    ldName: ldName,
                    ldImages: ldImages,
                    body: body,
                    imgs: domImgs,
                };
            }
            """) or {}
            browser.close()

            page_title = (data.get("title") or data.get("ldName") or data.get("ogTitle") or "").strip()
            combined = " ".join([
                page_title,
                data.get("ogTitle", "") or "",
                data.get("ldName", "") or "",
                data.get("body", "") or "",
            ])
            page_text = combined.lower()

            def _passes(src: str) -> bool:
                if not src or src.startswith("data:"):
                    return False
                lower = src.lower()
                if any(k in lower for k in SPEC_EXCLUDE_KEYWORDS):
                    return False
                if use_generic:
                    if not any(h in src for h in hints_list):
                        return False
                    if any(e in lower for e in excludes_list):
                        return False
                else:
                    ok = (
                        "/myassets/products/" in src or
                        ("ccdn.elektromarketim" in src and "/content/" not in src and "/logo" not in src) or
                        ("www.elektromarketim.com" in src and "-K." in src and
                         "/Data/" not in src and "/logo" not in src)
                    )
                    if not ok:
                        return False
                return True

            seen: set[str] = set()
            # Priority 1: og:image
            og_image = data.get("ogImage") or ""
            # Priority 2: ld+json Product.image (multiple possible)
            ld_images = data.get("ldImages") or []
            # Priority 3: DOM order
            dom_imgs = data.get("imgs") or []

            for s in [og_image] + list(ld_images) + list(dom_imgs):
                if not _passes(s):
                    continue
                full = _full_size_url(s)
                if full in seen:
                    continue
                seen.add(full)
                urls.append(full)
    except Exception as e:
        print(f"  [ürün sayfası hatası] {str(e)[:80]}")
    return page_title, page_text, urls


def _save_review(review: dict):
    review_dir = os.path.join(config.PROJECT_DIR, "review")
    os.makedirs(review_dir, exist_ok=True)
    path = os.path.join(review_dir, f"{_sanitize_dir(review['group_id'])}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(review, f, ensure_ascii=False, indent=2)


# ── main entry point ──────────────────────────────────────────────────────────

def find_and_download_images(
    group_id: str,
    product_name: str,
    brand: str,
    variants: list[dict] | None = None,
    max_images: int = None,
) -> list[str]:
    """
    Multi-strategy search + page-level verification.
    Writes a detailed JSON trace to review/{group_id}.json for audit.
    Returns list of local file paths.
    """
    if max_images is None:
        max_images = config.MAX_IMAGES_PER_PRODUCT
    variants = variants or []

    # ADIM 1.1: pHash cross-group duplicate guard
    _phash_load_cache()

    save_dir = os.path.join(config.IMAGES_DIR, _sanitize_dir(group_id))
    os.makedirs(save_dir, exist_ok=True)

    review = {
        "group_id": group_id,
        "product_name": product_name,
        "brand": brand,
        "specs": [],
        "model_codes": [],
        "queries": [],
        "candidates_visited": [],
        "accepted": None,
        "accepted_source": None,
        "brand_site_attempt": False,
        "brand_site_queries": [],
        "brand_site_candidates": 0,
        "rejection_reasons": [],
    }

    # Already downloaded?
    existing = sorted([
        os.path.join(save_dir, f) for f in os.listdir(save_dir)
        if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
    ])
    if existing:
        review["accepted"] = "Önceden indirilmiş"
        _save_review(review)
        return existing[:max_images]

    our_specs = _extract_variant_specs(variants)
    our_models = _model_codes(product_name)
    review["specs"] = sorted(our_specs)
    review["model_codes"] = sorted(our_models)
    print(f"  Spec: {sorted(our_specs)}  Model: {sorted(our_models)}")

    is_elektro = brand in ELEKTRO_BRANDS
    base = ELEKTRO_BASE if is_elektro else TEKNO_BASE

    def _make_url(q: str) -> str:
        return f"{base}/arama?q={quote(q)}" if is_elektro else f"{base}/arama/{quote(q)}"

    # Multi-strategy queries
    short4 = _short_name(product_name, brand, n=4)
    short3 = _short_name(product_name, brand, n=3)
    short2 = _short_name(product_name, brand, n=2)
    model_str = " ".join(sorted(our_models)[:2])

    raw_queries = [
        f"{brand} {short4}",
        f"{brand} {short2}",
    ]
    if model_str:
        raw_queries.append(f"{brand} {model_str}")
    raw_queries.append(brand)
    if model_str:
        raw_queries.append(model_str)

    seen = set()
    queries = []
    for q in raw_queries:
        q = q.strip()
        if q and q not in seen:
            seen.add(q)
            queries.append(q)

    # Collect candidates from all queries
    all_candidates: list[dict] = []
    seen_href: set[str] = set()
    for q in queries:
        url = _make_url(q)
        print(f"  Arama: '{q}'")
        review["queries"].append(q)
        cands = _playwright_search(url, product_name, brand)
        new = 0
        for c in cands:
            href = c.get("href", "")
            if href and href not in seen_href:
                seen_href.add(href)
                all_candidates.append(c)
                new += 1
        print(f"     {new} yeni aday (toplam {len(all_candidates)})")
        if len(all_candidates) >= 20:
            break

    if not all_candidates:
        review["rejection_reasons"].append("Primer kaynakta hiçbir sorgu sonuç döndürmedi")
        print(f"  Primer kaynakta aday yok — brand site fallback denenecek")
    else:
        all_candidates.sort(key=lambda x: x["score"], reverse=True)
        print(f"  {len(all_candidates)} aday, doğrulama başlıyor (max {MAX_PAGES_TO_VISIT} sayfa)")

    downloaded: list[str] = []
    tried: set[str] = set()

    def _try_dl(url: str) -> bool:
        if not url or url in tried:
            return False
        tried.add(url)
        full = _full_size_url(url)
        tried.add(full)
        ext = ".jpg"
        for e in (".png", ".webp", ".jpeg"):
            if e in url.lower().split("?")[0]:
                ext = e
                break
        dest = os.path.join(save_dir, f"img_{len(downloaded)+1}{ext}")
        if _download(full, dest) or _download(url, dest):
            # ADIM 1.1: cross-group phash duplicate kontrolü
            is_dup, other_gid, dist = _phash_is_cross_group_duplicate(dest, group_id)
            if is_dup:
                print(f"     [phash dup] {os.path.basename(dest)} ile {other_gid} arasında d={dist} (<{_PHASH_DUP_DISTANCE}) → reddedildi")
                try:
                    os.remove(dest)
                except OSError:
                    pass
                return False
            downloaded.append(dest)
            return True
        return False

    accepted_href = None
    for c in all_candidates[:MAX_PAGES_TO_VISIT]:
        if downloaded:
            break
        if c["score"] < MIN_SCORE:
            continue

        page_title, page_text, page_imgs = _playwright_product_page(c["href"])
        if not page_title:
            review["candidates_visited"].append({
                "href": c["href"], "page_title": "", "vscore": 0,
                "spec_matches": 0, "final_score": 0,
                "page_image_count": 0, "accepted": False, "reason": "Sayfa yüklenemedi",
            })
            continue

        vscore = _similarity_strict(product_name, page_title, brand)
        spec_n, spec_list = _spec_match_count(our_specs, page_text)
        spec_bonus = min(SPEC_BONUS_MAX, spec_n * SPEC_BONUS)

        # Bonus for model code match in page title
        title_models = _model_codes(page_title)
        model_match = len(our_models & title_models)
        model_bonus = min(0.2, model_match * 0.15)

        final_score = round(vscore + spec_bonus + model_bonus, 3)
        is_category = len(page_imgs) > 15

        cand = {
            "href": c["href"],
            "search_score": c["score"],
            "page_title": page_title[:150],
            "vscore": vscore,
            "spec_matches": spec_n,
            "matched_specs": spec_list,
            "model_match": model_match,
            "final_score": final_score,
            "page_image_count": len(page_imgs),
            "accepted": False,
            "reason": "",
        }
        print(f"  -> '{page_title[:55]}' v={vscore} spec={spec_n} model={model_match} final={final_score}")

        if is_category:
            cand["reason"] = f"Kategori sayfası ({len(page_imgs)} görsel)"
            review["candidates_visited"].append(cand)
            print(f"     red: kategori sayfası")
            continue

        if final_score < VERIFY_SCORE:
            cand["reason"] = f"Skor düşük (< {VERIFY_SCORE})"
            review["candidates_visited"].append(cand)
            print(f"     red: skor")
            continue

        for url in page_imgs:
            if len(downloaded) >= max_images:
                break
            _try_dl(url)

        if downloaded:
            cand["accepted"] = True
            cand["reason"] = f"Kabul edildi, {len(downloaded)} görsel"
            accepted_href = c["href"]
            print(f"     KABUL: {len(downloaded)} görsel indirildi")
        else:
            cand["reason"] = "İndirme başarısız"
        review["candidates_visited"].append(cand)

    # If primary source produced images, record source and finish
    if downloaded:
        review["accepted"] = accepted_href
        review["accepted_source"] = "elektromarketim" if is_elektro else "teknovasyon"
        # ADIM 1.1: pHash cache'e kayıt — diğer gruplar bu görselleri tanısın
        _phash_register_accepted(group_id, downloaded)
        _save_review(review)
        return downloaded

    # ── Step 2.5: brand-site fallback ────────────────────────────────────────
    brand_site = config.BRAND_SITES.get(brand)
    if brand_site and _should_skip_brand_site(brand, product_name):
        print(f"  Brand-site ATLANIYOR ({brand_site}) — pattern bilinen 'site'te yok'")
        review["brand_site_skipped"] = True
        brand_site = None  # bing fallback'a düş
    if brand_site:
        print(f"  Üretici site fallback: {brand_site}")
        review["brand_site_attempt"] = True
        try:
            from brand_site_scraper import (
                search_brand_site,
                PRODUCT_IMAGE_PATH_HINTS,
                EXCLUDE_IMAGE_HINTS,
                get_brand_img_hints,
                get_brand_id_patterns,
            )
        except Exception as e:
            print(f"  [brand site import hatası] {str(e)[:120]}")
            review["rejection_reasons"].append("Hiçbir aday VERIFY_SCORE'u geçemedi")
            _save_review(review)
            return downloaded

        bs_candidates = search_brand_site(
            group_id, product_name, brand, brand_site, variants, review
        )
        bs_candidates.sort(key=lambda x: x["score"], reverse=True)
        print(f"  {len(bs_candidates)} brand site aday, doğrulama başlıyor")

        # Per-brand-site image filter override (e.g. cw-enerji /images/product only)
        site_hints = get_brand_img_hints(brand_site)
        if site_hints:
            img_include, img_exclude = site_hints
        else:
            img_include, img_exclude = PRODUCT_IMAGE_PATH_HINTS, EXCLUDE_IMAGE_HINTS

        # Per-site product-id matching: when both url and img embed the same id,
        # keep only img URLs whose id == the product page's id (rejects related
        # products that share the page's img grid, e.g. cw-enerji).
        id_pats = get_brand_id_patterns(brand_site)

        for c in bs_candidates[:MAX_PAGES_TO_VISIT]:
            if downloaded:
                break
            if c["score"] < MIN_SCORE:
                continue

            page_title, page_text, page_imgs = _playwright_product_page(
                c["href"],
                img_path_hints=img_include,
                img_exclude_hints=img_exclude,
            )
            if not page_title:
                review["candidates_visited"].append({
                    "href": c["href"], "page_title": "", "vscore": 0,
                    "spec_matches": 0, "final_score": 0,
                    "page_image_count": 0, "accepted": False,
                    "source": "brand_site", "reason": "Sayfa yüklenemedi",
                })
                continue

            # Apply per-site product-id filter (e.g. cw-enerji): keep only
            # img URLs whose embedded id matches the product URL's id.
            if id_pats and page_imgs:
                url_pat, img_pat = id_pats
                m = re.search(url_pat, c["href"])
                if m:
                    pid = m.group(1)
                    filtered = []
                    for u in page_imgs:
                        mi = re.search(img_pat, u)
                        if mi and mi.group(1) == pid:
                            filtered.append(u)
                    if filtered:
                        print(f"  [id-match] {len(filtered)}/{len(page_imgs)} img kaldı (id={pid})")
                        page_imgs = filtered

            vscore = _similarity_strict(product_name, page_title, brand)
            spec_n, spec_list = _spec_match_count(our_specs, page_text)
            spec_bonus = min(SPEC_BONUS_MAX, spec_n * SPEC_BONUS)
            title_models = _model_codes(page_title)
            model_match = len(our_models & title_models)
            model_bonus = min(0.2, model_match * 0.15)
            final_score = round(vscore + spec_bonus + model_bonus, 3)
            # Brand-site adayları zaten URL marker ile gerçek ürün sayfası oldukları
            # garantili (e.g. cw-enerji /tr/urun/...). Cw-enerji ürün sayfaları 100+
            # related ürün thumbnail içeriyor; primer kaynak için anlamlı olan
            # >15 img kategori reddi burada false-positive üretiyor — bypass.
            is_category = False

            cand = {
                "href": c["href"],
                "search_score": c["score"],
                "page_title": page_title[:150],
                "vscore": vscore,
                "spec_matches": spec_n,
                "matched_specs": spec_list,
                "model_match": model_match,
                "final_score": final_score,
                "page_image_count": len(page_imgs),
                "accepted": False,
                "source": "brand_site",
                "reason": "",
            }
            print(f"  -> [brand] '{page_title[:50]}' v={vscore} spec={spec_n} model={model_match} final={final_score} imgs={len(page_imgs)}")

            if is_category:
                cand["reason"] = f"Kategori sayfası ({len(page_imgs)} görsel)"
                review["candidates_visited"].append(cand)
                print(f"     red: kategori sayfası")
                continue
            if final_score < VERIFY_SCORE:
                cand["reason"] = f"Skor düşük (< {VERIFY_SCORE})"
                review["candidates_visited"].append(cand)
                print(f"     red: skor")
                continue

            for url in page_imgs:
                if len(downloaded) >= max_images:
                    break
                _try_dl(url)

            if downloaded:
                cand["accepted"] = True
                cand["reason"] = f"Kabul edildi, {len(downloaded)} görsel"
                accepted_href = c["href"]
                review["accepted_source"] = "brand_site"
                print(f"     KABUL (brand site): {len(downloaded)} görsel indirildi")
            else:
                cand["reason"] = "İndirme başarısız"
            review["candidates_visited"].append(cand)

    # ── ADIM 3.4: Bing image search son fallback ────────────────────────────
    if not downloaded:
        try:
            from bing_image_search import download_from_bing
            print(f"  Bing fallback denenir...")
            review["bing_attempt"] = True
            bing_paths = download_from_bing(group_id, product_name, brand,
                                            variants=variants,
                                            max_images=max_images)
            if bing_paths:
                downloaded = bing_paths
                accepted_href = "bing_image_search"
                review["accepted_source"] = "bing"
                review["bing_downloaded"] = len(bing_paths)
                print(f"  KABUL (bing): {len(bing_paths)} görsel indirildi")
        except Exception as e:
            print(f"  [bing fallback hatası] {str(e)[:120]}")
            review["bing_error"] = str(e)[:200]

    if downloaded:
        review["accepted"] = accepted_href
        # ADIM 1.1: pHash cache'e kayıt (brand-site / bing dalı)
        _phash_register_accepted(group_id, downloaded)
    else:
        review["rejection_reasons"].append("Hiçbir aday VERIFY_SCORE'u geçemedi (bing dahil)")

    _save_review(review)
    return downloaded
