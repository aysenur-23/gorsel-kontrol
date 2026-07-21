# -*- coding: utf-8 -*-
"""
Bozuk Excel'i Drive + search_results + audit'ten yeniden inşa et.

Strateji:
1. Eski yedek Excel'in row/group yapısını oku (yedekte 244 satır dolu, tüm rows + group_id var)
2. Drive'daki tüm canlı dosyaları listele (721 dosya)
3. Her dosyayı row_index'e eşle:
   - 'GRP-AUTO-{gid}_N.ext' → gid'ye ait satırlar (image_finder/brand_scraper)
   - '*_search_row{N}.ext', '*_pw_row{N}.ext', 'ui_row{N}_*.ext' → row N
   - Slug-tabanlı eski (other) → search_results.json'da arayıp eşle
4. gemini_audit.json'da MISMATCH/WRONG/LOGO/SPEC/ALAKASIZ olanları AT
5. Her satır için Drive URL listesini (;ile) Excel hücresine yaz
6. Atomik olarak kaydet, eski bozuk dosyayı .corrupt yedeği yap
"""
import os
import re
import json
import shutil

from openpyxl import load_workbook
import config


BACKUP = r'C:\Users\aslan\Desktop\ikas_import_ready_limit_uyumlu_v8_final_before_phash_cleanup.xlsx'
TARGET = config.EXCEL_PATH
CORRUPT_BACKUP = TARGET + ".corrupt"

BAD_VERDICTS = {"MISMATCH", "WRONG_PRODUCT", "LOGO", "SPEC_SHEET", "ALAKASIZ"}


def main():
    # 1. Bozuk dosyayı .corrupt olarak yedekle
    if os.path.exists(TARGET):
        if not os.path.exists(CORRUPT_BACKUP):
            shutil.copy2(TARGET, CORRUPT_BACKUP)
            print(f"Bozuk dosya .corrupt olarak yedeklendi: {CORRUPT_BACKUP}")

    # 2. Eski yedeği yükle (yapı için)
    print(f"Yedek yükleniyor: {BACKUP}")
    wb = load_workbook(BACKUP)
    ws = wb.active
    print(f"Sheet: {ws.title}, max_row: {ws.max_row}")

    # 3. Header indices — backup'tan oku
    headers = {}
    for col_idx, cell in enumerate(ws[1], 1):
        headers[str(cell.value).lower().strip() if cell.value else ""] = col_idx
    print(f"Header'lar: {list(headers.keys())[:15]}...")

    # Group ID kolonunu bul
    gid_col = config.COL_GRUP_ID
    resim_col = config.COL_RESIM_URL
    print(f"COL_GRUP_ID={gid_col}, COL_RESIM_URL={resim_col}")

    # 4. Row → group_id map
    row_to_gid = {}
    gid_to_rows = {}
    for r in range(2, ws.max_row + 1):
        gid = ws.cell(row=r, column=gid_col).value
        if not gid: continue
        gid = str(gid).strip()
        row_to_gid[r] = gid
        gid_to_rows.setdefault(gid, []).append(r)
    print(f"Toplam satır: {len(row_to_gid)}, grup: {len(gid_to_rows)}")

    # 5. Drive inventory yükle
    with open("_drive_inventory.json", encoding="utf-8") as f:
        drive_files = json.load(f)
    print(f"Drive dosyaları: {len(drive_files)}")

    # 6. Audit
    with open(os.path.join(config.PROJECT_DIR, "gemini_audit.json"), encoding="utf-8") as f:
        audit = json.load(f)

    # 7. Search results
    with open(os.path.join(config.PROJECT_DIR, "search_results.json"), encoding="utf-8") as f:
        sr = json.load(f)
    # row_idx → drive_url (accepted)
    row_to_search_url = {}
    for ridx, r in sr.items():
        if r.get("verdict") == "accepted" and r.get("drive_url"):
            row_to_search_url[int(ridx)] = r["drive_url"]
    print(f"Search'ten kabul: {len(row_to_search_url)}")

    # 8. Drive dosyalarını row_index/gid'e eşle
    row_drive_urls = {}  # row_idx → set of (drive_url, file_id)

    # Pattern'lar
    pat_grp = re.compile(r"^(GRP-AUTO-\d+)_\d+\.")
    pat_search = re.compile(r"_search_row(\d+)\.")
    pat_pw = re.compile(r"_pw_row(\d+)\.")
    pat_ui = re.compile(r"^ui_row(\d+)_")

    matched_grp = matched_search = matched_pw = matched_ui = matched_search_json = 0
    skipped_bad = 0
    unmatched = []

    for f in drive_files:
        name = f["name"]
        fid = f["id"]
        url = f"https://drive.google.com/uc?id={fid}"

        # Audit'te yanlışsa atla
        a = audit.get(fid, {})
        verdict = a.get("overall_verdict") or a.get("classification")
        if verdict in BAD_VERDICTS:
            skipped_bad += 1
            continue

        # Pattern eşleştir
        target_rows = None

        m = pat_search.search(name)
        if m:
            r = int(m.group(1))
            target_rows = [r]
            matched_search += 1
        elif (m := pat_pw.search(name)):
            r = int(m.group(1))
            target_rows = [r]
            matched_pw += 1
        elif (m := pat_ui.match(name)):
            r = int(m.group(1))
            target_rows = [r]
            matched_ui += 1
        elif (m := pat_grp.match(name)):
            gid = m.group(1)
            target_rows = gid_to_rows.get(gid, [])
            if target_rows:
                matched_grp += 1
        else:
            # 'other' (slug-based) — search_results.json'da fid eşleştir
            for ridx, r in sr.items():
                if r.get("drive_url", "").endswith(fid):
                    target_rows = [int(ridx)]
                    matched_search_json += 1
                    break

        if not target_rows:
            unmatched.append(name)
            continue

        for r in target_rows:
            row_drive_urls.setdefault(r, []).append((url, fid))

    print(f"\nEşleşme:")
    print(f"  GRP-AUTO pattern: {matched_grp}")
    print(f"  _search_row: {matched_search}")
    print(f"  _pw_row: {matched_pw}")
    print(f"  ui_row: {matched_ui}")
    print(f"  Slug (search_results): {matched_search_json}")
    print(f"  Audit'te yanlış (atlandı): {skipped_bad}")
    print(f"  Hiç eşleşmeyen: {len(unmatched)}")
    if unmatched[:5]:
        print("  İlk 5 unmatched:", [u[:60] for u in unmatched[:5]])

    # 9. Excel'e yaz
    filled = 0
    for r, url_list in row_drive_urls.items():
        # Tekilleştir
        seen = set()
        uniq = []
        for url, fid in url_list:
            if fid in seen: continue
            seen.add(fid)
            uniq.append(url)
        cell_value = ";".join(uniq)
        ws.cell(row=r, column=resim_col).value = cell_value
        if cell_value: filled += 1

    print(f"\nDolu hücre: {filled} / {len(row_to_gid)}")

    # 10. Atomik kaydet
    tmp = TARGET + ".tmp"
    wb.save(tmp); wb.close()
    if os.path.exists(TARGET):
        os.remove(TARGET)
    os.rename(tmp, TARGET)
    print(f"\nYeni Excel kaydedildi: {TARGET}")
    print(f"Bozuk yedek: {CORRUPT_BACKUP}")


if __name__ == "__main__":
    main()
