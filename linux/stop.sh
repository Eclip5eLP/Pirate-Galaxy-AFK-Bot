#!/bin/bash
# Stop the bot (into orbit first, so the ship is safe), then the game and the hidden display.
#   --bot-only   leave the game and the display running; start.sh then takes the game over
#   --force      do not wait for the orbit
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"
cd "$ROOT" || exit 1
bot_only="" force=""
for option in "$@"; do
    case "$option" in
        --bot-only) bot_only=1 ;;
        --force) force=1 ;;
        *) die "Unknown option $option (known: --bot-only, --force)" ;;
    esac
done

end() {  # end <process ids>: politely, then for good
    [ $# -gt 0 ] || return 0
    kill "$@" 2>/dev/null
    for _ in $(seq 1 10); do kill -0 "$@" 2>/dev/null || return 0; sleep 0.5; done
    kill -9 "$@" 2>/dev/null
}

if bot_running; then
    if [ -z "$force" ]; then
        echo "Stopping the bot in orbit (up to 15 min) ..."
        touch logs/STOP_ORBIT
        stopped=""
        for _ in $(seq 1 180); do
            # shellcheck disable=SC2012
            log="$(ls -t logs/bot-*.log 2>/dev/null | head -1)"
            if [ -n "$log" ] && tail -5 "$log" | tr -d '\r' | grep -q "status: Stopped$"; then stopped=1; break; fi
            bot_running || { stopped=1; break; }
            sleep 5
        done
        [ -n "$stopped" ] || die "The bot did not stop within 15 min; nothing was closed. linux/stop.sh --force closes it anyway."
    fi
    # shellcheck disable=SC2046
    end $(marked pgbot_server/run.py)
    echo "Bot stopped."
else
    echo "The bot is not running."
fi
rm -f logs/STOP_ORBIT
[ -n "$bot_only" ] && exit 0

# The game's folder, for the lock files its launcher leaves when it is closed this way (they block the next start).
folders=()
for pid in $(marked java); do
    dir="$(readlink "/proc/$pid/cwd" 2>/dev/null)"
    while [ -n "$dir" ] && [ "$dir" != / ]; do
        [ -f "$dir/Launcher.exe" ] && { folders+=("$dir"); break; }
        dir="$(dirname "$dir")"
    done
done
# Wine only if this session started it: then everything in the prefix is ours.
server="$(prefix_server)"
if [ -n "$server" ] && marked | grep -qx "$server"; then
    kill -INT "$server" 2>/dev/null
    for _ in $(seq 1 10); do [ -z "$(prefix_server)" ] && break; sleep 0.5; done
fi
# shellcheck disable=SC2046
end $(marked)
rm -f "$SESSION"
for dir in "${folders[@]}"; do
    rm -f "$dir/Pirate Galaxy_standalone.lock" "$dir/gamedata/Pirate Galaxy/application.lock"
done
echo "Game and display closed."
