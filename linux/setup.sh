#!/bin/bash
# Prepare the bot under Wine: installs its Python packages and opens its window on your desktop, to choose the mode and
# settings and to link the remote page. Close the window afterwards and run start.sh. Do not press Start in this
# window: on your own desktop the bot would use your mouse.
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"
check_basics
command -v gamescope >/dev/null || echo "Note: gamescope is not installed yet; start.sh needs it."
{ display_running || bot_running; } && die "The bot is running. Stop it first: linux/stop.sh"
prefix_free || die "Something still runs in $WINEPREFIX (the game?). Close it first."
cd "$ROOT" || exit 1
echo "Checking the Python packages ..."
"$WINE" "$PGBOT_PYTHON" -m pip install --disable-pip-version-check -q -r linux/requirements.txt \
    || die "The packages could not be installed."
echo "Opening the bot window ..."
"$WINE" "$PGBOT_PYTHON" run_gui.py
