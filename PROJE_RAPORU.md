# Voltekno Ürün Görsel & Açıklama Otomasyonu — Detaylı Proje Raporu

> Son güncelleme: 2026-05-26
> Excel: `ikas_import_ready_limit_uyumlu_v8_final.xlsx`
> Kapsam: 297 ürün grubu / 1282 varyant satırı / 24 marka

---

## 1. Amaç

İkas'a yüklenecek ürün kataloğunu **AI ile doğrulanmış ve eksiksiz** hale getirmek:
- Her varyant satırına **doğru** ürün görseli (Google Drive linki)
- Her satıra **varyant-spesifik özgün** açıklama
- **Öncelik: doğruluk** (yanlış görsel koymaktansa boş bırak)

---

## 2. Güncel Durum (özet)

| Metrik | Değer |
|---|---|
| Toplam varyant satırı | 1282 |
| **Görselli satır** | **1125 (%88)** |
| Boş satır | 157 |
| **Varyant-spesifik açıklama** | **1282/1282 (%100)** |
| AI ile doğrulanmış görsel (audit) | 607 |
| Drive'a yüklenen (search ile) | 287 kabul |
| Kullanıcı onaylı satır | 4 |

> Not: Rakamlar deep audit çalışırken değişmektedir.

---

## 3. Denenen Yöntemler (kronolojik)

### Faz A — Image Hash Dedup (`image_audit.py`, `phash_validator.py`)
Drive'daki tüm görselleri perceptual hash (pHash) ile tarayıp duplicate / logo / spec-sheet şüphelilerini tespit etti.
- **Sonuç:** 25 suspect_logo, 15 spec_sheet, 6 exact_duplicate, 1 near_dup

### Faz B — Gemini Vision Sınıflandırma (`gemini_classify.py`)
Her görseli Gemini 2.5 Flash Vision ile kapsamlı doğrulama:
- `name_match`, `variant_consistency`, `description_consistency`, `brand_model_recognition`, `overall_verdict`
- **Sonuç (300 görsel ilk turda):** CORRECT 61, PARTIAL 158, MISMATCH 47, WRONG_PRODUCT 34

### Faz C — Görsel Kaynak Filtreleri (`image_finder.py`)
Aspect ratio + dosya boyutu + metin yoğunluğu ile logo/spec/banner ön-eleme.

### Faz D — Gemini Search ile Eksik Bulma (`gemini_search.py`)
Google Search grounding ile eksik 336 ürünü internette ara → görsel çek → Vision doğrula.
- **Kritik bulgu:** Gemini Search bazen URL **halüsine ediyor** (`cwnenerji.com` ↔ gerçek `cw-enerji.com`). Çözüm: grounding metadata'dan **gerçek Vertex redirect URL'leri** çıkarıldı.
- Multi-image extraction: og:image + ld+json + img tags + srcset + bg-image, skorla sıralama
- JS-rendered site blacklist (trendyol/hepsiburada/n11/mediamarkt)
- **Sonuç:** 135 yeni KABUL (%40 başarı)

### Faz E — Yanlışları Temizle (`cleanup_wrong_images.py`)
Vision'ın MISMATCH/WRONG_PRODUCT dediği 81 görseli Drive'dan sil + Excel'den çıkar → yeniden ara.
- **Sonuç:** 81 silindi, 3 yeni KABUL.

### Faz F — İnceleme Raporu (`review_report.py`)
Görsel ızgaralı HTML rapor (`review/index.html`).

### Faz G — İnteraktif Review UI (`review_ui.py` + `templates/review_ui.html`)
Flask tabanlı arayüz:
- Multi-image grid, her görselde `×` sil / `‹ ›` sırala
- `+ URL` / `+ Dosya` ile anlık ekleme (Drive upload + Excel yazma)
- `✓ Onayla` butonu + `📥 Onaylıları İndir` export
- `actions_log.json` ile eylem geçmişi
- Backend img proxy (adblock/CSP bypass + cache)

### Faz H — Playwright Deep-Scan (`gemini_search_playwright.py`)
JS-rendered siteleri (tommatech.de vb.) gerçek tarayıcı ile render et → img çek → Vision doğrula.
- Persistent browser session (1 kez aç, çok kez kullan)
- **Sonuç:** 63 + 67 + 23 = ~150 ek KABUL (iteratif orchestrator ile)

### Faz I — Varyant-Spesifik Açıklamalar (`regenerate_descriptions.py`)
**Sorun:** 297 grubun TAMAMINDA tüm varyantlar AYNI generic açıklamayı paylaşıyordu (12V 12Ah ile 24V 200Ah aynı metin).
**Çözüm:** Gemini Flash ile her satıra voltaj/Ah/kW detaylarını içeren 200-300 kelimelik özgün açıklama.
- **Sonuç:** 1282/1282 satır benzersiz açıklama (0 grup paylaşımlı).

### Faz J/K — Bataryasan PDF Karşılaştırma + Deep Audit
(Bkz. Bölüm 5)

---

## 4. ❌ Bulup da Yanlış Olarak İşaretlediğin Şeyler (Hatalarım)

### Hata 1 — PDF'ten görsel kesip kullanmak
- **Ne yaptım:** Bataryasan resmi PDF kataloğundan ürün görsellerini **kesip (crop)** Drive'a yükledim, Excel'e koydum.
- **Senin düzeltmen:** "PDF'ten kesip görselleri al demedim. O görselleri inceleyerek **internetten doğru görselleri bul** dedim."
- **Doğru yöntem:** PDF sadece **görsel referans** olmalı — internetten yüksek kaliteli ürün görseli bulup, PDF referansıyla Vision karşılaştırması yaparak doğrula.
- **Düzeltme durumu:** `find_bataryasan_internet.py` yazıldı — PDF-crop'ları silip internet görselleriyle değiştirecek (deep audit bitince çalışacak).

### Hata 2 — Excel'i eşzamanlı yazma → bozulma
- **Ne oldu:** review_ui + pipeline aynı anda Excel'e yazdı → `sheet1.xml` zlib corruption.
- **Çözüm:** `recover_excel.py` ile Drive envanteri + search_results + audit'ten yeniden inşa (1180→1134 satır, 46 kayıp). Sonra tüm yazmalara atomik + retry + thread-lock eklendi.
- **Ders:** UI ile pipeline aynı anda çalıştırılmamalı.

### Hata 3 — Onay sistemi yokken otomasyonun her şeye dokunması
- **Senin isteğin:** "onaylananlara artık karışmıyoruz, sadece açıklamalarını düzeltsek yeter"
- **Çözüm:** `approvals.json` + tüm görsel scriptlerine (`gemini_search_playwright`, `cleanup_wrong_images`, `find_bataryasan_internet`) onaylı-satır koruması eklendi.

---

## 5. 🔍 Önemli Bulgular

### Bulgu 1 — Bataryasan PDF Karşılaştırması (`compare_bataryasan_pdf.py`)
Resmi 2026 Nisan bayi PDF'i (14 ürün + 1 custom) ile Excel görselleri Vision ile karşılaştırıldı:
- ✅ Doğru: 6
- ❌ **Yanlış: 8** (örn. 24V 100Ah satırında 12V 18Ah görseli; 3 farklı varyant aynı 12V 12Ah görselini paylaşıyor)

### Bulgu 2 — Varyant Uyumsuzluğu (tüm markalar)
Vision audit'te **109 görsel** "PARTIAL + variant_consistency=mismatch" — yani ürün doğru ama **varyant yanlış**.
- Önceki audit (Faz B) sadece "ürün var mı?" bakıyordu, varyant detayını değil. Bu yüzden 12V 100Ah görseli 12V 12Ah satırında "CORRECT" geçebiliyordu.
- Deep audit (`run_deep_audit.py`) bunları `--variant-strict` ile yakalayıp temizliyor.

### Bulgu 3 — Görsel Duplikasyonu
- **448 drive_id birden fazla satırda** kullanılıyor.
- En kötü: **3 görsel 25'er satırda** paylaşılıyor (muhtemelen Off Grid / Victron büyük grupları).
- Kök sebep: Görseller başlangıçta **grup bazlı** atanmış, varyant bazlı değil.
- Çıktı: `duplicate_images_report.json` (deep audit üretiyor).

### Bulgu 4 — JS-Rendered Site Sorunu
- tommatech.de, cw-enerji.com gibi üretici siteleri JS ile içerik yüklüyor → HTTP scrape başarısız.
- Çözüm: Playwright deep-scan (gerçek tarayıcı render).

### Bulgu 5 — Gemini Search Halüsinasyonu
- Düşük sıcaklıkta Gemini Search bazen hiç arama yapmadan training memory'den cevap veriyor → typo'lu/var olmayan URL.
- Çözüm: grounding metadata'dan gerçek URL + HEAD probe ile erişilebilirlik kontrolü.

---

## 6. Marka Bazlı Durum (görselli / toplam)

| Marka | Görselli | Toplam | % |
|---|---|---|---|
| Victron | 511 | 565 | 90% |
| TommaTech | 129 | 138 | 93% |
| Orbus | 71 | 77 | 92% |
| Mexxsun | 56 | 66 | 85% |
| Venta | 49 | 56 | 88% |
| Off Grid Inverterler | 36 | 54 | 67% |
| Frecon | 30 | 37 | 81% |
| Apex | 27 | 30 | 90% |
| Deye | 20 | 28 | 71% |
| İstabreeze | 24 | 27 | 89% |
| Alpex | 17 | 25 | 68% |
| Electrozirve | 23 | 24 | 96% |
| Lexron | 17 | 23 | 74% |
| Teknik Solar | 20 | 22 | 91% |
| Uretech | 20 | 20 | 100% |
| Prismacell | 16 | 16 | 100% |
| Bataryasan | 13 | 14 | 93% |
| NP Power | 14 | 14 | 100% |
| Havensis | 7 | 12 | 58% |
| Solar Sarf | 5 | 11 | 45% |
| HIMS | 9 | 9 | 100% |
| Exelon | 6 | 7 | 86% |
| Altech | 2 | 4 | 50% |
| Pylontech | 3 | 3 | 100% |

**En çok eksik kalanlar:** Off Grid Inverterler, Solar Sarf, Havensis, Altech, Alpex, Deye.

---

## 7. Bulunamayanlar / Çözülemeyenler

| Durum | Sayı | Sebep |
|---|---|---|
| Boş satır | ~157 | Niş varyantlar, JS-rendered tek kaynak, Vision reddi |
| `no_candidate` (search) | 24 | Gemini hiç site bulamadı (çok spesifik ürün) |
| `no_correct_match` (search) | 112 | Vision tüm adayları reddetti (doğruluk önceliği) |
| Varyant duplikasyonu | 448 fid | Grup bazlı atama (manuel varyant özelleştirme gerek) |

**Not:** Bu satırlar bilinçli olarak boş/genel bırakıldı — yanlış görsel koymaktansa boş tercih edildi (senin "öncelik doğruluk" kuralın).

---

## 8. Üretilen Araçlar (Python toolkit)

| Dosya | İşlev |
|---|---|
| `image_audit.py` | pHash dedup + logo/spec tespiti |
| `gemini_classify.py` | Vision ile kapsamlı görsel doğrulama |
| `gemini_search.py` | Google Search grounding ile görsel bulma (HTTP) |
| `gemini_search_playwright.py` | JS-rendered site deep-scan (Playwright) |
| `regenerate_descriptions.py` | Varyant-spesifik açıklama üretimi |
| `cleanup_wrong_images.py` | Yanlış görsel temizliği (strict / variant-strict) |
| `compare_bataryasan_pdf.py` | PDF katalog ↔ Excel görsel Vision karşılaştırma |
| `find_bataryasan_internet.py` | PDF referansla internetten doğru görsel bulma |
| `run_deep_audit.py` | Orchestrator: audit→cleanup→search→rapor |
| `run_mopup.py` / `run_full_pipeline.py` | İteratif tam pipeline orchestrator'ları |
| `recover_excel.py` | Bozuk Excel'i Drive+JSON'dan yeniden inşa |
| `review_ui.py` + `templates/review_ui.html` | İnteraktif inceleme/onay arayüzü |
| `bataryasan_match.py` / `tommatech_match.py` / `hims_match.py` | Marka-spesifik varyant eşleştiriciler |

### Üretilen Veri / Log Dosyaları
- `gemini_audit.json` — tüm görsellerin Vision verdict'leri
- `search_results.json` — internet arama denetim izi
- `descriptions_cache.json` — üretilen açıklamalar
- `approvals.json` — kullanıcı onayları
- `actions_log.json` — UI eylem geçmişi
- `cleanup_log.json`, `bataryasan_fix_log.json` — temizlik/düzeltme kayıtları
- `duplicate_images_report.json` — duplikasyon raporu
- `_*.txt` — script çalışma logları

---

## 9. Çalışan Servisler (şu an)
- **Review UI:** http://localhost:8765 (canlı)
- **Deep audit:** arka planda (PW search fazı)
- **Sırada:** Bataryasan internet-search fix

---

## 10. Kalan Manuel İş Planı

### Faz 1 — Hızlı Onay (UI filtre: Vision CORRECT)
~275 yüksek-güven görseli gözle kontrol + `✓ Onayla`.

### Faz 2 — Marka Marka Düzelt
Küçük markalardan başla (Pylontech, NP Power, Uretech...) → büyüklere (Victron, TommaTech).

### Faz 3 — Eksik 157 Satır
Filtre: "Görsel yok" → Google'dan URL bul → `+ URL` → `✓ Onayla`.

### Faz 4 — Duplicate Düzeltme
`duplicate_images_report.json`'daki çok-paylaşımlı görseller için varyant-spesifik görsel ekle.

### Faz 5 — Test Export
`📥 Onaylıları İndir` → Ikas'a küçük batch test → sorun yoksa tümünü bitir.

---

## 11. Maliyet & Performans
- Gemini API: Tier 1 (ücretli) — toplam tahmini **~$5-8** (binlerce Vision + search çağrısı)
- Açıklama üretimi: 1282 satır × ~0.5sn = ~15 dk
- Deep audit: ~60-90 dk (PW search dahil)
- Drive: tüm görseller `Voltekno Görseller` klasöründe

---

## 12. Öğrenilen Dersler
1. **Varyant-seviye doğrulama şart** — "ürün doğru mu" yetmiyor, "varyant doğru mu" gerek.
2. **PDF = referans, kaynak değil** — kesip kullanma, karşılaştır.
3. **Eşzamanlı Excel yazma = bozulma** — tek yazıcı + atomik + retry.
4. **Onay = dokunulmazlık** — kullanıcı onayı otomasyonu durdurur.
5. **JS-rendered siteler için Playwright** — HTTP scrape yetmiyor.
6. **Gemini Search'e güvenme, grounding'e güven** — URL halüsinasyonu var.
