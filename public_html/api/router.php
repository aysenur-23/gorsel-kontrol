<?php
// /api/* ön denetleyici — tüm API uçları. review_ui.py Flask route'larının karşılığı.
require_once dirname(__DIR__) . '/lib/bootstrap.php';

// İstenen API yolunu çöz (Apache rewrite veya php -S ile aynı çalışır)
$uri  = parse_url($_SERVER['REQUEST_URI'] ?? '/', PHP_URL_PATH) ?: '/';
$pos  = strpos($uri, '/api/');
$path = $pos !== false ? substr($uri, $pos + 5) : '';
$path = trim($path, '/');
$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';

try {
    // ---- Dinamik yollar (prefix) ----
    if (str_starts_with($path, 'img/')) { return handle_img(substr($path, 4)); }
    if (str_starts_with($path, 'export/download/')) { return handle_export_download(substr($path, 16)); }

    switch ($path) {
        case 'rows':            return handle_rows();
        case 'stats':           return handle_stats();
        case 'changes':         return handle_changes();
        case 'decisions':       return json_out(state_load(DECISIONS_FILE));
        case 'approvals':       return json_out(state_load(APPROVALS_FILE));
        case 'decision':        return handle_decision();
        case 'row/approve':     return handle_approve();
        case 'row/edit_text':   return handle_edit_text();
        case 'description/image': return handle_description_image();
        case 'image/delete':    return handle_image_delete();
        case 'image/add_url':   return handle_image_add_url();
        case 'image/add_file':  return handle_image_add_file();
        case 'image/reorder':   return handle_image_reorder();
        case 'export/full':     return handle_export_full();
        case 'export/approved': return handle_export_approved();
        default:                json_err('bilinmeyen uç: ' . $path, 404);
    }
} catch (Throwable $e) {
    error_log('[api ' . $path . '] ' . $e->getMessage() . "\n" . $e->getTraceAsString());
    json_err('Sunucu hatası: ' . $e->getMessage(), 500);
}

// ============================ Uçlar ============================

function handle_rows(): void {
    $rows      = excel_rows_flat();
    $decisions = state_load(DECISIONS_FILE);
    $imgAudit  = state_load(IMAGE_AUDIT_FILE);
    $gemAudit  = state_load(GEMINI_AUDIT_FILE);
    $actions   = state_load(ACTIONS_LOG_FILE);
    $approvals = state_load(APPROVALS_FILE);
    $textEdits = state_load(TEXT_EDITS_FILE);

    $out = [];
    foreach ($rows as $r) {
        $ri  = (string) $r['row_index'];
        $url = $r['resim_url'] ?? '';
        $images = [];
        if ($url !== '') {
            foreach (explode(';', $url) as $u) {
                $u = trim($u);
                if ($u === '') continue;
                $fid = drive_id_from_url($u);
                if (!$fid) continue;
                $images[] = [
                    'file_id' => $fid,
                    'url'     => $u,
                    'flags'   => $imgAudit[$fid]['flags'] ?? [],
                    'gemini'  => $gemAudit[$fid] ?? null,
                ];
            }
        }
        $rowLog = $actions[$ri] ?? [];
        $lastAction = !empty($rowLog) ? end($rowLog) : null;
        $appMeta = $approvals[$ri] ?? null;
        $out[] = [
            'row_index'      => $r['row_index'],
            'grup_id'        => $r['grup_id'],
            'marka'          => $r['marka'],
            'isim'           => $r['isim'],
            'aciklama'       => $r['aciklama'],
            'kategori'       => $r['kategori'],
            'variant_tip1'   => $r['variant_tip1'],
            'variant_deger1' => $r['variant_deger1'],
            'variant_tip2'   => $r['variant_tip2'],
            'variant_deger2' => $r['variant_deger2'],
            'sku'            => $r['sku'],
            'barkod'         => $r['barkod'],
            'satis_fiyati'   => $r['satis_fiyati'],
            'indirimli_fiyat'=> $r['indirimli_fiyat'],
            'etiketler'      => $r['etiketler'],
            'resim_url'      => $url,
            'images'         => $images,
            'decision'       => $decisions[$ri]['action'] ?? null,
            'new_url'        => $decisions[$ri]['new_url'] ?? '',
            'actions_log'    => array_slice($rowLog, -5),
            'last_action'    => $lastAction,
            'approved'       => (bool) $appMeta,
            'approved_ts'    => $appMeta['ts'] ?? null,
            'edits'          => $textEdits[$ri] ?? (object)[],
        ];
    }
    json_out($out);
}

function handle_stats(): void {
    $rows = excel_rows_flat();
    $total = count($rows);
    $filled = 0;
    foreach ($rows as $r) if (($r['resim_url'] ?? '') !== '') $filled++;
    $decisions = state_load(DECISIONS_FILE);
    $by = ['keep' => 0, 'delete' => 0, 'update' => 0];
    foreach ($decisions as $d) { $a = $d['action'] ?? ''; if (isset($by[$a])) $by[$a]++; }
    json_out([
        'total_rows' => $total, 'filled' => $filled, 'empty' => $total - $filled,
        'pending_decisions' => count($decisions), 'by_action' => $by,
        'approved' => count(state_load(APPROVALS_FILE)),
    ]);
}

function handle_changes(): void {
    $log  = state_load(ACTIONS_LOG_FILE);
    $rows = excel_rows_flat();
    $label = [];
    foreach ($rows as $r) {
        $label[(string)$r['row_index']] = [
            'isim'    => mb_substr($r['isim'], 0, 70),
            'marka'   => $r['marka'],
            'grup_id' => $r['grup_id'],
        ];
    }
    $feed = [];
    $counts = ['add' => 0, 'delete' => 0, 'edit' => 0, 'approve' => 0, 'reorder' => 0];
    foreach ($log as $ri => $entries) {
        foreach ($entries as $e) {
            $a = $e['action'] ?? '';
            if ($a === 'add_url' || $a === 'add_file') $counts['add']++;
            elseif ($a === 'delete') $counts['delete']++;
            elseif (str_starts_with($a, 'edit_')) $counts['edit']++;
            elseif ($a === 'approve') $counts['approve']++;
            elseif ($a === 'reorder') $counts['reorder']++;
            $feed[] = [
                'row_index' => (int) $ri, 'action' => $a, 'ts' => $e['ts'] ?? 0,
                'old' => $e['old'] ?? '', 'new' => $e['new'] ?? '', 'source' => $e['source'] ?? '',
                'label' => $label[(string)$ri] ?? new stdClass(),
            ];
        }
    }
    usort($feed, fn($x, $y) => ($y['ts'] ?? 0) <=> ($x['ts'] ?? 0));
    json_out(['counts' => $counts, 'feed' => array_slice($feed, 0, 400), 'total' => count($feed)]);
}

function handle_decision(): void {
    $d = read_json_body();
    $ri = (string)($d['row_index'] ?? '');
    $action = $d['action'] ?? null;
    if ($action !== null && !in_array($action, ['keep', 'delete', 'update'], true)) json_err('geçersiz action');
    $dec = state_load(DECISIONS_FILE);
    if ($action === null) { unset($dec[$ri]); }
    else {
        $dec[$ri] = ['action' => $action];
        if ($action === 'update') $dec[$ri]['new_url'] = $d['new_url'] ?? '';
    }
    state_save(DECISIONS_FILE, $dec);
    json_out(['ok' => true, 'total_decisions' => count($dec)]);
}

function handle_approve(): void {
    $d = read_json_body();
    $ri = (string)($d['row_index'] ?? '');
    if ($ri === '') json_err('row_index gerekli');
    $approved = !empty($d['approved']);
    $ap = state_load(APPROVALS_FILE);
    if ($approved) { $ap[$ri] = ['approved' => true, 'ts' => now_ms()]; append_action((int)$ri, 'approve'); }
    else { unset($ap[$ri]); append_action((int)$ri, 'unapprove'); }
    state_save(APPROVALS_FILE, $ap);
    json_out(['ok' => true, 'approved' => $approved, 'total_approved' => count($ap)]);
}

function handle_edit_text(): void {
    $d = read_json_body();
    $ri = (int)($d['row_index'] ?? 0);
    $field = $d['field'] ?? '';
    $value = $d['value'] ?? null;
    $cols = ['isim' => COL_ISIM, 'aciklama' => COL_ACIKLAMA];
    if (!$ri || !isset($cols[$field]) || $value === null) json_err('row_index, geçerli field ve value gerekli');
    $value = trim((string)$value);
    $cur = excel_get_cell($ri, $field);
    if ($value === $cur) json_out(['ok' => true, 'changed' => false, 'value' => $value]);

    $edits = state_load(TEXT_EDITS_FILE);
    $key = (string)$ri;
    if (!isset($edits[$key])) $edits[$key] = [];
    if (!isset($edits[$key][$field])) {
        $edits[$key][$field] = ['old' => $cur, 'new' => $value, 'ts' => now_ms()];
    } else {
        $edits[$key][$field]['new'] = $value;
        $edits[$key][$field]['ts'] = now_ms();
    }
    state_save(TEXT_EDITS_FILE, $edits);
    excel_write_cell($ri, $value, $cols[$field]);
    append_action($ri, 'edit_' . $field, ['old' => mb_substr($cur, 0, 200), 'new' => mb_substr($value, 0, 200)]);
    json_out(['ok' => true, 'changed' => true, 'value' => $value, 'old' => $edits[$key][$field]['old']]);
}

function handle_description_image(): void {
    $ri = (int)($_POST['row_index'] ?? 0);
    if (!$ri || empty($_FILES['file'])) json_err('row_index ve file gerekli');

    $f = $_FILES['file'];
    if (($f['error'] ?? UPLOAD_ERR_NO_FILE) !== UPLOAD_ERR_OK) {
        json_err('yukleme hatasi: ' . ($f['error'] ?? 'bilinmeyen'));
    }

    $ext = strtolower(pathinfo($f['name'] ?? 'description-image', PATHINFO_EXTENSION));
    if (!in_array($ext, ['jpg', 'jpeg', 'png', 'webp', 'gif'], true)) {
        json_err('Sadece JPG, PNG, WEBP veya GIF yuklenebilir');
    }

    $stamp = (int) round(microtime(true) * 1000);
    $fname = "desc_row{$ri}_{$stamp}.{$ext}";
    $tmp = UPLOAD_TMP . '/' . $fname;
    if (!move_uploaded_file($f['tmp_name'], $tmp)) json_err('gecici dosya kaydedilemedi', 500);

    $size = @filesize($tmp) ?: 0;
    if ($size < 500) {
        @unlink($tmp);
        json_err('Dosya cok kucuk (<500B)');
    }
    if ($size > 12 * 1024 * 1024) {
        @unlink($tmp);
        json_err('Dosya 12 MB sinirini asiyor');
    }

    try {
        $driveUrl = drive_upload($tmp, $fname);
    } finally {
        @unlink($tmp);
    }

    $fid = drive_id_from_url($driveUrl);
    json_out([
        'ok' => true,
        'url' => $driveUrl,
        'file_id' => $fid,
        'preview_url' => $fid ? '/api/img/' . $fid : $driveUrl,
    ]);
}

function handle_image_delete(): void {
    $d = read_json_body();
    $ri = (int)($d['row_index'] ?? 0);
    $fid = $d['file_id'] ?? '';
    if (!$ri || !$fid) json_err('row_index ve file_id gerekli');

    $current = excel_get_cell($ri, 'resim_url');
    $kept = [];
    foreach (explode(';', $current) as $u) {
        $u = trim($u);
        if ($u === '') continue;
        if (drive_id_from_url($u) !== $fid) $kept[] = $u;
    }
    $newVal = implode(';', $kept);

    $driveOk = false; $driveErr = null;
    try { drive_trash($fid); $driveOk = true; }
    catch (Throwable $e) { $driveErr = mb_substr($e->getMessage(), 0, 200); }

    $changed = ($newVal !== $current);
    if ($changed) excel_write_cell($ri, $newVal, COL_RESIM_URL);
    append_action($ri, 'delete', ['file_id' => $fid, 'drive_ok' => $driveOk, 'excel_changed' => $changed, 'error' => $driveErr]);

    json_out(['ok' => $driveOk || $changed, 'drive_trashed' => $driveOk,
              'excel_changed' => $changed, 'new_value' => $newVal, 'error' => $driveErr]);
}

function _ext_from_bytes(string $head, string $srcUrl): string {
    if (str_starts_with($head, "\x89PNG")) return '.png';
    if (str_starts_with($head, "\xff\xd8\xff")) return '.jpg';
    if (str_starts_with($head, 'RIFF') && str_contains($head, 'WEBP')) return '.webp';
    if (str_starts_with($head, 'GIF87a') || str_starts_with($head, 'GIF89a')) return '.gif';
    if (preg_match('/\.(jpg|jpeg|png|webp|gif)(?:\?|$)/i', $srcUrl, $m)) return '.' . strtolower($m[1]);
    return '.jpg';
}

function handle_image_add_url(): void {
    $d = read_json_body();
    $ri = (int)($d['row_index'] ?? 0);
    $src = trim((string)($d['url'] ?? ''));
    $replace = !empty($d['replace']);
    if (!$ri || $src === '') json_err('row_index ve url gerekli');

    // İndir (gerçekçi başlıklar + Referer → hotlink aşımı)
    $pu = parse_url($src);
    $referer = ($pu['scheme'] ?? 'https') . '://' . ($pu['host'] ?? '') . '/';
    $ch = curl_init($src);
    curl_setopt_array($ch, [
        CURLOPT_RETURNTRANSFER => true, CURLOPT_FOLLOWLOCATION => true, CURLOPT_TIMEOUT => 25,
        CURLOPT_SSL_VERIFYPEER => false,
        CURLOPT_HTTPHEADER => [
            'User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36',
            'Accept: image/avif,image/webp,image/*,*/*;q=0.8', 'Referer: ' . $referer,
        ],
    ]);
    $body = curl_exec($ch);
    $status = curl_getinfo($ch, CURLINFO_HTTP_CODE);
    $ctype = curl_getinfo($ch, CURLINFO_CONTENT_TYPE) ?: '';
    curl_close($ch);
    if ($body === false || $status !== 200 || strlen($body) < 1000) {
        json_err("İndirme başarısız: status=$status, size=" . strlen((string)$body) . ", type=$ctype");
    }
    $head = substr($body, 0, 12);
    if (strpos($ctype, 'image') === false && !preg_match('/^(\x89PNG|\xff\xd8|RIFF|GIF8)/', $head)) {
        json_err("Görsel değil (Content-Type=$ctype). Doğrudan resim linki gir.");
    }

    $ext = _ext_from_bytes($head, $src);
    $fname = "ui_row{$ri}_" . time() . $ext;
    $tmp = UPLOAD_TMP . '/' . $fname;
    file_put_contents($tmp, $body);

    try {
        $driveUrl = drive_upload($tmp, $fname);
    } finally {
        @unlink($tmp);
    }

    $current = excel_get_cell($ri, 'resim_url');
    $trashedOld = [];
    if ($replace && $current !== '') {
        foreach (explode(';', $current) as $u) {
            $ofid = drive_id_from_url(trim($u));
            if ($ofid) { try { drive_trash($ofid); $trashedOld[] = $ofid; } catch (Throwable $e) {} }
        }
        $newVal = $driveUrl;
    } else {
        $newVal = $current !== '' ? ($current . ';' . $driveUrl) : $driveUrl;
    }
    excel_write_cell($ri, $newVal, COL_RESIM_URL);
    $newFid = drive_id_from_url($driveUrl);
    append_action($ri, 'add_url', ['file_id' => $newFid, 'url' => $driveUrl, 'source' => mb_substr($src, 0, 200), 'replaced' => $trashedOld]);
    json_out(['ok' => true, 'drive_url' => $driveUrl, 'file_id' => $newFid, 'new_value' => $newVal, 'trashed_old' => $trashedOld]);
}

function handle_image_add_file(): void {
    $ri = (int)($_POST['row_index'] ?? 0);
    $replace = ($_POST['replace'] ?? '') === '1';
    if (!$ri || empty($_FILES['file'])) json_err('row_index ve file gerekli');
    $f = $_FILES['file'];
    if ($f['error'] !== UPLOAD_ERR_OK) json_err('yükleme hatası: ' . $f['error']);
    $ext = strtolower(pathinfo($f['name'] ?? 'upload', PATHINFO_EXTENSION));
    if (!in_array($ext, ['jpg', 'jpeg', 'png', 'webp', 'gif'], true)) $ext = 'jpg';
    $fname = "ui_row{$ri}_" . time() . '.' . $ext;
    $tmp = UPLOAD_TMP . '/' . $fname;
    move_uploaded_file($f['tmp_name'], $tmp);
    if (filesize($tmp) < 500) { @unlink($tmp); json_err('Dosya çok küçük (<500B)'); }

    try {
        $driveUrl = drive_upload($tmp, $fname);
    } finally {
        @unlink($tmp);
    }

    $current = excel_get_cell($ri, 'resim_url');
    $trashedOld = [];
    if ($replace && $current !== '') {
        foreach (explode(';', $current) as $u) {
            $ofid = drive_id_from_url(trim($u));
            if ($ofid) { try { drive_trash($ofid); $trashedOld[] = $ofid; } catch (Throwable $e) {} }
        }
        $newVal = $driveUrl;
    } else {
        $newVal = $current !== '' ? ($current . ';' . $driveUrl) : $driveUrl;
    }
    excel_write_cell($ri, $newVal, COL_RESIM_URL);
    $newFid = drive_id_from_url($driveUrl);
    append_action($ri, 'add_file', ['file_id' => $newFid, 'url' => $driveUrl, 'source' => mb_substr($f['name'] ?? '', 0, 120), 'replaced' => $trashedOld]);
    json_out(['ok' => true, 'drive_url' => $driveUrl, 'file_id' => $newFid, 'new_value' => $newVal, 'trashed_old' => $trashedOld]);
}

function handle_image_reorder(): void {
    $d = read_json_body();
    $ri = (int)($d['row_index'] ?? 0);
    $order = $d['file_ids'] ?? null;
    if (!$ri || !is_array($order)) json_err('row_index ve file_ids (list) gerekli');
    $current = excel_get_cell($ri, 'resim_url');
    if ($current === '') json_err('hücre boş');

    $idToUrl = []; $extras = [];
    foreach (explode(';', $current) as $u) {
        $u = trim($u); if ($u === '') continue;
        $fid = drive_id_from_url($u);
        if ($fid) $idToUrl[$fid] = $u; else $extras[] = $u;
    }
    $ordered = []; $used = [];
    foreach ($order as $fid) { if (isset($idToUrl[$fid])) { $ordered[] = $idToUrl[$fid]; $used[$fid] = true; } }
    foreach ($idToUrl as $fid => $u) if (empty($used[$fid])) $ordered[] = $u;
    $ordered = array_merge($ordered, $extras);
    $newVal = implode(';', $ordered);

    $changed = ($newVal !== $current);
    if ($changed) { excel_write_cell($ri, $newVal, COL_RESIM_URL); append_action($ri, 'reorder', ['order' => $order]); }
    json_out(['ok' => true, 'new_value' => $newVal, 'changed' => $changed]);
}

function handle_export_full(): void {
    if (!is_file(EXCEL_PATH)) json_err('Excel yok', 404);
    $dl = 'voltekno_guncel_' . date('Y-m-d_Hi') . '.xlsx';
    header('Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');
    header('Content-Disposition: attachment; filename="' . $dl . '"');
    header('Content-Length: ' . filesize(EXCEL_PATH));
    readfile(EXCEL_PATH);
    exit;
}

function handle_export_approved(): void {
    $approvals = state_load(APPROVALS_FILE);
    if (empty($approvals)) json_err('Henüz onaylanmış satır yok', 400);
    $approvedRows = array_map('intval', array_keys($approvals));
    if (($_SERVER['REQUEST_METHOD'] ?? 'GET') === 'GET') {
        json_out(['approved_count' => count($approvedRows)]);
    }
    $set = array_flip($approvedRows);

    $reader = \PhpOffice\PhpSpreadsheet\IOFactory::createReader('Xlsx');
    $reader->setReadDataOnly(true);
    $src = $reader->load(EXCEL_PATH);
    $ss = $src->getActiveSheet();
    $data = $ss->toArray(null, true, false, false);
    $src->disconnectWorksheets(); unset($src);

    $dst = new \PhpOffice\PhpSpreadsheet\Spreadsheet();
    $ws = $dst->getActiveSheet();
    // Başlık (1. satır)
    $dstRow = 1;
    if (isset($data[0])) { _write_row($ws, $dstRow++, $data[0]); }
    $copied = 0;
    for ($i = 1; $i < count($data); $i++) {
        $excelRow = $i + 1; // 1-based, başlık dahil
        if (!isset($set[$excelRow])) continue;
        _write_row($ws, $dstRow++, $data[$i]);
        $copied++;
    }
    $outDir = APP_ROOT . '/exports';
    if (!is_dir($outDir)) @mkdir($outDir, 0775, true);
    $fname = 'ikas_onayli_' . date('Y-m-d_Hi') . '.xlsx';
    $out = $outDir . '/' . $fname;
    $writer = \PhpOffice\PhpSpreadsheet\IOFactory::createWriter($dst, 'Xlsx');
    $writer->save($out);
    $dst->disconnectWorksheets(); unset($dst);
    json_out(['ok' => true, 'approved_count' => $copied, 'filename' => $fname,
              'download_url' => '/api/export/download/' . $fname]);
}

function _write_row($ws, int $rowNum, array $vals): void {
    $col = 1;
    foreach ($vals as $v) {
        if ($v !== null && $v !== '') {
            $letter = \PhpOffice\PhpSpreadsheet\Cell\Coordinate::stringFromColumnIndex($col);
            $ws->setCellValueExplicit($letter . $rowNum, (string)$v,
                \PhpOffice\PhpSpreadsheet\Cell\DataType::TYPE_STRING);
        }
        $col++;
    }
}

function handle_export_download(string $filename): void {
    if (strpos($filename, '/') !== false || strpos($filename, '\\') !== false || strpos($filename, '..') !== false) json_err('geçersiz', 400);
    if (!str_ends_with($filename, '.xlsx')) json_err('geçersiz', 400);
    $p = APP_ROOT . '/exports/' . $filename;
    if (!is_file($p)) json_err('bulunamadı', 404);
    header('Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');
    header('Content-Disposition: attachment; filename="' . $filename . '"');
    header('Content-Length: ' . filesize($p));
    readfile($p);
    exit;
}

function handle_img(string $fileId): void {
    if (!preg_match('/^[A-Za-z0-9_-]+$/', $fileId)) { http_response_code(400); exit; }
    // İstenen genişlik: kart=400 (varsayılan), lightbox=1000.
    $sz = $_GET['sz'] ?? 'w400';
    if (!preg_match('/^w(\d{2,4})$/', $sz, $m)) { $sz = 'w400'; $width = 400; }
    else { $width = (int) $m[1]; }
    $cache = IMG_CACHE . '/' . $fileId . '_' . $sz . '.jpg';

    if (!is_file($cache) || filesize($cache) === 0) {
        // Drive'dan istenen boyutta indir (çoğu dosya zaten ~57KB/400px döner).
        // Büyük gelirse GD güvenlik ağı küçültür.
        $url = "https://drive.google.com/thumbnail?id=$fileId&sz=$sz";
        $ch = curl_init($url);
        curl_setopt_array($ch, [
            CURLOPT_RETURNTRANSFER => true, CURLOPT_FOLLOWLOCATION => true, CURLOPT_TIMEOUT => 15,
            CURLOPT_SSL_VERIFYPEER => false, CURLOPT_HTTPHEADER => ['User-Agent: Mozilla/5.0'],
        ]);
        $body = curl_exec($ch);
        $status = curl_getinfo($ch, CURLINFO_HTTP_CODE);
        curl_close($ch);
        // Gerçekten görsel mi? (HTML hata/onay sayfasını cache'leme!)
        $isImg = is_string($body) && strlen($body) > 500 &&
                 preg_match('/^(\x89PNG|\xff\xd8|GIF8|RIFF....WEBP)/s', substr($body, 0, 16));
        if ($status !== 200 || !$isImg) { http_response_code(404); exit; }

        // GD ile hedef genişliğe küçült (939KB → ~30KB). GD yoksa orijinali kullan.
        $out = _resize_jpeg($body, $width);
        file_put_contents($cache . '.tmp', $out !== null ? $out : $body);
        @rename($cache . '.tmp', $cache);
    }
    header('Content-Type: image/jpeg');
    header('Cache-Control: public, max-age=604800'); // 7 gün
    readfile($cache);
    exit;
}

// Görseli en fazla $maxW genişliğe küçült, JPEG döndür. Başarısızsa null.
function _resize_jpeg(string $data, int $maxW): ?string {
    if (!function_exists('imagecreatefromstring')) return null;
    $img = @imagecreatefromstring($data);
    if (!$img) return null;
    $w = imagesx($img); $h = imagesy($img);
    if ($w > $maxW) {
        $nh = (int) round($h * $maxW / $w);
        $resized = imagecreatetruecolor($maxW, $nh);
        // Beyaz zemin (şeffaf PNG'ler için)
        $white = imagecolorallocate($resized, 255, 255, 255);
        imagefilledrectangle($resized, 0, 0, $maxW, $nh, $white);
        imagecopyresampled($resized, $img, 0, 0, 0, 0, $maxW, $nh, $w, $h);
        imagedestroy($img);
        $img = $resized;
    }
    ob_start();
    imagejpeg($img, null, 82);
    $jpeg = ob_get_clean();
    imagedestroy($img);
    return $jpeg ?: null;
}
