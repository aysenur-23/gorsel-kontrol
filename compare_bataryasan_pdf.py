# -*- coding: utf-8 -*-
"""
Bataryasan resmi PDF kataloğu ile Excel/Drive görsellerini karşılaştır.

Adımlar:
1. PDF her sayfayı PNG'ye render et
2. Her PDF görseli (tablo satırının sağ kolonu) bbox ile crop et
3. Excel'de Bataryasan satırlarını yükle, Drive görsellerini indir
4. Variant isim eşleştirmesi ile satırları çiftleştir
5. Her çift için Gemini Vision: "aynı ürün mü?"
6. HTML rapor: pdf_img | excel_img | verdict
"""
import os
import re
import io
import json
import time

from dotenv import load_dotenv
load_dotenv()

import requests
import fitz  # PyMuPDF
from PIL import Image

from google import genai
from google.genai import types

import config
import excel_processor

PDF_PATH = r"C:\Users\aslan\Desktop\depo\voltekno\Bataryasan Enerji Ürün Listesi-2026_Nisan_Bayii.pdf"
OUT_DIR = os.path.join(config.PROJECT_DIR, "_bataryasan_compare")
os.makedirs(OUT_DIR, exist_ok=True)
PDF_IMG_DIR = os.path.join(OUT_DIR, "pdf_imgs")
EXCEL_IMG_DIR = os.path.join(OUT_DIR, "excel_imgs")
os.makedirs(PDF_IMG_DIR, exist_ok=True)
os.makedirs(EXCEL_IMG_DIR, exist_ok=True)
REPORT = os.path.join(OUT_DIR, "report.html")

API_KEY = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
MODEL = "gemini-2.5-flash"


def extract_pdf_products(pdf_path: str) -> list[dict]:
    """PDF'ten ürün satırlarını çıkar.

    PDF yapısı: her sayfada 3-4 ürün satırı. Sol kolonda metin (marka, model,
    ebat, ağırlık, fiyatlar), sağ kolonda 1 görsel. Sayfa yüksekliğine göre
    bbox tahmin: row_height = page_h / 3 (page 1) veya /4 (diğer sayfalar)

    Kullandığımız bbox: image hücresi sayfanın sağ ~%25'i, her satır eşit yükseklik
    """
    doc = fitz.open(pdf_path)
    products = []
    # PDF metni doc.get_text() ile alıp ürünleri parse et
    raw = ""
    for page in doc:
        raw += page.get_text() + "\n"

    # Variant pattern: "12V 12Ah", "12V 100Ah", "51.2V 100Ah" vb.
    # Her ürün için: voltaj_Ah → row description
    # PDF'te ürün adı blockları: "12V 12Ah\nBataryasan LiFePO4 Akü\n(ABSKutu-30A BMS)" gibi
    # Basit regex ile yakala
    pattern = re.compile(
        r"(\d{1,3}(?:\.\d)?V\s+\d{1,4}Ah)\s+"
        r"Bataryasan\s+LiFePO4\s+(Akü|Batarya\s+Paketi)\s+"
        r"\(([^)]+)\)",
        re.IGNORECASE,
    )

    matches = []
    for m in pattern.finditer(raw):
        voltaj_ah = m.group(1).strip()
        seri = m.group(2).strip()  # "Akü" veya "Batarya Paketi"
        bms_info = m.group(3).strip()  # "ABSKutu-30A BMS", "MetalKasa-100A BMS", "30A BMS"
        # Seri tipini belirle
        if "ABSKutu" in bms_info or "ABS Kutu" in bms_info:
            seri_tip = "ABS Kutu"
        elif "MetalKasa" in bms_info or "Metal Kasa" in bms_info:
            seri_tip = "Metal Kasa"
        else:
            seri_tip = "Batarya Paketi"
        matches.append({
            "variant": voltaj_ah,
            "seri": seri,
            "seri_tip": seri_tip,
            "bms": bms_info,
            "match_start": m.start(),
        })
    print(f"PDF'ten yakalanan ürün satırı: {len(matches)}")

    # Şimdi her sayfa için: kaç ürün var → bbox hesapla
    # Page boyutu
    products = []
    # Hangi ürün hangi sayfada — text'i tekrar parse ile bul
    # Daha basit: sayfa sayfa text çek + her sayfadaki ürünü bul
    prod_idx = 0
    for page_num, page in enumerate(doc):
        page_text = page.get_text()
        page_matches = list(pattern.finditer(page_text))
        if not page_matches:
            continue
        n = len(page_matches)
        page_h = page.rect.height
        page_w = page.rect.width
        # Header yaklaşık 100pt yukarıdan başlar, footer 50pt aşağı
        top_margin = 130 if page_num == 0 else 60
        bottom_margin = 80
        usable_h = page_h - top_margin - bottom_margin
        row_h = usable_h / n
        # Image bbox: sayfanın sağ %25'i (yaklaşık)
        img_x0 = page_w * 0.72
        img_x1 = page_w * 0.98
        for i, mm in enumerate(page_matches):
            y0 = top_margin + i * row_h + 5
            y1 = top_margin + (i + 1) * row_h - 5
            # Yüksek çözünürlük render
            zoom = 2.5
            mat = fitz.Matrix(zoom, zoom)
            clip = fitz.Rect(img_x0, y0, img_x1, y1)
            pix = page.get_pixmap(matrix=mat, clip=clip)
            voltaj_ah = mm.group(1).strip()
            bms_info = mm.group(3).strip()
            # Normalize newline + space, lowercase
            bms_norm = re.sub(r"\s+", "", bms_info).lower()
            seri_grup = mm.group(2).strip().lower()
            if "abskutu" in bms_norm:
                seri_tip = "ABS Kutu"
            elif "metalkasa" in bms_norm:
                seri_tip = "Metal Kasa"
            elif "batarya" in seri_grup.replace("\n", "") or "paketi" in bms_norm:
                seri_tip = "Batarya Paketi"
            else:
                seri_tip = "Batarya Paketi"

            safe_name = re.sub(r"\W+", "_",
                f"page{page_num+1}_{voltaj_ah}_{seri_tip}").strip("_")
            out_path = os.path.join(PDF_IMG_DIR, f"{safe_name}.png")
            pix.save(out_path)
            products.append({
                "variant": voltaj_ah,
                "seri_tip": seri_tip,
                "bms": bms_info,
                "page": page_num + 1,
                "pdf_img": out_path,
            })
            prod_idx += 1
    doc.close()
    print(f"PDF görselleri çıkarıldı: {len(products)} -> {PDF_IMG_DIR}")
    return products


def fetch_drive_image(file_id: str, dest: str) -> bool:
    if os.path.exists(dest) and os.path.getsize(dest) > 1000:
        return True
    url = f"https://drive.google.com/thumbnail?id={file_id}&sz=w800"
    try:
        r = requests.get(url, timeout=15, allow_redirects=True,
                         headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code == 200 and len(r.content) > 1000:
            with open(dest, "wb") as f: f.write(r.content)
            return True
    except Exception as e:
        print(f"  drive fetch fail {file_id}: {e}")
    return False


def get_drive_id(url: str) -> str | None:
    m = re.search(r"[?&]id=([A-Za-z0-9_-]{20,})", url)
    if m: return m.group(1)
    m = re.search(r"/file/d/([A-Za-z0-9_-]{20,})", url)
    if m: return m.group(1)
    return None


def variant_key(voltaj_ah: str, seri_tip: str) -> str:
    """'12V 12Ah' + 'ABS Kutu' → '12v_12ah_abs_kutu'"""
    v = re.sub(r"\s+", "", voltaj_ah.lower())
    s = re.sub(r"\W+", "_", seri_tip.lower())
    return f"{v}__{s}"


def excel_variant_key(row: dict) -> str | None:
    """Excel row'undan key üret. variant_deger1: '12V 12Ah LiFePO4 Akü (ABS Kutu 30A BMS)'"""
    var = row.get("variant_deger1", "")
    m_v = re.search(r"(\d{1,3}(?:\.\d)?V\s+\d{1,4}Ah)", var)
    if not m_v: return None
    voltaj_ah = m_v.group(1)
    if "abs" in var.lower() or "abs kutu" in var.lower():
        seri_tip = "ABS Kutu"
    elif "metal" in var.lower():
        seri_tip = "Metal Kasa"
    elif "batarya paketi" in var.lower() or "batarya pak" in var.lower():
        seri_tip = "Batarya Paketi"
    else:
        seri_tip = "?"
    return variant_key(voltaj_ah, seri_tip)


def gemini_compare(client, pdf_img_path: str, excel_img_path: str, variant: str, seri: str) -> dict:
    """İki görseli Vision'a sor: aynı ürün mü?"""
    prompt = f"""İki ürün görselini karşılaştır.

Görsel 1: Resmi Bataryasan kataloğundan ({variant} - {seri} serisi)
Görsel 2: E-ticaret sitemizden bu ürünün şu anki görseli

Soru: Bu iki görsel aynı modeli/varyantı gösteriyor mu?

JSON döndür:
{{
  "same_product": true/false,
  "confidence": "high|medium|low",
  "reasoning": "1-2 cümle Türkçe açıklama (renk, etiket, varyant farkı)"
}}"""
    try:
        with open(pdf_img_path, "rb") as f: pdf_bytes = f.read()
        with open(excel_img_path, "rb") as f: ex_bytes = f.read()
        # MIME tip
        ex_mime = "image/jpeg"
        if ex_bytes[:4] == b"\x89PNG": ex_mime = "image/png"
        elif ex_bytes[:4] == b"RIFF": ex_mime = "image/webp"

        resp = client.models.generate_content(
            model=MODEL,
            contents=[
                types.Part.from_bytes(data=pdf_bytes, mime_type="image/png"),
                types.Part.from_bytes(data=ex_bytes, mime_type=ex_mime),
                prompt,
            ],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
                thinking_config=types.ThinkingConfig(thinking_budget=0),
            ),
        )
        return json.loads(resp.text)
    except Exception as e:
        return {"error": str(e)[:200]}


def main():
    if not API_KEY:
        print("HATA: GEMINI_API_KEY yok"); return
    client = genai.Client(api_key=API_KEY)

    # 1. PDF parse + image extract
    pdf_products = extract_pdf_products(PDF_PATH)
    pdf_map = {variant_key(p["variant"], p["seri_tip"]): p for p in pdf_products}
    print(f"PDF key'leri: {list(pdf_map.keys())}")

    # 2. Excel Bataryasan satırları
    groups = excel_processor.load_product_groups()
    bata_rows = []
    for gid, rows in groups.items():
        for r in rows:
            if r.get("marka") == "Bataryasan":
                bata_rows.append(r)
    print(f"Excel'de Bataryasan: {len(bata_rows)} satır")

    # 3. Her Excel satırını PDF ile eşle + Drive'dan görsel indir + karşılaştır
    results = []
    for r in bata_rows:
        ek = excel_variant_key(r)
        pdf_entry = pdf_map.get(ek) if ek else None
        url = r.get("resim_url", "").strip()
        # İlk URL'i al
        first_url = url.split(";")[0].strip() if url else ""
        fid = get_drive_id(first_url) if first_url else None

        excel_img_path = None
        if fid:
            excel_img_path = os.path.join(EXCEL_IMG_DIR, f"row{r['row_index']}_{fid[:20]}.jpg")
            ok = fetch_drive_image(fid, excel_img_path)
            if not ok: excel_img_path = None

        item = {
            "row_index": r["row_index"],
            "isim": r["isim"],
            "variant": r.get("variant_deger1", ""),
            "excel_key": ek,
            "pdf_entry": pdf_entry,
            "drive_id": fid,
            "drive_url": first_url,
            "excel_img": excel_img_path,
            "verdict": None,
        }

        if pdf_entry and excel_img_path:
            print(f"\nrow {r['row_index']} ({r.get('variant_deger1','')[:50]})")
            print(f"  PDF: {pdf_entry['pdf_img']}")
            print(f"  Excel: {excel_img_path}")
            v = gemini_compare(client, pdf_entry["pdf_img"], excel_img_path,
                               pdf_entry["variant"], pdf_entry["seri_tip"])
            item["verdict"] = v
            print(f"  → same={v.get('same_product')} conf={v.get('confidence')} | {v.get('reasoning','')[:80]}")
            time.sleep(0.5)

        results.append(item)

    # 4. HTML rapor
    html = ['<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8"><title>Bataryasan PDF vs Excel</title>',
            '<style>',
            'body { font-family: system-ui, sans-serif; background:#15171a; color:#e6e6e6; padding: 20px; }',
            'table { border-collapse: collapse; width: 100%; }',
            'td, th { padding: 12px; border-bottom: 1px solid #2a2f37; vertical-align: top; }',
            'th { background: #1f2229; }',
            'img { max-width: 200px; max-height: 200px; background:white; border-radius:6px; }',
            'tr.match td { background: #1e3a24; }',
            'tr.mismatch td { background: #3a1e1e; }',
            '.variant { font-family: monospace; color:#8eb8ff; }',
            '.reason { font-size: 12px; color: #cde; max-width: 300px; }',
            '</style></head><body>',
            '<h1>Bataryasan: PDF Katalog vs Sitedeki Görsel</h1>',
            f'<p>Toplam {len(results)} satır karşılaştırıldı.</p>',
            '<table><tr><th>Row</th><th>Variant</th><th>PDF Görseli</th><th>Excel Görseli</th><th>Vision Verdict</th><th>Reasoning</th></tr>']

    match_count = mismatch_count = nodata_count = 0
    for it in results:
        v = it.get("verdict") or {}
        same = v.get("same_product")
        cls = ""
        if same is True: cls = "match"; match_count += 1
        elif same is False: cls = "mismatch"; mismatch_count += 1
        else: nodata_count += 1

        pdf_img_html = ""
        if it.get("pdf_entry"):
            p = it["pdf_entry"]
            pdf_rel = os.path.relpath(p["pdf_img"], OUT_DIR).replace("\\", "/")
            pdf_img_html = f'<img src="{pdf_rel}"><br><small>{p["variant"]} {p["seri_tip"]}</small>'
        else:
            pdf_img_html = "<em>PDF'te yok</em>"

        ex_img_html = ""
        if it.get("excel_img"):
            ex_rel = os.path.relpath(it["excel_img"], OUT_DIR).replace("\\", "/")
            ex_img_html = f'<img src="{ex_rel}">'
        else:
            ex_img_html = "<em>(Excel'de görsel yok)</em>"

        verdict_html = ""
        if same is True:
            verdict_html = f'<span style="color:#8eff9b">✓ AYNI</span> ({v.get("confidence","?")})'
        elif same is False:
            verdict_html = f'<span style="color:#ff8e8e">✗ FARKLI</span> ({v.get("confidence","?")})'
        else:
            verdict_html = '<span style="color:#888">—</span>'

        html.append(f'<tr class="{cls}">')
        html.append(f'<td>{it["row_index"]}</td>')
        html.append(f'<td><span class="variant">{it["variant"][:50]}</span></td>')
        html.append(f'<td>{pdf_img_html}</td>')
        html.append(f'<td>{ex_img_html}</td>')
        html.append(f'<td>{verdict_html}</td>')
        html.append(f'<td class="reason">{v.get("reasoning","")[:200]}</td>')
        html.append('</tr>')

    html.append('</table>')
    html.append(f'<h2>Özet</h2><ul>')
    html.append(f'<li>✓ Aynı ürün: {match_count}</li>')
    html.append(f'<li>✗ Farklı ürün: {mismatch_count}</li>')
    html.append(f'<li>— Karşılaştırılamadı: {nodata_count}</li>')
    html.append('</ul></body></html>')

    with open(REPORT, "w", encoding="utf-8") as f:
        f.write("\n".join(html))
    print(f"\n=== ÖZET ===")
    print(f"  ✓ Aynı: {match_count}")
    print(f"  ✗ Farklı: {mismatch_count}")
    print(f"  — Karşılaştırılamadı: {nodata_count}")
    print(f"  Rapor: {REPORT}")


if __name__ == "__main__":
    main()
