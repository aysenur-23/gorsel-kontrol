# Voltekno İnceleme Arayüzü — Geliştirme Planı

**Amaç:** Excel ↔ Drive ↔ Local görseller arasındaki **her durumu** tek arayüzde göstermek ve **tutarsızlıkları otomatik tespit edip işaret etmek**. Tamamen sağlıklı, doğrudan, hatasız bağ.

---

## 🔍 Mevcut durum (review/index.html v1)

**Veri kaynağı:** Sadece `review/*.json` (296 dosya)
**Gösterilen:**
- Grup ID, ürün adı, marka
- Spec/model kodları, sorgular
- Yerel görseller (`file:///...downloaded_images/...`)
- Aday URL'leri + skor

**Boşluklar:**
1. ❌ **Drive linki/thumbnail görünmüyor** — Excel'de var, UI'da yok
2. ❌ **Excel state senkron değil** — UI generate edildikten sonra Excel'i değiştirsen UI bilmez
3. ❌ **Görsel olmayan 94 grup gözükmüyor** — review JSON'u olanlar listede, olmayanlar yok
4. ❌ **Tutarsızlık tespiti yok** — "Excel boş ama local img var" gibi durumlar gizli kalıyor
5. ❌ **Eylem alınamaz** — sadece okunabilir, "sil/yeniden işle" butonu yok
6. ❌ **Açıklama gözükmüyor** — Excel'deki ürün açıklaması UI'da görünmez

---

## 🎯 Hedef arayüz (v2)

**Veri kaynağı:** `Excel + Drive + Local + Review JSON + pHash` — hepsi birleştirilmiş

**Her grup için gösterilecek:**
```
┌─────────────────────────────────────────────────────────┐
│ GRP-AUTO-0186 — Victron — VE.DIRECT Schuko (15 varyant) │
│ ┌────────────┐ ┌────────────┐ ┌────────────┐            │
│ │ Local img1 │ │ Local img2 │ │ Local img3 │  (3 imgs)  │
│ └────────────┘ └────────────┘ └────────────┘            │
│ Drive linkleri (kopyalanabilir):                         │
│  • drive.google.com/uc?id=ABC...  [kopyala] [aç]        │
│  • drive.google.com/uc?id=DEF...  [kopyala] [aç]        │
│  • drive.google.com/uc?id=GHI...  [kopyala] [aç]        │
│                                                          │
│ Açıklama (Excel'den, ilk 200 char):                      │
│  "Victron VE.DIRECT Schuko inverter, mobil sistemler..."│
│                                                          │
│ Eşleşme kaynağı: Bing → renovablesdelsur.com (0.717)    │
│ Excel satırı: row=240, RESIM_URL dolu, ACIKLAMA dolu    │
│                                                          │
│ [✓ Doğru]  [✗ Yanlış — sil]  [↻ Yeniden işle]          │
└─────────────────────────────────────────────────────────┘
```

**Status badge'leri:**
- 🟢 `OK` — Local + Drive + Excel hepsi tutarlı
- 🟡 `EXCEL_BOS` — Local img var, Excel boş (write hatası)
- 🟡 `LOCAL_EKSIK` — Excel/Drive var, local yok (silinmiş)
- 🔴 `DRIVE_404` — Excel'de Drive URL var ama Drive'da yok (silinmiş veya hatalı)
- 🟠 `GORSEL_YOK` — Hiçbir yerde görsel yok (kaynaklarda bulunamadı)
- 🟣 `ISLENMEMIS` — Hiç işlenmedi (deferred)
- 🔍 `PHASH_DUP` — Başka grupla aynı görsel (false-positive risk)

**Filtre + Sort:**
- Status filtresi: `all`, `OK`, `EXCEL_BOS`, `LOCAL_EKSIK`, `DRIVE_404`, `GORSEL_YOK`
- Marka filtresi: TommaTech, Victron, HIMS, vs.
- Sort: skor, grup ID, marka

---

## 📋 Geliştirme aşamaları

### Aşama A — Excel ↔ UI tam entegrasyon
**Süre:** 1 saat

**A.1** — `review_report.py`'ye Excel reader ekle:
- `excel_processor.load_product_groups()` çağır
- Her grup için: `resim_url` + `aciklama` + `row_index` + tüm varyantları çek

**A.2** — Her grup için Excel state'i UI'a yansıt:
- `Resim URL` doluysa: Drive linklerini parse et, kopyalanabilir göster
- `Açıklama` doluysa: ilk 200 karakteri preview olarak göster
- Variant count, ilk varyant detayı

**A.3** — Status badge sistemi ekle:
- 6 status değerinden birini hesapla per grup
- Sticky bar'da status sayaçları (5 OK, 2 EXCEL_BOS, 94 GORSEL_YOK, vs.)

**Acceptance:** UI'da her grup için Excel state görünür + tutarsızlık otomatik işaretlenir.

---

### Aşama B — Drive doğrudan görüntü
**Süre:** 45 dk

**B.1** — Drive thumbnail URL formatı:
- `drive.google.com/uc?id=ID` → görüntü olarak yüklenir
- Veya `drive.google.com/thumbnail?id=ID&sz=w200` (daha hızlı, küçük)

**B.2** — UI'da yan yana göster:
- Sol: local thumbnail (offline çalışsın)
- Sağ: Drive thumbnail (canlı, Drive state'i yansıtır)
- İkisi farklıysa: ⚠️ "DRIVE_LOCAL_MISMATCH" badge

**B.3** — Click-to-copy Drive ID:
- Linkin yanında 📋 button → clipboard'a Drive ID kopyalar

**Acceptance:** Her görsel için local + Drive paralel görünür; Drive 404 ise hata badge'i çıkar.

---

### Aşama C — Tüm 297 grup gözüksün
**Süre:** 30 dk

**C.1** — review_report'ı Excel-driven yap:
- review JSON varsa: detaylı göster
- review JSON yoksa: minimal kart (sadece grup ID + ürün adı + status: ISLENMEMIS veya GORSEL_YOK)

**C.2** — Sticky bar'da gerçek toplamlar:
```
Toplam: 297  |  OK: 200  |  GORSEL_YOK: 94  |  EXCEL_BOS: 0  |  LOCAL_EKSIK: 0  |  DRIVE_404: ?
```

**C.3** — Search box (üst bar):
- Grup ID, ürün adı, marka için canlı filter

**Acceptance:** 297/297 grup HTML'de görünür, gerçek durumla %100 senkron.

---

### Aşama D — Tutarsızlık otomatik tespit + onar butonu
**Süre:** 1 saat

**D.1** — `inconsistency_detector.py` yeni modül:
```python
def detect_inconsistencies() -> dict:
    """
    Her grup için 4 source state'i toplar:
      - local_imgs: downloaded_images/{gid}/ içeriği
      - drive_urls: Excel'in Resim URL kolonu
      - drive_alive: Drive API ile her ID'nin hala var olup olmadığı
      - review_state: review JSON'da accepted mı
    Status hesaplar, JSON'a kaydeder.
    """
```

**D.2** — UI'da inconsistency_report.json'u oku, badge'leri ata

**D.3** — Onar butonları (HTML form, backend gerek):
- `EXCEL_BOS` → "Excel'e yaz" butonu
- `DRIVE_404` → "Drive'a yeniden yükle" butonu
- `LOCAL_EKSIK` → "Drive'dan local'e indir" butonu

**Acceptance:** Tutarsızlık tespit edilince badge görünür; tek tıkla onarılır.

---

### Aşama E — Local Flask server (eylem alınabilir UI)
**Süre:** 2 saat (opsiyonel — statik HTML yeterli olabilir)

**E.1** — `serve_ui.py`:
- Flask app, port 5000
- `/` → review/index.html (canlı üretim)
- `/api/group/<gid>/cleanup` → cleanup_wrong_matches çağır
- `/api/group/<gid>/reprocess` → main.py --group-id çağır
- `/api/group/<gid>/fix-excel` → drive_manager + Excel write

**E.2** — Frontend JS:
- Butonlar fetch ile API'a istek atar
- Sonuçta sayfayı reload eder

**Acceptance:** Tarayıcıdan UI'a eylem yapılabilir, terminal komutu gerekmez.

---

### Aşama F — Drive klasör tarama + ekstralar tespit
**Süre:** 45 dk

**F.1** — Drive'daki "Voltekno Görseller" klasörünü API ile listele
**F.2** — Excel'de referans verilmeyen Drive dosyalarını tespit ("yetim" dosyalar)
**F.3** — UI'da "Drive Orphans" sekmesi: bu dosyalar gereksiz, silinmeli

**Acceptance:** Drive'da Excel'in bilmediği görsel kalmaz, %100 senkron.

---

## ⚡ Hızlı kazanım (Aşama A+C, ~1.5 saat)
Sadece A ve C'yi yapsak bile **tam Excel-UI senkronu** + **297 grup görünür** kazanılır. B, D ileri çalışma.

**Önerilen başlangıç sırası:**
1. Aşama A (1 sa) — Excel state UI'da görünür
2. Aşama C (30 dk) — 297 grup hepsi UI'da  
3. Aşama B (45 dk) — Drive thumbnails
4. Aşama D (1 sa) — Tutarsızlık tespiti + onar butonu (statik form, JS submit)
5. Aşama F (45 dk) — Drive orphan tespit
6. Aşama E (2 sa, opsiyonel) — Flask server interaktif eylemler

**Toplam:** ~4-6 saat (E olmadan ~3.5 saat).

---

## 🎨 UI mockup (text)

```
╔══════════════════════════════════════════════════════════════════╗
║ Voltekno İnceleme — 297 grup                                     ║
║ [OK: 200] [EXCEL_BOS: 0] [LOCAL_EKSIK: 0] [DRIVE_404: 0]         ║
║ [GORSEL_YOK: 94] [ISLENMEMIS: 1] [PHASH_DUP: 1]                  ║
║ 🔍 [search] Marka: [All ▼] Status: [All ▼]                       ║
╠══════════════════════════════════════════════════════════════════╣
║ ┌──────────────────────────────────────────────────────────────┐ ║
║ │ 🟢 OK  GRP-AUTO-0186  Victron — VE.DIRECT Schuko (15 var.)   │ ║
║ │ [img1] [img2] [img3]  ←local                                  │ ║
║ │ [drv1] [drv2] [drv3]  ←Drive thumbnails                       │ ║
║ │ 📋 drive.google.com/...ABC  [aç]                              │ ║
║ │ 📋 drive.google.com/...DEF  [aç]                              │ ║
║ │ 📋 drive.google.com/...GHI  [aç]                              │ ║
║ │ Açıklama: "Victron VE.DIRECT Schuko inverter..."  [tam metin] │ ║
║ │ Kaynak: Bing → renovablesdelsur.com (0.717)                   │ ║
║ │ [✓ Doğru] [✗ Sil] [↻ Yeniden işle]                            │ ║
║ └──────────────────────────────────────────────────────────────┘ ║
║ ┌──────────────────────────────────────────────────────────────┐ ║
║ │ 🟠 GORSEL_YOK  GRP-AUTO-0005  HIMS — C2l Adaptör (2 var.)    │ ║
║ │ (görsel bulunamadı — kaynaklarda yok)                         │ ║
║ │ Aranan sorgular: 'HIMS C2l Adaptör', 'HIMS C2l', 'HIMS'       │ ║
║ │ [📷 Manuel yükle] [🔎 Üretici ara]                            │ ║
║ └──────────────────────────────────────────────────────────────┘ ║
╚══════════════════════════════════════════════════════════════════╝
```

---

## 📌 İlk eyleme geçilecek (önerim)

**Bugün:** Aşama A + C → 1.5 saat, **tam Excel-UI senkron + 297 grup görünür**.
**Yarın:** Aşama B + D → Drive thumbnails + tutarsızlık badges.
**Sonra:** Aşama F + E → Drive orphans + Flask server (opsiyonel).

Bu plan tamam mı? A+C ile başlamamı ister misin?
