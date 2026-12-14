<?php
// POST /api/plugin/fpp-mcp/mcp: passes a Model Context Protocol request to the plugin's server on this
// player (scripts/postStart.sh) and returns its reply. FPP loads this file on every /api request, so it
// only declares functions, all prefixed fppmcp.

function getEndpointsfppmcp()
{
    return array(array('method' => 'POST', 'endpoint' => 'mcp', 'callback' => 'fppmcpForward'));
}

// Whether this request may change things. With FPP's UI password on, Apache has already asked for it
// (www/common/settings.php, SetupHtaccess). With it off, the token from the plugin's settings page must
// match; no token set means nothing may change.
function fppmcpMayWrite($passwordEnable, $token, $sent)
{
    if ($passwordEnable === '1') {
        return true;
    }
    return is_string($token) && $token !== '' && is_string($sent) && hash_equals($token, $sent);
}

// The headers to send on: the client's Mcp-* ones and its Content-Type (the server refuses anything but
// JSON), and our own word on writes. A browser's Origin goes too, so the
// server can refuse a request made by another website. Nothing else the client sent goes through, neither
// its token nor a copy of X-FPP-Writes.
function fppmcpHeaders($server, $mayWrite)
{
    $send = array(
        'Content-Type: ' . (isset($server['CONTENT_TYPE']) ? $server['CONTENT_TYPE'] : ''),
        'Accept: application/json, text/event-stream',
        'X-FPP-Writes: ' . ($mayWrite ? 'allowed' : 'refused'),
    );
    if (isset($server['HTTP_ORIGIN'])) {
        $send[] = 'Origin: ' . $server['HTTP_ORIGIN'];
    }
    foreach ($server as $name => $value) {
        if (strpos($name, 'HTTP_MCP_') === 0) {
            $send[] = str_replace('_', '-', substr($name, 5)) . ': ' . $value;
        }
    }
    return $send;
}

function fppmcpForward()
{
    $mayWrite = fppmcpMayWrite(
        ReadSettingFromFile('passwordEnable'),
        ReadSettingFromFile('McpToken', 'fpp-mcp'),
        isset($_SERVER['HTTP_X_FPP_MCP_TOKEN']) ? $_SERVER['HTTP_X_FPP_MCP_TOKEN'] : ''
    );
    $ch = curl_init('http://127.0.0.1:8765/mcp');
    curl_setopt_array($ch, array(
        CURLOPT_POST => true,
        CURLOPT_POSTFIELDS => file_get_contents('php://input'),
        CURLOPT_HTTPHEADER => fppmcpHeaders($_SERVER, $mayWrite),
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_CONNECTTIMEOUT => 3,
        CURLOPT_TIMEOUT => 60,
    ));
    $reply = curl_exec($ch);
    if ($reply === false) {
        http_response_code(502);
        return json(array('error' => 'The FPP MCP server on this player did not answer (it stops while fppd restarts); '
            . 'try again in a few seconds, then look in logs/plugin-fpp-mcp.log.'));
    }
    http_response_code(curl_getinfo($ch, CURLINFO_RESPONSE_CODE));
    $type = curl_getinfo($ch, CURLINFO_CONTENT_TYPE);
    if ($type) {
        header('Content-Type: ' . $type);
    }
    return $reply;
}
