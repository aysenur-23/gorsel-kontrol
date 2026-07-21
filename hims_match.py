# -*- coding: utf-8 -*-
"""
HIMS — Per-variant matcher (Elektromarketim /b/hims).

Excel HIMS varyantları (9 var, 3 grup):
  GRP-0004: Tip 2 Soketli Taşınabilir Araç Şarj Cihazı (3.6/7.4/11/22 kW) → HCTK serisi
  GRP-0005: C2L Adaptör (HIMS-00038, HIMS-532A-00041) → site'de yok
  GRP-0006: 5m Type 2 Kablolu Şarj İstasyonu Kablosu (3.6/7.4/11 kW) → EMEF serisi

Run:
    python hims_match.py            # dry-run
    python hims_match.py --apply    # img çek + Drive + Excel
"""
import re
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


def _norm(s: str) -> str:
    s = s.replace("İ", "i").replace("I", "i").lower()
    s = s.replace("ı","i").replace("ö","o").replace("ü","u")
    s = s.replace("ş","s").replace("ç","c").replace("ğ","g")
    return s


def fetch_hims_products() -> list[dict]:
    """Elektromarketim'in /b/hims sayfasından tüm ürün URL'leri."""
    r = requests.get("https://www.elektromarketim.com/b/hims",
                     headers={"User-Agent": UA, "Accept-Language": "tr-TR"},
                     timeout=15)
    links = re.findall(r'href="(/hims-[^"]+)"', r.text)
    out = []
    seen = set()
    for u in links:
        slug = u.lstrip("/")
        if slug in seen: continue
        seen.add(slug)
        low = _norm(slug)
        # Kategorize
        if "vantilator" in low or "hef-" in low:
            kind = "vantilator"  # alakasız
        elif "hctk" in low:
            kind = "hctk_charger"  # taşınabilir araç şarj cihazı
        elif "emef" in low and "kablo" in low:
            kind = "emef_cable"  # şarj kablosu
        elif "hcc" in low and "kablo" in low:
            kind = "hcc_cable"
        elif "hcts" in low:
            kind = "hcts_charger"  # kilitli soketli
        elif "hcdk" in low:
            kind = "hcdk_smart_station"  # smart şarj istasyonu
        elif "hevc" in low:
            kind = "hevc_wall"  # duvar tipi
        else:
            kind = "other"
        # kW
        m = re.search(r'-(\d+(?:[.,]\d+)?)kw', low) or re.search(r'(\d+(?:[.,]\d+)?)kw', low)
        kw = float(m.group(1).replace(",", ".")) if m else None
        # length (cable için)
        m = re.search(r'-(\d+)m-', low) or re.search(r'-(\d+)m$', low)
        length_m = int(m.group(1)) if m else None
        # color
        color = None
        for c in ("siyah","beyaz","gumus","mavi","yesil","turuncu"):
            if c in low: color = c; break
        out.append({"url": f"https://www.elektromarketim.com/{slug}",
                    "slug": slug, "norm": low, "kind": kind,
                    "kw": kw, "length_m": length_m, "color": color})
    return out


def parse_excel(deger1: str, isim: str) -> dict:
    low = _norm(deger1 + " " + isim)
    out = {"raw": deger1, "norm": low}
    # kW
    m = re.search(r'(\d+(?:[.,]\d+)?)\s*kw', low)
    if m: out["kw"] = float(m.group(1).replace(",", "."))
    # length — sadece "5m" / "5 m" / "5mt" gibi explicit yazımlar
    for n, pat in ((5, r'\b5\s*m[tr]?\b'), (3, r'\b3\s*m[tr]?\b'),
                   (7, r'\b7\s*m[tr]?\b'), (10, r'\b10\s*m[tr]?\b')):
        if re.search(pat, low):
            out["length_m"] = n
            break
    # Kategori (kind beklenen)
    if "adaptor" in low or "c2l" in low or "c2-l" in low:
        out["expected_kind"] = "adapter"  # site'de yok
    elif "kablo" in low and ("5m" in low or "5 m" in low):
        out["expected_kind"] = "emef_cable"
    elif "tasinabilir" in low and ("tip 2" in low or "type 2" in low or "soket" in low):
        out["expected_kind"] = "hctk_charger"
    elif "duvar" in low:
        out["expected_kind"] = "hevc_wall"
    else:
        out["expected_kind"] = "unknown"
    return out


def match_variant(ev: dict, products: list[dict]) -> dict | None:
    if ev.get("expected_kind") == "adapter":
        return None  # site'de C2L adaptör yok
    if ev.get("expected_kind") == "unknown":
        return None
    cands = [p for p in products if p["kind"] == ev["expected_kind"]]
    if not cands: return None
    # kW STRICT — exact tolerance dışı → eşleşme yok (atla)
    if ev.get("kw") is not None:
        cands = [p for p in cands if p.get("kw") is not None
                 and abs(p["kw"] - ev["kw"]) / max(ev["kw"], 1) <= 0.15]
        if not cands: return None
    # Length match (varsa öncelik)
    if ev.get("length_m") is not None:
        len_match = [p for p in cands if p.get("length_m") == ev["length_m"]]
        if len_match:
            cands = len_match
    # En spesifik aday — kısa slug tercih (genel model > varyant)
    cands.sort(key=lambda p: len(p["slug"]))
    return cands[0] if cands else None


def fetch_product_image(url: str) -> str | None:
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=15)
        if r.status_code != 200: return None
        # og:image
        m = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', r.text)
        if m:
            img = m.group(1)
            # Elektromarketim'in protocol-relative
            if img.startswith("//"): img = "https:" + img
            elif img.startswith("/"): img = "https://www.elektromarketim.com" + img
            return img
        # fallback: ccdn img
        m = re.search(r'src="(https://ccdn\.elektromarketim\.com/[^"]+\.(?:jpg|jpeg|png|webp))"', r.text)
        if m: return m.group(1)
    except Exception as e:
        print(f"  [img fail] {e}")
    return None


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--apply", action="store_true")
    args = p.parse_args()

    print("HIMS ürün havuzu çekiliyor...")
    products = fetch_hims_products()
    kind_count = {}
    for p in products:
        kind_count[p["kind"]] = kind_count.get(p["kind"], 0) + 1
    print(f"  {len(products)} HIMS ürünü:")
    for k, c in sorted(kind_count.items(), key=lambda x: -x[1]):
        print(f"    {k}: {c}")
    print()

    groups = excel_processor.load_product_groups()
    hims_gids = [g for g in groups if groups[g] and groups[g][0].get("marka") == "HIMS"]

    rows_to_update = []
    skipped = []
    for gid in hims_gids:
        rows = groups[gid]
        print(f"--- {gid} ({len(rows)} var) — {rows[0]['isim'][:50]}")
        for r in rows:
            deger = r.get("variant_deger1", "")
            ev = parse_excel(deger, rows[0]["isim"])
            m = match_variant(ev, products)
            if m:
                print(f"  OK row={r['row_index']} expected={ev['expected_kind']} kw={ev.get('kw')} len={ev.get('length_m')}")
                print(f"     => {m['slug'][:65]}")
                rows_to_update.append((r["row_index"], m["slug"], m["url"]))
            else:
                print(f"  -- row={r['row_index']} SKIP expected={ev['expected_kind']} kw={ev.get('kw')}")
                skipped.append((gid, r["row_index"], deger, ev.get("expected_kind")))
        print()

    print(f"=== ÖZET: {len(rows_to_update)}/{sum(len(groups[g]) for g in hims_gids)} eşleşti ===")
    if skipped:
        print("\nATLANANLAR:")
        for gid, row, dg, ek in skipped:
            print(f"  {gid} row={row} ({ek}): {dg[:55]}")

    if not args.apply:
        return

    print("\n=== APPLY ===")
    wb = load_workbook(config.EXCEL_PATH); ws = wb.active
    save_dir = os.path.join(config.IMAGES_DIR, "hims_variants")
    os.makedirs(save_dir, exist_ok=True)
    applied = 0
    for row_idx, slug, url in rows_to_update:
        print(f"\nrow={row_idx} slug={slug[:50]}")
        img = fetch_product_image(url)
        if not img:
            print("  [skip] img yok"); continue
        ext = os.path.splitext(urlparse(img).path)[1] or ".jpg"
        local = os.path.join(save_dir, f"{slug}{ext}")
        if not image_finder._download(img, local):
            print("  [skip] download fail"); continue
        print(f"  indi: {os.path.getsize(local)}B")
        link = drive_manager.upload_image(local, f"hims_{slug}{ext}")
        print(f"  drive: {link}")
        ws.cell(row=row_idx, column=config.COL_RESIM_URL).value = link
        applied += 1
    tmp = config.EXCEL_PATH + ".tmp"
    wb.save(tmp); wb.close()
    os.replace(tmp, config.EXCEL_PATH)
    print(f"\nExcel: {applied}/{len(rows_to_update)} satır güncellendi")


if __name__ == "__main__":
    main()
