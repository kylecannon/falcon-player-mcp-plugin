#!/bin/bash
# Stops the plugin's server before fppd stops.
# shellcheck source-path=SCRIPTDIR source=common.sh
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"

take_turn
stop_server
exit 0
