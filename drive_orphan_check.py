# -*- coding: utf-8 -*-
"""
Drive orphan tespiti — "Voltekno Görseller" klasöründe Excel'in referans
vermediği dosyaları tespit eder.

Çıkış:
  - drive_orphans.json    — yetim dosyaların listesi
  - konsol özet

Çalıştır:
    python drive_orphan_check.py            # sadece raporla
    python drive_orphan_check.py --trash    # tespit edilen yetimleri Drive'da trash'le
"""
import os
import sys
import json
import argparse

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import config
import excel_processor
import drive_manager


REPORT_PATH = os.path.join(config.PROJECT_DIR, "drive_orphans.json")


def list_drive_files() -> list[dict]:
    """Drive 'Voltekno Görseller' klasöründeki tüm dosyaları listele."""
    svc = drive_manager.get_service()
    folder_id = drive_manager.get_or_create_folder(config.DRIVE_FOLDER_NAME)

    all_files: list[dict] = []
    page_token = None
    while True:
        resp = svc.files().list(
            q=f"'{folder_id}' in parents and trashed=false",
            fields="nextPageToken, files(id, name, mimeType, size, createdTime, modifiedTime)",
            pageSize=1000,
            pageToken=page_token,
        ).execute()
        all_files.extend(resp.get("files", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return all_files


def get_referenced_drive_ids() -> set[str]:
    """Excel'in Resim URL kolonunda referans verilen tüm Drive ID'lerini topla."""
    import re
    groups = excel_processor.load_product_groups()
    ids: set[str] = set()
    for rows in groups.values():
        for r in rows:
            url = (r.get("resim_url") or "").strip()
            if "drive.google.com" not in url:
                continue
            for part in url.split(";"):
                m = (re.search(r'[?&]id=([A-Za-z0-9_-]+)', part)
                     or re.search(r'/d/([A-Za-z0-9_-]+)', part))
                if m:
                    ids.add(m.group(1))
    return ids


def run(trash_orphans: bool = False):
    print(">>> 1/3: Drive klasörü taranıyor...")
    drive_files = list_drive_files()
    print(f"    Toplam Drive dosyası: {len(drive_files)}")

    print("\n>>> 2/3: Excel'deki referanslı ID'ler çıkarılıyor...")
    excel_ids = get_referenced_drive_ids()
    print(f"    Excel'de referanslı: {len(excel_ids)} ID")

    print("\n>>> 3/3: Yetim tespit...")
    drive_ids = {f["id"] for f in drive_files}
    orphan_ids = drive_ids - excel_ids
    orphan_files = [f for f in drive_files if f["id"] in orphan_ids]
    missing_ids = excel_ids - drive_ids

    print(f"    Yetim (Drive'da var, Excel'de yok): {len(orphan_files)}")
    print(f"    Kayıp (Excel'de var, Drive'da yok): {len(missing_ids)}")

    # Toplam boyut yetimlerin
    total_size_kb = sum(int(f.get("size", 0) or 0) for f in orphan_files) / 1024
    print(f"    Yetim toplam boyut: {total_size_kb:.1f} KB")

    # Rapor yaz
    report = {
        "drive_total": len(drive_files),
        "excel_referenced": len(excel_ids),
        "orphans": orphan_files,
        "missing_in_drive": sorted(missing_ids),
        "total_orphan_size_kb": round(total_size_kb, 1),
    }
    tmp = REPORT_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2, default=str)
    os.replace(tmp, REPORT_PATH)
    print(f"\nRapor: {REPORT_PATH}")

    if orphan_files:
        print("\nİlk 20 yetim:")
        for f in orphan_files[:20]:
            size_kb = int(f.get("size", 0) or 0) / 1024
            print(f"  {f['id'][:18]}... {f['name'][:55]:<55}  {size_kb:>6.1f} KB")

    if missing_ids:
        print(f"\nKAYIP (Excel'de var ama Drive'da yok) — ilk 10:")
        for did in sorted(missing_ids)[:10]:
            print(f"  {did}")

    if trash_orphans and orphan_files:
        ans = input(f"\n{len(orphan_files)} yetim Drive'da trash'lensin mi? (yes/NO): ").strip().lower()
        if ans == "yes":
            svc = drive_manager.get_service()
            trashed = 0
            for f in orphan_files:
                try:
                    svc.files().update(fileId=f["id"], body={"trashed": True}).execute()
                    trashed += 1
                except Exception as e:
                    print(f"  trash err {f['id'][:10]}: {str(e)[:80]}")
            print(f"\n{trashed}/{len(orphan_files)} dosya trash'lendi")
        else:
            print("İptal edildi")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--trash", action="store_true",
                        help="Tespit edilen yetimleri Drive'da trash'le (onay sorar)")
    args = parser.parse_args()
    run(trash_orphans=args.trash)
