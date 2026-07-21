<?php
// Google Drive — yükleme, çöpe atma, klasör. drive_manager.py'nin PHP karşılığı.

use Google\Client as GoogleClient;
use Google\Service\Drive as GoogleDrive;
use Google\Service\Drive\DriveFile;
use Google\Service\Drive\Permission;

$GLOBALS['_drive_service'] = null;
$GLOBALS['_drive_folder']  = null;

/**
 * Yetkili Google\Service\Drive döndür.
 * token.json Python formatında ({token, refresh_token, ...}) → PHP client'a uyarlanır.
 * Access token süresi dolmuşsa refresh_token ile yenilenir ve token.json güncellenir.
 */
function drive_service(): GoogleDrive {
    if ($GLOBALS['_drive_service']) return $GLOBALS['_drive_service'];

    if (!is_file(CREDENTIALS_FILE)) {
        throw new RuntimeException('credentials.json bulunamadı: ' . CREDENTIALS_FILE);
    }
    if (!is_file(TOKEN_FILE)) {
        throw new RuntimeException('token.json bulunamadı. Yerelde bir kez oluşturup yükleyin.');
    }

    $client = new GoogleClient();
    $client->setAuthConfig(CREDENTIALS_FILE);
    $client->setScopes(['https://www.googleapis.com/auth/drive']);
    $client->setAccessType('offline');

    // SSL: uygulamayla gelen CA paketini kullan (sunucuda CA yoksa da çalışsın).
    $caBundle = __DIR__ . '/cacert.pem';
    if (is_file($caBundle)) {
        $client->setHttpClient(new \GuzzleHttp\Client([
            'verify' => $caBundle,
            'timeout' => 60,
        ]));
    }

    $tok = json_decode(file_get_contents(TOKEN_FILE), true) ?: [];
    $access  = $tok['token']         ?? ($tok['access_token'] ?? '');
    $refresh = $tok['refresh_token'] ?? '';

    if ($access !== '') {
        $client->setAccessToken([
            'access_token'  => $access,
            'refresh_token' => $refresh,
            'created'       => time() - 3600,   // süresi dolmuş varsay → gerekiyorsa yenilesin
            'expires_in'    => 3600,
        ]);
    }

    if ($client->isAccessTokenExpired()) {
        if ($refresh === '') {
            throw new RuntimeException('token.json refresh_token içermiyor; yeniden yetkilendirme gerekli.');
        }
        $new = $client->fetchAccessTokenWithRefreshToken($refresh);
        if (isset($new['error'])) {
            throw new RuntimeException('Drive token yenilenemedi: ' . ($new['error_description'] ?? $new['error']));
        }
        // token.json'ı güncelle (refresh_token'ı koru)
        $tok['token'] = $new['access_token'] ?? $access;
        if (!empty($new['refresh_token'])) $tok['refresh_token'] = $new['refresh_token'];
        @file_put_contents(TOKEN_FILE, json_encode($tok, JSON_UNESCAPED_UNICODE));
    }

    $GLOBALS['_drive_service'] = new GoogleDrive($client);
    return $GLOBALS['_drive_service'];
}

function drive_folder_id(): string {
    if ($GLOBALS['_drive_folder']) return $GLOBALS['_drive_folder'];
    $svc = drive_service();
    $name = str_replace("'", "\\'", DRIVE_FOLDER_NAME);
    $q = "name='$name' and mimeType='application/vnd.google-apps.folder' and trashed=false";
    $res = $svc->files->listFiles(['q' => $q, 'fields' => 'files(id,name)']);
    $files = $res->getFiles();
    if (count($files) > 0) {
        $GLOBALS['_drive_folder'] = $files[0]->getId();
    } else {
        $meta = new DriveFile(['name' => DRIVE_FOLDER_NAME, 'mimeType' => 'application/vnd.google-apps.folder']);
        $folder = $svc->files->create($meta, ['fields' => 'id']);
        $GLOBALS['_drive_folder'] = $folder->getId();
    }
    return $GLOBALS['_drive_folder'];
}

// Basit retry sarmalayıcı
function drive_retry(callable $fn, string $what, int $attempts = 3) {
    $lastErr = null;
    for ($i = 0; $i < $attempts; $i++) {
        try { return $fn(); }
        catch (Exception $e) {
            $lastErr = $e;
            if ($i === $attempts - 1) break;
            sleep(3 * ($i + 1));
        }
    }
    throw $lastErr;
}

function drive_verify_public_image(string $fileId, int $attempts = 5): string {
    $urls = [
        "https://drive.google.com/uc?export=view&id=$fileId",
        "https://drive.google.com/thumbnail?id=$fileId&sz=w2000",
    ];
    $lastError = 'public link not ready';
    $caBundle = __DIR__ . '/cacert.pem';

    for ($attempt = 0; $attempt < $attempts; $attempt++) {
        foreach ($urls as $url) {
            $ch = curl_init($url);
            $options = [
                CURLOPT_RETURNTRANSFER => true,
                CURLOPT_FOLLOWLOCATION => true,
                CURLOPT_TIMEOUT => 25,
                CURLOPT_CONNECTTIMEOUT => 10,
                CURLOPT_HTTPHEADER => ['User-Agent: Mozilla/5.0'],
            ];
            if (is_file($caBundle)) $options[CURLOPT_CAINFO] = $caBundle;
            curl_setopt_array($ch, $options);
            $body = curl_exec($ch);
            $status = (int) curl_getinfo($ch, CURLINFO_HTTP_CODE);
            $contentType = strtolower((string) curl_getinfo($ch, CURLINFO_CONTENT_TYPE));
            $curlError = curl_error($ch);
            curl_close($ch);

            if ($body !== false && $status === 200 && str_starts_with($contentType, 'image/') && strlen($body) >= 500) {
                return $url;
            }
            $lastError = $curlError !== ''
                ? $curlError
                : "status=$status, type=" . ($contentType ?: '-') . ', bytes=' . strlen((string)$body);
        }

        if ($attempt < $attempts - 1) sleep(min(2 ** $attempt, 8));
    }

    throw new RuntimeException('Drive public link verification failed: ' . $lastError);
}

/**
 * Yerel dosyayı Drive'a yükle ve anonim açıldığı doğrulanan linki döndür.
 * Aynı isimli eski dosyalar yeni dosya doğrulanana kadar korunur.
 */
function drive_upload(string $localPath, string $filename): string {
    $svc = drive_service();
    $folderId = drive_folder_id();

    $safe = str_replace("'", "\\'", $filename);
    $q = "name='$safe' and '$folderId' in parents and trashed=false";
    $existing = drive_retry(fn() => $svc->files->listFiles(['q' => $q, 'fields' => 'files(id,name)']), 'dup-check')->getFiles();
    $meta = new DriveFile(['name' => $filename, 'parents' => [$folderId]]);
    $content = file_get_contents($localPath);
    $mime = mime_content_type($localPath) ?: 'image/jpeg';
    $file = drive_retry(fn() => $svc->files->create($meta, [
        'data' => $content, 'mimeType' => $mime, 'uploadType' => 'multipart', 'fields' => 'id',
    ]), 'upload');
    $fileId = $file->getId();

    // Herkese açık okuma
    drive_retry(fn() => $svc->permissions->create($fileId, new Permission(['type' => 'anyone', 'role' => 'reader'])), 'perm');

    try {
        $publicUrl = drive_verify_public_image($fileId);
    } catch (Throwable $e) {
        try {
            drive_retry(fn() => $svc->files->update($fileId, new DriveFile(['trashed' => true])), 'trash-unverified');
        } catch (Throwable $cleanupError) { /* yoksay */ }
        throw $e;
    }

    foreach ($existing as $old) {
        try {
            drive_retry(fn() => $svc->files->update($old->getId(), new DriveFile(['trashed' => true])), 'trash-old');
        } catch (Throwable $e) { /* yoksay */ }
    }

    return $publicUrl;
}

function drive_trash(string $fileId): void {
    $svc = drive_service();
    drive_retry(fn() => $svc->files->update($fileId, new DriveFile(['trashed' => true])), 'trash');
}
