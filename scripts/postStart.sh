#!/bin/bash
# Starts the plugin's server in the background after fppd starts, as FPP's own user, never root.
# It listens on this device only; api.php is the way in.
# shellcheck source-path=SCRIPTDIR source=common.sh
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"

take_turn
stop_server # one left from before, so there are never two

touch "${PLUGIN_LOG}" && chown "${FPPUSER}:${FPPGROUP}" "${PLUGIN_LOG}" # root must not own the log
if [ ! -d "${PLUGIN_DIR}/lib" ]; then
    log "The Python packages are missing, so the server was not started; install the plugin again."
    exit 0
fi

# Installed or updated from FPP's web page, this script runs inside PHP's service, and a restart of PHP
# would end the server too. A scope of its own keeps it apart; without systemd, as in Docker, it goes without.
scope=()
if systemd-run --scope --quiet true 2> /dev/null; then
    scope=(systemd-run --scope --quiet --description="FPP MCP server")
fi

# systemd-run, setpriv and env each replace themselves with the next command, so $! is the server's own
# process id.
# The server writes little, so the log is opened once; a rotated log is let go at fppd's next start.
cd / || exit 0
nohup "${scope[@]}" setpriv --reuid "${FPPUSER}" --regid "${FPPGROUP}" --init-groups \
    env PYTHONPATH="${PLUGIN_DIR}/src:${PLUGIN_DIR}/lib" FPP_HOST=localhost \
    FPP_MCP_KEYCHAIN=off FPP_MCP_DATA_DIR="${PLUGIN_DATA}" \
    python3 -m fpp_mcp serve-http --host 127.0.0.1 --port 8765 \
    >> "${PLUGIN_LOG}" 2>&1 < /dev/null 9<&- &
echo $! > "${PID_FILE}"
# Until the command above has begun, its process does not look like our server and a stop would miss it.
for _ in 1 2 3 4 5 6 7 8 9 10; do
    server_pid > /dev/null && break
    sleep 0.1
done
exit 0
