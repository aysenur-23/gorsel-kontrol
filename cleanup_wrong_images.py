# -*- coding: utf-8 -*-
"""
Gemini Vision'ın MISMATCH/WRONG_PRODUCT verdict verdiği görselleri:
  1. Drive'dan sil
  2. Excel hücresinden ilgili URL'i çıkar (multi-URL hücrelerde tek tek)
  3. Hücre tamamen boşalırsa bir sonraki search run'ında otomatik işlenir

Çıktı: cleanup_log.json (silinen file_id'ler + güncellenen satırlar)
"""
import json
import os
import re
import sys

import config
import drive_manager
import excel_processor
from openpyxl import load_workbook


WRONG_VERDICTS_STANDARD = ("MISMATCH", "WRONG_PRODUCT")
WRONG_VERDICTS_STRICT = ("MISMATCH", "WRONG_PRODUCT", "LOGO", "SPEC_SHEET", "ALAKASIZ")
AUDIT = os.path.join(config.PROJECT_DIR, "gemini_audit.json")
LOG = os.path.join(config.PROJECT_DIR, "cleanup_log.json")
APPROVALS = os.path.join(config.PROJECT_DIR, "approvals.json")


def _load_approved_rows() -> set:
    if not os.path.exists(APPROVALS): return set()
    try:
        with open(APPROVALS, encoding="utf-8") as f:
            return {int(k) for k in json.load(f).keys()}
    except Exception:
        return set()


def main(dry_run: bool = False, strict: bool = False, variant_strict: bool = False):
    with open(AUDIT, encoding="utf-8") as f:
        audit = json.load(f)

    targets = WRONG_VERDICTS_STRICT if strict else WRONG_VERDICTS_STANDARD
    bad = [(fid, r) for fid, r in audit.items()
           if r.get("overall_verdict") in targets]

    # variant_strict modu: PARTIAL ama variant_consistency=mismatch olanları da yanlış say
    if variant_strict:
        for fid, r in audit.items():
            if r.get("overall_verdict") == "PARTIAL" and r.get("variant_consistency") == "mismatch":
                if not any(f == fid for f, _ in bad):
                    bad.append((fid, r))

    mode_parts = ["standart"]
    if strict: mode_parts.append("LOGO+SPEC+ALAKASIZ")
    if variant_strict: mode_parts.append("PARTIAL+variant_mismatch")
    print(f"Bulundu {len(bad)} yanlış görsel — mod: {' + '.join(mode_parts)}")
    print(f"Hedef verdict'ler: {targets}{' + PARTIAL/variant_mismatch' if variant_strict else ''}")

    # row_index'e göre grupla — aynı satırdaki birden fazla yanlışı toplu temizle
    # Onaylanmış satırlara DOKUNMAYIZ (kullanıcı manuel onaylamış)
    approved = _load_approved_rows()
    by_row = {}
    skipped_approved = 0
    for fid, r in bad:
        ri = r.get("row_index")
        if ri is None:
            continue
        if ri in approved:
            skipped_approved += 1
            continue
        by_row.setdefault(ri, []).append((fid, r))
    print(f"Etkilenen satır: {len(by_row)}")
    if skipped_approved:
        print(f"[approvals] {skipped_approved} onaylı görsel atlandı (kullanıcı kontrolü altında)")

    if dry_run:
        print("\n[DRY-RUN] Hiçbir değişiklik yapılmadı.")
        for ri, items in list(by_row.items())[:5]:
            print(f"  row {ri}: {len(items)} silinecek")
            for fid, r in items:
                print(f"    - {r.get('name')} | {r.get('overall_verdict')} | {fid}")
        return

    svc = drive_manager.get_service()
    wb = load_workbook(config.EXCEL_PATH)
    ws = wb.active

    log = {"deleted_drive": [], "drive_fail": [], "excel_cleared": [],
           "excel_kept": [], "no_change": []}

    for ri, items in sorted(by_row.items()):
        fids_to_remove = {fid for fid, _ in items}

        # Excel hücresini oku
        cell = ws.cell(row=ri, column=config.COL_RESIM_URL)
        current = str(cell.value or "").strip()
        if not current:
            print(f"row {ri}: zaten boş, skip")
            log["no_change"].append({"row": ri, "reason": "empty"})
            continue

        urls = [u.strip() for u in current.split(";") if u.strip()]
        kept = []
        removed = []
        for u in urls:
            m = re.search(r"id=([a-zA-Z0-9_-]{20,})", u)
            fid = m.group(1) if m else None
            if fid and fid in fids_to_remove:
                removed.append((u, fid))
            else:
                kept.append(u)

        if not removed:
            print(f"row {ri}: hücrede eşleşen file_id yok, skip")
            log["no_change"].append({"row": ri, "reason": "no_match"})
            continue

        new_value = ";".join(kept) if kept else ""
        cell.value = new_value
        print(f"row {ri}: {len(removed)} URL silindi, kalan: {len(kept)}")
        log["excel_cleared" if not kept else "excel_kept"].append({
            "row": ri, "removed": [r[1] for r in removed], "kept_count": len(kept),
        })

        # Drive'dan dosyaları sil
        for u, fid in removed:
            try:
                svc.files().delete(fileId=fid).execute()
                print(f"  drive deleted: {fid}")
                log["deleted_drive"].append(fid)
            except Exception as e:
                print(f"  drive fail {fid}: {str(e)[:80]}")
                log["drive_fail"].append({"id": fid, "err": str(e)[:200]})

    # Atomic Excel save
    tmp = config.EXCEL_PATH + ".tmp"
    wb.save(tmp); wb.close()
    os.replace(tmp, config.EXCEL_PATH)

    with open(LOG, "w", encoding="utf-8") as f:
        json.dump(log, f, ensure_ascii=False, indent=2)

    print(f"\n=== ÖZET ===")
    print(f"  Drive'dan silinen: {len(log['deleted_drive'])}")
    print(f"  Drive silme hatası: {len(log['drive_fail'])}")
    print(f"  Excel hücre tamamen boşaltıldı: {len(log['excel_cleared'])}")
    print(f"  Excel hücreden kısmi temizleme: {len(log['excel_kept'])}")
    print(f"  Değişmeyen: {len(log['no_change'])}")
    print(f"  Log: {LOG}")
    print(f"  → Sonraki adım: python gemini_search.py")


if __name__ == "__main__":
    dry = "--dry" in sys.argv or "--dry-run" in sys.argv
    strict = "--strict" in sys.argv
    variant_strict = "--variant-strict" in sys.argv
    main(dry_run=dry, strict=strict, variant_strict=variant_strict)
