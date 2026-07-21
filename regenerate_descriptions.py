# -*- coding: utf-8 -*-
"""
Excel açıklamalarını her satır için varyant-spesifik olarak yeniden üret.

Gemini 2.5 Flash kullanır. Marka + isim + variant + kategori + mevcut açıklama
girdi olarak verilir; çıktı 200-400 kelime özgün Türkçe SEO uyumlu açıklama.

Cache: descriptions_cache.json (row_index -> {desc, ts}) — kaldığı yerden devam.
"""
import os
import re
import time
import json
import sys

from dotenv import load_dotenv
load_dotenv()

from google import genai
from google.genai import types
from openpyxl import load_workbook

import config
import excel_processor

OUT = os.path.join(config.PROJECT_DIR, "descriptions_cache.json")
MODEL = "gemini-2.5-flash"
RATE_LIMIT_SEC = 0.5
API_KEY = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
COL_ACIKLAMA = config.COL_ACIKLAMA


SYSTEM_PROMPT = """Sen bir e-ticaret ürün açıklaması yazarısın. Voltekno (solar
enerji + elektrikli araç şarj) kataloğu için her ürün varyantı için özgün,
varyant-spesifik, SEO uyumlu Türkçe açıklama üretiyorsun.

KURALLAR:
1. Her açıklama 180-320 kelime arası olsun
2. Varyant bilgisini (voltaj, akım, kapasite, kW, ölçü, soket tipi vb.)
   açıklamanın içine doğal şekilde entegre et — generic kalmasın
3. İlk paragraf: ürünün ne işe yaradığı (varyantın spesifik kullanım alanları)
4. İkinci paragraf: teknik özellikler (varyant detayları + genel marka avantajları)
5. Üçüncü paragraf: kullanım alanları + güvenlik/sertifikalar (biliniyorsa)
6. Madde işareti kullanma, akıcı paragraflar
7. Aşırı abartı/satış pitch'i yok ("en iyi", "muhteşem" gibi)
8. SEO için marka + model + varyant değerleri açıklamada en az 1-2 kez geçsin
9. Excel'deki mevcut açıklama generic ise onu referans alarak özelleştir

ÇIKTI: SADECE açıklama metnini ver, başka başlık/meta yok."""


PROMPT_TEMPLATE = """Yaz: bu ürün varyantı için 200-300 kelimelik özgün Türkçe açıklama.

ÜRÜN BİLGİLERİ:
- Marka: {marka}
- Ürün adı: {isim}
- Kategori: {kategori}
- Varyant 1 ({vtip1}): {vdeger1}
- Varyant 2 ({vtip2}): {vdeger2}

MEVCUT GENERIC AÇIKLAMA (referans, üzerinde varyantı özelleştir):
{eski_aciklama}

Bu varyantın spesifik özelliklerini (V, Ah, kW, soket tipi, ölçü vb.)
açıklamanın içinde doğal akıcı şekilde belirt. Generic kelimelerden kaçın."""


def _load_cache():
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as f:
            return json.load(f)
    return {}


def _save_cache(c):
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(c, f, ensure_ascii=False, indent=2)
    os.replace(tmp, OUT)


def generate_one(client, row: dict) -> str | None:
    prompt = PROMPT_TEMPLATE.format(
        marka=row.get("marka", "?"),
        isim=row.get("isim", "?"),
        kategori=row.get("kategori", "?"),
        vtip1=row.get("variant_tip1", "—") or "—",
        vdeger1=row.get("variant_deger1", "—") or "—",
        vtip2=row.get("variant_tip2", "—") or "—",
        vdeger2=row.get("variant_deger2", "—") or "—",
        eski_aciklama=(row.get("aciklama") or "")[:600] or "(yok)",
    )
    try:
        resp = client.models.generate_content(
            model=MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                temperature=0.6,
                max_output_tokens=900,
                thinking_config=types.ThinkingConfig(thinking_budget=0),
            ),
        )
        text = (resp.text or "").strip()
        return text or None
    except Exception as e:
        print(f"  [gen fail] {str(e)[:120]}")
        return None


def main():
    if not API_KEY:
        print("HATA: GEMINI_API_KEY yok"); return
    client = genai.Client(api_key=API_KEY)

    groups = excel_processor.load_product_groups()
    all_rows = []
    for gid, rows in groups.items():
        for r in rows:
            all_rows.append(r)
    print(f"Toplam satır: {len(all_rows)}")

    cache = _load_cache()
    print(f"Cache: {len(cache)} önceden üretilmiş")

    todo = [r for r in all_rows if str(r["row_index"]) not in cache]
    print(f"İşlenecek: {len(todo)}")

    if not todo:
        print("Yapılacak yok."); return

    # Workbook açık tut, 20 satırda bir kaydet
    wb = load_workbook(config.EXCEL_PATH)
    ws = wb.active
    saved_count = 0

    try:
        for i, row in enumerate(todo, 1):
            ridx = str(row["row_index"])
            print(f"\n[{i}/{len(todo)}] row={ridx} | {row['marka']} | {row['isim'][:55]}")
            print(f"  var: {row.get('variant_deger1','')[:60]}")

            desc = generate_one(client, row)
            if not desc:
                cache[ridx] = {"error": True, "ts": int(time.time())}
                _save_cache(cache)
                time.sleep(RATE_LIMIT_SEC)
                continue
            cache[ridx] = {"desc": desc, "ts": int(time.time())}
            print(f"  ✓ {len(desc)} char | {desc[:90]}…")

            # Excel hücreye yaz (henüz save yok, batched)
            ws.cell(row=row["row_index"], column=COL_ACIKLAMA).value = desc
            saved_count += 1
            _save_cache(cache)

            # Her 20'de Excel atomik save
            if saved_count % 20 == 0:
                tmp = config.EXCEL_PATH + ".tmp"
                wb.save(tmp)
                # Windows file-lock'a karşı retry
                for attempt in range(8):
                    try:
                        if os.path.exists(config.EXCEL_PATH):
                            os.remove(config.EXCEL_PATH)
                        os.rename(tmp, config.EXCEL_PATH)
                        break
                    except PermissionError:
                        time.sleep(0.5 * (2 ** attempt))
                else:
                    print(f"  [save fail @ {i}]")
                print(f"  [Excel save @ {i}, total saved: {saved_count}]")

            time.sleep(RATE_LIMIT_SEC)

        # Final save
        tmp = config.EXCEL_PATH + ".tmp"
        wb.save(tmp); wb.close()
        for attempt in range(8):
            try:
                if os.path.exists(config.EXCEL_PATH):
                    os.remove(config.EXCEL_PATH)
                os.rename(tmp, config.EXCEL_PATH)
                break
            except PermissionError:
                time.sleep(0.5 * (2 ** attempt))

        print(f"\n=== ÖZET ===")
        print(f"İşlenen: {len(todo)}")
        print(f"Yazılan: {saved_count}")
        err = sum(1 for v in cache.values() if v.get("error"))
        print(f"Hata: {err}")
    finally:
        try: wb.close()
        except Exception: pass


if __name__ == "__main__":
    main()
