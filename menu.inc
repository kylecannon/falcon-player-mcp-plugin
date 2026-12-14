<?php
// FPP includes this once per menu, with $menu set to the menu's type and $plugin to this plugin's name.
if ($menu == 'content') {
    printf("<li><a href='plugin.php?plugin=%s&page=settings.php'>FPP MCP</a></li>\n", $plugin);
}
