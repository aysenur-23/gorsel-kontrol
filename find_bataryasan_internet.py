# -*- coding: utf-8 -*-
"""
Bataryasan ürünleri için internetten YÜKSEK KALİTELİ görsel bul.
PDF kataloğu sadece görsel REFERANS olarak kullanılır (kesilmez/yüklenmez).

Akış:
1. PDF'ten ürün görsellerini bellekte tut (referans)
2. Her Bataryasan satırı için:
   a. Daha önce yüklenmiş PDF-crop görselini Drive'dan sil + Excel'den çıkar
   b. Gemini Search ile internetten ara (üretici site + distribütör tercihi)
   c. PW ile sayfaları render et + img'leri çek
   d. Her img için Vision çağrısı — PDF REFERANSI + internet img karşılaştır
   e. "same_product=True" verdict'i → Drive'a yükle + Excel'e yaz
3. Yedek: hiçbir internet img match değilse satır boş kalır (manuel)

Onaylı satırlara dokunmaz.
"""
import os
import re
import json
import time
import io

from dotenv import load_dotenv
load_dotenv()

import requests
from google import genai
from google.genai import types
from openpyxl import load_workbook

import config
import drive_manager
import excel_processor
import image_finder

from compare_bataryasan_pdf import (
    extract_pdf_products, variant_key, excel_variant_key,
    get_drive_id, PDF_PATH,
)
from gemini_search import _gemini_search_image
from gemini_search_playwright import PlaywrightSession, JS_BL

API_KEY = os.environ.get("GEMINI_API_KEY")
APPROVALS = os.path.join(config.PROJECT_DIR, "approvals.json")
SAVE_DIR = os.path.join(config.IMAGES_DIR, "bataryasan_internet")
os.makedirs(SAVE_DIR, exist_ok=True)
LOG = os.path.join(config.PROJECT_DIR, "_bataryasan_internet_log.txt")


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_approved() -> set:
    if not os.path.exists(APPROVALS): return set()
    try:
        with open(APPROVALS, encoding="utf-8") as f:
            return {int(k) for k in json.load(f).keys()}
    except Exception: return set()


def vision_compare(client, pdf_ref_bytes: bytes, candidate_bytes: bytes,
                   variant: str, seri: str) -> dict:
    """PDF referans + internet adayı karşılaştır."""
    prompt = f"""Görsel 1: Bataryasan {variant} {seri} resmi katalog referansı.
Görsel 2: İnternette bulunan aday ürün görseli.

Soru: Görsel 2, Görsel 1 ile AYNI ürün modelini gösteriyor mu?
(Aynı renk + form + etiket + boyut + varyant)

JSON:
{{
  "same_product": true/false,
  "confidence": "high|medium|low",
  "image_quality": "high|medium|low",
  "reasoning": "1-2 cümle"
}}"""
    cand_mime = "image/jpeg"
    if candidate_bytes[:4] == b"\x89PNG": cand_mime = "image/png"
    elif candidate_bytes[:4] == b"RIFF": cand_mime = "image/webp"
    try:
        resp = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[
                types.Part.from_bytes(data=pdf_ref_bytes, mime_type="image/png"),
                types.Part.from_bytes(data=candidate_bytes, mime_type=cand_mime),
                prompt,
            ],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
                thinking_config=types.ThinkingConfig(thinking_budget=0),
            ),
        )
        return json.loads(resp.text)
    except Exception as e:
        return {"error": str(e)[:200]}


def main():
    open(LOG, "w", encoding="utf-8").close()
    log("=== BATARYASAN INTERNET SEARCH BAŞLADI ===")
    client = genai.Client(api_key=API_KEY)
    approved = load_approved()
    log(f"Onaylı satır: {len(approved)} (dokunulmayacak)")

    # 1. PDF referansları (sadece bellekte)
    pdf_products = extract_pdf_products(PDF_PATH)
    pdf_map = {variant_key(p["variant"], p["seri_tip"]): p for p in pdf_products}

    # 2. Excel Bataryasan satırları
    groups = excel_processor.load_product_groups()
    bata_rows = [r for gid, rows in groups.items() for r in rows
                 if r.get("marka") == "Bataryasan"]
    log(f"Bataryasan satır: {len(bata_rows)}")

    # 3. Önce PDF-crop yüklenmiş eski Drive görsellerini sil (Drive'daki "bataryasan_pdf_*" pattern)
    log("\n--- 3.1 PDF-crop temizliği ---")
    svc = drive_manager.get_service()
    fid_folder = drive_manager.get_or_create_folder(config.DRIVE_FOLDER_NAME)
    res = svc.files().list(
        q=f"'{fid_folder}' in parents and trashed=false and name contains 'bataryasan_pdf_'",
        fields="files(id,name)", pageSize=200,
    ).execute()
    pdf_crops = res.get("files", [])
    log(f"Drive'da {len(pdf_crops)} PDF-crop bulundu")
    pdf_crop_fids = {f["id"] for f in pdf_crops}
    for f in pdf_crops:
        try:
            svc.files().update(fileId=f["id"], body={"trashed": True}).execute()
        except Exception as e:
            log(f"  trash fail {f['id']}: {e}")
    log(f"  {len(pdf_crops)} PDF-crop trash atıldı")

    # Excel'den de bu URL'leri temizle
    wb = load_workbook(config.EXCEL_PATH)
    ws = wb.active
    for r in bata_rows:
        ri = r["row_index"]
        if ri in approved: continue
        cur = str(ws.cell(row=ri, column=config.COL_RESIM_URL).value or "").strip()
        if not cur: continue
        urls = [u.strip() for u in cur.split(";") if u.strip()]
        kept = [u for u in urls if get_drive_id(u) not in pdf_crop_fids]
        new_val = ";".join(kept) if kept else ""
        if new_val != cur:
            ws.cell(row=ri, column=config.COL_RESIM_URL).value = new_val

    # 4. Her satır için internet arama + Vision karşılaştırma
    log("\n--- 4. Internet search + PDF-referans Vision ---")
    pw = PlaywrightSession()
    accepted = rejected = skipped = errs = 0
    try:
        for r in bata_rows:
            ri = r["row_index"]
            if ri in approved:
                log(f"row {ri}: ONAYLI, atlandı"); skipped += 1; continue

            ek = excel_variant_key(r)
            pdf_entry = pdf_map.get(ek) if ek else None
            if not pdf_entry:
                log(f"row {ri}: PDF eşleşme yok ({r.get('variant_deger1','')[:50]})")
                rejected += 1; continue

            log(f"\nrow {ri}: {pdf_entry['variant']} {pdf_entry['seri_tip']}")
            # PDF referans dosyasını oku
            with open(pdf_entry["pdf_img"], "rb") as f: pdf_ref_bytes = f.read()

            # Gemini Search
            search_res = _gemini_search_image(client, r)
            cands = [c for c in search_res.get("candidates", [])
                     if c.get("source_page")
                     and not any(b in c["source_page"].lower() for b in JS_BL)]
            log(f"  → {len(cands)} usable source_page")
            if not cands:
                rejected += 1; continue

            chosen_local = chosen_verdict = None
            vision_calls = 0
            MAX_VISION = 8

            for ci, c in enumerate(cands[:3]):
                if chosen_local or vision_calls >= MAX_VISION: break
                sp = c["source_page"]
                log(f"  cand[{ci+1}]: {sp[:90]}")
                try:
                    img_urls = pw.extract_images(sp, max_imgs=4)
                except Exception as e:
                    log(f"    [pw fail] {str(e)[:80]}"); continue
                log(f"    → {len(img_urls)} img extracted")
                if not img_urls: continue

                for ii, url in enumerate(img_urls[:4]):
                    if vision_calls >= MAX_VISION: break
                    log(f"    img[{ii+1}]: {url[:80]}")
                    ext = ".jpg"
                    m = re.search(r"\.(jpg|jpeg|png|webp)(?:\?|$)", url.lower())
                    if m: ext = "." + m.group(1)
                    local = os.path.join(SAVE_DIR,
                        f"row{ri}_c{ci}_i{ii}{ext}")
                    if not image_finder._download(url, local, quality_check=False, min_bytes=2000):
                        log(f"      [dl fail]"); continue
                    with open(local, "rb") as f: cand_bytes = f.read()
                    if len(cand_bytes) < 3000:
                        log(f"      [too small]"); continue
                    verdict = vision_compare(client, pdf_ref_bytes, cand_bytes,
                                             pdf_entry["variant"], pdf_entry["seri_tip"])
                    vision_calls += 1
                    same = verdict.get("same_product")
                    conf = verdict.get("confidence")
                    qual = verdict.get("image_quality")
                    rsn = (verdict.get("reasoning") or "")[:80]
                    log(f"      → same={same} conf={conf} qual={qual} | {rsn}")
                    # high conf + medium-high quality
                    if same and conf in ("high", "medium"):
                        chosen_local = local
                        chosen_verdict = verdict
                        break
                    time.sleep(0.5)

            if not chosen_local:
                log(f"  → hiçbir aday geçemedi")
                rejected += 1; continue

            # Drive'a yükle + Excel'e yaz
            try:
                fname = f"bataryasan_internet_{pdf_entry['variant'].replace(' ','')}_{pdf_entry['seri_tip'].replace(' ','-')}_row{ri}.jpg"
                drive_link = drive_manager.upload_image(chosen_local, fname)
                log(f"  ✓ DRIVE: {drive_link[-50:]}")
                # Mevcut hücreye ekle (replace değil — multi-image OK)
                cur = str(ws.cell(row=ri, column=config.COL_RESIM_URL).value or "").strip()
                new_val = (cur + ";" + drive_link) if cur else drive_link
                ws.cell(row=ri, column=config.COL_RESIM_URL).value = new_val
                accepted += 1
            except Exception as e:
                log(f"  drive upload fail: {str(e)[:120]}")
                errs += 1
            time.sleep(0.5)

        # Excel kaydet (atomik, retry)
        tmp = config.EXCEL_PATH + ".tmp"
        wb.save(tmp); wb.close()
        for attempt in range(8):
            try:
                if os.path.exists(config.EXCEL_PATH):
                    os.remove(config.EXCEL_PATH)
                os.rename(tmp, config.EXCEL_PATH)
                break
            except PermissionError:
                time.sleep(0.5 * (2 ** attempt))

        log(f"\n=== ÖZET ===")
        log(f"  ✓ Kabul (internet): {accepted}")
        log(f"  ✗ Reddedildi: {rejected}")
        log(f"  ⏭ Onaylı (atlandı): {skipped}")
        log(f"  ✗ Hata: {errs}")
    finally:
        pw.close()


if __name__ == "__main__":
    main()
