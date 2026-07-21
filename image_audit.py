# -*- coding: utf-8 -*-
"""
Drive görsel kalite denetimi.

A) pHash dedup     — aynı/çok benzer görselleri yakala (spec sheet / logo şüphesi)
C) Heuristik filtre — aspect ratio + file size + ham metadata

Çıktı: image_audit.json
   {
     "file_id": {
       "name": ...,
       "size": int,
       "width": int, "height": int, "aspect": float,
       "phash": str,
       "flags": ["duplicate_of:XXX", "suspect_logo", "suspect_spec_sheet", ...]
     },
     ...
   }
"""
import io
import os
import json
from collections import defaultdict

from PIL import Image
import imagehash
from googleapiclient.http import MediaIoBaseDownload

import config
import drive_manager

OUT = os.path.join(config.PROJECT_DIR, "image_audit.json")
CACHE_DIR = os.path.join(config.PROJECT_DIR, "_audit_cache")
os.makedirs(CACHE_DIR, exist_ok=True)


def _download(svc, fid: str, name: str) -> bytes | None:
    path = os.path.join(CACHE_DIR, f"{fid}_{name[-40:]}")
    if os.path.exists(path) and os.path.getsize(path) > 0:
        with open(path, "rb") as f:
            return f.read()
    try:
        req = svc.files().get_media(fileId=fid)
        buf = io.BytesIO()
        dl = MediaIoBaseDownload(buf, req)
        done = False
        while not done:
            _, done = dl.next_chunk()
        data = buf.getvalue()
        with open(path, "wb") as f:
            f.write(data)
        return data
    except Exception as e:
        print(f"  [dl fail] {name}: {e}")
        return None


def _analyze_image(data: bytes) -> dict:
    out = {}
    try:
        img = Image.open(io.BytesIO(data))
        w, h = img.size
        out["width"] = w
        out["height"] = h
        out["aspect"] = round(w / max(h, 1), 3)
        out["phash"] = str(imagehash.phash(img, hash_size=12))
        # Suspect flags
        flags = []
        sz = len(data)
        ar = w / max(h, 1)
        # Logo şüphesi: kare ya da çok küçük dosya
        if 0.85 <= ar <= 1.18 and sz < 25000:
            flags.append("suspect_logo")
        # Spec sheet: portrait + büyük dosya (text-heavy A4)
        if (h / max(w, 1)) > 1.25 and sz > 40000:
            flags.append("suspect_spec_sheet")
        # İkon / placeholder
        if sz < 10000:
            flags.append("suspect_icon")
        # Çok yatay (banner)
        if ar > 2.5:
            flags.append("suspect_banner")
        out["flags"] = flags
    except Exception as e:
        out["error"] = str(e)
    return out


def main():
    svc = drive_manager.get_service()
    fid_folder = drive_manager.get_or_create_folder(config.DRIVE_FOLDER_NAME)
    print(f"Drive folder: {fid_folder}")

    files = svc.files().list(
        q=f"'{fid_folder}' in parents and trashed=false",
        fields="files(id, name, size)",
        pageSize=300,
    ).execute().get("files", [])
    print(f"Dosya sayısı: {len(files)}")

    results: dict[str, dict] = {}
    for i, f in enumerate(files, 1):
        fid = f["id"]
        name = f["name"]
        size = int(f.get("size", 0))
        print(f"[{i}/{len(files)}] {name} ({size}B)")
        data = _download(svc, fid, name)
        if not data:
            results[fid] = {"name": name, "size": size, "error": "download_fail"}
            continue
        r = _analyze_image(data)
        r["name"] = name
        r["size"] = size
        results[fid] = r

    # pHash duplicate gruplaması (Hamming dist <= 5 = "benzer")
    print("\nDuplicate analizi...")
    by_hash: dict[str, list[str]] = defaultdict(list)
    for fid, r in results.items():
        if r.get("phash"):
            by_hash[r["phash"]].append(fid)

    dup_groups = {h: fids for h, fids in by_hash.items() if len(fids) > 1}
    print(f"Exact duplicate group: {len(dup_groups)}")
    for h, fids in dup_groups.items():
        if len(fids) >= 2:
            base = fids[0]
            for f in fids[1:]:
                results[f].setdefault("flags", []).append(f"duplicate_of:{results[base]['name']}")

    # Near-duplicate (hamming <= 5)
    all_phash = [(fid, imagehash.hex_to_hash(r["phash"]))
                 for fid, r in results.items() if r.get("phash")]
    near_pairs = []
    for i in range(len(all_phash)):
        for j in range(i + 1, len(all_phash)):
            fid_a, h_a = all_phash[i]
            fid_b, h_b = all_phash[j]
            if str(h_a) == str(h_b):
                continue  # already in exact dup
            d = h_a - h_b
            if d <= 5:
                near_pairs.append((fid_a, fid_b, d))
                results[fid_b].setdefault("flags", []).append(
                    f"near_dup_of:{results[fid_a]['name']} (dist={d})")

    # Özet
    n_logo = sum(1 for r in results.values() if "suspect_logo" in r.get("flags", []))
    n_spec = sum(1 for r in results.values() if "suspect_spec_sheet" in r.get("flags", []))
    n_icon = sum(1 for r in results.values() if "suspect_icon" in r.get("flags", []))
    n_dup = sum(1 for r in results.values() if any("duplicate_of" in f for f in r.get("flags", [])))
    n_near = sum(1 for r in results.values() if any("near_dup_of" in f for f in r.get("flags", [])))
    print(f"\n=== ÖZET ===")
    print(f"  Toplam: {len(files)}")
    print(f"  suspect_logo: {n_logo}")
    print(f"  suspect_spec_sheet: {n_spec}")
    print(f"  suspect_icon: {n_icon}")
    print(f"  exact_duplicate: {n_dup}")
    print(f"  near_duplicate: {n_near}")

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"\nÇıktı: {OUT}")

    # En çok flag'lenen 30
    flagged = [(fid, r) for fid, r in results.items() if r.get("flags")]
    flagged.sort(key=lambda x: -len(x[1].get("flags", [])))
    print("\n=== EN ŞÜPHELI 30 ===")
    for fid, r in flagged[:30]:
        ar = r.get("aspect", "?")
        sz = r.get("size", "?")
        print(f"  {r['name'][:60]:60}  {sz:>8}B  aspect={ar}  flags={r['flags']}")


if __name__ == "__main__":
    main()
