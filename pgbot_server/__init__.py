"""Headless mode: the bot on Linux under Wine, with the game on a hidden gamescope display of their own.

Started by linux/start.sh. Nothing in pgbot imports this package. run.py starts the normal bot after wine_mode.apply()
has replaced, for this process only:
- screenshots: PrintWindow returns an all-black picture of the game under Wine; gamescope's own screenshot is used.
- the PC-only parts: virtual desktops, the visible window.
Real input (SendInput) and no window guard come from the bot itself under Wine (pgbot/input/real.py); game and bot are
alone on their display, so real input disturbs nobody.
"""
