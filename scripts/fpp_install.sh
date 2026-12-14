#!/bin/bash
# Installs the plugin's Python packages and starts its server. Safe to run again: FPP also runs it
# after an update.
set -e
# shellcheck source-path=SCRIPTDIR source=common.sh
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"

# Not declared in pluginInfo.json's dependencies.python: FPP installs those into the system Python, where
# they would shadow 8 packages the FPP image already has for every other program, and stay after an
# uninstall. In the plugin's own folder they touch nothing else and go away with the plugin.
# Same versions as pyproject.toml.
PACKAGES="mcp==2.3.0 httpx==0.29.0"
LIB="${PLUGIN_DIR}/lib"
WANTED="${PACKAGES} for $(python3 --version)"

if [ "$(cat "${LIB}/.installed" 2>/dev/null)" != "${WANTED}" ]; then
    echo "Installing ${PACKAGES} into ${LIB}"
    rm -rf "${LIB}.new"
    # Built beside the old one, so a failed download leaves a working plugin as it was.
    # shellcheck disable=SC2086 # one word per package
    python3 -m pip install --target "${LIB}.new" --no-cache-dir --root-user-action=ignore ${PACKAGES}
    echo "${WANTED}" > "${LIB}.new/.installed"
    take_turn # so no start meets a half-replaced folder
    stop_server
    rm -rf "${LIB}"
    mv "${LIB}.new" "${LIB}"
    exec 9<&- # postStart.sh below takes its own turn
fi
chown -R "${FPPUSER}:${FPPGROUP}" "${PLUGIN_DIR}"

# The settings page stores the token here; FPP keeps the mode when it writes the file. It starts with no
# token rather than empty, because FPP logs an error each time it reads an empty settings file.
[ -s "${PLUGIN_CONFIG}" ] || echo 'McpToken = ""' > "${PLUGIN_CONFIG}"
chown "${FPPUSER}:${FPPGROUP}" "${PLUGIN_CONFIG}"
chmod 600 "${PLUGIN_CONFIG}"

# FPP runs postStart.sh only when fppd starts; starting here saves restarting a running show.
"${PLUGIN_DIR}/scripts/postStart.sh"
echo "The FPP MCP server is starting; it answers at /api/plugin/fpp-mcp/mcp in a few seconds."
