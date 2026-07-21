<?php
// Ortak başlangıç: composer autoload + config + yardımcılar + .env

require_once __DIR__ . '/config.php';

// .env oku (varsa) — basit KEY=VALUE
$envFile = APP_ROOT . '/.env';
if (is_file($envFile)) {
    foreach (file($envFile, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES) as $line) {
        $line = trim($line);
        if ($line === '' || $line[0] === '#' || strpos($line, '=') === false) continue;
        [$k, $v] = explode('=', $line, 2);
        $k = trim($k); $v = trim($v);
        if ($k !== '' && getenv($k) === false) putenv("$k=$v");
    }
}

$autoload = APP_ROOT . '/vendor/autoload.php';
if (!is_file($autoload)) {
    http_response_code(500);
    header('Content-Type: application/json; charset=utf-8');
    echo json_encode(['error' => 'vendor/ yok. Sunucuda "composer install" çalıştırın.']);
    exit;
}
require_once $autoload;

require_once __DIR__ . '/state.php';
require_once __DIR__ . '/excel.php';
require_once __DIR__ . '/drive.php';
