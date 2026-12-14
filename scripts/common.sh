#!/bin/bash
# Shared by the plugin's scripts: where things are, and how to stop the server. Source it.
# FPP runs all of them as root with FPPDIR and SRCDIR set: the hooks around fppd's start and stop
# (fppinit, fppd_stop), and install and uninstall from the Plugin Manager.

# shellcheck disable=SC2034 # used by the scripts that source this

PLUGIN_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
: "${FPPDIR:=/opt/fpp}"
# shellcheck source=/dev/null
. "${FPPDIR}/scripts/common" # MEDIADIR, LOGDIR, CFGDIR, FPPUSER, FPPGROUP

PLUGIN_LOG="${LOGDIR}/plugin-fpp-mcp.log"
PLUGIN_CONFIG="${CFGDIR}/plugin.fpp-mcp"
PLUGIN_DATA="${MEDIADIR}/plugindata/fpp-mcp"
PID_FILE="${PLUGIN_DIR}/server.pid"

log() {
    echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "${PLUGIN_LOG}"
}

# take_turn: one script starts or stops the server at a time, or a second start could lose track of the
# first one's server. Waits up to 5 seconds, so fppd's stop is never held up for long. The lock is on the
# plugin's folder and ends with the script; a program left running must close it (9<&-).
take_turn() {
    exec 9< "${PLUGIN_DIR}"
    flock -w 5 9 || log "Another start or stop of the server is still running; going on without waiting for it."
}

# server_pid: the running server's process id, or nothing. After a power cut the PID file may name
# another program, so the command line must be ours too.
server_pid() {
    local pid
    pid="$(cat "${PID_FILE}" 2>/dev/null)"
    case "${pid}" in '' | *[!0-9]*) return 1 ;; esac
    case "$(ps -ww -p "${pid}" -o args= 2>/dev/null)" in
        *"fpp_mcp serve-http"*) echo "${pid}" ;;
        *) return 1 ;;
    esac
}

# stop_server: ends the server and removes its PID file. fppd's stop waits for this, so it returns as
# soon as the server is gone, and kills it after 2 seconds.
stop_server() {
    local pid
    if pid="$(server_pid)"; then
        kill "${pid}" 2>/dev/null || true
        for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
            kill -0 "${pid}" 2>/dev/null || break
            sleep 0.1
        done
        kill -9 "${pid}" 2>/dev/null || true # usually gone already
    fi
    rm -f "${PID_FILE}"
}
