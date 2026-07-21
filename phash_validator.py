# -*- coding: utf-8 -*-
"""
Perceptual-hash validator — compares pipeline-downloaded product images against
manually curated `_audit/` references to detect wrong matches.

How it works:
  1. Indexes all _audit/{brand}_{slug}.{ext} files into {brand: [(name, phash)]}
  2. For each downloaded_images/{group_id}/ image, finds closest audit ref
     of SAME brand by Hamming distance (smaller = more similar)
  3. Two signals:
       - "duplicate": one audit ref is closest match for >=2 different groups
                      at low distance → all those groups likely matched the
                      same source image (false-positive risk)
       - "no_match": closest distance > NOMATCH_THRESHOLD → no audit ref close
                     enough to validate
  4. Writes phash_report.json + appends warnings to review/*.json

Run:
    python phash_validator.py            # full scan + report
    python phash_validator.py --group GRP-AUTO-0017
"""

import os
import sys
import json
import argparse
import warnings

warnings.filterwarnings("ignore")

# Force UTF-8 stdout/stderr so output works on Windows CP1254 consoles.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from PIL import Image
import imagehash

import config


AUDIT_DIR = os.path.join(config.PROJECT_DIR, "_audit")
VARIANTS_PARENT = os.path.join(config.PROJECT_DIR, "downloaded_images")
REPORT_PATH = os.path.join(config.PROJECT_DIR, "phash_report.json")

# Distance thresholds (perceptual hash with hash_size=16 → max 256 bits diff)
DUPLICATE_THRESHOLD = 10   # very similar — same image
SIMILAR_THRESHOLD   = 18   # close — same product likely
NOMATCH_THRESHOLD   = 35   # far — no good audit ref


def _phash(path: str) -> imagehash.ImageHash | None:
    try:
        with Image.open(path) as img:
            img = img.convert("RGB")
            return imagehash.phash(img, hash_size=16)
    except Exception as e:
        print(f"  [phash err] {os.path.basename(path)}: {str(e)[:60]}")
        return None


def _brand_from_audit_filename(fname: str) -> str:
    """Filename pattern: '{brand}_{slug}.{ext}' → returns brand lowercase."""
    base = os.path.splitext(fname)[0]
    return base.split("_", 1)[0].lower() if "_" in base else ""


def _walk_collect(root_dir: str, source_label: str, index: dict):
    """Walk a directory, push image entries into index by brand."""
    if not os.path.isdir(root_dir):
        return
    for root, _dirs, files in os.walk(root_dir):
        folder = os.path.basename(root).lower()
        # Only walk {brand}_variants/ subfolders for downloaded_images (skip GRP-*)
        if root_dir == VARIANTS_PARENT and root != root_dir and not folder.endswith("_variants"):
            continue
        folder_brand = folder.removesuffix("_variants") if folder.endswith("_variants") else ""

        for f in sorted(files):
            if not f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                continue
            path = os.path.join(root, f)
            brand = folder_brand or _brand_from_audit_filename(f)
            if not brand:
                continue
            h = _phash(path)
            if h is None:
                continue
            rel = os.path.relpath(path, config.PROJECT_DIR).replace("\\", "/")
            index.setdefault(brand, []).append({
                "name": rel, "hash": h, "path": path, "source": source_label,
            })


def build_audit_index() -> dict:
    """
    Build a unified reference index from two sources:
      1. _audit/                  — manually curated ground truth
      2. downloaded_images/{brand}_variants/  — manufacturer catalog scrape

    Brand resolution:
      - Folder ending '_variants' → brand = folder prefix
      - Filename starting '{brand}_' → that brand
      - Else skip

    Returns {brand_lower: [{name, hash, path, source}, ...]}.
    """
    index: dict = {}
    _walk_collect(AUDIT_DIR, "audit", index)
    _walk_collect(VARIANTS_PARENT, "variants", index)
    return index


def validate_group(group_id: str, brand: str, audit_index: dict) -> dict:
    """Per-image audit comparison for one group's downloaded images."""
    img_dir = os.path.join(config.IMAGES_DIR, group_id)
    if not os.path.isdir(img_dir):
        return {"group_id": group_id, "checked": False, "reason": "klasör yok"}

    refs = audit_index.get(brand.lower(), [])
    if not refs:
        return {
            "group_id": group_id, "brand": brand,
            "checked": False, "reason": f"_audit/'de {brand} referansı yok",
        }

    results = []
    for img_file in sorted(os.listdir(img_dir)):
        if not img_file.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            continue
        path = os.path.join(img_dir, img_file)
        h = _phash(path)
        if h is None:
            continue
        ranked = sorted(refs, key=lambda r: h - r["hash"])
        closest = ranked[0]
        distance = int(h - closest["hash"])
        verdict = (
            "duplicate" if distance <= DUPLICATE_THRESHOLD else
            "similar"   if distance <= SIMILAR_THRESHOLD else
            "weak"      if distance <= NOMATCH_THRESHOLD else
            "no_match"
        )
        results.append({
            "image": img_file,
            "closest_audit": closest["name"],
            "distance": distance,
            "verdict": verdict,
        })
    return {
        "group_id": group_id, "brand": brand,
        "checked": True, "results": results,
    }


def detect_cross_group_duplicates(report: dict, threshold: int = DUPLICATE_THRESHOLD) -> dict:
    """
    Find audit refs that are 'closest' for images in >=2 different groups
    at low distance. These groups likely all matched the same source image
    (false-positive risk).
    """
    audit_to_groups: dict = {}
    for gid, r in report.items():
        if not r.get("checked"):
            continue
        for img in r.get("results", []):
            if img["distance"] <= threshold:
                audit_to_groups.setdefault(img["closest_audit"], []).append({
                    "group_id": gid,
                    "image": img["image"],
                    "distance": img["distance"],
                })
    return {a: gs for a, gs in audit_to_groups.items() if len(gs) > 1}


def append_warnings_to_review(report: dict, duplicates: dict):
    """Inject phash warnings into review/{group_id}.json for HTML report."""
    review_dir = os.path.join(config.PROJECT_DIR, "review")
    if not os.path.isdir(review_dir):
        return
    dup_groups: set = set()
    for groups in duplicates.values():
        for g in groups:
            dup_groups.add(g["group_id"])

    for gid, r in report.items():
        rev_path = os.path.join(review_dir, f"{gid}.json")
        if not os.path.exists(rev_path):
            continue
        try:
            with open(rev_path, encoding="utf-8") as f:
                rev = json.load(f)
        except Exception:
            continue
        rev["phash"] = {
            "checked": r.get("checked"),
            "results": r.get("results", []),
            "duplicate_of_other_group": gid in dup_groups,
        }
        tmp = rev_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rev, f, ensure_ascii=False, indent=2)
        os.replace(tmp, rev_path)


def run(target_group: str | None = None):
    import excel_processor

    print(f">>> _audit/ referansları indeksleniyor ({AUDIT_DIR})...")
    audit_index = build_audit_index()
    total_refs = sum(len(v) for v in audit_index.values())
    print(f"    {total_refs} referans / {len(audit_index)} marka")
    for brand, refs in sorted(audit_index.items()):
        print(f"      - {brand}: {len(refs)} adet")

    if not audit_index:
        print("Audit referansı yok, çıkılıyor")
        return

    print(f"\n>>> Excel grupları yükleniyor...")
    groups = excel_processor.load_product_groups()

    target_gids = [target_group] if target_group else sorted(groups.keys())
    print(f"    {len(target_gids)} grup taranacak")

    report = {}
    n_checked = 0
    n_unchecked = 0
    for gid in target_gids:
        if gid not in groups:
            continue
        brand = groups[gid][0].get("marka", "")
        r = validate_group(gid, brand, audit_index)
        report[gid] = r
        if r.get("checked"):
            n_checked += 1
        else:
            n_unchecked += 1

    print(f"\n>>> Tarandı: {n_checked} kontrol edildi, {n_unchecked} atlandı")

    # Verdict istatistikleri
    verdict_counts = {"duplicate": 0, "similar": 0, "weak": 0, "no_match": 0}
    for r in report.values():
        for img in r.get("results", []):
            verdict_counts[img["verdict"]] = verdict_counts.get(img["verdict"], 0) + 1
    print(f"    Verdict: {verdict_counts}")

    # Cross-group duplicate detection
    duplicates = detect_cross_group_duplicates(report)
    if duplicates:
        print(f"\n⚠ Yinelenen eşleşmeler ({len(duplicates)} audit ref ≥2 grupta):")
        for audit, groups_list in sorted(duplicates.items(), key=lambda x: -len(x[1])):
            print(f"  {audit}")
            for g in sorted(groups_list, key=lambda x: x["distance"]):
                print(f"        → {g['group_id']} / {g['image']} (distance={g['distance']})")
    else:
        print("\n✓ Yinelenen eşleşme yok")

    # Write report
    out = {
        "audit_refs_total": total_refs,
        "groups_checked": n_checked,
        "verdict_counts": verdict_counts,
        "cross_group_duplicates": duplicates,
        "per_group": report,
    }
    tmp = REPORT_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2, default=str)
    os.replace(tmp, REPORT_PATH)
    print(f"\nRapor: {REPORT_PATH}")

    # Inject warnings into review/*.json so HTML report picks them up
    append_warnings_to_review(report, duplicates)
    print(f"review/*.json'lara phash uyarıları eklendi")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="pHash validator")
    parser.add_argument("--group", help="Tek grup ID (örn. GRP-AUTO-0017)")
    args = parser.parse_args()
    run(target_group=args.group)
