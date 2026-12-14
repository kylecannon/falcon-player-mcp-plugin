#!/bin/bash
# Stops the server and removes what the plugin made. Safe to run twice. FPP deletes the plugin's
# folder afterwards.
# shellcheck source-path=SCRIPTDIR source=common.sh
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"

take_turn
stop_server
rm -rf "${PLUGIN_DIR:?}/lib" "${PLUGIN_DIR:?}/lib.new"
rm -f "${PLUGIN_LOG}" "${PLUGIN_LOG}".* # and FPP's rotated copies

# A Reinstall (FPP 10.4 sets this to 1) keeps the token.
if [ "${FPP_PLUGIN_REINSTALL:-0}" != "1" ]; then
    rm -f "${PLUGIN_CONFIG}"
fi

# Copies of playlists and the schedule from before a change are the owner's, so they stay.
if [ -d "${PLUGIN_DATA}" ]; then
    echo "Kept the playlist and schedule backups in ${PLUGIN_DATA}; delete that folder if you do not want them."
fi
exit 0
