"""
Turns the on-screen keyboard on and off in KDE Plasma.

KWin runs it as its input method (kwinrc), and needs KWIN_IM_SHOW_ALWAYS to
show it to a remote control: that one takes effect at the next sign in.
"""
import os
import shutil
import subprocess
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2]
KEY = ('--file', 'kwinrc', '--group', 'Wayland', '--key', 'InputMethod')


def _config():
    return Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')


def desktop_file():
    data = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share')
    return data / 'applications' / 'freetvlauncher-keyboard.desktop'


def env_file():
    return _config() / 'plasma-workspace' / 'env' / 'freetvlauncher-keyboard.sh'


def _previous():
    return _config() / 'FreeTVLauncher' / 'input_method.prev'


def _tool(name):
    return shutil.which(name + os.environ.get('KDE_SESSION_VERSION', '6'))


def supported():
    desktops = os.environ.get('XDG_CURRENT_DESKTOP', '').upper().split(':')
    return ('KDE' in desktops and os.environ.get('XDG_SESSION_TYPE') == 'wayland'
            and bool(_tool('kreadconfig') and _tool('kwriteconfig')))


def _current():
    return subprocess.run([_tool('kreadconfig'), *KEY], capture_output=True, text=True,
                          timeout=2, check=True).stdout.strip()


def _set(value):
    args = (value,) if value else ('--delete',)
    subprocess.run([_tool('kwriteconfig'), '--notify', *KEY, *args], timeout=2, check=True)


def enabled():
    try:
        return supported() and _current() == str(desktop_file())
    except (OSError, subprocess.SubprocessError):
        return False


def needs_sign_in():
    return os.environ.get('KWIN_IM_SHOW_ALWAYS') != '1'


def enable():
    old = _current()
    if old != str(desktop_file()):
        _previous().parent.mkdir(parents=True, exist_ok=True)
        _previous().write_text(old)
    desktop_file().parent.mkdir(parents=True, exist_ok=True)
    desktop_file().write_text(
        '[Desktop Entry]\n'
        'Type=Application\n'
        'Name=FreeTVLauncher Keyboard\n'
        f'Exec="{APP_DIR / "scripts" / "keyboard.sh"}"\n'
        'NoDisplay=true\n'
        'X-KDE-Wayland-VirtualKeyboard=true\n')
    env_file().parent.mkdir(parents=True, exist_ok=True)
    env_file().write_text('export KWIN_IM_SHOW_ALWAYS=1\n')
    _set(str(desktop_file()))


def disable():
    old = _previous().read_text().strip() if _previous().exists() else ''
    _set(old)
    for f in (desktop_file(), env_file(), _previous()):
        f.unlink(missing_ok=True)
