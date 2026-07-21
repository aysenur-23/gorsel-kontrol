# Voltekno Ürün Otomasyonu

Excel'deki Voltekno ürün listesi (297 grup / 1974 SKU) için Türk distribütör sitelerinden (Teknovasyon, Elektromarketim) ve üretici sitelerinden görsel bulup Google Drive'a yükleyen, Claude API ile profesyonel açıklama üreten ve Excel'i güncelleyen sequential pipeline.

## Kurulum

**Gereksinimler:** Python 3.11+, Google hesabı (Drive erişimi için), opsiyonel: Anthropic API anahtarı.

```powershell
cd "C:\Users\aslan\Desktop\voltekno-ürün"

# 1. Bağımlılıklar
pip install -r requirements.txt
playwright install chromium

# 2. Environment
copy .env.example .env
# .env dosyasını düzenle: EXCEL_PATH ve (opsiyonel) ANTHROPIC_API_KEY doldur

# 3. Google OAuth
# Google Cloud Console → APIs & Services → Credentials → OAuth 2.0 Client ID (Desktop)
# İndir, "credentials.json" olarak proje köküne yerleştir
# İlk çalıştırmada tarayıcı açılır, izin ver — token.json otomatik oluşturulur
```

## Çalıştırma

```powershell
python main.py --test                       # ilk 5 grup (smoke test)
python main.py --full                       # tüm 297 grup
python main.py --resume                     # progress.json'dan devam
python main.py --group-id GRP-AUTO-0001     # tek grup
python review_report.py                     # raporu yeniden üret
```

## Mimari

```
Excel → main.py → process_group() per grup:
  1. image_finder.find_and_download_images()   # Playwright multi-strategy
       └─ Teknovasyon / Elektromarketim → brand site fallback
  2. drive_manager.upload_images_for_group()   # public link
  3. description_generator.generate_*()        # şablon veya Claude Haiku
  4. excel_processor.write_group_results()     # atomik (tmp + os.replace)
→ review_report.generate_report()              # HTML audit
```

Detaylı mimari, modül referansı, eşikler ve roadmap için `STATUS.md`.

## Çıktılar

| Yer | İçerik |
|---|---|
| `downloaded_images/{grup}/` | İndirilen görseller (`img_1.jpg`, `img_2.png`...) |
| `review/{grup}.json` | Karar trace (sorgular, adaylar, skorlar, ret sebepleri) |
| `review/index.html` | Görsel audit raporu — tarayıcıda aç |
| Google Drive "Voltekno Görseller" | Yüklenen görseller (public link) |
| Excel | RESIM_URL ve ACIKLAMA kolonları güncellenir |
| `progress.json` | Devam için işlenen grup ID'leri |
| `errors.log` | `{grup_id}\t{hata}` |

## Troubleshooting

**Playwright timeout veya çok yavaş:**
`image_finder.py` içindeki `JS_TIMEOUT` (15000 ms) ve `_pw_goto_retry` (2 retry, 3-8s backoff) yeterli olmazsa siteye özel ağ problemi olabilir. `errors.log` ve `review/{grup}.json` içindeki `candidates_visited` reason alanlarını kontrol et.

**Drive upload "quota exceeded" veya 5xx:**
Faz 5 sonrası `drive_manager.upload_image` 3 retry exp backoff (5s/10s/20s) ile sarmalanmıştır. Quota aşıldıysa Google Cloud Console → Drive API quota arttırma talep et.

**Anthropic API rate limit:**
Faz 5 sonrası `description_generator._claude_description` 3 retry (10s/30s/90s) yapıyor; tüm retry'lar başarısız olursa şablon (`_template_description`) fallback'e düşer — exception fırlatmaz.

**"Görsel bulunamadı" (review JSON'da `accepted: null`):**
`candidates_visited` ve `brand_site_candidates` boşsa kaynak sitelerde ürün yok veya arama path'leri yetersiz. Üretici site eklenmesi gerekebilir — `config.BRAND_SITES`'ta marka için site URL'i var mı kontrol et. Yoksa `errors.log`'a düşer, manuel ekleme gerekir.

**"Kategori sayfası reddedildi":**
`page_image_count > 15` koşulu listing sayfalarını filtreler. Doğru ürün sayfası başka bir adayda olabilir — `MAX_PAGES_TO_VISIT` (6) sınırını artırmak deneyebilir.

**Excel bozulması:**
Yazım atomik (`tmp + os.replace`) — kesinti olursa orijinal korunur. `*_backup.xlsx` ilk run'da otomatik alınır.

**`EXCEL_PATH` env override çalışmıyor:**
`.env` dosyası proje kökünde mi? `python -c "import config; print(config.EXCEL_PATH)"` ile kontrol et.

## Güvenlik

- `credentials.json` ve `token.json` `.gitignore`'da — commit edilmez. Refresh token erişimi sınırsızdır, paylaşılırsa Drive'a tam erişim verir.
- `.env` dosyası da `.gitignore`'da — API anahtarları korunur.
- Excel dosyaları da gitignore'da (ürün verisi).

## Modüller (kısa)

| Dosya | İşlev |
|---|---|
| `main.py` | CLI + pipeline orkestrasyonu |
| `config.py` | Yollar, eşikler, BRAND_SITES, env override |
| `excel_processor.py` | Excel okuma + atomik yazma |
| `image_finder.py` | Playwright multi-strategy + verify |
| `brand_site_scraper.py` | Üretici site generic fallback |
| `drive_manager.py` | OAuth2 + upload |
| `description_generator.py` | Şablon + Claude Haiku |
| `review_report.py` | HTML audit rapor |

Detay için her dosya başında modül docstring + `STATUS.md` modül referans tablosu.
