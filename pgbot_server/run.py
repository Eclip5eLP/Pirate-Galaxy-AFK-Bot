"""Start the bot in server mode. Usage (under Wine, from the repository folder):
    wine 'C:\\Python313\\python.exe' pgbot_server/run.py [--start]
The bot window is hidden (gamescope would show it instead of the game); the remote page is the way to watch and
control it. --start: start the bot right away (the bot starts the game itself if it is not running)."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from pgbot_server import wine_mode  # noqa: E402


def main():
    wine_mode.apply()
    from pgbot.bot.core import Bot
    from pgbot.gui.app import ControlApp, STOP_FILE
    STOP_FILE.unlink(missing_ok=True)
    app = ControlApp(bot=Bot())
    app.root.withdraw()
    if "--start" in sys.argv[1:]:
        app.root.after(1500, app._start)
    app.run()


if __name__ == "__main__":
    main()
