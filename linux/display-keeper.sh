#!/bin/bash
# First program on the hidden display (started by start.sh through gamescope): saves how to reach the display and
# then only waits. gamescope closes the display, with everything on it, when this ends.
for name in DISPLAY WAYLAND_DISPLAY GAMESCOPE_WAYLAND_DISPLAY XDG_RUNTIME_DIR; do
    [ -n "${!name}" ] && printf 'export %s=%q\n' "$name" "${!name}"
done > "$1.new"
mv "$1.new" "$1"
while true; do sleep 3600; done
