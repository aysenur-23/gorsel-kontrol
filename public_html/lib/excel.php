<?php
// Excel okuma/yazma — PhpSpreadsheet. Okuma disk cache'li (mtime).

use PhpOffice\PhpSpreadsheet\IOFactory;
use PhpOffice\PhpSpreadsheet\Cell\Coordinate;

function _cell(array $row, int $col1based) {
    // $row 0-indexli; sütun 1-based
    $i = $col1based - 1;
    return $row[$i] ?? null;
}
function _s(array $row, int $col1based): string {
    $v = _cell($row, $col1based);
    return $v === null ? '' : trim((string) $v);
}

/**
 * Excel'i grup grup satırlara çevir (excel_processor.load_product_groups eşdeğeri).
 * Sonuç mtime bazlı disk cache'ine yazılır → tekrar parse yok.
 * @return array<int,array> row_index => satır dict
 */
function excel_rows_flat(): array {
    $mtime = is_file(EXCEL_PATH) ? filemtime(EXCEL_PATH) : 0;
    // Cache taze mi?
    if (is_file(ROWS_CACHE)) {
        $c = json_decode(@file_get_contents(ROWS_CACHE), true);
        if (is_array($c) && ($c['mtime'] ?? null) === $mtime && isset($c['rows'])) {
            return $c['rows'];
        }
    }
    $rows = _excel_parse();
    @file_put_contents(ROWS_CACHE, json_encode(['mtime' => $mtime, 'rows' => $rows], JSON_UNESCAPED_UNICODE));
    return $rows;
}

function _excel_parse(): array {
    if (!is_file(EXCEL_PATH)) return [];
    $reader = IOFactory::createReader('Xlsx');
    $reader->setReadDataOnly(true);
    $spreadsheet = $reader->load(EXCEL_PATH);
    $sheet = $spreadsheet->getActiveSheet();
    // ÖNEMLİ: toArray() tüm sütunları (AK'ya kadar) okuyor → 15s.
    // Sadece ihtiyacımız olan A:W (1-23) aralığını oku → ~0.1s.
    $hr = $sheet->getHighestRow();
    $data = $sheet->rangeToArray('A1:W' . $hr, null, true, false, false);
    $spreadsheet->disconnectWorksheets();
    unset($spreadsheet);

    $out = [];
    $rowNum = 0;
    foreach ($data as $r) {
        $rowNum++;
        if ($rowNum < 2) continue; // başlık
        $grup = _s($r, COL_GRUP_ID);
        // Python arayüzüyle aynı şekilde grup ID'si boş satırları da koru.
        // Her satıra deterministik bir sanal grup vererek toplam satır sayısını
        // Excel ile eşit tutar ve düzenleme işlemlerini satır bazında mümkün kılar.
        if ($grup === '') $grup = 'UNGROUPED-ROW-' . $rowNum;
        $out[] = [
            'row_index'      => $rowNum,
            'grup_id'        => $grup,
            'variant_id'     => _cell($r, COL_VARIANT_ID),
            'isim'           => _s($r, COL_ISIM),
            'aciklama'       => _s($r, COL_ACIKLAMA),
            'marka'          => _s($r, COL_MARKA),
            'kategori'       => _s($r, COL_KATEGORILER),
            'resim_url'      => _s($r, COL_RESIM_URL),
            'variant_tip1'   => _s($r, COL_VARIANT_TIP1),
            'variant_deger1' => _s($r, COL_VARIANT_DEGER1),
            'variant_tip2'   => _s($r, COL_VARIANT_TIP2),
            'variant_deger2' => _s($r, COL_VARIANT_DEGER2),
            'satis_fiyati'   => _s($r, COL_SATIS_FIYATI),
            'indirimli_fiyat'=> _s($r, COL_INDIRIMLI),
            'alis_fiyati'    => _s($r, COL_ALIS_FIYATI),
            'barkod'         => _s($r, COL_BARKOD),
            'sku'            => _s($r, COL_SKU),
            'etiketler'      => _s($r, COL_ETIKETLER),
        ];
    }
    return $out;
}

// Yazılan hücreyi satır cache'inde yerinde güncelle → tam re-parse gerekmez.
// Cache mtime'ı yeni dosya mtime'ına çekilir ki taze sayılsın.
function _patch_rows_cache(int $rowIdx, int $column, string $value): void {
    if (!is_file(ROWS_CACHE)) return;  // cache yoksa bir sonraki okuma parse eder
    $c = json_decode(@file_get_contents(ROWS_CACHE), true);
    if (!is_array($c) || !isset($c['rows'])) { @unlink(ROWS_CACHE); return; }
    $map = [COL_RESIM_URL => 'resim_url', COL_ISIM => 'isim', COL_ACIKLAMA => 'aciklama'];
    $field = $map[$column] ?? null;
    if ($field === null) { @unlink(ROWS_CACHE); return; } // bilinmeyen sütun → güvenli tarafta sil
    foreach ($c['rows'] as &$r) {
        if (($r['row_index'] ?? null) === $rowIdx) { $r[$field] = $value; break; }
    }
    unset($r);
    $c['mtime'] = is_file(EXCEL_PATH) ? filemtime(EXCEL_PATH) : 0;
    @file_put_contents(ROWS_CACHE, json_encode($c, JSON_UNESCAPED_UNICODE));
}

// Tek satırın belirli alanını cache'ten oku
function excel_get_cell(int $rowIdx, string $field): string {
    foreach (excel_rows_flat() as $r) {
        if ($r['row_index'] === $rowIdx) return (string) ($r[$field] ?? '');
    }
    return '';
}

/**
 * Bir hücreyi Excel'e yaz (atomik). column: 1-based.
 * Yazınca satır cache'i geçersiz kılınır.
 */
function excel_write_cell(int $rowIdx, string $value, int $column): void {
    $lock = fopen(EXCEL_PATH . '.lock', 'c');
    if ($lock) flock($lock, LOCK_EX);
    try {
        $reader = IOFactory::createReader('Xlsx');
        // Yazma için stilleri de koru (read-only DEĞİL)
        $spreadsheet = $reader->load(EXCEL_PATH);
        $sheet = $spreadsheet->getActiveSheet();
        $colLetter = Coordinate::stringFromColumnIndex($column);
        $sheet->setCellValue($colLetter . $rowIdx, $value);
        $writer = IOFactory::createWriter($spreadsheet, 'Xlsx');
        $tmp = EXCEL_PATH . '.tmp';
        $writer->save($tmp);
        $spreadsheet->disconnectWorksheets();
        unset($spreadsheet);
        if (!@rename($tmp, EXCEL_PATH)) {
            @unlink($tmp);
            throw new RuntimeException('Excel dosyasi guncellenemedi');
        }
        // Cache'i SİLME (yeniden 15s parse etme); ilgili satırı yerinde yama.
        _patch_rows_cache($rowIdx, $column, $value);
    } finally {
        if ($lock) { flock($lock, LOCK_UN); fclose($lock); }
    }
}
