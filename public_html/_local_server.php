<?php
// SADECE yerel test için router:  php -S localhost:8000 _local_server.php
// Hostinger'da kullanılmaz (orada Apache + .htaccess devreye girer).

$uri = parse_url($_SERVER['REQUEST_URI'] ?? '/', PHP_URL_PATH) ?: '/';

// /api/* → ön denetleyici
if (strpos($uri, '/api/') === 0) {
    require __DIR__ . '/api/router.php';
    return true;
}

// Gizli klasörlere erişimi engelle (canlıdaki .htaccess davranışı)
if (preg_match('#^/(data|lib|vendor|uploads|exports)(/|$)#', $uri)) {
    http_response_code(403);
    echo 'forbidden';
    return true;
}

// Kök → arayüz
if ($uri === '/' || $uri === '') {
    header('Content-Type: text/html; charset=utf-8');
    readfile(__DIR__ . '/index.html');
    return true;
}

// Var olan statik dosyayı php -S'in kendisi sunsun
$file = __DIR__ . $uri;
if (is_file($file)) return false;

// Aksi halde arayüze düş
header('Content-Type: text/html; charset=utf-8');
readfile(__DIR__ . '/index.html');
return true;
