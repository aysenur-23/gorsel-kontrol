"""
Voltekno Ürün Görseli + Açıklama Otomasyonu

Usage:
  python main.py --test           # İlk 10 grubu işle
  python main.py --full           # Tüm grupları işle
  python main.py --resume         # Kaldığı yerden devam et
  python main.py --group-id GRP-X # Tek grup işle
"""

import warnings
warnings.filterwarnings("ignore", category=RuntimeWarning)

import argparse
import json
import os
import sys
import time
import traceback

# Force UTF-8 for stdout/stderr so Unicode chars (->, ✓, emoji, etc.) don't crash
# the script on Windows consoles whose default code page is CP1254.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import config
import excel_processor
import image_finder
import drive_manager
import description_generator
import review_report


def load_progress() -> set[str]:
    if os.path.exists(config.PROGRESS_FILE):
        with open(config.PROGRESS_FILE) as f:
            data = json.load(f)
        return set(data.get("completed", []))
    return set()


def save_progress(completed: set[str]):
    with open(config.PROGRESS_FILE, "w") as f:
        json.dump({"completed": sorted(completed)}, f, ensure_ascii=False, indent=2)


def log_error(group_id: str, message: str):
    with open(config.ERRORS_LOG, "a", encoding="utf-8") as f:
        f.write(f"{group_id}\t{message}\n")


def reorder_deferred_last(group_ids: list[str], groups: dict) -> list[str]:
    """Push groups whose brand is in config.DEFERRED_BRANDS to the end."""
    primary, deferred = [], []
    for gid in group_ids:
        brand = (groups.get(gid) or [{}])[0].get("marka", "")
        if brand in config.DEFERRED_BRANDS:
            deferred.append(gid)
        else:
            primary.append(gid)
    return primary + deferred


def process_group(grup_id: str, rows: list[dict], verbose: bool = True) -> dict:
    """Process a single product group: find images, upload, generate description, update Excel."""
    first = rows[0]
    product_name = first["isim"]
    brand = first["marka"]

    if verbose:
        print(f"\n[{grup_id}] {brand} – {product_name[:60]}")

    # 1. Find and download images
    local_images = []
    try:
        local_images = image_finder.find_and_download_images(
            grup_id, product_name, brand, variants=rows
        )
        if verbose:
            print(f"  Görsel bulundu: {len(local_images)}")
    except Exception as e:
        log_error(grup_id, f"Görsel hatası: {e}")
        if verbose:
            print(f"  Görsel hatası: {e}")

    # 2. Upload to Drive
    drive_links = []
    if local_images:
        try:
            drive_links = drive_manager.upload_images_for_group(grup_id, local_images)
            if verbose:
                print(f"  Drive'a yüklendi: {len(drive_links)} görsel")
        except Exception as e:
            log_error(grup_id, f"Drive yükleme hatası: {e}")
            if verbose:
                print(f"  Drive yükleme hatası: {e}")
    else:
        log_error(grup_id, "Görsel bulunamadı")
        if verbose:
            print("  Görsel bulunamadı — errors.log'a eklendi")

    # 3. Generate descriptions
    descriptions = {}
    try:
        descriptions = description_generator.generate_descriptions_for_group(rows)
        if verbose:
            print(f"  Açıklama üretildi: {len(descriptions)} satır")
    except Exception as e:
        log_error(grup_id, f"Açıklama hatası: {e}")
        if verbose:
            print(f"  Açıklama hatası: {e}")

    # 4. Write to Excel
    try:
        excel_processor.write_group_results(grup_id, drive_links, descriptions)
    except Exception as e:
        log_error(grup_id, f"Excel yazma hatası: {e}")
        if verbose:
            print(f"  Excel yazma hatası: {e}")

    return {
        "grup_id": grup_id,
        "images_found": len(local_images),
        "images_uploaded": len(drive_links),
        "descriptions": len(descriptions),
    }


def run(group_ids: list[str], groups: dict, completed: set[str], test_mode: bool = False):
    total = len(group_ids)
    success = 0
    no_image = 0

    for i, grup_id in enumerate(group_ids, 1):
        if grup_id in completed:
            print(f"[{i}/{total}] {grup_id} — atlandı (zaten işlendi)")
            continue

        print(f"\n{'='*60}")
        print(f"[{i}/{total}] İşleniyor: {grup_id}")

        try:
            result = process_group(grup_id, groups[grup_id])
            completed.add(grup_id)
            save_progress(completed)
            success += 1
            if result["images_found"] == 0:
                no_image += 1
        except Exception as e:
            log_error(grup_id, f"Beklenmeyen hata: {traceback.format_exc()}")
            print(f"  HATA: {e}")

        # Small delay to be polite to servers
        time.sleep(1)

    print(f"\n{'='*60}")
    print(f"TAMAMLANDI")
    print(f"  Başarılı: {success}/{total}")
    print(f"  Görsel bulunamayan: {no_image}")
    print(f"  Hata log: {config.ERRORS_LOG}")
    try:
        review_report.generate_report()
    except Exception as e:
        print(f"  Rapor üretim hatası: {e}")
    if test_mode:
        print(f"\nTest modu tamamlandı. Sonuçları kontrol edin.")
        print(f"Tüm ürünler için: python main.py --full")


def main():
    parser = argparse.ArgumentParser(description="Voltekno ürün görseli + açıklama otomasyonu")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--test", action="store_true", help=f"İlk {config.TEST_GROUP_COUNT} grubu test et")
    group.add_argument("--full", action="store_true", help="Tüm grupları işle")
    group.add_argument("--resume", action="store_true", help="Kaldığı yerden devam et")
    group.add_argument("--group-id", type=str, help="Tek bir grup ID'si işle")
    args = parser.parse_args()

    print("Excel yükleniyor...")
    excel_processor.backup_excel()
    groups = excel_processor.load_product_groups()
    all_ids = excel_processor.get_group_ids_ordered(groups)
    print(f"Toplam {len(all_ids)} ürün grubu yüklendi.")

    completed = load_progress()

    if args.test:
        ordered = reorder_deferred_last(all_ids, groups)
        target_ids = [gid for gid in ordered if gid not in completed][:config.TEST_GROUP_COUNT]
        print(f"Test modu: {len(target_ids)} grup işlenecek (deferred markalar sona atıldı)")
        run(target_ids, groups, completed, test_mode=True)

    elif args.full:
        ordered = reorder_deferred_last(all_ids, groups)
        deferred_n = sum(1 for gid in ordered
                         if (groups.get(gid) or [{}])[0].get("marka", "") in config.DEFERRED_BRANDS)
        print(f"Tam mod: {len(ordered)} grup işlenecek "
              f"({len(completed)} zaten tamamlandi, {deferred_n} ertelendi -> sona)")
        run(ordered, groups, completed)

    elif args.resume:
        remaining = [gid for gid in all_ids if gid not in completed]
        ordered = reorder_deferred_last(remaining, groups)
        deferred_n = sum(1 for gid in ordered
                         if (groups.get(gid) or [{}])[0].get("marka", "") in config.DEFERRED_BRANDS)
        print(f"Devam modu: {len(ordered)} grup kaldi "
              f"({len(completed)} tamamlandi, {deferred_n} ertelendi -> sona)")
        run(ordered, groups, completed)

    elif args.group_id:
        if args.group_id not in groups:
            print(f"HATA: '{args.group_id}' bulunamadı. Mevcut ID'leri görmek için Excel'e bakın.")
            sys.exit(1)
        run([args.group_id], groups, completed)


if __name__ == "__main__":
    main()
