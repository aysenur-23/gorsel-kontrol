# -*- coding: utf-8 -*-
"""
Tam pipeline orchestrator — durmadan tek seferde çalışır.

Sıra:
  Phase 0: Mevcut çalışan gemini_search_playwright tamamlanana kadar bekle
  Phase 1 (iteration 1):
    1a) gemini_classify.main()  — Drive'daki yeni görselleri sınıflandır
    1b) cleanup_wrong_images.main(strict=True) — LOGO/SPEC/ALAKASIZ/MISMATCH/WRONG sil
    1c) gemini_search_playwright.main() — boşalan satırları doldur
  Phase 2 (iteration 2): aynı 3 adım — yeni eklenenleri de kontrol
  Phase 3: Final özet + Excel hash check

Çıktı: _pipeline_log.txt
"""
import os
import sys
import time
import json
import subprocess

import config

LOG_FILE = os.path.join(config.PROJECT_DIR, "_pipeline_log.txt")


def log(msg: str):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def find_python_pids() -> list[int]:
    """Çalışan tüm python.exe PID'lerini bul."""
    out = subprocess.run(
        ["cmd.exe", "/c", "tasklist /FI \"IMAGENAME eq python.exe\" /FO CSV /NH"],
        capture_output=True, text=True, timeout=20,
    )
    pids = []
    for line in (out.stdout or "").splitlines():
        parts = [p.strip('"') for p in line.split(",")]
        if len(parts) >= 2 and parts[0].lower() == "python.exe":
            try: pids.append(int(parts[1]))
            except ValueError: pass
    return pids


def wait_for_log_marker(log_path: str, marker: str, label: str, max_min: int = 180):
    """Verilen log dosyasında marker satırı görünene kadar bekle.
    Eğer log yoksa veya marker zaten varsa hemen geçer."""
    deadline = time.time() + max_min * 60
    last_size = -1
    while time.time() < deadline:
        if not os.path.exists(log_path):
            log(f"  [{label}] {log_path} yok — bekleme atlandı")
            return
        try:
            with open(log_path, encoding="utf-8", errors="ignore") as f:
                txt = f.read()
            if marker in txt:
                log(f"  [{label}] '{marker}' bulundu — devam")
                return
            sz = len(txt)
            if sz != last_size and sz - last_size > 0:
                log(f"  [{label}] {log_path} {sz} byte, '{marker}' yok — bekleniyor")
                last_size = sz
        except Exception as e:
            log(f"  [{label}] log oku hata: {e}")
        time.sleep(30)
    log(f"  [{label}] TIMEOUT — yine de devam")


def run_step(name: str, fn, *args, **kwargs):
    log(f">>> {name} BAŞLADI")
    t0 = time.time()
    try:
        fn(*args, **kwargs)
        log(f"<<< {name} BİTTİ ({int(time.time()-t0)}s)")
        return True
    except SystemExit:
        log(f"<<< {name} SystemExit — devam")
        return True
    except Exception as e:
        log(f"!!! {name} HATA: {str(e)[:300]}")
        import traceback
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(traceback.format_exc() + "\n")
        return False


def excel_state():
    import excel_processor
    groups = excel_processor.load_product_groups()
    total = sum(len(rows) for rows in groups.values())
    filled = sum(1 for rows in groups.values() for r in rows if r.get("resim_url"))
    return total, filled


def audit_state():
    """gemini_audit.json verdict counts."""
    p = os.path.join(config.PROJECT_DIR, "gemini_audit.json")
    if not os.path.exists(p): return {}
    with open(p, encoding="utf-8") as f:
        d = json.load(f)
    counts = {}
    for r in d.values():
        v = r.get("overall_verdict") or r.get("classification") or "?"
        counts[v] = counts.get(v, 0) + 1
    counts["__total__"] = len(d)
    return counts


def main():
    my_pid = os.getpid()
    open(LOG_FILE, "w", encoding="utf-8").close()  # truncate
    log(f"=== PIPELINE BAŞLADI (PID={my_pid}) ===")

    total, filled = excel_state()
    log(f"Başlangıç Excel: {filled}/{total} dolu (eksik: {total-filled})")
    log(f"Başlangıç audit: {audit_state()}")

    # Phase 0: Mevcut PW tamamlanmasını bekle (log dosyasında "=== ÖZET" görünmesi)
    log("\n=== PHASE 0: Önceki PW (_pw_log.txt) tamamlanmasını bekle ===")
    pw_log = os.path.join(config.PROJECT_DIR, "_pw_log.txt")
    wait_for_log_marker(pw_log, "=== ÖZET (Playwright Deep-Scan)", "phase0", max_min=180)
    # ek 30s güvenlik bekleme (Excel save flush)
    time.sleep(30)

    # 2 iterasyon: audit → cleanup → search
    for iteration in range(1, 3):
        log(f"\n=== ITERASYON {iteration}/2 ===")

        # Adım 1: Audit yeni eklenen görseller
        # gemini_classify, cache'i kullanır — sadece cache'te olmayan dosyaları sınıflandırır
        # Drive folder'da tüm dosyaları list eder
        log(f"\n--- iter{iteration}.1 AUDIT yeni görseller ---")
        import importlib, gemini_classify
        importlib.reload(gemini_classify)
        run_step(f"iter{iteration}.audit", gemini_classify.main)

        # Adım 2: Cleanup strict
        log(f"\n--- iter{iteration}.2 CLEANUP strict ---")
        import cleanup_wrong_images
        importlib.reload(cleanup_wrong_images)
        run_step(f"iter{iteration}.cleanup", cleanup_wrong_images.main,
                 dry_run=False, strict=True)

        # Adım 3: Playwright search (yeni boşalanlar için)
        log(f"\n--- iter{iteration}.3 PLAYWRIGHT search ---")
        import gemini_search_playwright
        importlib.reload(gemini_search_playwright)
        run_step(f"iter{iteration}.pw_search", gemini_search_playwright.main)

        total, filled = excel_state()
        log(f"\nIter {iteration} sonu: Excel {filled}/{total} dolu")
        log(f"Iter {iteration} audit: {audit_state()}")

    # Final özet
    log("\n=== FINAL ÖZET ===")
    total, filled = excel_state()
    log(f"Excel: {filled}/{total} dolu ({total-filled} eksik)")
    log(f"Audit: {audit_state()}")

    # Final HTML rapor
    try:
        import review_report
        importlib.reload(review_report)
        out = review_report.generate_report()
        log(f"Rapor: {out}")
    except Exception as e:
        log(f"Rapor hata: {e}")

    log("\n=== PIPELINE BİTTİ ===")


if __name__ == "__main__":
    main()
