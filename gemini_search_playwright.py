# -*- coding: utf-8 -*-
"""
Playwright-tabanlı deep-scan: JS-rendered sitelerden (tommatech.de, vb.) görsel çek.

Akış:
1. search_results.json'dan eksik satırları al (no_correct_match + no_candidate + upload_fail)
2. Gemini Search yeniden çalıştır (grounding URL'leri için)
3. Her source_page için PLAYWRIGHT ile JS render bekle → IMG'leri JS evaluate ile çek
4. Vision ile doğrula (gemini_classify.classify)
5. CORRECT/PARTIAL+high → Drive upload + Excel update

Çıktı: search_results.json (üzerine yazar) + Drive uploads + Excel updates
"""
import io
import os
import json
import re
import time
import requests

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
from gemini_search import (
    SEARCH_PROMPT, _gemini_search_image,
    _save_cache, MODEL,
)

API_KEY = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
OUT = os.path.join(config.PROJECT_DIR, "search_results.json")
SAVE_DIR = os.path.join(config.IMAGES_DIR, "search_playwright")
os.makedirs(SAVE_DIR, exist_ok=True)
RATE_LIMIT_SEC = 0.8

JS_BL = ("trendyol.com", "hepsiburada.com", "n11.com", "amazon.",
         "mediamarkt.com", "pttavm.com", "ciceksepeti.com", "akakce.com",
         "google.com", "youtube.com", "facebook.com", "instagram.com")


class PlaywrightSession:
    """Persistent browser session — 1 kez aç, çok kez kullan."""
    def __init__(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=True)
        self._ctx = self._browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/126.0.0.0 Safari/537.36",
            viewport={"width": 1366, "height": 900},
            locale="tr-TR",
        )

    def extract_images(self, url: str, max_imgs: int = 8) -> list[str]:
        """JS render sonrası img URL'leri (scored). Logo/icon filter."""
        page = self._ctx.new_page()
        out = []
        try:
            page.goto(url, timeout=25000, wait_until="domcontentloaded")
            try:
                # Lazy-load için biraz bekle + scroll
                page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass
            try:
                page.evaluate("window.scrollTo(0, document.body.scrollHeight/2)")
                page.wait_for_timeout(800)
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(800)
            except Exception:
                pass

            # Tüm <img>'leri natural size + src ile topla
            imgs = page.evaluate(r"""
            () => {
              const out = [];
              const ogi = document.querySelector('meta[property="og:image"]');
              if (ogi && ogi.content) out.push({src: ogi.content, w: 9999, h: 9999, og: true});
              // ld+json image
              for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
                try {
                  const j = JSON.parse(s.textContent);
                  const items = Array.isArray(j) ? j : [j];
                  for (const it of items) {
                    if (!it || !it.image) continue;
                    const im = Array.isArray(it.image) ? it.image : [it.image];
                    for (const i of im) {
                      const u = typeof i === 'string' ? i : (i && i.url) || null;
                      if (u) out.push({src: u, w: 9000, h: 9000, ld: true});
                    }
                  }
                } catch(e) {}
              }
              // Tüm <img>
              for (const im of document.querySelectorAll('img')) {
                const src = im.currentSrc || im.src || im.dataset.src || im.dataset.original || '';
                if (!src) continue;
                out.push({src, w: im.naturalWidth||0, h: im.naturalHeight||0});
              }
              return out;
            }
            """)
        finally:
            try: page.close()
            except Exception: pass

        # Scoring
        excludes = ("logo", "favicon", "banner", "placeholder", "sprite",
                    "/icons/", "/css/", "/js/", "newsletter", "footer",
                    "header-", "/payment", "/social/", "/share", "/badge",
                    "_thumbnail_50x", "cookie", "kvkk", "metaicon")
        hints = ("/uploads/", "/wp-content", "/product", "/urun", "/cache/",
                 "/images/", "/Image/", "/media/", "/photo", "/cdn",
                 "/dosyalar/", "/img/products")
        from urllib.parse import urljoin
        scored = []
        seen = set()
        for it in imgs:
            u = (it.get("src") or "").strip().replace("&amp;", "&")
            if not u or u.startswith("data:"): continue
            if u.startswith("//"): u = "https:" + u
            elif not u.startswith("http"): u = urljoin(url, u)
            if u in seen: continue
            seen.add(u)
            low = u.lower()
            if any(x in low for x in excludes): continue
            w = it.get("w") or 0
            h = it.get("h") or 0
            sc = 0.0
            if it.get("og"): sc += 3.0
            if it.get("ld"): sc += 2.5
            if w >= 400 and h >= 300: sc += 2.0
            elif w >= 200 and h >= 150: sc += 1.0
            for h_ in hints:
                if h_ in low: sc += 0.6
            if any(s in low for s in ("orig", "1200", "1500", "2000", "large", "main")):
                sc += 0.5
            if any(s in low for s in ("50x50", "100x100", "thumb", "small", "mini", "icon")):
                sc -= 1.0
            scored.append((sc, u))

        scored.sort(key=lambda x: -x[0])
        return [u for sc, u in scored[:max_imgs] if sc > 0]

    def close(self):
        try: self._ctx.close()
        except Exception: pass
        try: self._browser.close()
        except Exception: pass
        try: self._pw.stop()
        except Exception: pass


def _load_approvals() -> set:
    """Onaylanmış satır index'leri."""
    p = os.path.join(config.PROJECT_DIR, "approvals.json")
    if not os.path.exists(p): return set()
    try:
        with open(p, encoding="utf-8") as f:
            return {int(k) for k in json.load(f).keys()}
    except Exception:
        return set()


def _empty_rows() -> list[dict]:
    """resim_url'i boş Excel satırları — onaylanmışları HARİÇ TUT."""
    groups = excel_processor.load_product_groups()
    approved = _load_approvals()
    out = []
    skipped_approved = 0
    for gid, rows in groups.items():
        for r in rows:
            if not r.get("resim_url"):
                if r["row_index"] in approved:
                    skipped_approved += 1
                    continue
                out.append(r)
    if skipped_approved:
        print(f"[approvals] {skipped_approved} onaylı satır atlandı (görsel dokunulmayacak)")
    return out


def _download_candidate(url: str, dest_dir: str, row_idx: int, idx: int) -> str | None:
    try:
        ext_match = re.search(r'\.(jpg|jpeg|png|webp|gif)(?:\?|$)', url.lower())
        ext = "." + ext_match.group(1) if ext_match else ".jpg"
        dest = os.path.join(dest_dir, f"row{row_idx}_pw{idx}{ext}")
        ok = image_finder._download(url, dest, quality_check=False, min_bytes=2000)
        return dest if ok else None
    except Exception:
        return None


def main():
    if not API_KEY:
        print("HATA: GEMINI_API_KEY yok"); return
    client = genai.Client(api_key=API_KEY)

    # Cache yükle
    cache = {}
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as f:
            cache = json.load(f)
    print(f"Cache: {len(cache)} satır")

    empties = _empty_rows()
    print(f"Excel'de eksik: {len(empties)} satır")

    # Sadece daha önce başarısız olanları veya hiç işlenmemişleri al
    todo = []
    for r in empties:
        ridx = str(r["row_index"])
        if ridx not in cache:
            todo.append(r)
            continue
        v = cache[ridx].get("verdict")
        if v in ("no_correct_match", "no_candidate", "upload_fail"):
            todo.append(r)
    print(f"Playwright deep-scan: {len(todo)} satır")

    if not todo:
        print("Yapılacak satır yok."); return

    pw = PlaywrightSession()
    wb = load_workbook(config.EXCEL_PATH)
    ws = wb.active
    accepted = 0
    rejected = 0
    no_cand = 0

    MAX_SRC_PAGES = 3
    MAX_IMGS_PER_PAGE = 4
    MAX_VISION = 8

    try:
        for i, row in enumerate(todo, 1):
            ridx = str(row["row_index"])
            print(f"\n[{i}/{len(todo)}] row={ridx} | {row['marka']} | {row['isim'][:55]}")
            print(f"  variant: {row.get('variant_deger1','')[:60]}")

            # Search yeniden çalıştır (yeni grounding URL'leri ve prompt değişiklikleri için)
            search_result = _gemini_search_image(client, row)
            cache[ridx] = cache.get(ridx, {})
            cache[ridx]["search_pw"] = search_result
            cache[ridx]["row_info"] = {
                "marka": row['marka'], "isim": row['isim'],
                "variant": row.get('variant_deger1',''), "kategori": row.get('kategori',''),
            }
            cands = search_result.get("candidates", []) if search_result.get("found") else []
            # JS_BL hariç tut (zaten search_prompt yasaklıyor ama yine de filtre)
            cands = [c for c in cands if c.get("source_page")
                     and not any(b in c["source_page"].lower() for b in JS_BL)]
            print(f"  Search: {len(cands)} kullanılabilir source_page")
            if not cands:
                print(f"     | hiç aday yok")
                no_cand += 1
                cache[ridx]["verdict"] = "no_candidate"
                _save_cache(cache); time.sleep(RATE_LIMIT_SEC); continue

            chosen = None; chosen_verdict = None
            vision_calls = 0
            evaluated = cache[ridx].setdefault("pw_candidates_evaluated", [])

            for ci, c in enumerate(cands[:MAX_SRC_PAGES]):
                if chosen or vision_calls >= MAX_VISION: break
                source_page = c.get("source_page", "")
                print(f"  cand[{ci+1}]: {source_page[:90]}")
                try:
                    img_urls = pw.extract_images(source_page, max_imgs=MAX_IMGS_PER_PAGE)
                except Exception as e:
                    print(f"     [pw fail] {str(e)[:80]}")
                    continue
                print(f"     -> {len(img_urls)} img extracted (PW)")
                if not img_urls: continue

                for ii, url in enumerate(img_urls[:MAX_IMGS_PER_PAGE]):
                    if vision_calls >= MAX_VISION:
                        print(f"     [bütçe limit: {MAX_VISION}]"); break
                    print(f"    img[{ii+1}]: {url[:85]}")
                    local = _download_candidate(url, SAVE_DIR, row["row_index"], ci*10+ii)
                    if not local:
                        print(f"       [dl fail]"); continue
                    with open(local, "rb") as f:
                        img_data = f.read()
                    if len(img_data) < 3000:
                        print(f"       [too small {len(img_data)}B]"); continue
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
                        chosen = local; chosen_verdict = verdict; break
                    time.sleep(0.6)

            if not chosen:
                print(f"  -> hiçbir aday geçemedi (Vision call: {vision_calls})")
                rejected += 1
                cache[ridx]["verdict"] = "no_correct_match"
                _save_cache(cache); time.sleep(RATE_LIMIT_SEC); continue

            # Drive yükle + Excel yaz
            ext = os.path.splitext(chosen)[1] or ".jpg"
            marka_slug = re.sub(r'\W+', '-', row['marka'].lower())
            drive_name = f"{marka_slug}_pw_row{ridx}{ext}"
            try:
                drive_link = drive_manager.upload_image(chosen, drive_name)
            except Exception as e:
                print(f"  drive upload fail: {str(e)[:120]}")
                cache[ridx]["verdict"] = "upload_fail"
                cache[ridx]["error"] = str(e)[:200]
                drive_link = None
            if drive_link:
                try: print(f"  [OK] DRIVE: {drive_link[-50:]}")
                except UnicodeEncodeError: print(f"  [OK] DRIVE uploaded")
                ws.cell(row=row["row_index"], column=config.COL_RESIM_URL).value = drive_link
                cache[ridx]["verdict"] = "accepted"
                cache[ridx]["drive_url"] = drive_link
                cache[ridx]["gemini_audit"] = chosen_verdict
                accepted += 1

            _save_cache(cache)

            if i % 5 == 0:
                tmp = config.EXCEL_PATH + ".tmp"
                wb.save(tmp); os.replace(tmp, config.EXCEL_PATH)
                print(f"  [excel save @ {i}]")

            time.sleep(RATE_LIMIT_SEC)

        tmp = config.EXCEL_PATH + ".tmp"
        wb.save(tmp); wb.close(); os.replace(tmp, config.EXCEL_PATH)

        print(f"\n=== ÖZET (Playwright Deep-Scan) ===")
        print(f"  İşlenen: {len(todo)}")
        print(f"  ✓ KABUL: {accepted}")
        print(f"  ✗ Reddedildi (Vision): {rejected}")
        print(f"  - Aday yok: {no_cand}")
    finally:
        pw.close()


if __name__ == "__main__":
    main()
