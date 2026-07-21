# -*- coding: utf-8 -*-
"""
Mop-up: kalan 88 yanlış + 125 eksik için son tur.
1. cleanup_wrong_images.main(strict=True) → yanlışları sil
2. gemini_search_playwright.main() → eksikleri ara
3. gemini_classify.main() → yeni eklenenleri sınıflandır
4. cleanup_wrong_images.main(strict=True) → bu turdan yanlışları sil
5. review_report.generate_report() → final HTML

Log: _mopup_log.txt
"""
import os
import time
import sys
import json
import config

LOG = os.path.join(config.PROJECT_DIR, "_mopup_log.txt")


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def state():
    import excel_processor
    groups = excel_processor.load_product_groups()
    total = sum(len(rows) for rows in groups.values())
    filled = sum(1 for rows in groups.values() for r in rows if r.get("resim_url"))
    return total, filled


def audit_counts():
    p = os.path.join(config.PROJECT_DIR, "gemini_audit.json")
    if not os.path.exists(p): return {}
    with open(p, encoding="utf-8") as f:
        d = json.load(f)
    c = {}
    for r in d.values():
        v = r.get("overall_verdict") or r.get("classification") or "?"
        c[v] = c.get(v, 0) + 1
    c["__total__"] = len(d)
    return c


def run(name, fn, *args, **kwargs):
    log(f">>> {name}")
    t0 = time.time()
    try:
        fn(*args, **kwargs)
        log(f"<<< {name} OK ({int(time.time()-t0)}s)")
    except SystemExit:
        log(f"<<< {name} SystemExit")
    except Exception as e:
        log(f"!!! {name} HATA: {str(e)[:300]}")
        import traceback
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(traceback.format_exc())


def main():
    open(LOG, "w", encoding="utf-8").close()
    log("=== MOP-UP BAŞLADI ===")
    t, f_ = state()
    log(f"Başlangıç Excel: {f_}/{t} (eksik {t-f_})")
    log(f"Başlangıç audit: {audit_counts()}")

    # 1) Cleanup strict (önce mevcut yanlışları sil)
    import importlib, cleanup_wrong_images
    importlib.reload(cleanup_wrong_images)
    run("mop.1 cleanup_strict_initial", cleanup_wrong_images.main,
        dry_run=False, strict=True)

    t, f_ = state()
    log(f"Cleanup sonrası: Excel {f_}/{t}")

    # 2) PW search (boşalanlar + önceki no_correct_match retry)
    # gemini_search_playwright zaten no_correct_match'leri retry ediyor
    import gemini_search_playwright
    importlib.reload(gemini_search_playwright)
    run("mop.2 pw_search", gemini_search_playwright.main)

    t, f_ = state()
    log(f"PW search sonrası: Excel {f_}/{t}")

    # 3) Audit yeni
    import gemini_classify
    importlib.reload(gemini_classify)
    run("mop.3 audit_new", gemini_classify.main)
    log(f"Audit sonrası: {audit_counts()}")

    # 4) Cleanup yeni yanlışlar
    importlib.reload(cleanup_wrong_images)
    run("mop.4 cleanup_strict_final", cleanup_wrong_images.main,
        dry_run=False, strict=True)

    t, f_ = state()
    log(f"Final Excel: {f_}/{t} (eksik {t-f_})")
    log(f"Final audit: {audit_counts()}")

    # 5) Rapor
    import review_report
    importlib.reload(review_report)
    try:
        out = review_report.generate_report()
        log(f"Rapor: {out}")
    except Exception as e:
        log(f"Rapor hata: {e}")

    log("=== MOP-UP BİTTİ ===")


if __name__ == "__main__":
    main()
