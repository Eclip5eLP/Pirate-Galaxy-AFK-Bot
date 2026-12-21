# shellcheck shell=bash
# Shared by setup.sh, start.sh and stop.sh. Settings: environment variables, or lines in linux/local.env:
#   WINEPREFIX    the Wine prefix with the game and Python (default ~/.wine)
#   WINE          the wine command (default wine)
#   PGBOT_PYTHON  Python's Windows path in that prefix (default: found by itself)
#   PGBOT_FPS     frame rate of the hidden display (default 15)
#   PGBOT_SIZE    its size (default 1280x720)
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
# shellcheck disable=SC1091
[ -f "$ROOT/linux/local.env" ] && . "$ROOT/linux/local.env"
export WINEPREFIX="${WINEPREFIX:-$HOME/.wine}"
export WINEDEBUG="${WINEDEBUG:--all}"
WINE="${WINE:-wine}"
PATH="$PATH:/usr/games:/usr/local/games"
STATE="$ROOT/logs/linux"
SESSION="$STATE/display.env"

die() { echo "$*" >&2; exit 1; }

# Our own processes carry this mark (set by start.sh, inherited by everything it starts).
marked() {  # marked [text in the command line]: their process ids
    local dir pid
    for dir in /proc/[0-9]*; do
        pid="${dir#/proc/}"
        [ -O "$dir" ] && [ "$pid" != "$$" ] || continue
        { tr '\0' '\n' < "$dir/environ" | grep -qxF "PGBOT_SESSION=$ROOT"; } 2>/dev/null || continue
        if [ -n "${1:-}" ]; then
            { tr '\0' ' ' < "$dir/cmdline" | grep -qF -- "$1"; } 2>/dev/null || continue
        fi
        echo "$pid"
    done
}

bot_running() { [ -n "$(marked pgbot_server/run.py)" ]; }
display_running() { [ -s "$SESSION" ] && [ -n "$(marked linux/display-keeper.sh)" ]; }

prefix_server() {  # the wineserver of this prefix (it runs in a folder named after the prefix's device and inode)
    local name dir
    name="server-$(stat -L -c '%D-%i' "$WINEPREFIX" | awk -F- '{printf "%s-%x", $1, $2}')" || return
    for dir in /proc/[0-9]*; do
        [ -O "$dir" ] || continue
        case "$(readlink "$dir/cwd" 2>/dev/null)" in
            */"$name") case "$(cat "$dir/comm" 2>/dev/null)" in wineserver*) echo "${dir#/proc/}" ;; esac ;;
        esac
    done
}

prefix_free() {  # false while a program still runs in the prefix (Wine itself lingers a few seconds)
    for _ in $(seq 1 15); do [ -z "$(prefix_server)" ] && return 0; sleep 1; done
    return 1
}

find_python() {
    [ -n "${PGBOT_PYTHON:-}" ] && return
    local exe
    for exe in "$WINEPREFIX"/drive_c/Python313/python.exe "$WINEPREFIX/drive_c/Program Files/Python313/python.exe" \
               "$WINEPREFIX"/drive_c/users/*/AppData/Local/Programs/Python/Python313/python.exe; do
        [ -f "$exe" ] || continue
        # By its C: path: started by its Linux path Python does not find the files for its windows (Tcl).
        PGBOT_PYTHON="C:${exe#"$WINEPREFIX/drive_c"}"
        return
    done
    die "Python 3.13 for Windows (64-bit) is not installed in $WINEPREFIX. See the README, section Linux."
}

check_basics() {
    [ "$(id -u)" != 0 ] || die "Run this as your normal user, not as root."
    command -v "$WINE" >/dev/null || die "Wine is not installed (command '$WINE' not found)."
    [ -d "$WINEPREFIX/drive_c" ] || die "No Wine prefix at $WINEPREFIX. Set WINEPREFIX (see linux/common.sh)."
    find_python
    mkdir -p "$STATE"
}
