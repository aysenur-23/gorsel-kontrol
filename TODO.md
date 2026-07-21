# Voltekno Ürün Otomasyonu — Bitirme Planı

**Hedef:** 297 grubun tamamı için doğru görsel + doğru açıklama, Excel'e yazılı, Drive'a yüklenmiş.
**Yaklaşım:** Sırayla, her adımda sorun çöz, ölçümle, sonraki adıma geç.
**Son güncelleme:** 2026-05-20 (resume durduruldu, yeniden tasarım başlıyor)

---

## 📊 Mevcut durum

| Kategori | Adet | Aksiyon |
|---|---:|---|
| ✅ Doğru kabul (resume sırasında) | ~50 | Bırak, teyit et |
| 🔴 pHash kesin yanlış | 7 | Yeniden işle |
| ⚠ Şüpheli | 4 | Yeniden işle veya manuel |
| ❌ Görsel bulunamayan | 77 | Alternatif kaynak dene |
| ⏳ Henüz işlenmemiş | 159 | Sırayla işle |
| **Toplam** | **297** | |

---

## ADIM 1 — Pipeline'ı "self-correcting" yap (kritik)

**Süre tahmini:** 1.5 saat  
**Amaç:** Aynı görsel iki gruba düşemesin, yanlış kabul olmasın.

### 1.1 — `image_finder.py`'ye anlık pHash duplicate kontrolü ekle
**Dosya:** `image_finder.py`  
**Detay:**
- Modül seviyesinde `_ACCEPTED_PHASH_INDEX: dict[str, tuple[group_id, phash]]` cache
- Her kabul sonrası: yeni indirilen görseller hash'lenir, başka gruba ait olanlarla karşılaştırılır
- Distance ≤ 10 ise: bu adayı REDDET, sonraki adaya geç
- Cache her run'da `_accepted_phash_cache.json`'a serialize edilir → sonraki run da bilir
- Test: GRP-0017'yi yeniden işle, Trio Hybrid S img'ini reddetmeli

### 1.2 — `_similarity_strict()` cezasını sertleştir
**Dosya:** `image_finder.py:127`  
**Mevcut:** `if missing > 0.5: base * (1 - missing*0.8)`  
**Yeni:** `if missing >= 0.4: base * (1 - missing)` — daha agresif ceza  
**Etki:** Trio Inova/Castor/Zen → Hybrid S eşleşmesini reddetmeli

### 1.3 — Model kodu çıkarmayı zenginleştir
**Dosya:** `image_finder.py:82`  
**Yeni regex:** Trio model isimlerini (Inova, Castor, Zen, Plus-K, Hybrid-K, Hybrid-S) yakala.  
Pratik: Yer-bazlı çıkarım — "Trio" sonrası gelen ilk büyük harfli kelime model kodu.

### 1.4 — Çıktı: ADIM 1 sonu kontrol listesi
- [ ] pHash cache aktif, kabul aşamasında yazılıyor
- [ ] Test: GRP-0017 + GRP-0021 ardışık işlenirse, ikincisi Hybrid S kabul edilirken birincisi reject edilmeli
- [ ] `_similarity_strict("Trio Inova", "Trio Hybrid S 25kW HV", "TommaTech")` < 0.35 dönmeli
- [ ] STATUS.md'ye "ADIM 1 tamamlandı" notu

---

## ADIM 2 — Yanlış kabulleri temizle ve yeniden işle

**Süre tahmini:** 30 dk + 7 grup × ~2dk işlem = ~50dk  
**Amaç:** 7 KESIN YANLIŞ + 4 ŞÜPHELI grubu yeniden işle.

### 2.1 — `cleanup_wrong_matches.py` yaz
**Yeni dosya:** `cleanup_wrong_matches.py`  
**İçerik:** 11 grubu (0001, 0002, 0017-0020, 0039-0043) için:
- `downloaded_images/{grup}/` sil
- `progress.json`'dan çıkar (yeniden işlenmesi için)
- `review/{grup}.json` rename → `review/{grup}.before_phash_fix.json` (audit trail)
- Drive trash: Excel'deki ilgili `Resim URL` Drive ID'lerini trash'le
- Excel'de `Resim URL` ve `Açıklama` sütunlarını temizle (ilgili satırlar)

### 2.2 — Yeniden işle (--group-id sırayla)
```powershell
python main.py --group-id GRP-AUTO-0001
python main.py --group-id GRP-AUTO-0002
python main.py --group-id GRP-AUTO-0017
... vs (11 grup)
```
ADIM 1'deki yeni pipeline kullanır. Beklenti:
- Trio Inova/Castor/Zen → eşleşme bulunamadı (doğru!)  
- Trio Hybrid K → muhtemelen "Hybrid S" hala kabul edilir (manuel müdahale gerek)
- Bataryasan Abs/Metal → bataryasan.com'da varyant eşleşmesi
- R290/R32 Split → cw-enerji'de gerçekten yok, "bulunamadı" doğru sonuç

### 2.3 — Çıktı: ADIM 2 sonu kontrol listesi
- [ ] 11 grup yeniden işlendi
- [ ] pHash tekrar çalıştırıldı, duplicate listesi boş veya çok kısa
- [ ] STATUS.md güncel

---

## ADIM 3 — Eksik 77 grup için alternatif kaynakları aktive et

**Süre tahmini:** 3-4 saat  
**Amaç:** Marka bazında ek scraper'lar + verify mantığı.

### 3.1 — Marka × strateji matrisi

| Marka | Grup | Birincil | İkincil | Üçüncül | Strateji |
|---|---:|---|---|---|---|
| **Frecon** | 12 | teknovasyon (boş) | frecon.com.tr | bing image | Üretici sitesi direct |
| **İstabreeze** | 9 | teknovasyon | istabreeze.com | bing image | Üretici sitesi |
| **Mexxsun** | 8 | teknovasyon | mexxsun.com | bing image | Üretici sitesi |
| **Havensis** | 6 | teknovasyon | havensis.com | bing image | Üretici sitesi |
| **Deye** | 5 | teknovasyon | deye.com.cn (CN) | trendyol search | Çince site dikkat |
| **Alpex** | 4 | teknovasyon | alpex.com.tr | bing image | Üretici sitesi |
| **Orbus** | 4 | teknovasyon | orbus.com.tr | bing image | Üretici sitesi |
| **TommaTech kalan** | 13 | cw-enerji (boş) | tommatech.com.tr | bing image | Üretici site (NETWORK_CHANGED issue?) |
| **Apex/Electrozirve/Exelon/Lexron** | 12 | teknovasyon | brand site | bing | Hybrid |
| **HIMS** | 2 | elektromarketim (boş) | — | bing image | Manuel kalır |
| **Altech, NP Power** | 2 | teknovasyon | brand site | bing | Hybrid |

### 3.2 — `brand_site_scraper.py` genişletmeleri
- [ ] Frecon, İstabreeze, Mexxsun, Havensis için site-specific URL patterns ekle (eğer farklıysa)
- [ ] Tommatech.com.tr için `ERR_NETWORK_CHANGED` workaround: HTTP-mode + retry
- [ ] Çince site (deye.com.cn) için ek path varyantları

### 3.3 — `bing_image_search.py` yeni modül (NEW)
**Yeni dosya:** `bing_image_search.py`  
**Yaklaşım:**
- `bing.com/images/search?q={brand}+{product}&qft=+filterui:imagesize-large` ile arama
- Playwright ile aç, ilk 8 sonucun source domain'i + img URL'sini al
- Her sonuç için: source page'i ziyaret edip title alıp `_similarity_strict` uygula
- VERIFY_SCORE eşiği daha yüksek (0.45) — Bing genel arama olduğu için daha sıkı
- Domain blacklist: pinterest, reddit, blogspot, vs (gürültü kaynakları)

### 3.4 — `image_finder.py` çoklu strateji loop
- Strateji listesi: ["primary", "brand_site", "bing_images"]
- Her stratejide kabul olursa break, yoksa sonraki
- Her başarısız strateji `review.attempted_strategies` listesine eklenir
- En az 3 strateji denenmiş olmalı (boş sonuç bile)

### 3.5 — Çıktı: ADIM 3 sonu kontrol listesi
- [ ] Bing image search modülü çalışıyor (testte 5 ürün için doğru görsel buluyor)
- [ ] `find_and_download_images` 3 stratejiyi sırayla deniyor
- [ ] 77 eksik gruptan en az 40'ı için yeni görsel bulundu

---

## ADIM 4 — Victron için özel scraper (en büyük yığın)

**Süre tahmini:** 2 saat  
**Amaç:** 112 Victron grup için victronenergy.com direct scrape.

### 4.1 — Victron site analizi
- `https://www.victronenergy.com/` ürün kataloğu çok yapısal
- URL pattern: `/{kategori}/{slug}` (örn. `/inverters/phoenix-inverter`)
- og:image + structured data güvenilir
- İngilizce site (Excel'deki Türkçe isim → İngilizce çeviri gerekebilir veya model kodu yeterli)

### 4.2 — `victron_match.py` yeni modül (tommatech_match.py kalıbı)
- `https://www.victronenergy.com/search?term={query}` arama
- Veya kategori sayfası tarama (inverters, mppt, batteries, etc.)
- Model kodu eşleşmesi (Multiplus, Phoenix, BlueSolar, SmartSolar gibi)

### 4.3 — `image_finder.py`'ye Victron entegrasyonu
- `if brand == "Victron": from victron_match import search_victron`
- Diğer markalar için generic flow

### 4.4 — Test: 10 Victron grup için pipeline
- [ ] En az 8/10 doğru görsel
- [ ] Wattage/model kod uyumu sayfa içeriğinden teyit

---

## ADIM 5 — Tam çalışma: resume + cleanup loop

**Süre tahmini:** 4-6 saat (otomatik, sadece monitor)  
**Amaç:** 297 grubun tamamı için final pipeline.

### 5.1 — `python main.py --resume` yeni pipeline'la
- Background, monitor her 2dk

### 5.2 — Bitince pHash full validation
- Cross-group duplicate listesi boş olmalı (ADIM 1'deki check sayesinde)
- Kalan eksikleri identify et (görsel bulunamayan)

### 5.3 — Final cleanup
- Hala eksik kalanları `eksik_urun_listesi_final.csv`'ye yaz
- Marka × neden tablosu (manuel müdahale yol haritası)

---

## ADIM 6 — Manuel teyit + final teslim

**Süre tahmini:** 1-2 saat  
**Amaç:** Şüphelileri ele al, üretim için hazır hale getir.

### 6.1 — `review_ui.py` ile manuel teyit
- Düşük skorlu (0.4-0.6) kabuller gözden geçir
- Yanlışları "Sil" işaretle, Uygula

### 6.2 — Excel final kontrol
- Resim URL dolu / boş oranı
- Açıklama dolu / boş oranı
- Backup al

### 6.3 — STATUS.md final rapor
- Toplam başarı oranı
- Marka × sonuç tablosu
- Manuel müdahale gerek kalan listesi

---

## Çalışma kuralları

1. **Her ADIM tamamlanmadan sonrakine geçme.** Bir adımın acceptance criteria'sı tamam değilse, fix it.
2. **STATUS.md her adımda güncellenecek** — adımın sonunda durum + bulgular yazılır.
3. **Test-first her şey:** Önce 1-2 grupta dene, sonuç doğruysa toplu yap.
4. **pHash her büyük operasyonun sonunda çalıştırılacak** — duplicate detection.
5. **Backup öncelikli:** Excel'e yazmadan önce mevcut Excel sağlam mı kontrol et.

---

## Şu an

- ▶ ADIM 1.1 başlıyor: pHash duplicate kontrolü `image_finder.py`'ye eklenecek
- Resume durduruldu (134/297'de kalmıştı)
- STATUS.md güncel
