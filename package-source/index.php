<?php
/**
 * Paketquelle für das Synology Paket-Zentrum.
 *
 * DSM fragt per POST an, was GitHub Pages mit 405 ablehnt. Diese Datei nimmt die Anfrage an und liefert
 * den Katalog aus dem neuesten GitHub-Release. Neue Versionen erscheinen dadurch ohne Upload auf den Server.
 */
declare(strict_types=1);

const PROJECT = 'https://github.com/meyer-productions/cloud-sync-watch';
const CACHE_SECONDS = 900;

function fetch_catalog(string $url): ?string
{
    $curl = curl_init($url);
    curl_setopt_array($curl, [
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_FOLLOWLOCATION => true,
        CURLOPT_MAXREDIRS => 5,
        CURLOPT_CONNECTTIMEOUT => 5,
        CURLOPT_TIMEOUT => 10,
        CURLOPT_USERAGENT => 'dsm-package-source',
    ]);
    $body = curl_exec($curl);
    $status = curl_getinfo($curl, CURLINFO_RESPONSE_CODE);
    return is_string($body) && $status === 200 ? $body : null;
}

/** Liefert die Paketliste oder null, wenn der Inhalt kein gültiger Katalog ist. */
function parse_catalog(?string $json): ?array
{
    $data = $json === null ? null : json_decode($json, true);
    if (!is_array($data) || !is_array($data['packages'] ?? null)) {
        return null;
    }
    foreach ($data['packages'] as $package) {
        $link = is_array($package) ? ($package['link'] ?? null) : null;
        if (!is_string($link) || strpos($link, PROJECT . '/releases/download/') !== 0) {
            return null;
        }
    }
    return $data['packages'];
}

function load_packages(): ?array
{
    $url = getenv('DSM_CATALOG_URL') ?: PROJECT . '/releases/latest/download/packages.json';
    $cache = sys_get_temp_dir() . '/dsm-source-' . md5($url) . '.json';
    $cached = is_file($cache) ? parse_catalog((string) file_get_contents($cache)) : null;
    if ($cached !== null && time() - (int) filemtime($cache) < CACHE_SECONDS) {
        return $cached;
    }
    $json = fetch_catalog($url);
    $packages = parse_catalog($json);
    if ($packages !== null) {
        file_put_contents($cache, $json, LOCK_EX);
        return $packages;
    }
    if ($cached !== null) {
        touch($cache); // GitHub gestört: alten Stand weiter ausliefern, nicht bei jeder Anfrage neu versuchen
    }
    return $cached;
}

function param(string $name): string
{
    $value = $_POST[$name] ?? $_GET[$name] ?? '';
    return is_string($value) ? $value : '';
}

if (param('build') === '' && param('arch') === '') {
    header('Location: ' . PROJECT . '#installation', true, 302);
    exit;
}

header('Content-Type: application/json; charset=utf-8');
header('Cache-Control: no-store');

$packages = (int) param('major') >= 7 ? load_packages() : [];
if ($packages === null) {
    http_response_code(503);
    $packages = [];
}
$german = param('language') === 'ger';
foreach ($packages as &$package) {
    if ($german && isset($package['desc_ger'])) {
        $package['desc'] = $package['desc_ger'];
    }
    unset($package['desc_ger']);
}
unset($package);
echo json_encode(['packages' => $packages], JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
