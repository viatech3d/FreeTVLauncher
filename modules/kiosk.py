"""
Keeping the user in the launcher.

The keyboard shortcuts are filtered by the input service, which does it only
while the file written here stays fresh: a launcher that closes or hangs gives
the keyboard back. Desktop mode stops writing it. While locked, the window
cannot be closed, it takes the focus back when nothing else is open and, on
KDE, the screen corners do nothing. While a password is asked for, the launcher
does not cover the dialog and answers to nothing.
"""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from modules.atv.services import runtime_dir

ASK_MS = 2000
STATUS_SECONDS = 30
# processes that only live while a password is being asked for: one that stayed
# afterwards would leave the launcher deaf. Names as the kernel keeps them, 15
# characters at most
PROMPTS = {'pkexec', 'polkit-agent-he', 'ksshaskpass', 'ssh-askpass'}
PROMPT_AGE = 0.25               # seconds an answer is good for, with events pouring in
_asked = (-1.0, False)
# (group, key, value that turns it off) of kwinrc
CORNERS = [('Effect-overview', 'BorderActivate', '9'),
           ('Effect-windowview', 'BorderActivate', '9'),
           ('Effect-windowview', 'BorderActivateAll', '9'),
           ('TabBox', 'BorderActivate', '9'),
           ('TabBox', 'BorderAlternativeActivate', '9')] + [
    ('ElectricBorders', edge, 'None') for edge in
    ('Top', 'TopRight', 'Right', 'BottomRight', 'Bottom', 'BottomLeft', 'Left', 'TopLeft')]


def request_file():
    return runtime_dir() / 'freetvlauncher-keylock'


def installed_as_kiosk():
    config = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    return (config / 'systemd' / 'user' / 'freetvlauncher.service').exists()


def ask(on):
    """Ask the input service for the lock, or stop asking."""
    try:
        if on:
            request_file().touch()
        else:
            request_file().unlink(missing_ok=True)
    except OSError as e:
        print(f"keyboard lock: {e}")


def password_prompt(proc='/proc'):
    """Whether the system is asking for a password right now."""
    for comm in Path(proc).glob('[0-9]*/comm'):
        try:
            name = comm.read_text().strip()
        except OSError:                             # it just ended
            continue
        if name in PROMPTS or name.startswith('pinentry'):
            return True
    return False


def asking():
    """password_prompt(), cheap enough to ask on every key and mouse move."""
    global _asked
    now = time.monotonic()
    if now - _asked[0] > PROMPT_AGE:
        _asked = (now, password_prompt())
    return _asked[1]


def available():
    """The input service is running and can lock the keyboard."""
    path = runtime_dir() / 'freetvlauncher-keylock-status'
    try:
        return time.time() - path.stat().st_mtime < STATUS_SECONDS and path.read_text().strip() == 'ok'
    except OSError:
        return False


class ScreenCorners:
    """KWin's screen edges, off while locked. What was there is written down, to
    put it back even if the launcher died in between."""

    def __init__(self, data_dir, run=None):
        self.saved = Path(data_dir) / 'screen_corners.json'
        self.run = run or self._run
        self.off = False

    @staticmethod
    def _run(command):
        try:
            return subprocess.run(command, capture_output=True, text=True, timeout=3).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ''

    @staticmethod
    def tools():
        for version in ('6', '5'):
            read, write = shutil.which(f'kreadconfig{version}'), shutil.which(f'kwriteconfig{version}')
            if read and write:
                return read, write
        return None

    def set(self, off):
        if off == self.off and not (not off and self.saved.exists()):
            return
        tools = self.tools()
        if not tools:
            return
        read, write = tools

        def key(program, group, name):
            return [program, '--file', 'kwinrc', '--group', group, '--key', name]
        if off:
            if not self.saved.exists():             # else it holds the user's own already
                before = [[g, k, self.run(key(read, g, k))] for g, k, _ in CORNERS]
                self.saved.write_text(json.dumps(before), encoding='utf-8')
            for group, name, value in CORNERS:
                self.run(key(write, group, name) + [value])
        else:
            try:
                before = json.loads(self.saved.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                before = []
            for group, name, value in before:
                self.run(key(write, group, name) + ([value] if value else ['--delete']))
            self.saved.unlink(missing_ok=True)
        self.off = off
        self.run(['busctl', '--user', 'call', 'org.kde.KWin', '/KWin', 'org.kde.KWin', 'reconfigure'])
