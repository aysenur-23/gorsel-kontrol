# -*- coding: utf-8 -*-
"""
Bataryasan — Per-variant matcher.

Excel'deki her Bataryasan varyantı (variant_deger1) için bataryasan.com/shop/'tan
spesifik ürün URL'sini bulur. Variant fields üzerinden voltage + capacity + tip
çıkar, site ürün slug'larıyla deterministic eşleştirme yapar.

Run:
    python bataryasan_match.py            # dry-run, eşleşme tablosu
    python bataryasan_match.py --apply    # her satır için img çek + Drive + Excel
"""
import re
import sys
import os
import argparse
import requests
from urllib.parse import urlparse

import config
import excel_processor
import image_finder
import drive_manager
from openpyxl import load_workbook

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36"


def _norm_v(s: str) -> str:
    """'51.2' ==> '51_2', '12' ==> '12' (slug-safe normalization)."""
    return s.replace(".", "_").replace(",", "_")


def _parse_excel_variant(deger1: str) -> dict:
    """
    Examples:
      '12V 12Ah LiFePO4 Akü (ABS Kutu 30A BMS)'
      '24V 200Ah LiFePO4 Akü (Metal Kasa 100A BMS)'
      '12V 50Ah LiFePO4 Batarya Paketi (50A BMS)'
      '51.2V 100Ah LiFePO4 Akü (Metal Kasa 100A BMS)'
    """
    low = deger1.lower()
    out = {"raw": deger1}
    m = re.search(r'(\d+(?:[.,]\d+)?)\s*v\b', low)
    if m: out["voltage"] = m.group(1).replace(",", ".")
    m = re.search(r'(\d+(?:[.,]\d+)?)\s*ah\b', low)
    if m: out["capacity"] = m.group(1).replace(",", ".")
    if "metal kasa" in low: out["tip"] = "metal_kasa"  # ==> rack-tipi
    elif "abs kutu" in low: out["tip"] = "abs_kutu"    # ==> standart aku
    elif "batarya paketi" in low or "paketi" in low: out["tip"] = "paketi"
    else: out["tip"] = "other"
    return out


def _parse_site_slug(slug: str) -> dict:
    """
    Slug formats observed:
      teklif-al-bataryasan-12-v-12-ah-lifepo4-aku
      bataryasan-12-v-100-ah-lifepo4-aku
      bataryasan-12-v-100-ah-eco-lifepo4-aku
      teklif-al-bataryasan-48-v-100-ah-lifepo4-rack-tipi-aku
      teklif-al-bataryasan-12-v-50-ah-lifepo4-batarya
      teklif-al-bataryasan-51-2-v-100-ah-lifepo4-rack-tipi-aku
    """
    low = slug.lower()
    out = {"slug": slug, "url": f"https://bataryasan.com/product/{slug}/"}
    m = re.search(r'-(\d+(?:-\d+)?)-v-', low)
    if m: out["voltage"] = m.group(1).replace("-", ".")
    m = re.search(r'-(\d+(?:-\d+)?)-ah-', low)
    if m: out["capacity"] = m.group(1).replace("-", ".")
    if "rack-tipi" in low: out["tip"] = "metal_kasa"
    elif "-batarya" in low and "-aku" not in low: out["tip"] = "paketi"
    elif "-aku" in low: out["tip"] = "abs_kutu"
    elif "balance" in low or "bms" in low: out["tip"] = "bms_module"
    elif "solid-state" in low or "hucre" in low or "pil" in low: out["tip"] = "cell"
    elif "ess" in low or "depolama" in low: out["tip"] = "ess"
    else: out["tip"] = "other"
    out["is_eco"] = "-eco-" in low
    return out


def fetch_site_products() -> list[dict]:
    r = requests.get("https://bataryasan.com/shop/",
                     headers={"User-Agent": UA, "Accept-Language": "tr-TR"},
                     timeout=20, allow_redirects=True)
    r.raise_for_status()
    links = re.findall(r'href="(https://bataryasan\.com/product/[^"]+)"', r.text)
    seen = set()
    out = []
    for u in links:
        slug = u.rstrip("/").split("/")[-1]
        if slug in seen: continue
        seen.add(slug)
        if "bataryasan" not in slug.lower(): continue
        out.append(_parse_site_slug(slug))
    return out


def match_variant(ev: dict, products: list[dict]) -> dict | None:
    """voltage + capacity + tip exact match. Prefer non-eco variant."""
    cands = []
    for p in products:
        if ev.get("voltage") and p.get("voltage") != ev.get("voltage"): continue
        if ev.get("capacity") and p.get("capacity") != ev.get("capacity"): continue
        if ev.get("tip") and p.get("tip") != ev.get("tip"): continue
        cands.append(p)
    if not cands: return None
    # prefer non-eco when both exist
    non_eco = [p for p in cands if not p.get("is_eco")]
    if non_eco: return non_eco[0]
    return cands[0]


def fetch_product_image(url: str) -> str | None:
    """Bataryasan ürün sayfasından og:image çek."""
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=15)
        if r.status_code != 200: return None
        m = re.search(r'<meta\s+property="og:image"\s+content="([^"]+)"', r.text)
        if m: return m.group(1)
    except Exception as e:
        print(f"  [img fetch fail] {e}")
    return None


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--apply", action="store_true",
                   help="Drive upload + Excel write yap (yoksa sadece dry-run)")
    args = p.parse_args()

    print("Site ürünleri çekiliyor...")
    products = fetch_site_products()
    print(f"  {len(products)} Bataryasan ürünü bulundu\n")

    groups = excel_processor.load_product_groups()
    bata_gids = [gid for gid, rows in groups.items()
                 if rows and rows[0].get("marka") == "Bataryasan"]

    rows_to_update: list[tuple[int, str, str]] = []  # (row_idx, slug, img_url)

    print(f"=== EŞLEŞTİRME (Excel {sum(len(groups[g]) for g in bata_gids)} varyant) ===\n")
    for gid in bata_gids:
        rows = groups[gid]
        print(f"--- {gid} ({len(rows)} varyant) — {rows[0]['isim']}")
        for r in rows:
            deger1 = r.get("variant_deger1", "")
            ev = _parse_excel_variant(deger1)
            match = match_variant(ev, products)
            status = "OK" if match else "--"
            print(f"  {status} row={r['row_index']}  {deger1[:55]}")
            if match:
                print(f"      ==> {match['slug']}")
                rows_to_update.append((r["row_index"], match["slug"], match["url"]))
            else:
                print(f"      ==> ESLEŞME YOK (voltage={ev.get('voltage')} capacity={ev.get('capacity')} tip={ev.get('tip')})")
        print()

    matched = len(rows_to_update)
    total = sum(len(groups[g]) for g in bata_gids)
    print(f"=== ÖZET: {matched}/{total} varyant eşleşti ({100*matched//total}%) ===")

    if not args.apply:
        print("\n[dry-run] --apply ile gerçekten uygula")
        return

    # APPLY: her eşleşen varyant için img çek + Drive upload + Excel write
    print("\n=== APPLY ===")
    wb = load_workbook(config.EXCEL_PATH)
    ws = wb.active
    drive_svc = drive_manager.get_service()
    folder_id = drive_manager.get_or_create_folder(config.DRIVE_FOLDER_NAME)

    save_dir = os.path.join(config.IMAGES_DIR, "bataryasan_variants")
    os.makedirs(save_dir, exist_ok=True)

    for row_idx, slug, url in rows_to_update:
        print(f"\nrow={row_idx} slug={slug}")
        img_url = fetch_product_image(url)
        if not img_url:
            print("  [skip] og:image bulunamadı")
            continue
        ext = os.path.splitext(urlparse(img_url).path)[1] or ".jpg"
        local = os.path.join(save_dir, f"{slug}{ext}")
        if not image_finder._download(img_url, local):
            print(f"  [skip] download fail {img_url[:80]}")
            continue
        print(f"  indi: {os.path.getsize(local)} bayt")
        # Drive upload (her satır için ayrı dosya: bataryasan_{slug}.ext)
        drive_link = drive_manager.upload_image(local, f"bataryasan_{slug}{ext}")
        print(f"  drive: {drive_link}")
        ws.cell(row=row_idx, column=config.COL_RESIM_URL).value = drive_link

    tmp = config.EXCEL_PATH + ".tmp"
    wb.save(tmp); wb.close()
    os.replace(tmp, config.EXCEL_PATH)
    print(f"\nExcel güncellendi: {matched} satır")


if __name__ == "__main__":
    main()
