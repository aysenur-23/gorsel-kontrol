# -*- coding: utf-8 -*-
"""
Deep audit orchestrator — Bataryasan benzeri varyant-uyumsuzluk pattern'ını
tüm markalarda otomatik yakala + temizle + yeniden ara.

Adımlar:
1. Audit yeni Drive görselleri (cache'te olmayanlar — Bataryasan PDF fix dahil)
2. cleanup --strict --variant-strict (PARTIAL+variant_mismatch dahil)
   → Onaylı satırlar otomatik korunur
3. PW search (boşalan + önceki no_correct_match)
4. Audit yeniden (yeni eklenenler)
5. cleanup --strict --variant-strict (yeni yanlışlar varsa)
6. Duplicate raporu üret
7. Final review_report.html
"""
import os
import re
import time
import json
import sys
import importlib

import config

LOG = os.path.join(config.PROJECT_DIR, "_deep_audit_log.txt")


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def run_step(name, fn, *args, **kwargs):
    log(f">>> {name}")
    t0 = time.time()
    try:
        fn(*args, **kwargs)
        log(f"<<< {name} OK ({int(time.time()-t0)}s)")
        return True
    except SystemExit:
        log(f"<<< {name} SystemExit")
        return True
    except Exception as e:
        log(f"!!! {name} HATA: {str(e)[:300]}")
        import traceback
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(traceback.format_exc())
        return False


def state():
    import excel_processor
    groups = excel_processor.load_product_groups()
    total = sum(len(rows) for rows in groups.values())
    filled = sum(1 for rows in groups.values() for r in rows if r.get("resim_url"))
    return total, filled


def audit_counts():
    p = os.path.join(config.PROJECT_DIR, "gemini_audit.json")
    if not os.path.exists(p): return {}
    with open(p, encoding="utf-8") as f: d = json.load(f)
    c = {}
    for r in d.values():
        v = r.get("overall_verdict") or r.get("classification") or "?"
        c[v] = c.get(v, 0) + 1
    pm = sum(1 for r in d.values()
             if r.get("overall_verdict") == "PARTIAL" and r.get("variant_consistency") == "mismatch")
    c["PARTIAL_variant_mismatch"] = pm
    c["__total__"] = len(d)
    return c


def duplicate_report():
    """Aynı drive_id'nin kaç satırda kullanıldığını raporla."""
    import excel_processor
    groups = excel_processor.load_product_groups()
    fid_to_rows = {}
    for gid, rows in groups.items():
        for r in rows:
            url = r.get("resim_url", "")
            if not url: continue
            for u in url.split(";"):
                m = re.search(r"id=([A-Za-z0-9_-]{20,})", u.strip())
                if m:
                    fid_to_rows.setdefault(m.group(1), []).append(
                        {"row": r["row_index"], "marka": r["marka"], "isim": r["isim"][:50]})
    dups = {fid: rows for fid, rows in fid_to_rows.items() if len(rows) > 1}
    out_path = os.path.join(config.PROJECT_DIR, "duplicate_images_report.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"total_unique": len(fid_to_rows),
                   "duplicates": dups,
                   "duplicate_count": len(dups)},
                  f, ensure_ascii=False, indent=2)
    log(f"Duplicate report: {len(dups)}/{len(fid_to_rows)} fid birden fazla satırda -> {out_path}")
    # Top 10
    top = sorted(dups.items(), key=lambda x: -len(x[1]))[:10]
    log("Top 10 paylaşılan:")
    for fid, rs in top:
        markas = ",".join(sorted(set(r["marka"] for r in rs)))
        log(f"  {fid[:32]}... -> {len(rs)} satır [{markas}]")


def main():
    open(LOG, "w", encoding="utf-8").close()
    log("=== DEEP AUDIT BAŞLADI ===")
    t, f_ = state()
    log(f"Başlangıç: Excel {f_}/{t} (eksik {t-f_})")
    log(f"Başlangıç audit: {audit_counts()}")

    # 1. Yeni Drive görselleri audit et
    log("\n--- 1. Yeni görselleri audit et ---")
    import gemini_classify; importlib.reload(gemini_classify)
    run_step("audit_new_drive_images", gemini_classify.main)
    log(f"Audit sonrası: {audit_counts()}")

    # 2. cleanup --strict --variant-strict
    log("\n--- 2. Cleanup: strict + variant_strict (onaylı korunur) ---")
    import cleanup_wrong_images; importlib.reload(cleanup_wrong_images)
    run_step("cleanup_strict_variant", cleanup_wrong_images.main,
             dry_run=False, strict=True, variant_strict=True)
    t, f_ = state()
    log(f"Cleanup sonrası: Excel {f_}/{t}")

    # 3. PW search (yeni boşalanlar + önceki no_correct_match)
    log("\n--- 3. PW search ---")
    import gemini_search_playwright; importlib.reload(gemini_search_playwright)
    run_step("pw_search", gemini_search_playwright.main)
    t, f_ = state()
    log(f"PW search sonrası: Excel {f_}/{t}")

    # 4. Audit yeniden (yeni eklenenler)
    log("\n--- 4. Audit yeni eklenenler ---")
    importlib.reload(gemini_classify)
    run_step("audit_after_search", gemini_classify.main)
    log(f"Audit: {audit_counts()}")

    # 5. Cleanup yeniden
    log("\n--- 5. Cleanup (yeni yanlışlar) ---")
    importlib.reload(cleanup_wrong_images)
    run_step("cleanup_final", cleanup_wrong_images.main,
             dry_run=False, strict=True, variant_strict=True)

    # 6. Duplicate raporu
    log("\n--- 6. Duplicate raporu ---")
    duplicate_report()

    # 7. Final HTML rapor
    log("\n--- 7. Final review_report ---")
    try:
        import review_report; importlib.reload(review_report)
        out = review_report.generate_report()
        log(f"Rapor: {out}")
    except Exception as e:
        log(f"Rapor hata: {e}")

    t, f_ = state()
    log(f"\n=== FINAL ===")
    log(f"Excel: {f_}/{t} (eksik {t-f_})")
    log(f"Audit: {audit_counts()}")
    log("=== DEEP AUDIT BİTTİ ===")


if __name__ == "__main__":
    main()
