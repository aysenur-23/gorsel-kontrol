# -*- coding: utf-8 -*-
"""
TommaTech — Per-variant matcher (cw-enerji.com).

Excel'deki her TommaTech varyantı için cw-enerji'nin tüm TommaTech ürün
havuzundan (321 ürün, 8 kategori) deterministic eşleşme bulur.

Bataryasan matcher'dan farkı:
  - cw-enerji og:image vermiyor; Playwright + id-match ile img alınır
  - 321 ürün, çoklu seri (TopCon, Trio Hybrid, Easy Life, Dark Series, ...)
  - Match: series + closest wattage/power (Excel varyant fields'tan parse)

Run:
    python tommatech_match.py            # dry-run, eşleşme tablosu
    python tommatech_match.py --apply    # img çek + Drive + Excel
"""
import re
import os
import argparse
import requests
from urllib.parse import urlparse
from collections import defaultdict

import config
import excel_processor
import image_finder
import drive_manager
from openpyxl import load_workbook

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36"

CW_BASE = "https://cw-enerji.com"
CW_CATEGORIES = [
    "/tr/urunler/gunes-paneli",
    "/tr/urunler/inverter",
    "/tr/urunler/enerji-depolama-sistemleri",
    "/tr/urunler/sarj-kontrol-cihazi",
    "/tr/urunler/solar-paket",
    "/tr/urunler/solar-ekipmanlar",
    "/tr/urunler/isi-pompasi",
    "/tr/urunler/elektrikli-arac-sarj-istasyonlari",
]

# Series anahtar kelimeleri — Excel ↔ slug eşleştirme tag'leri.
# Bir Excel varyantı ve site slug'ı aynı tag'i içeriyorsa muhtemelen
# aynı seriden ürünlerdir. wattage/power tie-breaker yapar.
SERIES_TAGS = [
    # (excel_keywords, slug_keywords, kind, kind_tolerance, min_unit, max_unit)
    # Her seri için UNIQUE kind — farklı panel serileri birbirine match olmasın.
    # min_unit/max_unit: bu serinin cw-enerji'de sahip olduğu wattage/power range
    # (None=sınır yok). Bu range dışındaki Excel varyantlar otomatik atlanır.
    # slug_keywords boş → cw-enerji'de bu seri YOK, match=None.
    ({"topcon"},                {"topcon"},                "panel_topcon",     0.05, 420, 900),
    ({"dark", "series"},        {"dark-series"},           "panel_dark",       0.05, 110, 900),
    ({"flexible"},              {"flexibleesnek"},         "panel_flexible",   0.05, 110, 250),
    ({"katlanabilir"},          {"katlanabilir"},          "panel_katlanabilir", 0.10, 25, 150),
    ({"easy", "life"},          {"easy-life"},             "easy_life",        0.10, 15, 150),
    ({"trio", "hybrid"},        {"trio-hybrid"},           "hybrid_inverter",  0.15, 6, 50),
    ({"mikro", "inverter"},     {"mikro-inverter"},        "micro_inverter",   0.10, 100, 1000),
    ({"sulama", "pompa"},       {"sulama"},                "pump",             0.15, 2, 700),
    ({"isi", "pompasi"},        {"isi-pompasi"},           "heat_pump",        0.15, 5, 30),
    ({"batarya", "sarj"},       {"batarya-sarj"},          "charger",          0.35, 10, 300),
    ({"prox", "mppt"},          {"prox"},                  "smart_inverter",   0.15, 2, 8),
    ({"moduler"},               {"moduler"},               "battery_module",   0.10, 100, 300),
    ({"paralel", "box"},        {"batarya-paralel"},       "battery_accessory", 0.20, 1, 10),
    # Cw-enerji'de bulunmayan seriler — Excel'de tanı, MISSING olarak işaretle
    ({"trio", "plus"},          set(),                     "MISSING_trio_plus_k",   None, None, None),
    ({"trio", "inova"},         set(),                     "MISSING_trio_inova",    None, None, None),
    ({"trio", "castor"},        set(),                     "MISSING_trio_castor",   None, None, None),
    ({"trio", "zen"},           set(),                     "MISSING_trio_zen",      None, None, None),
    ({"mrn1"},                  set(),                     "MISSING_lfp_mrn1",      None, None, None),
    ({"mrn3"},                  set(),                     "MISSING_lfp_mrn3",      None, None, None),
    ({"mobil", "guc"},          set(),                     "MISSING_mobil_guc",     None, None, None),
    ({"lityum", "power", "cable"}, set(),                  "MISSING_lityum_cable",  None, None, None),
    # EVI Excel'de var ama cw-enerji'de "Titan/R32 Power/Aquavera" isimlerinde
    # — aynı işlevsellik (inverter ısı pompası). heat_pump tag'i ile eşleştir.
    # ({"evi"}, ...) artık MISSING değil; isi+pompasi tag'i zaten heat_pump döner.
    ({"spi", "tt"},             set(),                     "MISSING_spi_tt",        None, None, None),
    ({"36tn10"},                set(),                     "MISSING_36tn10_small",  None, None, None),
]


def _norm(s: str) -> str:
    # Turkish "İ".lower() → "i̇" (i + combining dot). Manuel düzelt.
    s = s.replace("İ", "i").replace("I", "i")
    s = s.lower()
    s = s.replace("ı","i").replace("ö","o").replace("ü","u")
    s = s.replace("ş","s").replace("ç","c").replace("ğ","g")
    return s


def _kws(text: str) -> set:
    return set(re.findall(r"[a-z0-9]+", _norm(text)))


def _parse_excel_variant(deger1: str) -> dict:
    """Parse 'Model: 450Wp 16BB TOPcon Güneş Paneli' → {wp, series_tags, ...}"""
    low = _norm(deger1)
    out = {"raw": deger1, "norm": low, "kws": _kws(deger1)}
    # wattage Wp
    m = re.search(r'(\d+(?:[.,]\d+)?)\s*wp\b', low)
    if m: out["wp"] = float(m.group(1).replace(",", "."))
    # power kW (Excel — birim açık)
    m = re.search(r'(\d+(?:[.,]\d+)?)\s*kw\b', low)
    if m: out["kw"] = float(m.group(1).replace(",", "."))
    # Heat pump Excel naming: "ISI POMPASI-R290-TRIFAZE-14.8" → 14.8 kW
    if "kw" not in out and ("isi" in low and "pompasi" in low):
        m = re.search(r'-(\d+(?:[.,]\d+)?)\s*$', low)
        if m: out["kw"] = float(m.group(1).replace(",", "."))
    # voltage V
    m = re.search(r'(\d+(?:[.,]\d+)?)\s*v\b', low)
    if m: out["v"] = float(m.group(1).replace(",", "."))
    # capacity Ah / Wh
    m = re.search(r'(\d+(?:[.,]\d+)?)\s*ah\b', low)
    if m: out["ah"] = float(m.group(1).replace(",", "."))
    m = re.search(r'(\d+(?:[.,]\d+)?)\s*wh\b', low)
    if m: out["wh"] = float(m.group(1).replace(",", "."))
    # current A (charger)
    m = re.search(r'(\d+(?:[.,]\d+)?)\s*a\b(?!h)', low)
    if m: out["a"] = float(m.group(1).replace(",", "."))
    # series tag detection — Excel keywords tüm eşleşmeli
    tags = []
    for excel_kws, _slug_kws, kind, _tol, _mn, _mx in SERIES_TAGS:
        if all(k in low for k in excel_kws):
            tags.append(kind)
    out["series"] = tags
    return out


def _parse_slug(url: str) -> dict:
    """Parse cw-enerji ürün URL → {wp, slug, kws, ...}"""
    slug = url.rstrip("/").split("/")[-1].replace(".html", "")
    low = slug.lower()
    out = {"url": url, "slug": slug, "norm": low, "kws": _kws(slug)}
    m = re.search(r'(\d+(?:[.,]\d+)?)wp', low)
    if m: out["wp"] = float(m.group(1).replace(",", "."))
    # Slug kW parsing:
    #   "-22-kw-..."  (tireli, sulama) → tam değer (22 kW)
    #   "22kw-..."    (tiresiz, ısı pompası) → 3 digit ise /10 (182kw = 18.2 kW)
    m = re.search(r'-(\d+(?:[.,]\d+)?)-kw', low)
    if m:
        out["kw"] = float(m.group(1).replace(",", "."))
    else:
        m = re.search(r'(\d+(?:[.,]\d+)?)kw', low)
        if m:
            v = float(m.group(1).replace(",", "."))
            # 3+ digit ve nokta yok ise decimal normalize
            if v >= 100 and "." not in m.group(1):
                v = v / 10.0
            out["kw"] = v
    # voltage: vdc/vac değil sadece v (DC/AC pump voltage'ı battery V ile karıştırma)
    m = re.search(r'(\d+(?:[.,]\d+)?)v(?![ad]c)', low)
    if m:
        v = float(m.group(1).replace(",", "."))
        # Cw-enerji slug'larında "25.6V" → "256v" (noktasız). 3+ digit ise /10.
        if v >= 100 and v not in (110, 120, 220, 240, 380):
            v = v / 10.0
        out["v"] = v
    m = re.search(r'(\d+(?:[.,]\d+)?)ah', low)
    if m: out["ah"] = float(m.group(1).replace(",", "."))
    m = re.search(r'(\d+(?:[.,]\d+)?)wh', low)
    if m: out["wh"] = float(m.group(1).replace(",", "."))
    m = re.search(r'-(\d+)a-?(?!h)', low)
    if m: out["a"] = float(m.group(1))
    # url id (cw-enerji: ...-2054.html)
    m = re.search(r'-(\d+)$', slug.replace(".html", ""))
    if m: out["url_id"] = m.group(1)
    # series tag detection — slug keywords herhangi biri yeter
    tags = []
    for _ek, slug_kws, kind, _tol, _mn, _mx in SERIES_TAGS:
        if not slug_kws:
            continue  # MISSING_* tag'leri cw-enerji'de yok, skip
        if any(k in low for k in slug_kws):
            tags.append(kind)
    out["series"] = tags
    return out


def fetch_cw_tommatech() -> list[dict]:
    """8 kategoriden tüm TommaTech ürün URL'lerini çıkar + parse et."""
    seen = set()
    out = []
    for cat in CW_CATEGORIES:
        url = CW_BASE + cat
        r = requests.get(url, headers={"User-Agent": UA, "Accept-Language": "tr-TR"},
                         timeout=20, allow_redirects=True)
        urls = re.findall(r'href="(https://cw-enerji\.com/tr/urun/tommatech-[^"]+)"', r.text)
        for u in urls:
            if u in seen: continue
            seen.add(u)
            out.append(_parse_slug(u))
    return out


def _series_meta(kind: str) -> tuple[float | None, float | None, float | None]:
    """kind → (tolerance, min_unit, max_unit). None varsa bilinmiyor."""
    for _ek, _sk, k, tol, mn, mx in SERIES_TAGS:
        if k == kind:
            return tol, mn, mx
    return None, None, None


def _tolerance_for(series_tags: list[str]) -> float | None:
    """Series'in en sıkı tolerance'ını döndür. MISSING tag varsa None."""
    tol = None
    for s in series_tags:
        if s.startswith("MISSING_"):
            return None
        t, _, _ = _series_meta(s)
        if t is not None:
            tol = t if tol is None else min(tol, t)
    return tol if tol is not None else 0.20


def _ev_in_range(ev: dict, series_tags: list[str]) -> bool:
    """Excel varyantının numeric değeri cw-enerji'nin sahip olduğu range içinde mi?"""
    val = ev.get("wp") or ev.get("kw") or ev.get("wh")
    if val is None:
        return True  # numeric yok, range check yapma
    for s in series_tags:
        if s.startswith("MISSING_"):
            return False
        _, mn, mx = _series_meta(s)
        if mn is not None and val < mn:
            return False
        if mx is not None and val > mx:
            return False
    return True


def match_variant(ev: dict, products: list[dict]) -> dict | None:
    """Series exact + numeric tolerance match. None = atla."""
    if not ev.get("series"):
        return None  # Excel'de seri ipucu yok
    tol = _tolerance_for(ev["series"])
    if tol is None:
        return None  # MISSING — cw-enerji'de seri yok, atla
    if not _ev_in_range(ev, ev["series"]):
        return None  # numeric değer cw-enerji range dışı, atla
    cands = [p for p in products if any(s in p.get("series", []) for s in ev["series"])]
    if not cands:
        return None
    def _dist(p):
        d, n = 0.0, 0
        for key in ("wp", "kw", "v", "ah", "wh", "a"):
            if key in ev and key in p:
                d += abs(ev[key] - p[key]) / max(ev[key], 1)
                n += 1
        # numeric match yoksa "n/a" döner, tek aday durumunda accept (battery_accessory gibi)
        return ("na", 0) if n == 0 else ("ok", d / n)
    scored = sorted(cands, key=lambda p: _dist(p)[1])
    best = scored[0]
    kind_d, d = _dist(best)
    if kind_d == "na":
        # numeric tag yok — tek aday varsa kabul, çoklu aday varsa belirsiz → atla
        if len(cands) == 1:
            best["_dist"] = "na-only-one"
            return best
        return None
    if d > tol:
        return None  # tolerance aşıldı
    best["_dist"] = round(d, 3)
    return best


def fetch_product_image_pw(url: str) -> str | None:
    """Playwright + id-match → ana ürün img URL'i (cw-enerji)."""
    from brand_site_scraper import get_brand_img_hints, get_brand_id_patterns
    hints, excludes = get_brand_img_hints("cw-enerji.com")
    id_pats = get_brand_id_patterns("cw-enerji.com")
    try:
        title, body, imgs = image_finder._playwright_product_page(
            url, img_path_hints=hints, img_exclude_hints=excludes
        )
    except Exception as e:
        print(f"  [pw fail] {e}")
        return None
    # id-match filter (cw-enerji specific)
    if id_pats and imgs:
        url_pat, img_pat = id_pats
        m = re.search(url_pat, url)
        if m:
            pid = m.group(1)
            filtered = [u for u in imgs if (mi := re.search(img_pat, u)) and mi.group(1) == pid]
            if filtered:
                imgs = filtered
    return imgs[0] if imgs else None


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--apply", action="store_true")
    args = p.parse_args()

    print("cw-enerji TommaTech ürün havuzu çekiliyor...")
    products = fetch_cw_tommatech()
    print(f"  {len(products)} ürün, series dağılımı:")
    from collections import Counter
    series_dist = Counter()
    for p in products:
        for s in p.get("series", []) or ["?"]:
            series_dist[s] += 1
    for k, v in series_dist.most_common():
        print(f"    {k}: {v}")
    print()

    groups = excel_processor.load_product_groups()
    tomma_gids = [g for g in groups if groups[g] and groups[g][0].get("marka") == "TommaTech"]
    print(f"=== EŞLEŞTİRME (Excel {sum(len(groups[g]) for g in tomma_gids)} varyant, {len(tomma_gids)} grup) ===\n")

    rows_to_update: list[tuple[int, str, str]] = []
    matched_n = 0
    by_grp_stats = []
    missing_series: dict[str, list] = {}  # series_kind → [(gid, row_idx, deger1)]
    for gid in tomma_gids:
        rows = groups[gid]
        ok = 0
        details = []
        for r in rows:
            deger1 = r.get("variant_deger1", "")
            ev = _parse_excel_variant(deger1)
            match = match_variant(ev, products)
            if match:
                ok += 1
                rows_to_update.append((r["row_index"], match["slug"], match["url"]))
                details.append(("OK", deger1[:50], match["slug"][:55], match.get("_dist", "?")))
            else:
                miss_kind = "no_series"
                if ev.get("series"):
                    miss_kinds = [s for s in ev["series"] if s.startswith("MISSING_")]
                    if miss_kinds:
                        miss_kind = miss_kinds[0]
                    elif not _ev_in_range(ev, ev["series"]):
                        miss_kind = "out_of_range"
                    else:
                        miss_kind = "tolerance_exceeded"
                missing_series.setdefault(miss_kind, []).append((gid, r["row_index"], deger1))
                details.append(("--", deger1[:50], f"SKIP ({miss_kind})", ""))
        by_grp_stats.append((gid, rows[0]["isim"][:45], ok, len(rows), details))
        matched_n += ok

    total = sum(len(groups[g]) for g in tomma_gids)
    print(f"GENEL: {matched_n}/{total} varyant eşleşti ({100*matched_n//total}%)\n")

    for gid, name, ok, n, details in by_grp_stats:
        marker = "OK" if ok == n else ("--" if ok == 0 else "PART")
        print(f"[{marker}] {gid} ({ok}/{n}) - {name}")
        for status, ex, sl, dist in details:
            d = f" d={dist}" if dist != "" else ""
            print(f"  {status} {ex}{d}")
            print(f"        => {sl}")
        print()

    print("\n=== ATLANAN (cw-enerji'de YOK / tolerance dışı) ===")
    for kind, items in sorted(missing_series.items(), key=lambda x: -len(x[1])):
        print(f"\n[{kind}] {len(items)} varyant:")
        for gid, row, dg in items:
            print(f"  {gid} row={row}  {dg[:60]}")

    if not args.apply:
        print("[dry-run] --apply ile gerçekten uygula")
        return

    # APPLY: Playwright + id-match ile her satır için img al + upload
    print("\n=== APPLY ===")
    wb = load_workbook(config.EXCEL_PATH)
    ws = wb.active
    save_dir = os.path.join(config.IMAGES_DIR, "tommatech_variants")
    os.makedirs(save_dir, exist_ok=True)
    applied = 0

    for row_idx, slug, url in rows_to_update:
        print(f"\nrow={row_idx} slug={slug}")
        img_url = fetch_product_image_pw(url)
        if not img_url:
            print(f"  [skip] img bulunamadı")
            continue
        ext = os.path.splitext(urlparse(img_url).path)[1] or ".jpg"
        local = os.path.join(save_dir, f"{slug}{ext}")
        if not image_finder._download(img_url, local):
            print(f"  [skip] download fail")
            continue
        print(f"  indi: {os.path.getsize(local)} bayt")
        link = drive_manager.upload_image(local, f"tommatech_{slug}{ext}")
        print(f"  drive: {link}")
        ws.cell(row=row_idx, column=config.COL_RESIM_URL).value = link
        applied += 1

    tmp = config.EXCEL_PATH + ".tmp"
    wb.save(tmp); wb.close()
    os.replace(tmp, config.EXCEL_PATH)
    print(f"\nExcel güncellendi: {applied}/{len(rows_to_update)} satır")


if __name__ == "__main__":
    main()
