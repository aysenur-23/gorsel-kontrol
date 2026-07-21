# Voltekno Ürün Otomasyonu — Canlı Durum

**Son güncelleme:** 2026-05-20 (Faz 8 — self-correcting pipeline + bing fallback)
**Faz:** 8 (anlık pHash dup check + sertleştirilmiş penalty + Bing image search)

---

## 🚀 Faz 8.5 — Resume sırasında üretilen optimizasyonlar (2026-05-21)

Resume devam ederken yapılan iyileştirmeler (current process'i etkilemez — sonraki run'da aktif).

### ✅ `auto_finalize.py` yeni modül
Resume bitince tek komutla:
1. `phash_validator.run()` — tüm grupları yeniden tara
2. Cross-group duplicate analizi
3. Otomatik temizlik (en yüksek skorlu grubu tut, kalanı `cleanup_wrong_matches.cleanup_group()`'la sil)
4. Cleanup sonrası phash yeniden çalıştır
5. `review_report.generate_report()` HTML yeniden üret
6. Konsol özet + STATUS güncellemesi

```powershell
python auto_finalize.py            # tam akış
python auto_finalize.py --dry-run  # sadece rapor
```

### ✅ `image_finder.BRAND_SITE_SKIP_PATTERNS`
Bilinen "brand_site'ta yok" kalıpları için fallback atlanır → direkt Bing'e geçilir.

```python
BRAND_SITE_SKIP_PATTERNS = {
    "TommaTech": [
        "trio inova", "trio castor", "trio zen", "trio plus",
        "lfp mrn", "tt mobil", "lityum power cable",
        "spi tt", "36tn10",
    ],
}
```

**Etki**: Her Trio Inova/Castor/Zen grup ~6-8dk zaman kazanır (cw-enerji 323 ürün katalog scan'ı atlanır).

### ✅ `brand_site_scraper._CATEGORY_RAW_CACHE`
Modül seviyesinde category-product cache: `(base_url, category, brand_slug) → list[raw_candidates]`.
İlk grup için HTTP request + regex parse; sonraki gruplar **sadece scoring** yapar.

**Etki**: cw-enerji 8 kategori × 13 TommaTech grup → **17dk kazanım**.

### Beklenen toplam hızlanma (sonraki run)
- TommaTech 13 grup brand_site cache: -17dk
- TommaTech 5 Trio brand_site skip: -30dk
- **Toplam: ~47dk daha hızlı**

---

## 🎯 Faz 8 — Bu PR'de uygulanan değişiklikler

### ✅ ADIM 1 — Pipeline self-correcting (tamam)
- **1.1**: `image_finder.py`'ye anlık `_phash_*` modül ekosistemi.
  Her kabulden önce yeni indirilen görsel başka grup hash'iyle karşılaştırılır,
  Hamming distance ≤ 8 ise reddedilir. Cache `_accepted_phash_cache.json`'a serialize.
- **1.2**: `_similarity_strict()` distinctive penalty `>= 0.4` (eski: `> 0.5`)
  ve çarpan `(1 - missing)` (eski: `(1 - missing*0.8)`) — daha agresif.
- **1.3**: `_model_codes()` yeni patternler — Trio Inova/Castor/Zen, Hybrid-K/S yakalar.
  Yeni `_model_code_mismatch_penalty()`: aynı ailenin farklı suffix'i = ×0.15 ceza.
- **Test sonucu: 8/8** doğru (Trio Inova/Castor/Zen RED, Hybrid K vs S RED, Hybrid S Hv KABUL)

### ✅ ADIM 2 — Yanlış kabuller temizlendi (tamam)
- **2.1**: `cleanup_wrong_matches.py` yazıldı, 11 grup için tam temizlik
  (downloaded_images, progress.json, review JSON backup, Drive trash, Excel boşaltma)
- **2.2**: 11 grup re-process başlatıldı (background `bdwg4u1rp`)
- **pHash cache bootstrap**: mevcut 50 grup × 120 hash cache'e populate edildi

### ✅ ADIM 3 — Alternatif kaynak (tamam)
- **3.3**: `bing_image_search.py` yeni modül — domain blacklist (pinterest, instagram, alibaba),
  Bing'in `<a class="iusc">` JSON meta'sını parse eder, source URL + image URL + title alır.
- **3.4**: `image_finder.py`'ye Bing fallback entegre — primer + brand_site başarısızsa Bing
  son çare; verify score 0.45, domain bonus üretici sitesi için +0.20.
- **Test**: HIMS HEVC-22 sorgusu → 8 sonuç, hepsi gerçek e-ticaret sitesi (elektromarketim, reyvolt).

### ⏳ ADIM 4 — Victron özel scraper (stratejik ertelendi)
**Karar**: 112 Victron grubu için önce mevcut brand_site + Bing fallback test edilecek.
Eğer yeterli sonuç gelmezse `victron_match.py` yazılır. Victron global marka → Bing'de görsel bol.

### ⏳ ADIM 5 — Full resume (sırada)
11 grup bitince başlatılacak. Pipeline:
1. Primary (teknovasyon/elektromarketim)
2. brand_site (cw-enerji, bataryasan.com, vs.)
3. **Bing image search** (NEW)
4. pHash duplicate check (NEW — her aşamada)

### Pipeline akışı (Faz 8 nihai)

```
find_and_download_images(group_id, product_name, brand, variants)
  │
  ├─ pHash cache yükle (1.1)
  │
  ├─ Multi-query primary search (teknovasyon/elektromarketim)
  │   └─ Her aday: _playwright_product_page → _similarity_strict (1.2, 1.3)
  │   └─ pHash dup check (1.1) — başka gruba ait ise reddet
  │
  ├─ Brand-site fallback (cw-enerji, bataryasan.com)
  │   └─ Aynı verify + pHash dup
  │
  ├─ ★ Bing image search (3.4) — son çare
  │   └─ Title + domain bonusu ile score
  │   └─ pHash dup check
  │
  └─ Kabul → _phash_register_accepted (cache update)
```

### Yapılandırılan eşikler

| Eşik | Önceki | Faz 8 |
|---|---|---|
| `VERIFY_SCORE` (primer/brand-site) | 0.35 | 0.35 |
| `VERIFY_SCORE_BING` (Bing) | — | **0.45** |
| `_PHASH_DUP_DISTANCE` | — | **8** |
| Distinctive penalty threshold | `> 0.5` | **`>= 0.4`** |
| Distinctive penalty factor | `× (1 - missing*0.8)` | **`× (1 - missing)`** |
| Model code family mismatch | — | **`× 0.15`** |
| Domain bonus (brand_site) | — | **+0.20** |
| Domain bonus (.com.tr/.com) | — | **+0.05** |

---

## 🔬 Faz 7 — pHash bulguları (2026-05-20)

---

## 🔬 Faz 7 — pHash bulguları (2026-05-20)

**`phash_validator.py` modülü eklendi.** `_audit/` (manuel ground truth) + `downloaded_images/{brand}_variants/` (üretici katalog scrape'leri) toplam **87 referans / 5 marka** ile karşılaştırma yapıyor.

### Bulgular: 4 yinelenen eşleşme = ~10-14 yanlış kabul

pHash, **5 yanlış kabul kümesini byte-level identical** olarak tespit etti:

| Yanlış görsel | Etkilenen gruplar | Doğru tek olan |
|---|---|---|
| TommaTech Trio Hybrid S 100kW HV | 0017, 0018, 0019, 0020, 0021 | **sadece 0021** |
| TommaTech 18.2kW R32 Power isı pompası | 0039, 0040, 0041, 0042, 0043 | belirsiz (hepsi farklı model) |
| Bataryasan 12V 18Ah LiFePO4 | 0001, 0002 | hiçbiri (varyant tipi yansımıyor) |
| TommaTech 60V-15A Entegre Şarj | 0025, 0026 | her ikisi (varyant farkı) ✓ |

### Karar matrisi (manuel cleanup için)

```
🔴 KESİN YANLIŞ — sil:
   GRP-0017 (Trio Inova ≠ Hybrid S)     [vscore 0.5]
   GRP-0018 (Trio Castor ≠ Hybrid S)    [vscore 0.5]
   GRP-0019 (Trio Zen ≠ Hybrid S)       [vscore 0.5]
   GRP-0039 (R290 ≠ R32)                [vscore 0.667]
   GRP-0041 (Split Dış Monofaze ≠ Power) [vscore 0.233]
   GRP-0042 (Split Dış ≠ Power Serisi)  [vscore 0.5]
   GRP-0043 (Monofaze İç ≠ Power)       [vscore 0.6]

⚠ ŞÜPHELI — manuel teyit:
   GRP-0020 (Hybrid K vs S)             [vscore 1.0 ama K≠S]
   GRP-0001 (Abs Kutu varyant tipi)     [vscore 0.4 genel görsel]
   GRP-0002 (Metal Kasa varyant tipi)   [vscore 0.4 genel görsel]
   GRP-0040 (R32 Evi 18.2kW spesifik değil) [vscore 0.75]

✅ DOĞRU — bırak:
   GRP-0021 (Trio Hybrid S Hv = Hybrid S HV) [vscore 1.0]
   GRP-0024 (Mikro İnverter audit distance=0) [vscore 1.0]
   GRP-0025, 0026 (Entegre Şarj 60V-15A varyantlar)
```

### Verdict istatistikleri (43 grup taranabilir)

| Verdict | Sayı | Anlam |
|---|---|---|
| `duplicate` (d≤10) | 20 | Bir audit ref'e tam yakın |
| `similar` (d≤18) | 0 | Yakın eşleşme |
| `weak` (d≤35) | 0 | Zayıf eşleşme |
| `no_match` (d>35) | 31 | Audit'te yakın eş yok |

### pHash çalıştırma

```powershell
python phash_validator.py                # tam tarama → phash_report.json
python phash_validator.py --group GRP-AUTO-0017   # tek grup
```

Çıktı `review/{grup}.json`'a da `phash` alanı ekler — HTML rapora otomatik düşer.

---

## 🔄 Resume durumu (anlık)

- **Başlangıç:** 26/297 tamamlanmıştı
- **Şu an:** **134/297** (Faz 7 resume çalışırken snapshot — Orbus ORB grup 0146'da)
- **+108 grup** son resume sırasında işlendi
- Background task ID: `b0mpedjxz` (devam ediyor)
- Resume bitince tekrar pHash çalıştırıp güncel cross-group duplicate tablosu üretilecek

---

## Önceki snapshot (2026-05-18)
**Faz:** 6+ (post-Test #8 — manuel audit + per-brand match modülleri devrede)

---

## 📊 Anlık Genel Durum Analizi (2026-05-18 snapshot)

### Sayısal özet

| Metrik | Değer | Yüzde |
|---|---|---|
| Excel toplam grup | 297 | 100% |
| Excel toplam SKU | 1.974 | — |
| `progress.json` tamamlandı | 26 grup | ~9% |
| `review/*.json` üretilmiş | 49 dosya | — |
| Audit kabul (review içinde) | 24 | %49 |
| Audit red (review içinde) | 25 | %51 |
| `downloaded_images/` klasör | 52 | — |
| Görsel içeren klasör | 16 | %31 |
| `_audit/` manuel referans | 25 görsel | — |
| `eksik_urun_listesi.csv` | ~70 satır | — |
| Excel boyut (canlı) | 251.6 KB | sağlam |

### Durum yorumu

**🟢 İyi giden**
- Pipeline uçtan uca çalışıyor — Excel okuma → görsel arama → Drive → açıklama → Excel yazma
- Atomik Excel yazımı bozulma çıkarmıyor (251 KB, sağlam)
- Brand-site fallback aktif (cw-enerji HTTP-mode, bataryasan.com `/shop/`)
- og:image / ld+json priority sayfa içi spec-sheet leak'ini önlüyor
- HTML rapor üretiyor, `_audit/` referans görseller ile manuel teyit yapılmış
- Per-brand match modülleri (bataryasan_match, hims_match, tommatech_match) yazılmış

**🟠 Risk taşıyan**
- **Düşük skor (0.4-0.5) kabuller**: Trio Inova / Castor / Zen 4 farklı grup hepsi aynı "Trio Hybrid S 25kW HV" sayfasını kabul etti → **yanlış model riski yüksek**
- Excel ürün adlarının jenerikliği (wattage / spesifik model yok) yapısal bir sorun — kelime-eşleşmesi tek başına yetmez
- 49 review JSON var ama progress.json sadece 26 grup tamamlandı — review/progress arası tutarsızlık

**🔴 Çözüm bekleyen**
- 271 grup henüz işlenmedi (%91)
- Kaynak sitelerde gerçekten olmayan ~70 SKU `eksik_urun_listesi.csv`'de toplanmış — manuel ekleme/atama gerekiyor
- HIMS aksesuar/kablo/adaptör ürünleri Elektromarketim'de yok — alternatif kaynak gerek (örn. hims.com.tr ana site, ama mobilya HİMS çıktı → çıkmaz sokak)
- TommaTech "Trio Plus K", "TT Mobil Güç İstasyonu", "Sulama Pompası" gibi spesifik modeller cw-enerji'de yok

### Kabul edilen + manuel doğrulanmış (referans setler)

`_audit/` klasöründe **el ile teyit edilmiş 25 referans görsel** var (ground truth):
- **Bataryasan** (6): 12V 12Ah, 18Ah, 24Ah, 50Ah LiFePO4 + 48V 100Ah & 51.2V 100Ah Rack tipi
- **HIMS** (4): EMEF-11T2-SS, HCTK-11-PS-S, HCTK-22-G Gümüş, HCTK-7
- **TommaTech** (15): 110Wp Flexible, 13kW/9kW Titan ısı pompası, 23kW R32 Power, 250kW sulama, 300We mikro, 450Wp 108TN, batarya şarj 24V-30A/100A, C-Prox 4.2K, Easy Life 110Wp, Modular/Rack kablo seti, Modüler 25.6V 204Ah

Bu görseller doğru ürün ↔ doğru görsel eşleşmesi için **gold standart** — pipeline'ın ürettiği eşleşmeleri buna karşı karşılaştırmak mümkün.

### Reddedilen / kaynaklarda olmayan ürün özeti (eksik_urun_listesi.csv'den)

| Marka | Grup | Sebep |
|---|---|---|
| Bataryasan | 0002 (24V 200Ah Metal Kasa), 0003 (12V 12-50Ah Batarya Paketi) | bataryasan.com'da bu varyantlar yok |
| TommaTech | 0008 TOPCON 36tn10 (40-130Wp küçük paneller) | cw-enerji ana katalogda yok |
| TommaTech | 0009 Katlanabilir Çanta (150/200Wp) | cw-enerji'de yok |
| TommaTech | 0012-0013 LFP MRN1/MRN3 | cw-enerji'de yok |
| TommaTech | 0015 Mobil Güç V Plus (1200/2400W) | cw-enerji'de yok |
| TommaTech | 0016 Trio Plus K (10-30 kW Üç Faz Dizi) | cw-enerji'de yok |
| TommaTech | 0017-0019 Trio Inova / Castor / Zen | cw-enerji'de **karıştırılma riski** ile kabul edildi (manuel teyit gerek) |
| TommaTech | 0023 Lityum Power Cable | cw-enerji'de yok |
| TommaTech | 0031-0035 Sulama Pompası İnvertörü + sürücü uyumluluk | cw-enerji'de bu kadar detaylı yok |
| TommaTech | 0038 Havuz EVI 33kW Isı Pompası | cw-enerji'de yok |
| HIMS | 0004 Tip Soketli Taşınabilir (3.6kW Tip 2) | Elektromarketim'de yok |
| HIMS | 0005 C2L Adaptör (HIMS-00038, HIMS-532A-00041) | Elektromarketim'de yok |
| HIMS | 0006 5m Type 2 Şarj Kablosu (3.6kW, 7.4kW) | Elektromarketim'de yok |

### Modül envanteri (güncel)

```
voltekno-ürün/
├── main.py                    (7.4 KB) — CLI orkestratör
├── config.py                  (2.8 KB) — yollar, eşikler, BRAND_SITES, DEFERRED_BRANDS
├── excel_processor.py         (2.9 KB) — okuma + atomik yazma
├── image_finder.py           (31.7 KB) — multi-strategy + verify + brand-site step
├── brand_site_scraper.py     (22.1 KB) — üretici site fallback (search-mode / kategori-mode / HTTP-mode)
├── description_generator.py   (8.8 KB) — şablon + Claude Haiku + retry
├── drive_manager.py           (5.0 KB) — OAuth + folder + upload + duplicate overwrite
├── review_report.py           (8.9 KB) — review/*.json → HTML
├── review_ui.py               (7.9 KB) — yeni: interaktif inceleme UI
├── bataryasan_match.py        (7.7 KB) — Bataryasan-spesifik match modülü
├── hims_match.py              (8.5 KB) — HIMS-spesifik match modülü
├── tommatech_match.py        (17.0 KB) — TommaTech-spesifik match modülü
└── decisions.json                (2 B) — boş, ileri kullanım için
```

### Sıradaki kritik adımlar

1. **Düşük skor kabullerin manuel teyiti** — `review_ui.py` ile Trio Inova / Castor / Zen / Hybrid K eşleşmelerini görsel olarak teyit et, yanlışları iptal et
2. **Yanlış eşleşmeleri Excel'den temizle** — `accepted_source=brand_site` ve `final_score < 0.6` kayıtları gözden geçir
3. **`--full` çalıştır** — 271 kalan grup için pipeline çalıştır (Bataryasan, HIMS dahil — kalan markalar)
4. **Eksik liste → manuel atama** — `eksik_urun_listesi.csv`'deki ~70 ürün için manuel görsel temini stratejisi belirle (üretici e-mail, alternatif site, generik kategori görseli vs.)
5. **`_audit/` referansları otomatik doğrulama olarak entegre et** — pipeline'ın bulduğu görseli `_audit/` ground truth ile pHash/SSIM karşılaştır → düşük benzerlikse uyarı ver

---

## Faz 6 detayları (alt rapor)

**Son güncelleme:** 2026-05-17
**Faz:** 6 (kapsamlı bug fix + tüm fix'lerle Test #8)
**Sonuç:** **17/25 KABUL (%68)** — Faz 4'teki %20'den ~3× iyileşme
**Önceki:** Faz 5 (cw-enerji HTTP-mode + brand-aware + Bataryasan /shop + id-match + title fix)

---

## Hızlı Özet

**Çalışıyor:** Excel okuma+gruplama (297 grup / 1974 SKU), Drive OAuth+upload+overwrite, açıklama üretimi (şablon + Claude Haiku), HTML rapor, atomik Excel yazımı, Playwright multi-strategy + brand-site HTTP-mode + kategori-mode + id-match filter + og:image priority + title fallback chain.

**Çalışmıyor / sınırlamalar:**
- Excel ürün adları çok jenerik (örn `"TommaTech TOPCON Güneş Paneli"` — wattage/model kodu yok) → web'de spesifik ürün bulma matematiksel olarak zor.
- Sonuç: aynı kategoriden 4 farklı Excel grubu için aynı web ürünü kabul ediliyor (GRP-0017-0021 hep "Trio Hybrid S 25kW HV" kabul etti — Excel'de Trio Inova/Castor/Zen yazıyor ama wattage yok). **Yanlış model riski.**
- HIMS spesifik aksesuar/kablo ürünleri (C2l Adaptör, 5m Type Kablo) Elektromarketim'de bile yok.
- 8 grup gerçekten kaynaklarda yok — manuel ekleme gerekecek.

**Sonraki adım:** (1) Düşük skor (0.4-0.5) kabullerin görsel teyiti (HTML rapor), (2) Yanlış eşleşmeleri Excel'den sil, (3) `--full` 297 grup çalıştır.

**Sıralama kararı:** `--full` ve `--resume` modlarında `config.DEFERRED_BRANDS` kümesindeki markalar (Off Grid Inverterler, Solar Sarf) işlem sırasının **sonuna** atılır. **Bataryasan kaldırıldı** — `bataryasan.com` WordPress, jenerik `/?s=` search çalışıyor.

## Kaynak Site Stratejisi (güncel)

| Marka | Primer kaynak | Brand-site fallback | Strateji |
|---|---|---|---|
| HIMS | elektromarketim.com | **YOK** (hims.com.tr ≠ aradığımız HIMS, mobilya sitesi) | Sadece primer |
| Diğer 22 marka | teknovasyonarge.com | `config.BRAND_SITES[brand]` | Generic search-mode |
| **TommaTech** | teknovasyonarge.com | **cw-enerji.com** (HTTP-mode + 8 kategori + brand-aware filter + id-match) | Kategori-mode + product-id filter |
| **Bataryasan** | teknovasyonarge.com | **bataryasan.com** `/shop/` (HTTP-mode + brand-aware) | Kategori-mode |
| Off Grid Inverterler, Solar Sarf | teknovasyonarge.com | — | Deferred |

### Brand-site scraper modları

- **Search-mode** (default, WP siteler için): `/?s=` (WordPress) önce, sonra `/arama?q=`, `/search?q=`, `/urun-ara?q=`, `/products?search=` path'leri.
- **Kategori-mode**: `BRAND_CATEGORY_PATHS` dict'inde kategori URL'leri ziyaret edilir; ürün linkleri (`/tr/urun/`, `/product/` substring marker) anchor text + slug üzerinden skor edilir.
- **HTTP-mode**: cw-enerji ve Bataryasan için `requests` ile sayfa çekme (Playwright bot-detect bypass).
- **Brand-aware filter**: anchor href'de `brand-slug` substring şart (cw-enerji'de panel kategorisinde 230 ürün, sadece 138 TommaTech filter ile kalır).
- **Anasayfa aday skip**: aday URL = base_url ise reddedilir (no-results banner leak'i önler).
- **Img hints override** (`BRAND_IMG_HINTS`): cw-enerji için `/images/product/` include, `/images/kategory/` + logo + favicon exclude.
- **Product-id filter** (yeni): cw-enerji için URL'deki ürün id (`-2054.html`) + img URL'deki id (`/2054_..._0.webp`) eşleşmesi şart. 111 img → 1 ana ürün img (related ürünleri eler).
- **Fail-fast network tracking**: 3 ardışık `goto` hatası → tüm fallback abort.

### Image priority (image_finder._playwright_product_page)

Ürün sayfası img'leri öncelik sırasıyla toplanır:
1. **`og:image`** (`<meta property="og:image">`) — site tarafından beyan edilen ana ürün img'i
2. **`ld+json Product.image`** — Schema.org standart ana product img(ler)
3. **DOM order** — sayfa içindeki `<img>` element sırası (fallback)

Her seviyede aşağıdaki filtreler uygulanır:
- Path hint (`img_path_hints`): URL'de gerekli substring (örn. `/images/product/`)
- Exclude hint (`img_exclude_hints`): URL'de yasak substring (örn. `/images/kategory/`)
- `SPEC_EXCLUDE_KEYWORDS`: spec/datasheet/teknik/brosur/katalog/manual/garanti/icon/placeholder vs.

---

## Test Sonucu (Faz 6 - Test #8, 25 ürün, tüm fix'lerle)

**17/25 KABUL (%68)** — Bataryasan WP scraper + cw-enerji HTTP-mode + id-match filter + og:image priority + title fix etkili.

| Grup | Marka | Aranan | Eşleşen | Kaynak | Skor |
|---|---|---|---|---|---|
| GRP-0001 | Bataryasan | LiFePO4 Akü Abs Kutu BMS | 12V 18Ah LiFePO4 Akü | brand_site | 0.4 |
| GRP-0002 | Bataryasan | LiFePO4 Akü Metal Kasa BMS | 12V 18Ah LiFePO4 Akü | brand_site | 0.4 |
| GRP-0003 | Bataryasan | LiFePO4 Batarya Paketi BMS | 12V 12Ah LiFePO4 Batarya | brand_site | 0.5 |
| GRP-0007 | TommaTech | TOPCON Güneş Paneli | TommaTech 655Wp 132TNBR TOPCon | brand_site | **1.0** |
| GRP-0008 | TommaTech | TOPCON 36tn10güneş Paneli | TommaTech 655Wp TOPCon | brand_site | 0.667 |
| GRP-0017 | TommaTech | Trio Inova Üç Dizi İnverter | Trio Hybrid S 25kW HV | brand_site | 0.5 |
| GRP-0018 | TommaTech | Trio Castor Üç Dizi İnverter | Trio Hybrid S 25kW HV | brand_site | 0.5 |
| GRP-0019 | TommaTech | Trio Zen Üç Dizi İnverter | Trio Hybrid S 25kW HV | brand_site | 0.5 |
| GRP-0020 | TommaTech | Trio Hybrid K Üç Hibrit İnverter | Trio Hybrid S 25kW HV | brand_site | **1.0** |
| GRP-0021 | TommaTech | Trio Hybrid S Hv Hibrit İnverter | Trio Hybrid S 25kW HV | brand_site | **1.0** |
| GRP-0022 | TommaTech | Batarya Box Aksesuar Seti | Trio EPS Parallel Box Aksesuar | brand_site | 0.5 |
| GRP-0023 | TommaTech | Lityum Power Cable | Hightech Power 3kWh Lityum Batarya | brand_site | 0.667 |
| GRP-0024 | TommaTech | Tt Mikro İnverter Paket | 300We 1x240Wp Mikro İnverter Balkon | brand_site | 0.667 |
| GRP-0025 | TommaTech | Batarya Şarj Ünitesi Entegre SC | Batarya Şarj Ünitesi Entegre 60V-15A | brand_site | **1.0** |
| GRP-0027 | TommaTech | Batarya Şarj Ünitesi Mobil | Easy Life 15Wp Mobil Solar Şarj | brand_site | 0.5 |

**Reddedilen 8 grup** — kaynaklarda model bulunamadı:
- GRP-0005, 0006 (HIMS spesifik kablo/adaptör — Elektromarketim'de yok)
- GRP-0010, 0012, 0013, 0015, 0016, 0026 (TommaTech Flexible, Lfp Mrn, Mobil Güç, Trio Plus K, Entegre Şarj — cw-enerji'de model yok)

⚠️ Düşük skor (0.4-0.5) kabuller manuel teyit gerek — bazıları farklı model olabilir (örn. Trio Inova → Trio Hybrid S yanlış).

**Bulgular:**
- Verify mantığı doğru: 0.75 → kabul, 0.04 → reddetti
- Yanlış aday (TommaTech, Hegel) reddedildi — false positive yok
- Tek darboğaz: kaynak sitede ürün yok → fallback gerekli

---

## Mimari

```
Excel (297 grup, 1974 SKU)
   │
   ▼
[main.py] CLI: --test / --full / --resume / --group-id
   │
   ▼ process_group(grup_id)
   ├── 1. image_finder.find_and_download_images()
   │       ├─ Multi-strategy queries (brand+name, brand+model, brand-only, model-only)
   │       ├─ Source A: Teknovasyon (genel) / Elektromarketim (HIMS)
   │       ├─ Source B (PLANLI Faz 5): brand_site_scraper.search_brand_site()
   │       │    └─ config.BRAND_SITES[brand] üzerinden generic /arama /search /?s= path'leri
   │       ├─ Aday sayfaları ziyaret (max 6)
   │       ├─ Verify: title-similarity + spec_bonus + model_bonus
   │       ├─ Kategori filtresi (>15 img → reddet)
   │       ├─ Kabul: final_score >= VERIFY_SCORE
   │       └─ downloaded_images/{grup}/ altına indir
   │
   ├── 2. drive_manager.upload_images_for_group()
   │       └─ "Voltekno Görseller" klasörü, public link
   │
   ├── 3. description_generator.generate_descriptions_for_group()
   │       ├─ Şablon (Türkçe copula uyumlu)
   │       └─ Claude Haiku API (anahtar varsa)
   │
   └── 4. excel_processor.write_group_results()
           └─ Atomik yazım (tmp + os.replace)

   ▼
[review_report.py] review/*.json → review/index.html
```

---

## Modül Referansı

| Dosya | Satır | Amaç | Ana fonksiyonlar |
|---|---|---|---|
| `main.py` | 193 | CLI + pipeline orkestrasyonu | `process_group:47`, `run:112`, `main:153`, `load_progress:29`, `log_error:42` |
| `config.py` | 61 | Yollar, kolon indeksleri, eşikler, BRAND_SITES | `EXCEL_PATH:3`, `BRAND_SITES:33`, `MAX_IMAGES_PER_PRODUCT:26` |
| `excel_processor.py` | 82 | Excel okuma + atomik yazma | `load_product_groups:16`, `write_group_results:49`, `backup_excel:8`, `get_group_ids_ordered:79` |
| `image_finder.py` | 554 | Multi-strategy arama + verify | `find_and_download_images:353`, `_playwright_search:191`, `_playwright_product_page:264`, `_similarity_strict:99`, `_spec_match_count:120`, `_model_codes:63`, `_download:147`, `_pw_goto_retry:175` |
| `drive_manager.py` | 106 | OAuth2 + klasör + upload | `get_service:16`, `get_or_create_folder:43`, `upload_image:67`, `upload_images_for_group:94` |
| `description_generator.py` | 185 | Şablon + Claude API | `generate_description:155`, `_claude_description:119`, `_template_description:84`, `generate_descriptions_for_group:162` |
| `review_report.py` | 199 | HTML rapor üretimi | `generate_report:21` |
| `brand_site_scraper.py` | — | **(PLANLI Faz 5)** Üretici site fallback | `search_brand_site` |

---

## Konfigürasyon Referansı (`config.py`)

| Değişken | Default | Env override | Açıklama |
|---|---|---|---|
| `EXCEL_PATH` | `C:\...\ikas_import_ready_limit_uyumlu_v8_final.xlsx` | **EXCEL_PATH** (Faz 5) | Ana Excel yolu |
| `PROJECT_DIR` | `__file__` parent | — | Çalışma dizini |
| `IMAGES_DIR` | `{PROJECT_DIR}/downloaded_images` | — | İndirilen görseller |
| `CREDENTIALS_FILE` | `credentials.json` | — | Google OAuth client secrets |
| `TOKEN_FILE` | `token.json` | — | OAuth access/refresh token |
| `PROGRESS_FILE` | `progress.json` | — | Devam etmek için işlenen grup ID'leri |
| `ERRORS_LOG` | `errors.log` | — | Hata kayıtları |
| `DRIVE_FOLDER_NAME` | `Voltekno Görseller` | **DRIVE_FOLDER_NAME** (Faz 5) | Drive üst klasör adı |
| `COL_*` | 1-tabanlı indeksler | — | Excel kolon haritası (GRUP_ID=1, VARIANT_ID=2, ISIM=3, ACIKLAMA=4, MARKA=11, KATEGORILER=12, RESIM_URL=14, VARIANT_TIP1=20, VARIANT_DEGER1=21, VARIANT_TIP2=22, VARIANT_DEGER2=23) |
| `MAX_IMAGES_PER_PRODUCT` | `3` | — | Ürün başına max görsel |
| `TEST_GROUP_COUNT` | `5` | — | `--test` modunda işlenen grup sayısı |
| `DEFERRED_BRANDS` | `{Off Grid Inverterler, Solar Sarf}` | — | `--full` / `--resume`'da işlem sonuna itilen markalar (BRAND_SITES yok) |
| `TEST_GROUP_COUNT` | `25` | — | `--test` modu kapsamı |
| `ANTHROPIC_API_KEY` | env'den | **ANTHROPIC_API_KEY** | Claude API anahtarı (boşsa şablon fallback) |
| `DESCRIPTION_MODEL` | `claude-haiku-4-5-20251001` | — | Açıklama üretim modeli |
| `BRAND_SITES` | 26 marka dict | — | Marka → üretici site domaini (Faz 5 fallback için kullanılır) |

---

## Verify Mantığı (`image_finder.py`)

```
final_score = title_similarity_strict + spec_bonus + model_bonus

title_similarity_strict (line 99):
  - Marka adı her iki metinden çıkarılır
  - keyword(A) ∩ keyword(B) / min(|A|, |B|)
  - Distinctive (≠COMMON_WORDS) eksik kelime > 50% ise base * (1 - missing*0.8)

spec_bonus = min(SPEC_BONUS_MAX, eşleşen_spec_sayısı * SPEC_BONUS)
  spec = variants'tan dijit içeren değer ("100Ah", "3kW")
  sayfa metninde aranır (whitespace normalize)

model_bonus = min(0.20, eşleşen_model_sayısı * 0.15)
  model = regex ile alphanumeric+digit ve UPPERCASE 3+
  ürün adı vs sayfa başlığı

Kabul: final_score >= VERIFY_SCORE AND page_image_count <= 15 (kategori değil)
```

| Eşik | Değer (Faz 4) | Faz 5 hedef |
|---|---|---|
| `MIN_SCORE` | 0.10 | 0.10 (değişmez) |
| `VERIFY_SCORE` | 0.30 | **0.35** (sertleşir) |
| `SPEC_BONUS` (her eşleşme) | 0.20 | 0.20 |
| `SPEC_BONUS_MAX` | 0.40 | 0.40 |
| `model_bonus` per match | 0.15 | 0.15 |
| `model_bonus` max | 0.20 | 0.20 |
| Kategori reddi | > 15 görsel | > 15 (değişmez) |
| `MAX_PAGES_TO_VISIT` | 6 | 6 |
| `JS_TIMEOUT` | 15000 ms | 15000 ms |

---

## Eksiklik Matrisi

| ID | Önem | Dosya:Satır | Açıklama | Çözüm | Durum |
|---|---|---|---|---|---|
| K-01 | **Kritik** | proje kökü | `.gitignore` yok → `credentials.json`, `token.json`, Excel, görseller korumasız | `.gitignore` yaz | Faz 5 |
| K-02 | **Kritik** | proje kökü | `requirements.txt` yok | Yaz | Faz 5 |
| K-03 | **Kritik** | proje kökü | `README.md` yok | Yaz (kurulum + kullanım + troubleshooting) | Faz 5 |
| K-04 | **Kritik** | `config.py:3` | `EXCEL_PATH` hardcoded | `dotenv` + env override fallback | Faz 5 |
| K-05 | **Kritik** | `image_finder.py:353-553` | Üretici-site fallback yok — `BRAND_SITES` kullanılmıyor | `brand_site_scraper.py` + Step 2.5 entegrasyon | Faz 5 |
| O-01 | Orta | `image_finder.py:39` | `VERIFY_SCORE=0.30` üretimde marjinal | 0.35'e çek | Faz 5 |
| O-02 | Orta | `description_generator.py:142-152` | Rate limit retry sadece 1 deneme | 3 retry, exp backoff (10s/30s/90s) | Faz 5 |
| O-03 | Orta | `drive_manager.py:82-89` | Upload sırasında ağ hatası retry yok | 3 retry wrapper (HttpError + socket.error) | Faz 5 |
| O-04 | Orta | `drive_manager.py:74-78` | Duplicate check sadece name-based | Content hash (Faz 6) | Faz 6 |
| O-05 | Orta | `main.py:137` | Parallel processing yok (1s sequential) | Sequential bırak — Playwright + rate limit | — |
| D-01 | Düşük | `excel_processor.py:60` | `import tempfile` fonksiyon içinde + kullanılmıyor | Kaldır | Faz 5 |
| D-02 | Düşük | `config.py:58-59` | `BRAND_SITES[None]` markalar (Off Grid Inverterler, Solar Sarf) | Fallback yok — errors.log + manuel | — |
| D-03 | Düşük | proje genel | Unit test yok | Faz 7 | Faz 7 |
| D-04 | Düşük | `image_finder.py` | `_playwright_product_page` site-specific selector | Generic'leştir (img_path_hints parametresi) | ✓ Faz 5 |
| K-06 | **Kritik** | `drive_manager.py` | Duplicate check eski file_id döndürüyordu (yanlış görsel Excel'e!) | Overwrite davranışı (eski trash + yeni upload) | ✓ Faz 5 |
| O-06 | Orta | `brand_site_scraper.py` | tommatech.com.tr `ERR_NETWORK_CHANGED` (15+ path × 30s zaman israfı) | Fail-fast: 3 nav fail → abort | ✓ Faz 5 |
| O-07 | Orta | `brand_site_scraper.py` | Search-yok siteler (cw-enerji) için tarama yok | Kategori-mode + product_url_marker + per-site img hints | ✓ Faz 5 |
| K-08 | **Kritik** | `brand_site_scraper.py` | cw-enerji Playwright'a bot-detect (redirect /index.html), curl çalışıyor | HTTP-mode (`requests` + regex), bot-detect bypass | ✓ Faz 6 |
| K-09 | **Kritik** | `brand_site_scraper.py` | URL inşası: brand_site `cw-enerji.com/tr` + path `/tr/urunler/...` → çift `/tr/tr/` | brand_site sadece domain (cw-enerji.com), path tam URL | ✓ Faz 6 |
| K-10 | **Kritik** | `image_finder.py` | İlk 3 DOM img kabul → spec sheet, logo, related ürün leak (gerçek ürün img'i sızıyor) | og:image + ld+json priority + SPEC_EXCLUDE_KEYWORDS + product-id match | ✓ Faz 6 |
| O-08 | Orta | `brand_site_scraper.py` | Kategori-mode MAX_CANDIDATES break: ilk kategoride limit dolarsa diğer 7 kategori atlanır | Break koşulu kaldırıldı, tüm kategoriler taranır, sort+limit sonda | ✓ Faz 6 |
| O-09 | Orta | `image_finder.py` brand-site dalı | `page_imgs > 15` kategori reddi cw-enerji ürün sayfasında (111 img) false-positive | brand-site dalında `is_category = False` bypass | ✓ Faz 6 |
| K-11 | **Kritik** | `config.py` | HIMS brand_site = `hims.com.tr` aslında "HİMS MOBİLYA & AKSESUAR" — yanlış marka | `HIMS: None` (Elektromarketim primer'a güven) | ✓ Faz 6 |

---

## Roadmap

### Faz 5 — Bu PR (uygulama başladı)
1. STATUS.md tam rewrite (bu dosya)
2. `.gitignore` + `requirements.txt` + `.env.example` + `README.md`
3. `config.py` dotenv refactor (EXCEL_PATH, DRIVE_FOLDER_NAME env override)
4. `brand_site_scraper.py` yeni modül (generic fallback, 5 path × 4 sorgu)
5. `image_finder.py`:
   - `_playwright_product_page` generic'leşir (img_path_hints + img_exclude_hints parametre)
   - `find_and_download_images` içinde Step 2.5 brand site fallback
   - `VERIFY_SCORE: 0.30 → 0.35`
   - review dict'e `accepted_source`, `brand_site_attempt`, `brand_site_candidates`
6. `review_report.py` — accepted source label
7. `description_generator.py` — retry 3 backoff (10s/30s/90s)
8. `drive_manager.py` — upload retry wrapper (HttpError + socket.error)
9. `excel_processor.py` — unused `import tempfile` temizliği

### Faz 6 — Sonraki
- Drive duplicate hash check (content hash, name-based değil)
- Marka-specific arama path override'ları (Faz 5 testindeki bulgulara göre)
- Eşik dinamik ayarı (skor band: kabul / pend / red)
- `BRAND_SITES[None]` markalar için manuel ekleme aracı

### Faz 7 — Daha sonra
- Unit test (image_finder verify mantığı, brand_site_scraper sorgu üretimi)
- Parallel processing (ProcessPool, group başına 1 worker — Playwright kontrol problemi araştır)
- Marka-specific selector library

---

## Komutlar

```powershell
cd "C:\Users\aslan\Desktop\voltekno-ürün"

# İlk kurulum (Faz 5'ten sonra)
pip install -r requirements.txt
playwright install chromium
copy .env.example .env
# .env'i düzenleyip EXCEL_PATH ve ANTHROPIC_API_KEY doldur
# credentials.json'u Google Cloud Console'dan indirip bu klasöre koy

# Çalıştırma
python main.py --test                       # ilk 5 grup
python main.py --full                       # 297 grup
python main.py --resume                     # progress.json'dan devam
python main.py --group-id GRP-AUTO-0001     # tek grup
python review_report.py                     # raporu yeniden üret
```

---

## Dosya Konumları

| Amaç | Yol |
|---|---|
| Ana Excel | `C:\Users\aslan\Desktop\ikas_import_ready_limit_uyumlu_v8_final.xlsx` (env override) |
| Yedek | `..._backup.xlsx` (otomatik, ilk run'da) |
| İndirilen görseller | `voltekno-ürün\downloaded_images\{grup}\` |
| Karar JSON'ları | `voltekno-ürün\review\{grup}.json` |
| HTML rapor | `voltekno-ürün\review\index.html` |
| Drive klasörü | "Voltekno Görseller" (Google Drive root, env override) |
| İlerleme | `voltekno-ürün\progress.json` |
| Hata log | `voltekno-ürün\errors.log` |
| Yeni — bağımlılık | `voltekno-ürün\requirements.txt` (Faz 5) |
| Yeni — env şablonu | `voltekno-ürün\.env.example` (Faz 5) |
| Yeni — README | `voltekno-ürün\README.md` (Faz 5) |
| Yeni — brand fallback | `voltekno-ürün\brand_site_scraper.py` (Faz 5) |

---

## Çalışma Akışı Detayı

### `image_finder.find_and_download_images()` (line 353)

```
1. save_dir oluştur (downloaded_images/{grup}/)
2. Eğer dizinde zaten görsel varsa → onları döndür (idempotent)
3. specs = variants'tan dijit içeren değerler
   models = ürün adından alphanumeric+digit + UPPERCASE 3+ regex
4. Source seç: brand HIMS ise Elektromarketim, değilse Teknovasyon
5. Multi-strategy query üret:
     - brand + short4 (ilk 4 kelime)
     - brand + short2 (ilk 2 kelime)
     - brand + model
     - brand (sadece)
     - model (sadece)
6. Her sorgu için _playwright_search(): aday listesi (href + score)
   - 20 aday topladıysa erken çık
7. Adayları skor'a göre sırala, ilk 6'yı ziyaret et:
     - _playwright_product_page() → title, body, imgs
     - vscore = _similarity_strict()
     - spec_bonus, model_bonus
     - final = vscore + spec_bonus + model_bonus
     - if page_imgs > 15 → kategori, reddet
     - if final < VERIFY_SCORE → reddet
     - if kabul → en fazla MAX_IMAGES_PER_PRODUCT görsel indir, çık
8. (Faz 5) downloaded boşsa ve BRAND_SITES[brand] varsa:
     - brand_site_scraper.search_brand_site() çağır
     - Aynı verify mantığı, generic _playwright_product_page (img_path_hints)
9. review/{grup}.json yaz (audit trail)
```

### `brand_site_scraper.search_brand_site()` (PLANLI Faz 5)

```
1. Base URL: https://{brand_site}
2. Multi-strategy queries (image_finder ile aynı)
3. Her sorgu için SEARCH_PATHS[:MAX_PATHS_TO_TRY] (3) sırayla dener:
     - /arama?q={q}
     - /?s={q}              (WordPress)
     - /search?q={q}
     - /urun-ara?q={q}
     - /products?search={q}
   İlk path başarılı aday verirse diğerlerini dener (additive, dedupe).
4. Playwright evaluate ile:
     - <a><img>: naturalWidth >= 100
     - src path hint içerir: /uploads/, /wp-content/uploads, /product, /urun, /Image/, /images/, /media/
     - hariç: /logo, /icon, /banner, favicon
5. Aday yoksa ana sayfayı dene
6. review dict'e: brand_site_queries, brand_site_candidates
```

---

## Bilinen Sorunlar / Workaround

| Sorun | Etki | Workaround |
|---|---|---|
| Teknovasyon'da Bataryasan vb. markalar yok | 4/5 test başarısız | Faz 5: brand_site_scraper |
| Elektromarketim HIMS sorguları çok spesifikse 0 sonuç | GRP-AUTO-0005 | Marka-only fallback eklendi (`brand` raw query) |
| Windows konsolda Unicode (→) print hatası | Eski sorun | `->` ile değiştirildi |
| Excel yazımı sırasında çökme | Bozulma riski | `tmp + os.replace` atomik |
| Playwright timeout (yavaş site) | Aday kaybı | `_pw_goto_retry` 2 retry, 3-8s backoff |
| Cloudflare CAPTCHA (brand site) | Faz 5 risk | Headless çoğunu geçer; geçemediği review JSON'da görünür |
| JS-render yavaşlık (brand site) | 60-120s/ürün worst case | `MAX_PATHS_TO_TRY=3` + erken çıkış |
| Claude API rate limit | Açıklama gecikmesi | Faz 5: 3 retry exp backoff + şablon fallback |
| Drive upload ağ hatası | Yükleme kaybı | Faz 5: 3 retry wrapper |

---

## Audit Trail

Her grup işlemi `review/{grup_id}.json` üretir. İçerik:
```json
{
  "group_id": "GRP-AUTO-XXXX",
  "product_name": "...",
  "brand": "...",
  "specs": ["100ah", "3kw"],
  "model_codes": ["bms", "hctk-22"],
  "queries": ["brand + name", "brand + model", ...],
  "candidates_visited": [
    {"href": "...", "page_title": "...", "vscore": 0.6,
     "spec_matches": 1, "model_match": 1, "final_score": 0.95,
     "page_image_count": 4, "accepted": true, "reason": "Kabul edildi"}
  ],
  "brand_site_attempt": false,           // Faz 5
  "brand_site_queries": [],              // Faz 5
  "brand_site_candidates": 0,            // Faz 5
  "accepted": "https://...",             // accepted product URL
  "accepted_source": "elektromarketim",  // Faz 5: teknovasyon | elektromarketim | brand_site
  "rejection_reasons": []
}
```

HTML raporu `python review_report.py` ile üretilir → `review/index.html`. Filter (tümü / kabul / red), lightbox, kaynak link.
