# -*- coding: utf-8 -*-
"""
Voltekno İnceleme Arayüzü — sade, kullanıcı dostu tasarım.

Tasarım kuralları:
  - Varsayılan görünüm: sadece görsel + ürün adı + açıklama + eylem paneli
  - Teknik içerik (sorgular, adaylar, spec/model) tek "Detaylar ▾" altında
  - Status: border-left rengi + küçük dot (chip yok, badge yok)
  - Eylem paneli kompakt: input + button + sonuç çizgisi
"""
import os
import re
import json
from html import escape

import config


def _safe(name: str) -> str:
    return re.sub(r'[\\/*?:"<>|]', "_", name)


def _drive_ids_from_url(url: str) -> list[str]:
    if not url:
        return []
    ids: list[str] = []
    for part in url.split(";"):
        part = part.strip()
        if not part:
            continue
        m = re.search(r'[?&]id=([A-Za-z0-9_-]+)', part) or re.search(r'/d/([A-Za-z0-9_-]+)', part)
        if m:
            ids.append(m.group(1))
    return ids


def _drive_thumbnail(file_id: str, size: int = 260) -> str:
    return f"https://drive.google.com/thumbnail?id={file_id}&sz=w{size}"


def _drive_view(file_id: str) -> str:
    return f"https://drive.google.com/uc?id={file_id}"


def _load_review_json(gid: str) -> dict | None:
    p = os.path.join(config.PROJECT_DIR, "review", f"{gid}.json")
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _local_images(gid: str) -> list[str]:
    d = os.path.join(config.IMAGES_DIR, _safe(gid))
    if not os.path.isdir(d):
        return []
    return sorted(
        f for f in os.listdir(d)
        if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
    )


_MISSING_DRIVE_IDS: set[str] | None = None


def _load_missing_drive_ids() -> set[str]:
    global _MISSING_DRIVE_IDS
    if _MISSING_DRIVE_IDS is not None:
        return _MISSING_DRIVE_IDS
    p = os.path.join(config.PROJECT_DIR, "drive_orphans.json")
    if not os.path.exists(p):
        _MISSING_DRIVE_IDS = set()
        return _MISSING_DRIVE_IDS
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        _MISSING_DRIVE_IDS = set(data.get("missing_in_drive", []))
    except Exception:
        _MISSING_DRIVE_IDS = set()
    return _MISSING_DRIVE_IDS


def _reset_caches():
    global _MISSING_DRIVE_IDS
    _MISSING_DRIVE_IDS = None


def _is_accepted(rows: list[dict], local_imgs: list[str]) -> tuple[bool, list[str]]:
    """Returns (accepted, drive_ids)."""
    first = rows[0] if rows else {}
    excel_url = (first.get("resim_url") or "").strip()
    drive_ids = _drive_ids_from_url(excel_url) if "drive.google.com" in excel_url else []
    missing = _load_missing_drive_ids()
    if drive_ids and missing and all(d in missing for d in drive_ids):
        return False, drive_ids
    return (bool(drive_ids) or bool(local_imgs)), drive_ids


CSS = """
* { box-sizing: border-box; }
body { font-family: -apple-system, system-ui, "Segoe UI", sans-serif;
       background: #14161a; color: #e8e8e8; margin: 0; font-size: 14px;
       line-height: 1.5; }
a { color: #7aa8e0; text-decoration: none; }
a:hover { text-decoration: underline; }

/* Üst bar */
.bar { position: sticky; top: 0; z-index: 10; background: #1c1f24;
       padding: 16px 28px; border-bottom: 1px solid #2a2f37;
       display: flex; gap: 16px; align-items: center; flex-wrap: wrap;
       box-shadow: 0 2px 8px rgba(0,0,0,0.2); }
.bar h1 { margin: 0; font-size: 17px; font-weight: 600; }
.counts { display: flex; gap: 10px; color: #98a2ad; font-size: 13px; }
.counts span { padding: 3px 10px; border-radius: 12px;
               background: #14161a; }
.counts .ok { color: #7ed991; }
.counts .no { color: #ff9b9b; }
.filter-chips { display: flex; gap: 6px; }
.chip { padding: 5px 12px; border-radius: 16px; cursor: pointer;
        background: #14161a; color: #98a2ad; font-size: 12px;
        user-select: none; transition: all 0.15s; border: 1px solid #2a2f37; }
.chip:hover { background: #1c1f24; color: #e8e8e8; }
.chip.active { background: #2a3140; color: #7aa8e0;
               border-color: #7aa8e0; }
.search-box { flex: 1; max-width: 320px; margin-left: auto; }
.search-box input { width: 100%; background: #14161a; color: #e8e8e8;
                    border: 1px solid #2a2f37; padding: 8px 14px;
                    border-radius: 6px; font-size: 13px; }
.search-box input:focus { outline: none; border-color: #7aa8e0; }
.brand-sel { background: #14161a; color: #e8e8e8; border: 1px solid #2a2f37;
             padding: 8px 12px; border-radius: 6px; font-size: 13px; }

.container { padding: 24px 28px; max-width: 1200px; margin: 0 auto; }

/* Ürün kartı — sade */
.product {
  background: #1c1f24; border-radius: 10px;
  padding: 18px 22px; margin-bottom: 14px;
  border-left: 3px solid #3a4048;
  transition: border-color 0.15s;
}
.product.accepted { border-left-color: #4caf50; }
.product.rejected { border-left-color: #ff6b6b; }

.head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
        margin-bottom: 8px; }
.dot { width: 8px; height: 8px; border-radius: 50%;
       background: #4a5260; flex-shrink: 0; }
.accepted .dot { background: #4caf50; }
.rejected .dot { background: #ff6b6b; }
.gid { color: #7aa8e0; font-size: 12px; font-family: 'Consolas', monospace; }
.brand { color: #ffb88e; font-weight: 600; }
.title-text { color: #e8e8e8; font-weight: 500; }
.vcount { color: #6a727c; font-size: 11px; margin-left: auto; }

/* Görseller */
.images { display: flex; gap: 8px; flex-wrap: wrap; margin: 12px 0; }
.images img { height: 160px; max-width: 220px; object-fit: contain;
              background: white; padding: 4px; border-radius: 6px;
              cursor: zoom-in; transition: transform 0.15s; }
.images img:hover { transform: scale(1.04); z-index: 2; }
.thumb-wrap { position: relative; display: inline-block; }
.thumb-wrap .btn-overlay { position: absolute; top: 6px; right: 6px;
                           display: flex; gap: 4px; opacity: 0;
                           transition: opacity 0.15s; }
.thumb-wrap:hover .btn-overlay { opacity: 1; }
.btn-overlay button {
  background: rgba(0,0,0,0.78); border: none; padding: 5px 8px;
  border-radius: 4px; cursor: pointer; font-size: 13px;
  color: white;
}
.btn-overlay button:hover { background: rgba(40,40,40,0.95); }
.btn-overlay .reject { color: #ff8e8e; }
.btn-overlay .replace { color: #8eeaff; }

.empty {
  padding: 28px 20px; text-align: center; color: #98a2ad;
  background: #14161a; border-radius: 6px; margin: 12px 0;
  font-size: 13px;
}
.empty .helper-links {
  display: flex; gap: 8px; justify-content: center; margin-top: 14px;
  flex-wrap: wrap;
}
.empty .helper-links a, .empty .helper-links button {
  display: inline-flex; align-items: center; gap: 5px;
  padding: 6px 12px; background: #1c1f24; color: #b6bdc7;
  border: 1px solid #2a2f37; border-radius: 5px;
  text-decoration: none; font-size: 12px; cursor: pointer;
  transition: all 0.15s;
}
.empty .helper-links a:hover, .empty .helper-links button:hover {
  background: #2a3140; color: #7aa8e0; border-color: #7aa8e0;
  text-decoration: none;
}

/* Açıklama */
.desc { color: #b6bdc7; font-size: 13px; margin: 10px 0;
        max-height: 60px; overflow: hidden; cursor: pointer;
        position: relative; line-height: 1.55; }
.desc.expanded { max-height: none; }
.desc:not(.expanded)::after {
  content: ''; position: absolute; bottom: 0; left: 0; right: 0;
  height: 24px; background: linear-gradient(transparent, #1c1f24);
}

/* Eylem paneli — kompakt */
.actions {
  display: flex; gap: 6px; align-items: center;
  margin-top: 12px; padding-top: 12px;
  border-top: 1px solid #2a2f37;
}
.actions input {
  flex: 1; background: #14161a; color: #e8e8e8; border: 1px solid #2a2f37;
  padding: 7px 12px; border-radius: 5px; font-size: 12px;
}
.actions input:focus { outline: none; border-color: #4caf50; }
.actions button {
  background: #2a3a2a; color: #7ed991; border: 1px solid #3a5a3a;
  padding: 7px 14px; border-radius: 5px; cursor: pointer;
  font-size: 12px; font-weight: 500;
}
.actions button:hover { background: #3a4a3a; }
.action-result { font-size: 11px; padding: 3px 8px; border-radius: 3px;
                 font-family: 'Consolas', monospace;
                 display: none; }
.action-result.show { display: inline; }
.action-result.ok { color: #7ed991; background: #1e3a24; }
.action-result.err { color: #ff8e8e; background: #3a1e1e; }
.action-result.busy { color: #7aa8e0; background: #2a3140; }

/* URL preview pane */
.preview-pane {
  display: none; margin-top: 10px; padding: 12px;
  background: #14161a; border-radius: 6px;
  text-align: center;
}
.preview-pane.open { display: block; }
.preview-pane img { max-height: 200px; max-width: 100%; border-radius: 5px;
                    background: white; padding: 4px; }
.preview-pane .pv-status { font-size: 11px; color: #98a2ad;
                           margin-top: 6px; font-family: 'Consolas', monospace; }
.preview-pane .pv-status.err { color: #ff8e8e; }
.preview-pane .pv-status.ok { color: #7ed991; }
.btn-preview {
  background: #1c1f24 !important; color: #98a2ad !important;
  border: 1px solid #2a2f37 !important;
}
.btn-preview:hover { color: #7aa8e0 !important; }

/* Steps panel */
.steps {
  display: none; margin-top: 10px; padding: 10px 14px;
  background: #14161a; border-radius: 6px;
  font-family: 'Consolas', monospace; font-size: 11px;
}
.steps.open { display: block; }
.step { padding: 2px 0; color: #98a2ad; }
.step.pending { color: #7aa8e0; }
.step.done { color: #7ed991; }
.step.fail { color: #ff8e8e; }

/* Detaylar — collapsed */
details.tech {
  margin-top: 12px; font-size: 12px;
}
details.tech summary {
  cursor: pointer; color: #6a727c; padding: 4px 0;
  user-select: none; outline: none;
}
details.tech summary:hover { color: #98a2ad; }
details.tech[open] summary { color: #98a2ad; margin-bottom: 8px; }
.tech-content {
  padding: 8px 0; color: #98a2ad; font-size: 12px;
}
.tech-content .row { margin: 4px 0; }
.tech-content .label { color: #6a727c; margin-right: 6px; }
.tech-content code { background: #14161a; padding: 1px 5px;
                     border-radius: 3px; color: #b6bdc7;
                     font-family: 'Consolas', monospace; font-size: 11px; }
.cand { background: #14161a; padding: 8px 12px; margin: 4px 0;
        border-radius: 4px; font-size: 11px;
        border-left: 2px solid #3a4048; }
.cand.ok { border-color: #4caf50; }
.cand.no { border-color: #ff6b6b; opacity: 0.75; }
.cand .ctitle { color: #cde; font-weight: 500; margin-bottom: 2px; }
.cand .cmeta { color: #6a727c; font-size: 10px; font-family: 'Consolas', monospace; }

/* Drive linkler — minimal */
.drive-links { font-size: 11px; margin: 8px 0; }
.drive-link { display: flex; align-items: center; gap: 6px;
              padding: 2px 0; }
.drive-link a { flex: 1; font-family: 'Consolas', monospace;
                white-space: nowrap; overflow: hidden;
                text-overflow: ellipsis; }
.drive-link button { background: transparent; color: #6a727c;
                     border: 1px solid #2a2f37; padding: 2px 6px;
                     border-radius: 3px; cursor: pointer; font-size: 11px; }
.drive-link button:hover { color: #7ed991; border-color: #7ed991; }
.drive-link button.copied { color: #7ed991; border-color: #7ed991; }

/* Floating "next missing" button */
.fab-next {
  position: fixed; bottom: 24px; right: 24px; z-index: 50;
  background: #2a3a2a; color: #7ed991;
  border: 1px solid #3a5a3a; border-radius: 30px;
  padding: 10px 18px; cursor: pointer; font-size: 13px; font-weight: 600;
  box-shadow: 0 4px 12px rgba(0,0,0,0.4);
  transition: all 0.15s;
  display: none;
}
.fab-next:hover { background: #3a4a3a; transform: translateY(-2px); }
.fab-next.show { display: block; }
.fab-hint {
  position: fixed; bottom: 24px; left: 24px; z-index: 50;
  background: #1c1f24; color: #6a727c;
  border: 1px solid #2a2f37; border-radius: 4px;
  padding: 6px 12px; font-size: 11px; font-family: 'Consolas', monospace;
}
.fab-hint kbd {
  background: #14161a; color: #b6bdc7; padding: 1px 5px;
  border-radius: 3px; border: 1px solid #2a2f37; font-size: 10px;
}

/* Lightbox */
.lightbox { position: fixed; inset: 0; background: rgba(0,0,0,0.94);
            display: none; align-items: center; justify-content: center;
            z-index: 100; cursor: zoom-out; }
.lightbox.open { display: flex; }
.lightbox img { max-width: 95vw; max-height: 95vh; }

.hidden { display: none !important; }
"""


def _render_product(item: dict, out_path_dir: str) -> str:
    gid = item["gid"]
    first = item["first"]
    rows = item["rows"]
    review = item["review"]
    local_imgs = item["local_imgs"]
    drive_ids = item["drive_ids"]
    accepted = item["accepted"]

    brand = first.get("marka", "")
    isim = first.get("isim", "")
    kategori = first.get("kategori", "")
    aciklama = (first.get("aciklama") or "").strip()

    cls = "accepted" if accepted else "rejected"
    h: list[str] = []
    h.append(
        f'<div class="product {cls}" id="{escape(gid)}" '
        f'data-status="{cls}" '
        f'data-brand="{escape(brand)}" '
        f'data-search="{escape((gid + " " + brand + " " + isim).lower())}">'
    )

    # Header (tek satır)
    h.append('<div class="head">')
    h.append('<span class="dot"></span>')
    h.append(f'<span class="gid">{escape(gid)}</span>')
    h.append(f'<span class="brand">{escape(brand)}</span>')
    h.append(f'<span class="title-text">{escape(isim)}</span>')
    h.append(f'<span class="vcount">{len(rows)} varyant</span>')
    h.append('</div>')

    # Görseller
    if drive_ids:
        h.append('<div class="images">')
        for did in drive_ids:
            tu = _drive_thumbnail(did)
            vu = _drive_view(did)
            h.append(
                f'<div class="thumb-wrap">'
                f'<img src="{escape(tu)}" alt="" onclick="lb(\'{escape(vu)}\')">'
                f'<div class="btn-overlay">'
                f'<button class="replace" title="Değiştir" '
                f'onclick="replaceImg(\'{escape(gid)}\',\'{escape(did)}\')">🔄</button>'
                f'<button class="reject" title="Reddet" '
                f'onclick="rejectImg(\'{escape(gid)}\',\'{escape(did)}\')">🗑</button>'
                f'</div></div>'
            )
        h.append('</div>')
    elif local_imgs:
        h.append('<div class="images">')
        for img in local_imgs:
            rel = os.path.relpath(
                os.path.join(config.IMAGES_DIR, _safe(gid), img),
                out_path_dir,
            ).replace("\\", "/")
            h.append(f'<img src="{rel}" alt="" onclick="lb(this.src)">')
        h.append('</div>')
    elif not accepted:
        # Hiç görsel yok → yardımcı placeholder + arama linkleri
        if review:
            from urllib.parse import quote
            query = quote(f"{brand} {isim}")
            h.append('<div class="empty">')
            h.append('🔍 Kaynaklarda görsel bulunamadı. Yardımcı aramalar:')
            h.append('<div class="helper-links">')
            h.append(
                f'<a href="https://www.google.com/search?tbm=isch&q={query}" target="_blank">'
                f'🔎 Google Görseller</a>'
            )
            h.append(
                f'<a href="https://www.bing.com/images/search?q={query}" target="_blank">'
                f'🔎 Bing Görseller</a>'
            )
            h.append(
                f'<a href="https://www.trendyol.com/sr?q={query}" target="_blank">'
                f'🛒 Trendyol</a>'
            )
            h.append(
                f'<a href="https://www.hepsiburada.com/ara?q={query}" target="_blank">'
                f'🛒 Hepsiburada</a>'
            )
            # Brand site varsa onu da ekle
            brand_site = config.BRAND_SITES.get(brand)
            if brand_site:
                h.append(
                    f'<a href="https://{brand_site}" target="_blank">'
                    f'🏭 {escape(brand_site)}</a>'
                )
            h.append(
                f'<button onclick="copyQuery(\'{escape(brand + " " + isim)}\', this)">'
                f'📋 Sorguyu kopyala</button>'
            )
            h.append('</div>')
            h.append('</div>')
        else:
            h.append('<div class="empty">⏳ Bu grup henüz işlenmemiş.</div>')

    # Açıklama preview (collapsed)
    if aciklama:
        h.append(
            f'<div class="desc" onclick="this.classList.toggle(\'expanded\')">'
            f'{escape(aciklama)}'
            f'</div>'
        )

    # Eylem paneli — her zaman görünür
    h.append('<div class="actions">')
    h.append(
        f'<input type="url" id="add-{escape(gid)}" '
        f'oninput="previewUrl(\'{escape(gid)}\')" '
        f'placeholder="Yeni görsel URL\'si yapıştır...">'
    )
    h.append(f'<button class="btn-preview" id="preview-btn-{escape(gid)}" '
             f'onclick="togglePreview(\'{escape(gid)}\')" style="display:none">'
             f'👁 Önizle</button>')
    h.append(f'<button onclick="addImg(\'{escape(gid)}\')">➕ Ekle</button>')
    h.append(f'<span class="action-result" id="result-{escape(gid)}"></span>')
    h.append('</div>')
    h.append(f'<div class="preview-pane" id="preview-{escape(gid)}"></div>')
    h.append(f'<div class="steps" id="steps-{escape(gid)}"></div>')

    # Detaylar (collapsed, tüm teknik içerik burada)
    if review or drive_ids or kategori:
        h.append('<details class="tech">')
        h.append('<summary>▸ Teknik detay</summary>')
        h.append('<div class="tech-content">')

        if kategori:
            h.append(f'<div class="row"><span class="label">Kategori:</span>{escape(kategori)}</div>')

        if review:
            specs = review.get("specs", [])
            models = review.get("model_codes", [])
            if specs:
                h.append(f'<div class="row"><span class="label">Spec:</span>' +
                         " ".join(f"<code>{escape(s)}</code>" for s in specs) + '</div>')
            if models:
                h.append(f'<div class="row"><span class="label">Model:</span>' +
                         " ".join(f"<code>{escape(m)}</code>" for m in models) + '</div>')

            accepted_url = review.get("accepted")
            source = review.get("accepted_source")
            source_label = {
                "teknovasyon": "Teknovasyon",
                "elektromarketim": "Elektromarketim",
                "brand_site": "Üretici sitesi",
                "bing": "Bing",
            }.get(source, source or "")
            if accepted_url and accepted_url != "Önceden indirilmiş":
                h.append(
                    f'<div class="row"><span class="label">Kaynak:</span>'
                    f'{escape(source_label)} → '
                    f'<a href="{escape(accepted_url)}" target="_blank">{escape(accepted_url[:80])}</a>'
                    f'</div>'
                )

            # Drive linkleri
            if drive_ids:
                h.append('<div class="drive-links">')
                for did in drive_ids:
                    vu = _drive_view(did)
                    h.append(
                        f'<div class="drive-link">'
                        f'<a href="{escape(vu)}" target="_blank">{escape(vu)}</a>'
                        f'<button onclick="cp(this,\'{escape(vu)}\')">📋</button>'
                        f'</div>'
                    )
                h.append('</div>')

            # Adaylar
            cands = review.get("candidates_visited", [])
            if cands:
                h.append(f'<details><summary style="margin-top:10px;cursor:pointer;color:#6a727c">'
                         f'▸ Aday değerlendirmeleri ({len(cands)})</summary>')
                for c in cands:
                    ccls = "ok" if c.get("accepted") else "no"
                    h.append(f'<div class="cand {ccls}">')
                    h.append(f'<div class="ctitle">{escape(c.get("page_title", "")[:100])}</div>')
                    h.append(
                        f'<div class="cmeta">'
                        f'final={c.get("final_score", 0)} | '
                        f'başlık={c.get("vscore", 0)} | '
                        f'spec={c.get("spec_matches", 0)} | '
                        f'model={c.get("model_match", 0)}'
                        f'</div>'
                    )
                    if c.get("reason"):
                        h.append(f'<div style="color:#ffb88e;margin-top:2px">{escape(c["reason"])}</div>')
                    h.append('</div>')
                h.append('</details>')

        h.append('</div></details>')

    h.append('</div>')  # /.product
    return "".join(h)


def generate_report() -> str:
    _reset_caches()
    out_path = os.path.join(config.PROJECT_DIR, "review", "index.html")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    out_dir = os.path.dirname(out_path)

    import excel_processor
    groups = excel_processor.load_product_groups()

    items: list[dict] = []
    accepted_count = 0
    brand_missing: dict[str, list[int]] = {}  # brand → [missing, total]

    for gid in sorted(groups.keys()):
        rows = groups[gid]
        first = rows[0] if rows else {}
        review = _load_review_json(gid)
        local_imgs = _local_images(gid)
        accepted, drive_ids = _is_accepted(rows, local_imgs)
        if accepted:
            accepted_count += 1
        brand = first.get("marka", "")
        if brand not in brand_missing:
            brand_missing[brand] = [0, 0]
        brand_missing[brand][1] += 1
        if not accepted:
            brand_missing[brand][0] += 1
        items.append({
            "gid": gid, "rows": rows, "first": first,
            "review": review, "local_imgs": local_imgs,
            "drive_ids": drive_ids, "accepted": accepted,
        })

    total = len(items)
    rejected_count = total - accepted_count

    html: list[str] = []
    html.append(f'<!DOCTYPE html><html lang="tr"><head>'
                f'<meta charset="utf-8"><title>Voltekno İnceleme</title>'
                f'<style>{CSS}</style></head><body>')

    # Sticky bar — minimal
    html.append('<div class="bar">')
    html.append('<h1>Voltekno İnceleme</h1>')
    html.append('<div class="counts">')
    html.append(f'<span>Toplam <b>{total}</b></span>')
    html.append(f'<span class="ok">Tamam <b>{accepted_count}</b></span>')
    html.append(f'<span class="no">Eksik <b>{rejected_count}</b></span>')
    html.append('</div>')
    html.append('<div class="filter-chips">')
    html.append('<span class="chip active" data-filter="all">Tümü</span>')
    html.append('<span class="chip" data-filter="accepted">✓ Tamam</span>')
    html.append('<span class="chip" data-filter="rejected">⚠ Eksik</span>')
    html.append('</div>')
    html.append('<select class="brand-sel"><option value="">Tüm markalar</option>')
    for brand in sorted(brand_missing.keys()):
        if not brand:
            continue
        b_miss, b_total = brand_missing[brand]
        label = f"{brand} ({b_miss}/{b_total} eksik)" if b_miss else f"{brand} ✓"
        html.append(f'<option value="{escape(brand)}">{escape(label)}</option>')
    html.append('</select>')
    html.append('<select class="brand-sel" id="sort-sel">'
                '<option value="gid">Sıra: GID</option>'
                '<option value="missing-first">Sıra: Eksikler önce</option>'
                '<option value="brand">Sıra: Markaya göre</option>'
                '</select>')
    html.append('<div class="search-box"><input id="search" type="search" placeholder="🔍 Ürün, marka veya GID ara..."></div>')
    html.append('</div>')

    html.append('<div class="container">')
    for it in items:
        html.append(_render_product(it, out_dir))
    html.append('</div>')

    html.append("""
<button class="fab-next" id="fab-next" onclick="jumpToNextMissing()">🎯 Sonraki eksik ↓</button>
<div class="fab-hint"><kbd>/</kbd> ara · <kbd>N</kbd> sonraki eksik · <kbd>Esc</kbd> kapat</div>
<div class="lightbox" id="lb" onclick="this.classList.remove('open')"><img id="lbi" src=""></div>
<script>
let activeStatus = 'all', activeBrand = '', searchTerm = '';

// URL state — filter ve scroll position korunur
function saveState() {
  const u = new URL(window.location);
  u.searchParams.set('status', activeStatus);
  if (activeBrand) u.searchParams.set('brand', activeBrand); else u.searchParams.delete('brand');
  if (searchTerm) u.searchParams.set('q', searchTerm); else u.searchParams.delete('q');
  history.replaceState(null, '', u);
}

function restoreState() {
  const u = new URL(window.location);
  activeStatus = u.searchParams.get('status') || 'all';
  activeBrand = u.searchParams.get('brand') || '';
  searchTerm = u.searchParams.get('q') || '';
  // UI elemanlarını senkronize et
  document.querySelectorAll('.chip').forEach(c => {
    c.classList.toggle('active', c.dataset.filter === activeStatus);
  });
  const brandSel = document.querySelector('.brand-sel');
  if (brandSel) brandSel.value = activeBrand;
  const search = document.getElementById('search');
  if (search) search.value = searchTerm;
  applyFilters();
}

// Hash → scroll to group
function restoreScroll() {
  const gid = window.location.hash.replace('#', '');
  if (gid) {
    const el = document.querySelector(`[data-search^="${gid.toLowerCase()}"]`);
    if (el) el.scrollIntoView({behavior: 'smooth', block: 'center'});
  }
}

function lb(src) {
  document.getElementById('lbi').src = src;
  document.getElementById('lb').classList.add('open');
}

function cp(btn, text) {
  navigator.clipboard.writeText(text).then(() => {
    btn.classList.add('copied'); btn.textContent = '✓';
    setTimeout(() => { btn.classList.remove('copied'); btn.textContent = '📋'; }, 1200);
  });
}
function copyQuery(query, btn) {
  navigator.clipboard.writeText(query).then(() => {
    const orig = btn.textContent;
    btn.textContent = '✓ Kopyalandı';
    setTimeout(() => { btn.textContent = orig; }, 1500);
  });
}

// URL preview — input değişince "Önizle" butonu beliriyor
function previewUrl(gid) {
  const input = document.getElementById('add-' + gid);
  const btn = document.getElementById('preview-btn-' + gid);
  const pane = document.getElementById('preview-' + gid);
  if (!btn || !pane) return;
  const url = (input.value || '').trim();
  if (url && url.startsWith('http')) {
    btn.style.display = 'inline-block';
  } else {
    btn.style.display = 'none';
    pane.classList.remove('open');
    pane.innerHTML = '';
  }
}

function togglePreview(gid) {
  const input = document.getElementById('add-' + gid);
  const pane = document.getElementById('preview-' + gid);
  if (!pane) return;
  if (pane.classList.contains('open')) {
    pane.classList.remove('open');
    pane.innerHTML = '';
    return;
  }
  const url = (input.value || '').trim();
  if (!url) return;
  pane.innerHTML = `
    <img src="${url}"
         onload="document.getElementById('pv-status-${gid}').className='pv-status ok'; document.getElementById('pv-status-${gid}').textContent='✓ Görsel yüklenebilir';"
         onerror="this.style.display='none'; document.getElementById('pv-status-${gid}').className='pv-status err'; document.getElementById('pv-status-${gid}').textContent='✗ Görsel yüklenemedi — URL\\'yi kontrol et';">
    <div class="pv-status" id="pv-status-${gid}">⏳ Önizleme yükleniyor...</div>
  `;
  pane.classList.add('open');
}

function applyFilters() {
  document.querySelectorAll('.product').forEach(el => {
    const ms = activeStatus === 'all' || el.dataset.status === activeStatus;
    const mb = !activeBrand || el.dataset.brand === activeBrand;
    const mq = !searchTerm || el.dataset.search.includes(searchTerm);
    el.classList.toggle('hidden', !(ms && mb && mq));
  });
}

document.querySelectorAll('.chip').forEach(c => {
  c.addEventListener('click', () => {
    activeStatus = c.dataset.filter;
    document.querySelectorAll('.chip').forEach(o => o.classList.remove('active'));
    c.classList.add('active');
    applyFilters();
    saveState();
  });
});

document.getElementById('search').addEventListener('input', e => {
  searchTerm = e.target.value.toLowerCase(); applyFilters(); saveState();
});

document.querySelector('.brand-sel').addEventListener('change', e => {
  activeBrand = e.target.value; applyFilters(); saveState();
});

// Sıralama
document.getElementById('sort-sel').addEventListener('change', e => {
  const mode = e.target.value;
  const container = document.querySelector('.container');
  const cards = Array.from(container.querySelectorAll('.product'));
  cards.sort((a, b) => {
    if (mode === 'missing-first') {
      const am = a.dataset.status === 'rejected' ? 0 : 1;
      const bm = b.dataset.status === 'rejected' ? 0 : 1;
      if (am !== bm) return am - bm;
      return a.dataset.search.localeCompare(b.dataset.search);
    }
    if (mode === 'brand') {
      return a.dataset.brand.localeCompare(b.dataset.brand) ||
             a.dataset.search.localeCompare(b.dataset.search);
    }
    // default: GID (data-search içinde gid var ilk olarak)
    return a.dataset.search.localeCompare(b.dataset.search);
  });
  cards.forEach(c => container.appendChild(c));
});

// ── API ──
async function apiCall(path, body) {
  try {
    const r = await fetch(path, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body || {}),
    });
    return await r.json();
  } catch (e) { return {ok: false, error: e.message}; }
}

function setResult(gid, text, kind) {
  const el = document.getElementById('result-' + gid);
  if (!el) return;
  el.textContent = text;
  el.className = 'action-result show ' + kind;
}

function step(label, info) {
  if (!info) return `<div class="step pending">⏳ ${label}</div>`;
  const cls = info.ok ? 'done' : 'fail';
  const icon = info.ok ? '✓' : '✗';
  return `<div class="step ${cls}">${icon} ${label}: ${(info.msg || '').slice(0, 120)}</div>`;
}

function renderSteps(gid, r, labels) {
  const panel = document.getElementById('steps-' + gid);
  if (!panel) return;
  const s = r.steps || {};
  panel.innerHTML = labels.map(([k, l]) => step(l, s[k])).join('');
  panel.classList.add('open');
}

async function addImg(gid) {
  const input = document.getElementById('add-' + gid);
  const url = (input.value || '').trim();
  if (!url || !url.startsWith('http')) {
    setResult(gid, 'URL http:// veya https:// ile başlamalı', 'err');
    return;
  }
  setResult(gid, '⏳ İşleniyor...', 'busy');
  const panel = document.getElementById('steps-' + gid);
  if (panel) {
    panel.innerHTML = ['Doğrula','İndir','Drive','Excel','Mapping','pHash']
      .map(l => `<div class="step pending">⏳ ${l}</div>`).join('');
    panel.classList.add('open');
  }
  const r = await apiCall(`/api/group/${gid}/add`, {url});
  renderSteps(gid, r, [
    ['validate','Doğrula'],['download','İndir'],['drive','Drive'],
    ['excel','Excel'],['meta','Mapping'],['phash','pHash']
  ]);
  if (r.ok) {
    setResult(gid, '✓ Eklendi', 'ok');
    input.value = '';
    window.location.hash = gid;  // reload sonrası bu gruba scroll
    setTimeout(() => location.reload(), 2500);
  } else {
    setResult(gid, '✗ ' + (r.error || 'hata'), 'err');
  }
}

async function rejectImg(gid, driveId) {
  if (!confirm(`Bu görseli reddet?\\nDrive'dan ve Excel'den çıkarılacak.`)) return;
  setResult(gid, '⏳ Reddediliyor...', 'busy');
  const panel = document.getElementById('steps-' + gid);
  if (panel) {
    panel.innerHTML = ['Doğrula','Drive trash','Excel','Local']
      .map(l => `<div class="step pending">⏳ ${l}</div>`).join('');
    panel.classList.add('open');
  }
  const r = await apiCall(`/api/group/${gid}/reject`, {drive_id: driveId});
  renderSteps(gid, r, [['validate','Doğrula'],['drive','Drive trash'],['excel','Excel'],['local','Local']]);
  if (r.ok) {
    setResult(gid, '✓ Reddedildi', 'ok');
    window.location.hash = gid;
    setTimeout(() => location.reload(), 2000);
  } else {
    setResult(gid, '✗ ' + (r.error || ''), 'err');
  }
}

async function replaceImg(gid, oldDriveId) {
  const newUrl = prompt(`Yeni görsel URL'si:`, '');
  if (!newUrl) return;
  if (!newUrl.startsWith('http')) { setResult(gid, 'Geçersiz URL', 'err'); return; }
  setResult(gid, '⏳ Değiştiriliyor...', 'busy');
  const r = await apiCall(`/api/group/${gid}/replace`, {old_drive_id: oldDriveId, new_url: newUrl});
  if (r.ok) {
    setResult(gid, '✓ Değiştirildi', 'ok');
    window.location.hash = gid;
    setTimeout(() => location.reload(), 2000);
  } else {
    setResult(gid, '✗ ' + (r.error || ''), 'err');
  }
}

// Sayfa yüklenince state'i geri yükle, ardından scroll
window.addEventListener('DOMContentLoaded', () => {
  restoreState();
  setTimeout(restoreScroll, 100);  // resimler yüklenmeden scroll
});

// "Sonraki eksik" — viewport'tan sonra ilk rejected karta scroll
function jumpToNextMissing() {
  const cards = Array.from(document.querySelectorAll('.product.rejected:not(.hidden)'));
  if (!cards.length) return;
  const scrollY = window.scrollY + 100;
  const next = cards.find(c => c.offsetTop > scrollY) || cards[0];
  next.scrollIntoView({behavior: 'smooth', block: 'start'});
}

// FAB göster/gizle — sayfa kaydırılınca beliriyor
window.addEventListener('scroll', () => {
  const fab = document.getElementById('fab-next');
  if (!fab) return;
  fab.classList.toggle('show', window.scrollY > 300);
});

// Klavye kısayolları: "/" arama, "N" sonraki eksik, "Esc" kapat
document.addEventListener('keydown', e => {
  if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA') {
    if (e.key === 'Escape') e.target.blur();
    return;
  }
  if (e.key === '/') {
    e.preventDefault();
    document.getElementById('search').focus();
  } else if (e.key === 'n' || e.key === 'N') {
    e.preventDefault();
    jumpToNextMissing();
  } else if (e.key === 'Escape') {
    const lb = document.getElementById('lb');
    if (lb.classList.contains('open')) lb.classList.remove('open');
  }
});
</script></body></html>
""")

    with open(out_path, "w", encoding="utf-8") as f:
        f.write("".join(html))

    print(f"İnceleme raporu: {out_path}")
    print(f"Toplam: {total} | Tamam: {accepted_count} | Eksik: {rejected_count}")
    return out_path


if __name__ == "__main__":
    generate_report()
