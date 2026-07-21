# Voltekno İnceleme UI — Hostinger `public_html` (PHP) Kurulumu

Bu, uygulamanın **PHP sürümü**dür: doğrudan `public_html`'de çalışır, **Python App / Passenger gerektirmez.**
Arayüz aynı; arka uç PHP'ye taşındı. Görseller yine **Google Drive**'da tutulur (mevcut akış korundu),
veri `data/ikas_..._v8_final.xlsx` + JSON dosyalarında.

Hazır paket: bu depodaki **`public_html/`** klasörü. Kurulum = bu klasörün içeriğini Hostinger'a yüklemek.

---

## 0) Ön koşullar (Hostinger)

- **PHP 8.1 veya üstü** (hPanel → *PHP Configuration* / *MultiPHP Manager*).
- Şu PHP eklentileri açık olmalı (Hostinger'da standart olarak açıktır):
  `curl`, `openssl`, `mbstring`, `zip`, `gd`, `fileinfo`.
- Herhangi bir Hostinger paylaşımlı plan yeter (Python App gerekmez).

---

## 1) Yüklenecek dosyalar — `public_html/` içindekiler

```
public_html/
├── index.html            ← arayüz
├── .htaccess             ← yönlendirme + güvenlik  (ŞART)
├── .env                  ← ayar (Drive klasör adı)
├── composer.json
├── api/
│   └── router.php        ← tüm /api/* uçları
├── lib/
│   ├── bootstrap.php  config.php  state.php  excel.php  drive.php
│   └── cacert.pem        ← SSL sertifikaları (Drive bağlantısı için ŞART)
├── vendor/               ← PHP kütüphaneleri (PhpSpreadsheet + Google)
├── data/                 ← GİZLİ veri (aşağıya bak)  ← .htaccess ile web'e kapalı
│   ├── ikas_import_ready_limit_uyumlu_v8_final.xlsx
│   ├── credentials.json  token.json          ← Google kimlik
│   ├── actions_log.json  approvals.json  decisions.json  text_edits.json
│   ├── image_audit.json  gemini_audit.json   ← (varsa; Vision etiketleri)
│   └── .htaccess         ← "Require all denied"
├── uploads/tmp/          ← geçici (boş olabilir)
└── exports/              ← otomatik oluşur
```

> ⚠️ **En önemli kural:** `public_html` klasörünün **kendisini** değil, **içindekileri**
> Hostinger'daki `public_html` klasörünün içine koyacaksın. Yani sonuçta
> `.../public_html/index.html`, `.../public_html/api/router.php` olmalı.

---

## 2) Yükleme (iki yol)

**A) Hazır zip ile — önerilen (hızlı):**
Proje kökünde senin için hazırladığım **`voltekno_public_html.zip`** (≈3.2 MB) var.
İçindeki dosyalar `public_html`'in **içeriği** (ileri-bölü yollarıyla, Linux uyumlu).
1. Hostinger hPanel → **File Manager** → domainin `public_html`'ine gir.
2. **Upload** → `voltekno_public_html.zip`'i yükle.
3. Zip'e sağ tık → **Extract** (public_html içine açılır: `public_html/index.html`, `public_html/api/...`).
4. Zip'i sunucudan sil.

**B) FTP ile:** FileZilla vb. ile aynı dosyaları `public_html`'e kopyala.
(`vendor/` çok dosya içerdiğinden FTP yavaş olur; **zip yöntemi daha iyi.**)

### `vendor/` hakkında
Composer kütüphaneleri. İki seçeneğin var:
- **Yükle (kolay):** paketteki `vendor/` klasörünü olduğu gibi (zip içinde) yükle.
- **VEYA SSH varsa:** `public_html`'de şunu çalıştır → `composer install --no-dev`
  (Hostinger'da Composer, hPanel'in *Advanced → SSH Access* ile kullanılabilir.)

---

## 3) PHP sürümünü ayarla

hPanel → **PHP Configuration** (veya *MultiPHP Manager*) → domain için **PHP 8.1+** seç.
Aynı ekranda *PHP extensions* sekmesinden yukarıdaki eklentilerin açık olduğunu doğrula.

---

## 4) Test

1. Tarayıcıda domaini aç (örn. `https://siten.com`). Arayüz gelip **1282 ürünü** listelemeli.
2. Bir üründe: görsel **ekle** (URL/dosya), **sil**, **onayla**, ürün adı/açıklama **düzenle**.
3. Üstten **📦 Tümünü İndir (Excel)** → güncel Excel iner. **🕑 Değişiklikler** → geçmiş.
4. Açılmazsa → **Sorun Giderme** (aşağı).

---

## 5) Güvenlik (dikkat — erişim TAMAMEN AÇIK)

- Linki bilen **herkes** görsel ekleyip silebilir, metin düzenleyebilir, Excel indirebilir.
  Uygulamanın **Google Drive silme yetkisi** olduğunu unutma.
- `data/` klasörü (kimlik, token, Excel) `.htaccess` ile **web'den erişilemez** (403).
  Bu koruma için `public_html/.htaccess` ve `data/.htaccess`'in yüklendiğinden emin ol.
- İleride kötüye kullanım olursa: bana söyle, **tek ortak parola** eklemek kısa iş.

---

## 6) Google Drive oturumu

- Görsel ekleme/silme Drive'a bağlanır. `data/token.json` yerelde bir kez oluşturulmuş
  ve `refresh_token` içeriyor → sunucuda **otomatik yenilenir**, tarayıcıyla giriş gerekmez.
- Bir gün `invalid_grant` görürsen: yerelde yeniden yetkilendir, oluşan `token.json`'ı
  `data/` içine tekrar yükle.
- SSL hatası (`certificate`) alırsan `lib/cacert.pem` yüklenmemiştir — onu yükle.

---

## 7) Veriyi güncel tutma

`data/` içindeki dosyalar **paketlediğim andaki** durumdur. Yüklemeden önce en güncel
`ikas_..._v8_final.xlsx` ve JSON durum dosyalarını `data/`'ya kopyala. Site canlıyken yapılan
değişiklikler zaten sunucudaki `data/ikas_...xlsx`'e işlenir; **📦 Tümünü İndir** ile alınır.

---

## 7.5) Performans (hazır — ek ayar gerekmez)

Hız için şunlar zaten kodda:
- **Gzip:** `/api/rows` yanıtı (4.5 MB) sıkıştırılarak ~0.6 MB iniyor (7x).
- **Görseller doğrudan Google Drive'dan:** Kartlardaki görseller tarayıcıda doğrudan
  `drive.google.com/thumbnail` (≈57 KB, 400px) üzerinden yüklenir — **PHP sunucusu görsel
  trafiğine karışmaz**. Bu, paylaşımlı hosting'de eşzamanlı istekle süreç limitinin aşılıp
  **503 hatası** verilmesini önler. (Bir format başarısız olursa otomatik `lh3.googleusercontent.com`
  CDN'ine düşer; ikisi de olmazsa "(yüklenemedi)".)
- **Lazy loading:** Görseller yalnızca ekranda görününce yüklenir.
- **Excel önbelleği:** İlk okuma ~2 sn, sonrası anlık; değişiklikte satır bazlı yamalanır.

> `data/_img_cache` klasörünün **yazılabilir** olduğundan emin ol (Hostinger'da varsayılan olarak yazılabilir).
> Bazı büyük/sorunlu görseller Drive tarafında bozuk thumbnail döndürüp "(yüklenemedi)" gösterebilir —
> bu tek tek dosyaya özgüdür, sayfayı etkilemez.

## 8) Sorun Giderme

| Belirti | Çözüm |
|---|---|
| Sayfa boş / 500 hata | PHP 8.1+ seçili mi? Eklentiler açık mı? `vendor/` yüklendi mi? |
| `/api/...` 404 | `.htaccess` yüklendi mi, `mod_rewrite` aktif mi (Hostinger'da açık) |
| Görsel eklenince SSL hatası | `lib/cacert.pem` yüklü mü |
| `credentials.json bulunamadı` | `data/credentials.json` + `data/token.json` yüklü mü |
| İlk açılış yavaş | Normal: Excel ilk okumada ~2 sn parse edilir, sonra önbellekten hızlı |
| `data/dosya.xlsx` tarayıcıdan iniyor | İnmemeli — `.htaccess` eksik; yükle (güvenlik açığı) |

---

## Not: Bu depodaki Python dosyaları
`review_ui.py`, `passenger_wsgi.py`, `requirements-web.txt`, `DEPLOY_HOSTINGER.md` (Python App
sürümü) bu `public_html` kurulumunda **kullanılmaz** — yok sayabilirsin. PHP sürümü tek başına
`public_html/` klasöründe çalışır.
