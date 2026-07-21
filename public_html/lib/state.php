<?php
// JSON durum dosyaları için yardımcılar (decisions/approvals/actions/text_edits)

function state_load(string $file): array {
    if (!is_file($file)) return [];
    $raw = @file_get_contents($file);
    if ($raw === false || $raw === '') return [];
    $d = json_decode($raw, true);
    return is_array($d) ? $d : [];
}

function state_save(string $file, array $data): void {
    $tmp = $file . '.tmp';
    file_put_contents($tmp, json_encode($data, JSON_UNESCAPED_UNICODE | JSON_PRETTY_PRINT), LOCK_EX);
    @rename($tmp, $file);
}

function now_ms(): int {
    return (int) round(microtime(true) * 1000);
}

// Satırın işlem geçmişine kayıt ekle (son 20 tutulur)
function append_action(int $rowIdx, string $action, array $extra = []): array {
    $log = state_load(ACTIONS_LOG_FILE);
    $key = (string) $rowIdx;
    $entry = array_merge(['action' => $action, 'ts' => now_ms()], $extra);
    if (!isset($log[$key]) || !is_array($log[$key])) $log[$key] = [];
    $log[$key][] = $entry;
    $log[$key] = array_slice($log[$key], -20);
    state_save(ACTIONS_LOG_FILE, $log);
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
