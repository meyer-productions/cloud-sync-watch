<?php
/**
 * Paketquelle für das Synology Paket-Zentrum.
 *
 * DSM fragt per POST an, was GitHub Pages mit 405 ablehnt. Diese Datei nimmt die Anfrage an und liefert
 * die Kataloge (packages.json) aus dem neuesten GitHub-Release jedes Projekts als eine Paketliste. Neue Versionen
 * erscheinen dadurch ohne Upload auf den Server. Eine neue App braucht nur eine Zeile in PROJECTS.
 */
declare(strict_types=1);

const PROJECTS = [
    'meyer-productions/cloud-sync-watch',
];
const WEBSITE = 'https://meyer.productions/projekte/';
const CACHE_SECONDS = 900;

function fetch_catalog(string $url): ?string
{
    // Nur Tests setzen DSM_GITHUB_URL und brauchen HTTP
    $protocols = getenv('DSM_GITHUB_URL') ? CURLPROTO_HTTP : CURLPROTO_HTTPS;
    $curl = curl_init($url);
    curl_setopt_array($curl, [
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_FOLLOWLOCATION => true,
        CURLOPT_MAXREDIRS => 5,
        CURLOPT_PROTOCOLS => $protocols,
        CURLOPT_REDIR_PROTOCOLS => $protocols,
        CURLOPT_CONNECTTIMEOUT => 5,
        CURLOPT_TIMEOUT => 10,
        CURLOPT_USERAGENT => 'dsm-package-source',
    ]);
    $body = curl_exec($curl);
    $status = curl_getinfo($curl, CURLINFO_RESPONSE_CODE);
    return is_string($body) && $status === 200 ? $body : null;
}

/** Liefert die Paketliste oder null, wenn der Inhalt kein gültiger Katalog ist. */
function parse_catalog(?string $json, string $project): ?array
{
    $data = $json === null ? null : json_decode($json, true);
    if (!is_array($data) || !is_array($data['packages'] ?? null)) {
        return null;
    }
    $pattern = '#^https://github\.com/' . preg_quote($project, '#') . '/releases/download/\w[\w.-]*/\w[\w.-]*\.spk$#D';
    foreach ($data['packages'] as $package) {
        $link = is_array($package) ? ($package['link'] ?? null) : null;
        if (!is_string($link) || preg_match($pattern, $link) !== 1) {
            return null;
        }
    }
    return $data['packages'];
}

function load_packages(string $project): ?array
{
    $url = (getenv('DSM_GITHUB_URL') ?: 'https://github.com') . '/' . $project . '/releases/latest/download/packages.json';
    $cache = sys_get_temp_dir() . '/dsm-source-' . md5($url) . '.json';
    // Das Temp-Verzeichnis kann geteilt sein: nur eigene Dateien verwenden
    $own = is_file($cache) && !is_link($cache) && fileowner($cache) === (function_exists('posix_geteuid') ? posix_geteuid() : getmyuid());
    $cached = $own ? parse_catalog((string) file_get_contents($cache), $project) : null;
    if ($cached !== null && time() - (int) filemtime($cache) < CACHE_SECONDS) {
        return $cached;
    }
    $json = fetch_catalog($url);
    $packages = parse_catalog($json, $project);
    if ($packages !== null) {
        // Über eine neue Datei ersetzen, damit nie ein fremder Link beschrieben wird
        $new = @tempnam(dirname($cache), 'dsm');
        if ($new !== false && (@file_put_contents($new, $json) === false || !@rename($new, $cache))) {
            @unlink($new);
        }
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
    header('Location: ' . WEBSITE, true, 302);
    exit;
}

header('Content-Type: application/json; charset=utf-8');
header('Cache-Control: no-store');

$packages = [];
if ((int) param('major') >= 7) {
    // Ist ein Projekt nicht abrufbar, bleiben die anderen sichtbar
    $catalogs = array_filter(array_map('load_packages', PROJECTS), 'is_array');
    $packages = array_merge([], ...array_values($catalogs));
    if ($catalogs === []) {
        http_response_code(503);
    }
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
