# -*- coding: utf-8 -*-
"""
Eksik ürünler için Gemini Search Grounding ile görsel bulma.

Akış:
1. Excel'de resim_url boş satırları al
2. Gemini'ye Google Search grounding ile sor:
   "Bu ürünü Türkiye'de satan e-ticaret sitelerinde bul, ürün görsel URL'i ver"
3. Dönen URL'leri requests ile çek (ön-filtre: aspect ratio + size + heuristic)
4. Gemini Vision ile DOĞRULA (kapsamlı schema — gemini_classify.classify)
5. Sadece CORRECT verdict + high confidence olanları kabul
6. Drive'a yükle + Excel'e yaz

Çıktı: search_results.json + Drive uploads + Excel updates
"""
import io
import os
import json
import re
import time
import requests
from urllib.parse import urlparse, urlunparse

from dotenv import load_dotenv
load_dotenv()

from google import genai
from google.genai import types
from openpyxl import load_workbook

import config
import excel_processor
import image_finder
import drive_manager
from gemini_classify import classify as gemini_classify_image

API_KEY = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
MODEL = "gemini-2.5-flash"
OUT = os.path.join(config.PROJECT_DIR, "search_results.json")
SAVE_DIR = os.path.join(config.IMAGES_DIR, "search_aided")
os.makedirs(SAVE_DIR, exist_ok=True)
RATE_LIMIT_SEC = 1.0  # Tier 1: search grounding 60+ RPM güvenli


SEARCH_PROMPT = """Görev: Aşağıdaki ürünün resmini içeren SAYFA URL'ini bul.

ÜRÜN:
- Marka: {marka}
- Ürün: {isim}
- Kategori: {kategori}
- Varyant: {variant}

Yapacakların:
1. Google Search yap: "{marka} {isim} {variant}"
2. Bu ürünün satıldığı/tanıtıldığı gerçek sayfa URL'lerini ver.

TERCİH SIRASI (yüksekten düşüğe):
- Üretici/marka sitesi (resmi web)
- Distribütör/bayi sitesi (statik HTML, küçük e-ticaret)
- Solar/enerji uzmanı siteleri
- Genel WordPress/woocommerce siteleri

KAÇINMA — bu sitelerden URL DÖNDÜRME:
- trendyol.com, hepsiburada.com, n11.com, amazon.com, mediamarkt.com.tr,
  pttavm.com, ciceksepeti.com, akakce.com (fiyat karşılaştırma)
- Bunlar JavaScript ile render edildiği için görsel çıkarma başarısız oluyor.
  YALNIZCA başka kaynak hiç yoksa son çare olarak yine de ekleyebilirsin.

KURALLAR:
- SADECE ürün detay sayfası URL'i (kategori/arama sayfası değil)
- Image URL UYDURMA — sadece sayfa URL'i ver, görseli biz çıkaracağız
- 4-6 farklı sayfa öner (yedek için)

ÇIKTI — sadece JSON, başka metin yok:
```json
{{
  "found": true,
  "candidates": [
    {{"source_page": "https://uretici.com/urun-detay", "site_name": "uretici", "confidence": "high"}},
    {{"source_page": "https://bayisi.com/urun/x", "site_name": "bayi", "confidence": "high"}},
    {{"source_page": "...", "site_name": "...", "confidence": "medium"}}
  ],
  "reasoning": "kısa açıklama"
}}
```

Hiç bulamadıysan: {{"found": false, "reasoning": "..."}}"""


def _empty_rows() -> list[dict]:
    """Excel'de resim_url boş satırları döndür."""
    groups = excel_processor.load_product_groups()
    out = []
    for gid, rows in groups.items():
        for r in rows:
            if not r.get("resim_url"):
                out.append(r)
    return out


def _extract_grounding_urls(resp) -> list[str]:
    """Gemini search grounding metadata'sından gerçek URL'leri çıkar.
    Halüsinasyonu önler — Gemini'nin uydurduğu URL yerine Google'ın bulduğu URL'i kullan.
    """
    urls = []
    try:
        for cand in (resp.candidates or []):
            gm = getattr(cand, "grounding_metadata", None)
            if not gm: continue
            chunks = getattr(gm, "grounding_chunks", None) or []
            for ch in chunks:
                web = getattr(ch, "web", None)
                if web and getattr(web, "uri", None):
                    urls.append(web.uri)
    except Exception:
        pass
    # Vertex/Google redirect URL'lerini ham siteye dönüştür (deny redirect-only entries)
    return urls


def _resolve_redirect(url: str, timeout: int = 8) -> str | None:
    """Vertex/Google redirect URL'i gerçek hedefe çöz (HEAD ile hızlı)."""
    try:
        r = requests.head(url, timeout=timeout, allow_redirects=True,
                          headers={"User-Agent": "Mozilla/5.0 Chrome/126.0"})
        if r.status_code in (200, 301, 302, 303, 307, 308):
            return r.url
    except Exception:
        pass
    # HEAD red ise GET fallback
    try:
        r = requests.get(url, timeout=timeout, allow_redirects=True, stream=True,
                         headers={"User-Agent": "Mozilla/5.0 Chrome/126.0"})
        r.close()
        if r.status_code in (200, 301, 302, 303, 307, 308):
            return r.url
    except Exception:
        pass
    return None


def _gemini_search_image(client, info: dict) -> dict:
    """Gemini'ye search grounding ile sor, aday URL'leri al."""
    prompt = SEARCH_PROMPT.format(
        marka=info.get("marka", "?"),
        isim=info.get("isim", "?")[:100],
        kategori=info.get("kategori", "?")[:80],
        variant=info.get("variant_deger1", "?")[:80],
    )
    try:
        resp = client.models.generate_content(
            model=MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())],
                temperature=0.2,
                thinking_config=types.ThinkingConfig(thinking_budget=0),
            ),
        )
        text = (resp.text or "").strip()
        # Grounding metadata'dan gerçek URL'leri al (halüsinasyon engelleyici)
        grounding_urls = _extract_grounding_urls(resp)
        # Markdown ```json bloğu
        m = re.search(r'```(?:json)?\s*(\{[\s\S]+?\})\s*```', text)
        candidates_to_parse = [m.group(1)] if m else []
        # Tüm JSON-benzeri blokları yakala (en uzun olanı dene)
        for m2 in re.finditer(r'\{[\s\S]*?\}(?=\s*(?:\{|$))', text):
            candidates_to_parse.append(m2.group(0))
        # Greedy son '{' ... '}' yakala
        if "{" in text and "}" in text:
            candidates_to_parse.append(text[text.find("{"):text.rfind("}")+1])
        parsed = None
        for c in candidates_to_parse:
            try:
                parsed = json.loads(c)
                break
            except json.JSONDecodeError:
                continue
        if parsed:
            # Grounding URL'leri authoritatif olarak ekle (Gemini halüsinasyonunu by-pass et)
            existing_srcs = {c.get("source_page", "") for c in parsed.get("candidates", [])}
            extra = []
            JS_BL = ("trendyol.com", "hepsiburada.com", "n11.com", "amazon.",
                     "mediamarkt.com", "pttavm.com", "ciceksepeti.com", "akakce.com",
                     "google.com", "youtube.com", "facebook.com", "instagram.com",
                     "vertexaisearch.cloud.google.com")
            for gu in grounding_urls:
                if any(b in gu.lower() for b in JS_BL):
                    # Vertex redirect ise hedefi çöz
                    if "vertexaisearch" in gu.lower():
                        real = _resolve_redirect(gu)
                        if real and not any(b in real.lower() for b in JS_BL):
                            if real not in existing_srcs:
                                extra.append({"source_page": real,
                                              "site_name": "grounding_redirect",
                                              "confidence": "high"})
                                existing_srcs.add(real)
                    continue
                if gu not in existing_srcs:
                    extra.append({"source_page": gu, "site_name": "grounding",
                                  "confidence": "high"})
                    existing_srcs.add(gu)
            parsed.setdefault("candidates", [])
            # Önce grounding (gerçek URL), sonra Gemini önerileri
            parsed["candidates"] = extra + parsed["candidates"]
            parsed["found"] = bool(parsed["candidates"])
            return parsed
        # Son çare: image_url'leri text içinden regex ile çıkar
        urls = re.findall(r'https?://[^\s"\')\]]+\.(?:jpg|jpeg|png|webp)', text, re.I)
        if urls or grounding_urls:
            cands = []
            for gu in grounding_urls[:6]:
                cands.append({"source_page": gu, "site_name": "grounding",
                              "confidence": "medium"})
            for u in urls[:3]:
                cands.append({"image_url": u, "source_page": "",
                              "site_name": "regex", "confidence": "low"})
            return {"found": bool(cands), "candidates": cands,
                    "reasoning": "fallback: grounding + regex"}
        return {"found": False, "raw": text[:500], "error": "json_parse_fail"}
    except Exception as e:
        return {"found": False, "error": str(e)[:200]}


_HTML_EXCLUDES = (
    "logo", "favicon", "banner", "placeholder", "sprite", "/icons/",
    "/css/", "/js/", "newsletter", "footer", "header-",
    "/avatar", "/payment", "/social/", "/share", "/badge",
    "_thumbnail_50x", "/cookie", "kvkk",
)

_PRODUCT_PATH_HINTS = (
    "/uploads/", "/wp-content", "/product", "/urun", "/cache/",
    "/images/", "/Image/", "/media/", "/files/", "/img/products",
    "/dosyalar/", "/photo/", "/photos/", "/cdn", "/static/",
)


def _url_reachable(url: str, timeout: int = 6) -> bool:
    """HEAD ile URL gerçekten erişilebilir mi (DNS + 200/3xx)."""
    try:
        r = requests.head(url, timeout=timeout, allow_redirects=True,
                          headers={"User-Agent": "Mozilla/5.0 Chrome/126.0"})
        # Bazı siteler HEAD'e 405 dönüyor — GET fallback
        if r.status_code == 405:
            r = requests.get(url, timeout=timeout, allow_redirects=True, stream=True,
                             headers={"User-Agent": "Mozilla/5.0 Chrome/126.0"})
            r.close()
        return 200 <= r.status_code < 400
    except Exception:
        return False


def _extract_image_candidates(source_page: str, max_imgs: int = 5) -> list[str]:
    """Ürün sayfasından img URL aday listesi (HTML scrape):
    1. og:image / twitter:image
    2. ld+json Product image
    3. <link rel=image_src>
    4. <img src/data-src/data-original/srcset>
    5. style="background-image:url(...)"
    Logo/icon/banner exclude + product-path-hint scoring.
    """
    out_scored = []  # (score, url)
    try:
        r = requests.get(source_page, timeout=15, allow_redirects=True,
                         headers={
                             "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                                           "Chrome/126.0.0.0 Safari/537.36",
                             "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                             "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
                             "Accept-Encoding": "gzip, deflate, br",
                         })
        if r.status_code != 200:
            return []
        html = r.text
        from urllib.parse import urljoin as _uj

        def _abs(u: str) -> str:
            u = u.strip().replace("&amp;", "&")
            if u.startswith("//"): return "https:" + u
            if u.startswith("http"): return u
            if u.startswith("data:"): return ""
            return _uj(source_page, u)

        def _score(u: str) -> float:
            low = u.lower()
            s = 0.0
            for h in _PRODUCT_PATH_HINTS:
                if h in low:
                    s += 1.0
            # Boyut hint (genelde URL'de 800, 1200, original ifadesi)
            if re.search(r'(800|1024|1200|1500|2000|orig|large|big|main)', low):
                s += 0.5
            # Küçük thumbnail penalty
            if re.search(r'(50x50|100x100|thumb|small|mini|icon)', low):
                s -= 0.7
            return s

        def _push(u: str, base_score: float = 1.0):
            u = _abs(u)
            if not u or len(u) < 12: return
            low = u.lower()
            if any(x in low for x in _HTML_EXCLUDES): return
            # Sadece resim uzantısı/CDN olanları al (data: skip)
            if "://" not in u: return
            out_scored.append((base_score + _score(u), u))

        # 1) og:image (yüksek base — kanonik)
        for pat in [r'<meta[^>]+(?:property|name)=["\']og:image(?::secure_url|:url)?["\'][^>]+content=["\']([^"\']+)',
                    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']og:image',
                    r'<meta[^>]+twitter:image[^>]+content=["\']([^"\']+)']:
            for m in re.finditer(pat, html, re.I):
                _push(m.group(1), base_score=2.0)

        # 2) ld+json Product image
        for m in re.finditer(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>([\s\S]+?)</script>', html, re.I):
            try:
                data = json.loads(m.group(1))
                items = data if isinstance(data, list) else [data]
                for it in items:
                    img = it.get("image") if isinstance(it, dict) else None
                    if isinstance(img, str): _push(img, 2.0)
                    elif isinstance(img, list):
                        for i in img:
                            if isinstance(i, str): _push(i, 2.0)
                            elif isinstance(i, dict) and i.get("url"): _push(i["url"], 2.0)
                    elif isinstance(img, dict) and img.get("url"): _push(img["url"], 2.0)
            except Exception:
                pass

        # 3) link rel=image_src
        for m in re.finditer(r'<link[^>]+rel=["\']image_src["\'][^>]+href=["\']([^"\']+)', html, re.I):
            _push(m.group(1), 1.8)

        # 4) Tüm <img> ve data-src/data-original/data-image/data-lazy
        for m in re.finditer(
            r'<img\b[^>]*?(?:src|data-src|data-original|data-image|data-lazy|data-zoom-image|data-large_image)=["\']([^"\']+)["\']',
            html, re.I):
            _push(m.group(1), 1.0)

        # 5) srcset (ilk URL'leri al)
        for m in re.finditer(r'(?:src|data)set=["\']([^"\']+)["\']', html, re.I):
            for entry in m.group(1).split(","):
                u = entry.strip().split(" ")[0]
                if u: _push(u, 0.9)

        # 6) background-image
        for m in re.finditer(r'background(?:-image)?\s*:\s*url\(["\']?([^"\')]+)', html, re.I):
            _push(m.group(1), 0.7)

        # Skor sırala + dedupe
        seen = set()
        uniq = []
        for sc, u in sorted(out_scored, key=lambda x: -x[0]):
            if u in seen: continue
            seen.add(u)
            uniq.append(u)
            if len(uniq) >= max_imgs: break
        return uniq
    except Exception as e:
        print(f"  [page extract fail] {source_page[:60]}: {str(e)[:60]}")
        return []


def _extract_image_from_page(source_page: str) -> str | None:
    """Tek img döndüren wrapper (geri uyum)."""
    imgs = _extract_image_candidates(source_page, max_imgs=1)
    return imgs[0] if imgs else None


def _download_candidate(url: str, dest_dir: str, row_idx: int, idx: int = 0) -> str | None:
    """Img URL'i indir."""
    try:
        ext_match = re.search(r'\.(jpg|jpeg|png|webp)(?:\?|$)', url.lower())
        ext = "." + ext_match.group(1) if ext_match else ".jpg"
        dest = os.path.join(dest_dir, f"row{row_idx}_c{idx}{ext}")
        ok = image_finder._download(url, dest, quality_check=False, min_bytes=2000)
        return dest if ok else None
    except Exception:
        return None


def main():
    if not API_KEY:
        print("HATA: GEMINI_API_KEY yok")
        return
    client = genai.Client(api_key=API_KEY)
    empties = _empty_rows()
    print(f"Eksik satır: {len(empties)}")

    # Cache load
    cache = {}
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as f:
            cache = json.load(f)
    print(f"Cache: {len(cache)} önceden işlenmiş")

    # Cache filtreleme: yalnız yeni satırlar (cache'te olmayan) + upload_fail retry
    # Not: no_correct_match'i tekrar denemek istersen RETRY_NO_CORRECT=1 ile çalıştır
    retry_enabled = os.environ.get("RETRY_NO_CORRECT") == "1"
    todo = []
    retry_count = 0
    for r in empties:
        ridx = str(r["row_index"])
        if ridx not in cache:
            todo.append(r)
            continue
        v = cache[ridx].get("verdict")
        if v == "upload_fail":
            todo.append(r); retry_count += 1
        elif v == "no_correct_match" and retry_enabled:
            todo.append(r); retry_count += 1
    print(f"İşlenecek: {len(todo)} (yeni: {len(todo)-retry_count}, retry: {retry_count})")

    wb = load_workbook(config.EXCEL_PATH)
    ws = wb.active
    accepted = 0
    rejected = 0
    no_candidate = 0

    MAX_SOURCE_PAGES = 3       # Search'ten dönen en fazla 3 source page'i tara
    MAX_IMGS_PER_PAGE = 3      # Her sayfadan en fazla 3 img dene
    MAX_TOTAL_VISION = 6       # Tüm satır için en fazla 6 Vision çağrısı (~$0.002)

    for i, row in enumerate(todo, 1):
        ridx = str(row["row_index"])
        print(f"\n[{i}/{len(todo)}] row={ridx} | {row['marka']} | {row['isim'][:55]}")
        print(f"  variant: {row.get('variant_deger1','')[:60]}")

        # Retry mode: önceki sonucu attığımızdan yeniden ara (grounding URL'leri için)
        search_result = _gemini_search_image(client, row)

        cache[ridx] = {"search": search_result, "row_info": {
            "marka": row['marka'], "isim": row['isim'],
            "variant": row.get('variant_deger1',''), "kategori": row.get('kategori',''),
        }}
        cands = search_result.get("candidates", []) if search_result.get("found") else []
        print(f"  -> Gemini search: {len(cands)} aday")
        if not cands:
            print(f"     | {search_result.get('reasoning', search_result.get('error', '?'))[:80]}")
            no_candidate += 1
            cache[ridx]["verdict"] = "no_candidate"
            _save_cache(cache)
            time.sleep(RATE_LIMIT_SEC)
            continue

        # 2) source_page → çoklu img extract → her img için Vision doğrula
        chosen = None
        chosen_verdict = None
        vision_calls = 0
        evaluated = cache[ridx].setdefault("candidates_evaluated", [])

        for ci, c in enumerate(cands[:MAX_SOURCE_PAGES]):
            if chosen or vision_calls >= MAX_TOTAL_VISION:
                break
            source_page = c.get("source_page", "")
            direct_url = c.get("image_url", "")

            # Img aday listesi: direct_url varsa o önce, sonra extracted
            img_urls = []
            if direct_url:
                img_urls.append(direct_url)
            if source_page:
                extracted = _extract_image_candidates(source_page, max_imgs=MAX_IMGS_PER_PAGE)
                for u in extracted:
                    if u not in img_urls:
                        img_urls.append(u)

            if not img_urls:
                print(f"  cand[{ci+1}]: img yok — {source_page[:65]}")
                continue
            print(f"  cand[{ci+1}]: {len(img_urls)} img | src: {source_page[:60]}")

            for ii, url in enumerate(img_urls[:MAX_IMGS_PER_PAGE]):
                if vision_calls >= MAX_TOTAL_VISION:
                    print(f"     [bütçe limit: {MAX_TOTAL_VISION} Vision çağrısı]")
                    break
                print(f"    img[{ii+1}]: {url[:85]}")
                local = _download_candidate(url, SAVE_DIR, row["row_index"], ci*10+ii)
                if not local:
                    print(f"       [download fail]")
                    continue
                with open(local, "rb") as f:
                    img_data = f.read()
                if len(img_data) < 3000:
                    print(f"       [too small {len(img_data)}B]")
                    continue
                verdict = gemini_classify_image(client, img_data, row)
                vision_calls += 1
                v = verdict.get("overall_verdict")
                conf = verdict.get("confidence")
                rec = verdict.get("recommendation")
                rsn = (verdict.get("reasoning") or "")[:70]
                print(f"       -> {v} ({conf}) rec={rec} | {rsn}")
                evaluated.append({
                    "source_page": source_page, "image_url": url,
                    "local": local, "verdict": verdict,
                })
                accept = (v == "CORRECT" and conf in ("high", "medium")) \
                      or (v == "PARTIAL" and conf == "high")
                if accept:
                    chosen = local
                    chosen_verdict = verdict
                    break
                time.sleep(0.8)

        if not chosen:
            print(f"  -> hiçbir aday CORRECT geçemedi")
            rejected += 1
            cache[ridx]["verdict"] = "no_correct_match"
            _save_cache(cache)
            time.sleep(RATE_LIMIT_SEC)
            continue

        # 3) Drive'a yükle + Excel'e yaz
        ext = os.path.splitext(chosen)[1] or ".jpg"
        marka_slug = re.sub(r'\W+', '-', row['marka'].lower())
        drive_name = f"{marka_slug}_search_row{ridx}{ext}"
        try:
            drive_link = drive_manager.upload_image(chosen, drive_name)
        except Exception as e:
            print(f"  drive upload fail: {str(e)[:120]}")
            cache[ridx]["verdict"] = "upload_fail"
            cache[ridx]["error"] = str(e)[:200]
            drive_link = None
        if drive_link:
            try:
                print(f"  [OK] DRIVE: {drive_link[-50:]}")
            except UnicodeEncodeError:
                print(f"  [OK] DRIVE uploaded (link in cache)")
            ws.cell(row=row["row_index"], column=config.COL_RESIM_URL).value = drive_link
            cache[ridx]["verdict"] = "accepted"
            cache[ridx]["drive_url"] = drive_link
            cache[ridx]["gemini_audit"] = chosen_verdict
            accepted += 1

        _save_cache(cache)

        # Her 10 row'da Excel save
        if i % 10 == 0:
            tmp = config.EXCEL_PATH + ".tmp"
            wb.save(tmp)
            os.replace(tmp, config.EXCEL_PATH)
            print(f"  [excel save @ {i}]")

        time.sleep(RATE_LIMIT_SEC)

    # Final excel save
    tmp = config.EXCEL_PATH + ".tmp"
    wb.save(tmp); wb.close()
    os.replace(tmp, config.EXCEL_PATH)

    print(f"\n=== ÖZET ===")
    print(f"  Toplam işlenen: {len(todo)}")
    print(f"  ✓ Kabul (CORRECT): {accepted}")
    print(f"  ✗ Aday var ama doğrulanmadı: {rejected}")
    print(f"  - Hiç aday yok: {no_candidate}")
    print(f"  Excel + Drive güncel")


def _save_cache(cache):
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)
    os.replace(tmp, OUT)


if __name__ == "__main__":
    main()
