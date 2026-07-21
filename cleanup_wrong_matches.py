# -*- coding: utf-8 -*-
"""
Yanlış kabul edilmiş grupları temizler — yeniden işlenebilmesi için.

Bu script aşağıdakileri yapar (her grup için):
  1. downloaded_images/{grup}/ klasörünü temizle
  2. progress.json'dan grup ID'sini çıkar (resume yeniden işleyecek)
  3. review/{grup}.json'u review/{grup}.before_phash_fix.json'a taşı (audit)
  4. _accepted_phash_cache.json'dan grup hash'lerini çıkar
  5. Excel'deki ilgili satırların Resim URL'sini temizle (boş yap)
  6. Drive'da o görselleri trash'le

Çalıştır:
    python cleanup_wrong_matches.py          # tüm bilinen yanlışları temizle
    python cleanup_wrong_matches.py --dry-run  # ne yapılacak göster, dokunma
"""
import sys
import os
import json
import shutil
import argparse
from urllib.parse import urlparse, parse_qs

# Force UTF-8
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import config
import excel_processor

# Bilinen yanlış kabuller (pHash analizinden)
WRONG_GROUPS = [
    # Trio inverter karışıklıkları (hep Hybrid S görseli aldı)
    "GRP-AUTO-0017",  # Trio Inova
    "GRP-AUTO-0018",  # Trio Castor
    "GRP-AUTO-0019",  # Trio Zen
    # R290 → R32 karışıklığı
    "GRP-AUTO-0039",  # Isı Pompası R290
    # R32 Split varyantları → Power Serisi
    "GRP-AUTO-0041",
    "GRP-AUTO-0042",
    "GRP-AUTO-0043",
]

SUSPICIOUS_GROUPS = [
    "GRP-AUTO-0001",  # Bataryasan Abs Kutu - varyant tipi yansımıyor
    "GRP-AUTO-0002",  # Bataryasan Metal Kasa - varyant tipi yansımıyor
    "GRP-AUTO-0020",  # Trio Hybrid K - K vs S karışıklık
    "GRP-AUTO-0040",  # R32 Evi 18.2kW spesifik değil
]

ALL_TARGETS = WRONG_GROUPS + SUSPICIOUS_GROUPS


def _drive_id_from_url(url: str) -> str:
    try:
        q = parse_qs(urlparse(url).query)
        return q.get("id", [""])[0]
    except Exception:
        return ""


def cleanup_group(grup_id: str, dry_run: bool = False) -> dict:
    """Tek grubu temizle. Hangi adımların gerçekleştirildiğini dict döndür."""
    actions = {"grup_id": grup_id, "actions": []}

    # 1. downloaded_images/{grup}/
    img_dir = os.path.join(config.IMAGES_DIR, grup_id)
    if os.path.isdir(img_dir):
        n_files = sum(1 for _ in os.listdir(img_dir))
        if dry_run:
            actions["actions"].append(f"WOULD remove {img_dir} ({n_files} files)")
        else:
            shutil.rmtree(img_dir, ignore_errors=True)
            actions["actions"].append(f"removed downloaded_images/ ({n_files} files)")

    # 2. progress.json
    if os.path.exists(config.PROGRESS_FILE):
        with open(config.PROGRESS_FILE, encoding="utf-8") as f:
            prog = json.load(f)
        completed = prog.get("completed", [])
        if grup_id in completed:
            if dry_run:
                actions["actions"].append("WOULD remove from progress.json")
            else:
                completed.remove(grup_id)
                prog["completed"] = completed
                tmp = config.PROGRESS_FILE + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(prog, f, ensure_ascii=False, indent=2)
                os.replace(tmp, config.PROGRESS_FILE)
                actions["actions"].append("removed from progress.json")

    # 3. review/{grup}.json → before_phash_fix.json
    review_path = os.path.join(config.PROJECT_DIR, "review", f"{grup_id}.json")
    if os.path.exists(review_path):
        backup_path = os.path.join(
            config.PROJECT_DIR, "review", f"{grup_id}.before_phash_fix.json"
        )
        if dry_run:
            actions["actions"].append(f"WOULD move review JSON → backup")
        else:
            # Eğer backup zaten varsa, üzerine yazma — birden fazla cleanup olabilir
            if not os.path.exists(backup_path):
                shutil.move(review_path, backup_path)
                actions["actions"].append("backed up review JSON")
            else:
                os.remove(review_path)
                actions["actions"].append("review JSON deleted (backup already exists)")

    # 4. _accepted_phash_cache.json'dan çıkar
    cache_path = os.path.join(config.PROJECT_DIR, "_accepted_phash_cache.json")
    if os.path.exists(cache_path):
        try:
            with open(cache_path, encoding="utf-8") as f:
                cache = json.load(f)
            if grup_id in cache:
                if dry_run:
                    actions["actions"].append("WOULD remove from phash cache")
                else:
                    del cache[grup_id]
                    tmp = cache_path + ".tmp"
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump(cache, f, ensure_ascii=False, indent=2)
                    os.replace(tmp, cache_path)
                    actions["actions"].append("removed from phash cache")
        except Exception as e:
            actions["actions"].append(f"phash cache hatası: {e}")

    # 5+6. Excel + Drive
    groups = excel_processor.load_product_groups()
    if grup_id in groups:
        rows = groups[grup_id]
        drive_ids = set()
        row_idxs = []
        for r in rows:
            row_idx = r["row_index"]
            row_idxs.append(row_idx)
            cur_url = r.get("resim_url", "")
            if cur_url:
                for u in cur_url.split(";"):
                    did = _drive_id_from_url(u.strip())
                    if did:
                        drive_ids.add(did)

        if drive_ids:
            if dry_run:
                actions["actions"].append(f"WOULD trash {len(drive_ids)} Drive files")
            else:
                try:
                    import drive_manager
                    svc = drive_manager.get_service()
                    trashed = 0
                    for did in drive_ids:
                        try:
                            svc.files().update(fileId=did, body={"trashed": True}).execute()
                            trashed += 1
                        except Exception as e:
                            actions["actions"].append(f"trash fail {did[:10]}: {e}")
                    actions["actions"].append(f"trashed {trashed}/{len(drive_ids)} Drive files")
                except Exception as e:
                    actions["actions"].append(f"Drive servisi yüklenemedi: {e}")

        if row_idxs:
            if dry_run:
                actions["actions"].append(f"WOULD clear Resim URL for {len(row_idxs)} rows")
            else:
                from openpyxl import load_workbook
                wb = load_workbook(config.EXCEL_PATH)
                ws = wb.active
                for ridx in row_idxs:
                    ws.cell(row=ridx, column=config.COL_RESIM_URL).value = None
                tmp = config.EXCEL_PATH + ".tmp"
                wb.save(tmp); wb.close()
                os.replace(tmp, config.EXCEL_PATH)
                actions["actions"].append(f"cleared Resim URL in {len(row_idxs)} Excel rows")

    return actions


def main():
    parser = argparse.ArgumentParser(description="Yanlış eşleşmeleri temizle")
    parser.add_argument("--dry-run", action="store_true", help="Sadece göster, dokunma")
    parser.add_argument("--only-wrong", action="store_true",
                        help="Sadece KESIN yanlış olanları temizle (şüphelileri bırak)")
    parser.add_argument("--groups", nargs="+", help="Özel grup ID'leri")
    args = parser.parse_args()

    if args.groups:
        targets = args.groups
    elif args.only_wrong:
        targets = WRONG_GROUPS
    else:
        targets = ALL_TARGETS

    mode = "DRY RUN" if args.dry_run else "GERÇEK TEMIZLIK"
    print(f"=== {mode} — {len(targets)} grup ===")
    print()

    all_results = []
    for gid in targets:
        print(f"--- {gid} ---")
        result = cleanup_group(gid, dry_run=args.dry_run)
        for a in result["actions"]:
            print(f"  {a}")
        if not result["actions"]:
            print(f"  (zaten temiz)")
        all_results.append(result)
        print()

    # Özet
    print("=" * 50)
    print(f"Toplam: {len(all_results)} grup işlendi")
    if not args.dry_run:
        print(f"Yeniden işlemek için: python main.py --resume")
        print(f"  (veya tek tek: python main.py --group-id GRP-AUTO-XXXX)")


if __name__ == "__main__":
    main()
