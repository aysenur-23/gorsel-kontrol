# -*- coding: utf-8 -*-
"""
Bataryasan PDF karşılaştırmasında 'farklı ürün' tespit edilen satırların
Drive görselini sil + PDF'ten çıkarılmış doğru görseli Drive'a yükle + Excel'e yaz.

Onaylanmış satırlara dokunmaz (approvals.json).
"""
import os
import re
import json
import time

import config
import drive_manager
import excel_processor
from openpyxl import load_workbook

from compare_bataryasan_pdf import (
    extract_pdf_products, variant_key, excel_variant_key,
    get_drive_id, fetch_drive_image, gemini_compare,
    PDF_PATH, PDF_IMG_DIR, EXCEL_IMG_DIR,
)
from dotenv import load_dotenv
load_dotenv()
from google import genai

API_KEY = os.environ.get("GEMINI_API_KEY")
APPROVALS = os.path.join(config.PROJECT_DIR, "approvals.json")


def _load_approved() -> set:
    if not os.path.exists(APPROVALS): return set()
    try:
        with open(APPROVALS, encoding="utf-8") as f:
            return {int(k) for k in json.load(f).keys()}
    except Exception:
        return set()


def main():
    client = genai.Client(api_key=API_KEY)
    approved = _load_approved()
    print(f"Onaylı satır: {len(approved)} (dokunulmayacak)")

    # 1. PDF ürün listesi
    pdf_products = extract_pdf_products(PDF_PATH)
    pdf_map = {variant_key(p["variant"], p["seri_tip"]): p for p in pdf_products}

    # 2. Excel Bataryasan satırları
    groups = excel_processor.load_product_groups()
    bata_rows = [r for gid, rows in groups.items() for r in rows
                 if r.get("marka") == "Bataryasan"]
    print(f"Bataryasan satır: {len(bata_rows)}")

    # 3. Drive servisi + Excel workbook
    svc = drive_manager.get_service()
    wb = load_workbook(config.EXCEL_PATH)
    ws = wb.active

    actions = {"replaced": [], "skipped_approved": [], "no_pdf_match": [],
               "no_excel_img": [], "already_correct": [], "errors": []}

    for r in bata_rows:
        ri = r["row_index"]
        if ri in approved:
            print(f"row {ri}: ONAYLI — atlandı")
            actions["skipped_approved"].append(ri)
            continue

        ek = excel_variant_key(r)
        pdf_entry = pdf_map.get(ek) if ek else None
        if not pdf_entry:
            print(f"row {ri}: PDF'te eşleşme yok ({r.get('variant_deger1','')[:50]})")
            actions["no_pdf_match"].append(ri)
            continue

        url = r.get("resim_url", "").strip()
        first_url = url.split(";")[0].strip() if url else ""
        fid = get_drive_id(first_url) if first_url else None

        if not fid:
            # Boş satır — sadece PDF'ten yükle
            new_fid = None
        else:
            # Önce mevcut görseli indirip karşılaştır
            ex_img = os.path.join(EXCEL_IMG_DIR, f"row{ri}_{fid[:20]}.jpg")
            if fetch_drive_image(fid, ex_img):
                verdict = gemini_compare(client, pdf_entry["pdf_img"], ex_img,
                                          pdf_entry["variant"], pdf_entry["seri_tip"])
                if verdict.get("same_product"):
                    print(f"row {ri}: zaten DOĞRU ({pdf_entry['variant']}) — atlandı")
                    actions["already_correct"].append(ri)
                    continue
                # Farklı — eskiyi sil
                try:
                    svc.files().update(fileId=fid, body={"trashed": True}).execute()
                    print(f"row {ri}: eski drive görseli trash edildi ({fid[:30]})")
                except Exception as e:
                    print(f"row {ri}: trash fail: {str(e)[:80]}")

        # PDF görselini Drive'a yükle
        pdf_img_path = pdf_entry["pdf_img"]
        fname = f"bataryasan_pdf_{pdf_entry['variant'].replace(' ','')}_{pdf_entry['seri_tip'].replace(' ','-')}_row{ri}.png"
        try:
            drive_link = drive_manager.upload_image(pdf_img_path, fname)
            print(f"row {ri}: [OK] PDF görseli yüklendi — {drive_link[-50:]}")
        except Exception as e:
            print(f"row {ri}: drive upload fail: {str(e)[:120]}")
            actions["errors"].append({"row": ri, "err": str(e)[:200]})
            continue

        # Excel'e yaz (sadece PDF görseli — replace)
        ws.cell(row=ri, column=config.COL_RESIM_URL).value = drive_link
        actions["replaced"].append({"row": ri, "variant": pdf_entry["variant"],
                                     "seri": pdf_entry["seri_tip"], "new_url": drive_link})

    # Atomik Excel kaydet
    tmp = config.EXCEL_PATH + ".tmp"
    wb.save(tmp); wb.close()
    # Windows file-lock retry
    for attempt in range(8):
        try:
            if os.path.exists(config.EXCEL_PATH):
                os.remove(config.EXCEL_PATH)
            os.rename(tmp, config.EXCEL_PATH)
            break
        except PermissionError:
            time.sleep(0.5 * (2 ** attempt))

    print(f"\n=== ÖZET ===")
    print(f"  ✓ Değiştirilen: {len(actions['replaced'])}")
    print(f"  • Zaten doğru: {len(actions['already_correct'])}")
    print(f"  ⏭ Onaylı (atlandı): {len(actions['skipped_approved'])}")
    print(f"  — PDF'te eşleşme yok: {len(actions['no_pdf_match'])}")
    print(f"  ✗ Hata: {len(actions['errors'])}")

    out = os.path.join(config.PROJECT_DIR, "bataryasan_fix_log.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(actions, f, ensure_ascii=False, indent=2)
    print(f"Log: {out}")


if __name__ == "__main__":
    main()
