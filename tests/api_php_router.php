<?php
// Runs the plugin's api.php under `php -S` for tests/test_api_php.py, with stand-ins for the two FPP
// functions it calls. API_PHP, PASSWORD_ENABLE and MCP_TOKEN come from the environment.
function json($data)
{
    header('Content-Type: application/json; charset=utf-8');
    return json_encode($data);
}

function ReadSettingFromFile($name, $plugin = '')
{
    $value = getenv($plugin === '' && $name === 'passwordEnable' ? 'PASSWORD_ENABLE'
        : ($plugin === 'fpp-mcp' && $name === 'McpToken' ? 'MCP_TOKEN' : 'NO_SUCH_SETTING'));
    return $value; // false when not set, as FPP's returns for a setting that is not in the file
}

require getenv('API_PHP');
$routes = getEndpointsfppmcp();
if ($_SERVER['REQUEST_METHOD'] === $routes[0]['method'] && $_SERVER['REQUEST_URI'] === '/api/plugin/fpp-mcp/' . $routes[0]['endpoint']) {
    echo call_user_func($routes[0]['callback']);
} else {
    http_response_code(404);
}
