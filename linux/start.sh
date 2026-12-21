#!/bin/bash
# Start the bot and the game on a hidden display of their own (gamescope), with its own mouse and keyboard: your
# desktop stays free. The bot starts the game and logs in by itself. Run setup.sh once before.
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"
check_basics
command -v gamescope >/dev/null || die "gamescope is not installed."
bot_running && die "The bot is running already. Stop it with linux/stop.sh"
cd "$ROOT" || exit 1
export PGBOT_SESSION="$ROOT"
if ! display_running; then
    # Game, bot and Wine must all be on the hidden display.
    prefix_free || die "Something still runs in $WINEPREFIX (the game or the bot window?). Close it first."
    size="${PGBOT_SIZE:-1280x720}" fps="${PGBOT_FPS:-15}"
    rm -f "$SESSION"
    setsid nohup gamescope --backend headless -W "${size%x*}" -H "${size#*x}" -w "${size%x*}" -h "${size#*x}" \
        -r "$fps" -o "$fps" -- "$ROOT/linux/display-keeper.sh" "$SESSION" > "$STATE/display.log" 2>&1 &
    for _ in $(seq 1 30); do [ -s "$SESSION" ] && break; sleep 1; done
    [ -s "$SESSION" ] || die "The hidden display did not start. Its log: $STATE/display.log"
fi
# shellcheck disable=SC1090
. "$SESSION"
shot="$(command -v gamescopectl)" && export PGBOT_GAMESCOPECTL="$shot"
rm -f logs/STOP logs/STOP_ORBIT
setsid nohup "$WINE" "$PGBOT_PYTHON" pgbot_server/run.py --start > "$STATE/bot.log" 2>&1 &
for _ in $(seq 1 20); do sleep 1; bot_running && break; done
sleep 5
bot_running || die "The bot did not start. Its output: $STATE/bot.log"
echo "The bot runs on the hidden display $DISPLAY. Watch it on the remote page or in the newest logs/bot-*.log"
echo "Stop it with linux/stop.sh"
