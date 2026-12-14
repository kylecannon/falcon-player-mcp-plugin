<?php
// The plugin's settings page, shown inside FPP's plugin.php, which has loaded the plugin's settings.
$fppmcpUrl = 'http://' . $_SERVER['HTTP_HOST'] . '/api/plugin/fpp-mcp/mcp';
$fppmcpPasswordOn = ReadSettingFromFile('passwordEnable') === '1';
?>
<p>Agents on your network use this address: <code><?= htmlspecialchars($fppmcpUrl, ENT_QUOTES, 'UTF-8') ?></code></p>
<?php if ($fppmcpPasswordOn): ?>
<p>FPP's UI password is on, so every request needs it and the token below is not used.</p>
<?php else: ?>
<p>FPP's UI password is off. Anyone on your network can read this player's status, files, playlists, schedule and
    log here. Changes need the token below, sent in the <code>X-FPP-MCP-Token</code> header; with no token set,
    nothing can be changed.</p>
<p>The token stops changes nobody meant to make. It does not keep people out: without a UI password, FPP lets anyone
    on your network read its settings, this one included.</p>
<?php endif; ?>
<?php PrintPluginSettingGroup('fpp-mcp', 'fppMcp'); ?>
