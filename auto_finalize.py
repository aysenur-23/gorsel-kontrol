# -*- coding: utf-8 -*-
"""
Resume sonrası otomatik kapanış işlemleri.

Akış:
  1. pHash validator çalıştır (recursive _audit + variants)
  2. Cross-group duplicate'leri tespit et
  3. Yeni duplicate varsa otomatik temizle (en yüksek skorlu kabulü tut, kalanı sil)
  4. review_report HTML'i yeniden üret
  5. Final özet + STATUS.md güncellemesi

Run:
    python auto_finalize.py            # tam akış
    python auto_finalize.py --dry-run  # sadece rapor, temizleme yapma
"""
import sys
import os
import json
import argparse

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import config


def step_phash():
    """pHash validator çalıştır."""
    print(">>> 1/4: pHash validator çalıştırılıyor...")
    import phash_validator
    phash_validator.run()
    print()


def step_detect_duplicates() -> dict:
    """phash_report.json'dan cross-group duplicate'leri çek."""
    print(">>> 2/4: Cross-group duplicate analizi...")
    rep_path = os.path.join(config.PROJECT_DIR, "phash_report.json")
    if not os.path.exists(rep_path):
        print("    phash_report.json yok")
        return {}
    with open(rep_path, encoding="utf-8") as f:
        rep = json.load(f)
    dups = rep.get("cross_group_duplicates", {})
    if not dups:
        print("    Yinelenen eşleşme yok ✓")
        return {}
    print(f"    {len(dups)} duplicate ref tespit edildi:")
    for audit, gs in dups.items():
        print(f"      {audit}")
        for g in gs:
            print(f"        - {g['group_id']} / {g['image']} (d={g['distance']})")
    print()
    return dups


def _pick_best_group(group_ids: list[str]) -> str | None:
    """
    Aynı duplicate'e düşen gruplardan EN YÜKSEK final_score olanı tut, kalanı sil.
    Tie-break: en kısa product_name (en spesifik) tut.
    """
    best_gid = None
    best_score = -1
    best_namelen = 999
    for gid in group_ids:
        rev_path = os.path.join(config.PROJECT_DIR, "review", f"{gid}.json")
        if not os.path.exists(rev_path):
            continue
        try:
            with open(rev_path, encoding="utf-8") as f:
                rev = json.load(f)
        except Exception:
            continue
        # En yüksek final_score olan kabulü bul
        final = 0
        for c in rev.get("candidates_visited", []):
            if c.get("accepted"):
                final = max(final, c.get("final_score", 0))
                break
        nlen = len(rev.get("product_name", ""))
        if (final > best_score) or (final == best_score and nlen < best_namelen):
            best_gid = gid
            best_score = final
            best_namelen = nlen
    return best_gid


def step_cleanup_duplicates(dups: dict, dry_run: bool = False):
    """Duplicate gruplarda en iyiyi tut, kalanı temizle."""
    if not dups:
        return
    print(">>> 3/4: Otomatik duplicate temizliği")
    to_clean: list[str] = []
    for audit, gs in dups.items():
        group_ids = list({g["group_id"] for g in gs})
        if len(group_ids) < 2:
            continue
        keeper = _pick_best_group(group_ids)
        for gid in group_ids:
            if gid != keeper:
                to_clean.append(gid)
        print(f"    {audit}: tutuluyor={keeper}, temizlenecek={[g for g in group_ids if g != keeper]}")

    if not to_clean:
        print("    Temizlenecek bir şey yok")
        return

    print(f"\n    {len(to_clean)} grup temizlenecek...")
    if dry_run:
        print("    (DRY-RUN — gerçek temizlik yok)")
        return

    import cleanup_wrong_matches as CW
    for gid in to_clean:
        print(f"\n    --- {gid} ---")
        result = CW.cleanup_group(gid, dry_run=False)
        for a in result["actions"]:
            print(f"      {a}")
    print()


def step_regenerate_html():
    """review_report HTML'i yeniden üret."""
    print(">>> 4/4: HTML rapor yeniden üretiliyor...")
    import review_report
    out = review_report.generate_report()
    print(f"    Rapor: {out}")
    print()


def write_summary():
    """Final özet konsola + STATUS.md'ye."""
    print("=" * 60)
    print("FINAL ÖZET")
    print("=" * 60)
    import excel_processor
    groups = excel_processor.load_product_groups()
    completed = set()
    pf = config.PROGRESS_FILE
    if os.path.exists(pf):
        with open(pf, encoding="utf-8") as f:
            completed = set(json.load(f).get("completed", []))

    n_total = len(groups)
    n_completed = len(completed)
    n_with_images = 0
    for gid in completed:
        d = os.path.join(config.IMAGES_DIR, gid)
        if os.path.isdir(d) and any(
            f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
            for f in os.listdir(d)
        ):
            n_with_images += 1

    n_missing_imgs = n_completed - n_with_images
    n_not_processed = n_total - n_completed

    print(f"Toplam grup:           {n_total}")
    print(f"İşlendi:               {n_completed}  ({n_completed/n_total*100:.1f}%)")
    print(f"Görsel bulundu:        {n_with_images}  ({n_with_images/n_total*100:.1f}%)")
    print(f"Görsel bulunamadı:     {n_missing_imgs}")
    print(f"Henüz işlenmemiş:      {n_not_processed}")
    print()
    print(f"İnceleme: review/index.html")
    print(f"Phash rapor: phash_report.json")


def run(dry_run: bool = False):
    step_phash()
    dups = step_detect_duplicates()
    step_cleanup_duplicates(dups, dry_run=dry_run)
    if dups and not dry_run:
        # Cleanup sonrası phash'i tekrar çalıştır (artık duplicate olmamalı)
        print(">>> 5/5: Cleanup sonrası pHash yeniden çalıştırılıyor...")
        import importlib
        import phash_validator
        importlib.reload(phash_validator)
        phash_validator.run()
        print()
    step_regenerate_html()
    write_summary()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    run(dry_run=args.dry_run)
