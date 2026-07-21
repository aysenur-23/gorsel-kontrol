# -*- coding: utf-8 -*-
"""
Gemini Vision ile görsel sınıflandırma.

Her Drive görseli için sor:
  - Bu Excel'deki ürün ile uyumlu mu?
  - Yoksa LOGO / SPEC_SHEET / ALAKASIZ / BENZER_MODEL mi?

Çıktı: gemini_audit.json
   {
     "file_id": {
       "name": ..., "ürün_adı": ...,
       "classification": "PRODUCT" | "LOGO" | "SPEC_SHEET" | "ALAKASIZ" | "BENZER_MODEL",
       "confidence": "high" | "medium" | "low",
       "reasoning": "..."
     }
   }

Free tier: 15 RPM, 1500 req/gün (Gemini Flash 2.5).
"""
import io
import os
import json
import time

from googleapiclient.http import MediaIoBaseDownload
from google import genai
from google.genai import types

import config
import excel_processor
import drive_manager

OUT = os.path.join(config.PROJECT_DIR, "gemini_audit.json")
CACHE_DIR = os.path.join(config.PROJECT_DIR, "_audit_cache")
MODEL = "gemini-2.5-flash"
RATE_LIMIT_SEC = 0.4  # Tier 1: 1000 RPM, 150 RPM güvenli bant

API_KEY = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")


def _build_excel_lookup() -> dict[str, dict]:
    """Drive file_id → Excel grup + variant + açıklama bilgisi."""
    groups = excel_processor.load_product_groups()
    by_drive_url = {}
    for gid, rows in groups.items():
        for r in rows:
            url = r.get("resim_url", "")
            if not url: continue
            import re
            for u in url.split(";"):
                m = re.search(r"id=([a-zA-Z0-9_-]{20,})", u)
                if m:
                    by_drive_url[m.group(1)] = {
                        "grup_id": gid,
                        "marka": r["marka"],
                        "isim": r["isim"],
                        "variant_tip1": r.get("variant_tip1", ""),
                        "variant_deger1": r.get("variant_deger1", ""),
                        "variant_tip2": r.get("variant_tip2", ""),
                        "variant_deger2": r.get("variant_deger2", ""),
                        "aciklama": r.get("aciklama", ""),
                        "kategori": r.get("kategori", ""),
                        "row_index": r["row_index"],
                    }
    return by_drive_url


def _download_cached(svc, fid: str, name: str) -> bytes | None:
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
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return data
    except Exception as e:
        return None


CLASSIFY_PROMPT = """Sen bir e-ticaret ürün doğrulayıcısısın. Voltekno katalogundaki ürün \
için seçilen görseli ÜRÜN ADI + AÇIKLAMA + VARYANT bilgileriyle çapraz doğrula.

ÇÇEKLEME BİLGİLERİ (Excel'den):
- Marka: {marka}
- Ürün adı: {isim}
- Kategori: {kategori}
- Varyant: {vtip1}: {vdeger1} {vtip2}: {vdeger2}
- Açıklama (varsa): {aciklama}

GÖREVİN:
1. **Görsel analizi**: Görselde gerçekte ne gözüküyor? (marka/model/kategori/dış özellikler)
2. **Ad eşleşmesi**: Görsel Excel ürün adı ile aynı ürün mü?
3. **Varyant tutarlılığı**: Excel'deki varyant (V, Ah, kW, soket tipi, renk vb.) görselde görünüyor mu?
4. **Açıklama tutarlılığı**: Açıklamada bahsedilen özellikler (renk, soket, kapasite, vb.) görselde var mı?
5. **Marka/model bilgi kontrolü**: Bu marka + model bilgilerine göre görsel makul mu? \
(Genel bilgilerinle: TommaTech panel, Bataryasan akü, HIMS şarj cihazı vb. nasıl görünmeli?)

JSON döndür:
{{
  "image_subject": "Görseldeki ürünün NET tanımı (marka/model/kategori)",
  "name_match": "high|medium|low|none",
  "variant_consistency": "matches|partial|mismatch|cannot_verify",
  "description_consistency": "consistent|partial|inconsistent|no_description",
  "brand_model_recognition": "specific_match|generic_match|wrong_model|generic_only|unknown",
  "issues": ["Sorun 1", "Sorun 2"],
  "overall_verdict": "CORRECT|PARTIAL|MISMATCH|WRONG_PRODUCT|LOGO|SPEC_SHEET|ALAKASIZ",
  "confidence": "high|medium|low",
  "recommendation": "keep|replace|verify_manually",
  "reasoning": "1-2 cümlede neden bu verdict (Türkçe)"
}}

NOTLAR:
- Ürün adı çok jenerik ise (ör. "Bataryasan LiFePO4 Akü Abs Kutu BMS"), \
varyant değerlerine (12V 100Ah) bak.
- Ürün adı ile sayfa adı tam aynı olmak zorunda değil, ama AYNI ÜRÜN olmalı.
- Görsel logo/spec sheet/banner/ikon ise overall_verdict=LOGO/SPEC_SHEET/ALAKASIZ.
- Aynı serinin farklı modeli ise overall_verdict=PARTIAL (görsel doğru kategori ama yanlış kapasite).
"""


def classify(client, image_bytes: bytes, info: dict) -> dict:
    """Gemini'ye gönder, kapsamlı doğrulama JSON'u al."""
    aciklama = (info.get("aciklama") or "").strip()[:600] or "(yok)"
    prompt = CLASSIFY_PROMPT.format(
        marka=info.get("marka", "?"),
        isim=info.get("isim", "?")[:120],
        kategori=info.get("kategori", "?")[:80],
        vtip1=info.get("variant_tip1", ""),
        vdeger1=info.get("variant_deger1", "?")[:80],
        vtip2=info.get("variant_tip2", ""),
        vdeger2=info.get("variant_deger2", "")[:60],
        aciklama=aciklama,
    )
    # mime type tahmin
    mime = "image/jpeg"
    if image_bytes[:4] == b"\x89PNG": mime = "image/png"
    elif image_bytes[:4] == b"RIFF": mime = "image/webp"

    try:
        resp = client.models.generate_content(
            model=MODEL,
            contents=[
                types.Part.from_bytes(data=image_bytes, mime_type=mime),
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
        print("HATA: GEMINI_API_KEY veya GOOGLE_API_KEY env var gerek.")
        print("ai.google.dev'den ücretsiz al, .env'e ekle: GEMINI_API_KEY=...")
        return
    client = genai.Client(api_key=API_KEY)
    svc = drive_manager.get_service()
    fid_folder = drive_manager.get_or_create_folder(config.DRIVE_FOLDER_NAME)
    files = svc.files().list(
        q=f"'{fid_folder}' in parents and trashed=false",
        fields="files(id, name, size)", pageSize=300,
    ).execute().get("files", [])
    print(f"Drive: {len(files)} dosya")

    lookup = _build_excel_lookup()
    print(f"Excel mapping: {len(lookup)} URL → satır")

    # Mevcut sonuçları yükle (kaldığı yerden devam)
    cache = {}
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as f:
            cache = json.load(f)
    print(f"Cache: {len(cache)} önceden sınıflandırılmış")

    todo = [f for f in files if f["id"] not in cache]
    print(f"İşlenecek: {len(todo)}")

    for i, f in enumerate(todo, 1):
        fid = f["id"]
        name = f["name"]
        info = lookup.get(fid, {"marka":"?","isim":"?","variant_deger1":"?"})
        print(f"\n[{i}/{len(todo)}] {name[:60]}")
        print(f"  -> Excel: {info.get('marka','?')} | {info.get('isim','?')[:55]}")

        data = _download_cached(svc, fid, name)
        if not data:
            cache[fid] = {"name": name, "error": "download_fail"}
            continue

        result = classify(client, data, info)
        result["name"] = name
        result["marka"] = info.get("marka", "")
        result["isim"] = info.get("isim", "")
        result["variant"] = info.get("variant_deger1", "")
        result["row_index"] = info.get("row_index")
        cache[fid] = result

        verdict = result.get("overall_verdict", result.get("classification", "?"))
        conf = result.get("confidence", "?")
        name_m = result.get("name_match", "?")
        var_m = result.get("variant_consistency", "?")
        desc_m = result.get("description_consistency", "?")
        rec = result.get("recommendation", "?")
        reasoning = (result.get("reasoning") or result.get("error") or "")[:80]
        print(f"  -> {verdict} ({conf})  name={name_m} variant={var_m} desc={desc_m} rec={rec}")
        if reasoning:
            print(f"     | {reasoning}")
        issues = result.get("issues", [])
        if issues:
            for iss in issues[:3]:
                print(f"     ! {iss[:75]}")

        # Atomic write her 5 sonuçta
        if i % 5 == 0 or i == len(todo):
            tmp = OUT + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(cache, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, OUT)

        time.sleep(RATE_LIMIT_SEC)

    # Özet — verdict + recommendation
    by_verdict = {}
    by_rec = {}
    for r in cache.values():
        v = r.get("overall_verdict") or r.get("classification") or "ERROR"
        by_verdict[v] = by_verdict.get(v, 0) + 1
        rec = r.get("recommendation", "?")
        by_rec[rec] = by_rec.get(rec, 0) + 1
    print(f"\n=== ÖZET ({len(cache)} dosya) ===")
    print("Verdict:")
    for c, n in sorted(by_verdict.items(), key=lambda x: -x[1]):
        print(f"  {c}: {n}")
    print("Recommendation:")
    for c, n in sorted(by_rec.items(), key=lambda x: -x[1]):
        print(f"  {c}: {n}")
    print(f"\nÇıktı: {OUT}")


if __name__ == "__main__":
    main()
