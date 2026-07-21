<?php
// JSON durum dosyaları için yardımcılar (decisions/approvals/actions/text_edits)

function state_load(string $file): array {
    if (!is_file($file)) return [];
    $raw = @file_get_contents($file);
    if ($raw === false || $raw === '') return [];
    $d = json_decode($raw, true);
    return is_array($d) ? $d : [];
}

function state_write_unlocked(string $file, array $data): void {
    $json = json_encode($data, JSON_UNESCAPED_UNICODE | JSON_PRETTY_PRINT);
    if ($json === false) throw new RuntimeException('Durum verisi JSON olarak kodlanamadı');

    $tmp = $file . '.' . getmypid() . '.' . bin2hex(random_bytes(6)) . '.tmp';
    if (file_put_contents($tmp, $json, LOCK_EX) === false) {
        throw new RuntimeException('Geçici durum dosyası yazılamadı');
    }
    if (!@rename($tmp, $file)) {
        @unlink($tmp);
        throw new RuntimeException('Durum dosyası atomik olarak değiştirilemedi');
    }
}

/**
 * Bir JSON durum dosyasını süreçler arası kilit altında atomik günceller.
 * Callback güncellenmiş diziyi döndürmelidir.
 */
function state_update(string $file, callable $mutator): array {
    $lock = @fopen($file . '.lock', 'c+');
    if ($lock === false) throw new RuntimeException('Durum kilidi açılamadı');
    if (!flock($lock, LOCK_EX)) {
        fclose($lock);
        throw new RuntimeException('Durum kilidi alınamadı');
    }

    try {
        $current = state_load($file);
        $updated = $mutator($current);
        if (!is_array($updated)) throw new RuntimeException('Durum güncellemesi dizi döndürmedi');
        state_write_unlocked($file, $updated);
        return $updated;
    } finally {
        flock($lock, LOCK_UN);
        fclose($lock);
    }
}

function state_save(string $file, array $data): void {
    state_update($file, fn(array $current): array => $data);
}

function now_ms(): int {
    return (int) round(microtime(true) * 1000);
}

// Satırın işlem geçmişine kayıt ekle (son 20 tutulur)
function append_action(int $rowIdx, string $action, array $extra = []): array {
    $key = (string) $rowIdx;
    $entry = array_merge(['action' => $action, 'ts' => now_ms()], $extra);
    state_update(ACTIONS_LOG_FILE, function(array $log) use ($key, $entry): array {
        if (!isset($log[$key]) || !is_array($log[$key])) $log[$key] = [];
        $log[$key][] = $entry;
        $log[$key] = array_slice($log[$key], -20);
        return $log;
    });
    return $entry;
}

// Drive uc URL'inden file_id çıkar
function drive_id_from_url(string $url): ?string {
    if (preg_match('/[?&]id=([^&]+)/', $url, $m)) {
        return urldecode($m[1]);
    }
    return null;
}

// JSON yanıt gönder + çık. Büyük JSON'lar (özellikle /api/rows ~4.5MB) gzip'lenir.
function json_out($data, int $status = 200): void {
    // Sadece JSON yanıtları sıkıştır (dosya/görsel uçları Content-Length set ettiği için onlara dokunma).
    if (extension_loaded('zlib') && !ini_get('zlib.output_compression')
        && strpos($_SERVER['HTTP_ACCEPT_ENCODING'] ?? '', 'gzip') !== false) {
        @ob_start('ob_gzhandler');
    }
    http_response_code($status);
    header('Content-Type: application/json; charset=utf-8');
    echo json_encode($data, JSON_UNESCAPED_UNICODE);
    exit;
}

function json_err(string $msg, int $status = 400): void {
    json_out(['error' => $msg], $status);
}

// POST gövdesini JSON olarak oku
function read_json_body(): array {
    $raw = file_get_contents('php://input');
    if ($raw === '' || $raw === false) return [];
    $d = json_decode($raw, true);
    return is_array($d) ? $d : [];
}
