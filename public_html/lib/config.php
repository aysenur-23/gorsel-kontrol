<?php
// Voltekno İnceleme UI — PHP sürümü yapılandırması

// Klasörler
define('APP_ROOT', dirname(__DIR__));                 // .../public_html
define('DATA_DIR', APP_ROOT . '/data');               // xlsx + json + gizli dosyalar
define('UPLOAD_TMP', APP_ROOT . '/uploads/tmp');      // geçici indirmeler
define('IMG_CACHE', DATA_DIR . '/_img_cache');        // Drive thumbnail cache
define('ROWS_CACHE', DATA_DIR . '/_rows_cache.json'); // Excel satır snapshot cache

// Ana veri dosyaları
define('EXCEL_PATH', DATA_DIR . '/ikas_import_ready_limit_uyumlu_v8_final.xlsx');
define('DECISIONS_FILE', DATA_DIR . '/decisions.json');
define('APPROVALS_FILE', DATA_DIR . '/approvals.json');
define('ACTIONS_LOG_FILE', DATA_DIR . '/actions_log.json');
define('TEXT_EDITS_FILE', DATA_DIR . '/text_edits.json');
define('IMAGE_AUDIT_FILE', DATA_DIR . '/image_audit.json');
define('GEMINI_AUDIT_FILE', DATA_DIR . '/gemini_audit.json');

// Google Drive
define('CREDENTIALS_FILE', DATA_DIR . '/credentials.json');
define('TOKEN_FILE', DATA_DIR . '/token.json');
define('DRIVE_FOLDER_NAME', getenv('DRIVE_FOLDER_NAME') ?: 'Voltekno Görseller');

// Excel sütun indexleri (1-based) — config.py ile birebir aynı
const COL_GRUP_ID       = 1;
const COL_VARIANT_ID    = 2;
const COL_ISIM          = 3;
const COL_ACIKLAMA      = 4;
const COL_SATIS_FIYATI  = 5;
const COL_INDIRIMLI     = 6;
const COL_ALIS_FIYATI   = 7;
const COL_BARKOD        = 8;
const COL_SKU           = 9;
const COL_ETIKETLER     = 13;
const COL_MARKA         = 11;
const COL_KATEGORILER   = 12;
const COL_RESIM_URL     = 14;
const COL_VARIANT_TIP1  = 20;
const COL_VARIANT_DEGER1= 21;
const COL_VARIANT_TIP2  = 22;
const COL_VARIANT_DEGER2= 23;

// Klasörleri garanti et
foreach ([UPLOAD_TMP, IMG_CACHE] as $d) {
    if (!is_dir($d)) @mkdir($d, 0775, true);
}

// PhpSpreadsheet büyük dosya için bellek
@ini_set('memory_limit', '512M');
@set_time_limit(120);

// UTF-8 JSON çıktısı için
mb_internal_encoding('UTF-8');
